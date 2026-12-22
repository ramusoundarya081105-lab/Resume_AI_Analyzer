import json
import os
import re
import threading
from collections import defaultdict
from datetime import datetime

import anthropic
from dotenv import load_dotenv
from flask import Flask, Response, jsonify, request
from pypdf import PdfReader

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------- Find and load .env (checks a few likely places) ----------
ENV_CANDIDATES = [
    os.path.join(BASE_DIR, ".env"),
    os.path.join(BASE_DIR, "templates", ".env"),
    os.path.join(os.getcwd(), ".env"),
    os.path.join(BASE_DIR, ".env.txt"),
]
ENV_PATH = next((p for p in ENV_CANDIDATES if os.path.exists(p)), None)
if ENV_PATH:
    load_dotenv(ENV_PATH, override=True, encoding="utf-8-sig")

PLACEHOLDER = "paste-your-college-api-key-here"
API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip().strip('"').strip("'")
MODEL = os.getenv("MODEL", "claude-sonnet-5-5").strip()
PRICE_IN = float(os.getenv("PRICE_IN_PER_MTOK", "3"))
PRICE_OUT = float(os.getenv("PRICE_OUT_PER_MTOK", "15"))
BUDGET = float(os.getenv("BUDGET_USD", "0"))
USAGE_FILE = os.path.join(BASE_DIR, "usage_log.json")
MAX_TEXT_CHARS = 15000

print("-" * 60)
print("Project folder :", BASE_DIR)
print(".env file      :", ENV_PATH or "NOT FOUND (app.py pakkathula .env file create pannunga)")
if ENV_PATH and ENV_PATH != os.path.join(BASE_DIR, ".env"):
    print("WARNING        : .env thappana idathula/peyar la irukku. app.py kooda 'resume_ai' folder la '.env' nu rename/move pannunga.")
if not API_KEY:
    print("API key        : EMPTY (.env la ANTHROPIC_API_KEY= pinnadi key paste pannunga)")
elif API_KEY == PLACEHOLDER:
    print("API key        : innum placeholder-a dhan irukku, real key paste pannunga")
else:
    print(f"API key        : OK (length {len(API_KEY)})")
print("-" * 60)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
client = anthropic.Anthropic(api_key=API_KEY) if API_KEY and API_KEY != PLACEHOLDER else None
lock = threading.Lock()


# ---------- Helpers ----------
def mask_key(key):
    if not key or key == PLACEHOLDER:
        return ""
    return key[:8] + "..." + key[-4:] if len(key) > 14 else "****"


def load_usage():
    if os.path.exists(USAGE_FILE):
        try:
            with open(USAGE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return []
    return []


def log_usage(feature, response):
    entry = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "feature": feature,
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    }
    with lock:
        data = load_usage()
        data.append(entry)
        with open(USAGE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)


def cost(inp, out):
    return round(inp / 1e6 * PRICE_IN + out / 1e6 * PRICE_OUT, 4)


def friendly_error(e):
    if isinstance(e, anthropic.AuthenticationError):
        return "API key thappu or expire aayiduchu. .env file-la key-a check pannunga."
    if isinstance(e, anthropic.PermissionDeniedError):
        return "Indha key-ku indha model use panna permission illa. .env la MODEL maathi paarunga."
    if isinstance(e, anthropic.NotFoundError):
        return f"Model '{MODEL}' kedaikala. .env la MODEL name check pannunga."
    if isinstance(e, anthropic.RateLimitError):
        return "Rate limit / quota mudinjiduchu. Konjam neram kazhichu try pannunga."
    if isinstance(e, anthropic.APIConnectionError):
        return "Internet / API connection problem. Network check pannunga."
    if isinstance(e, anthropic.APIStatusError):
        return f"API error {e.status_code}: {e.message}"
    return str(e)


def ask_claude(feature, system, messages, max_tokens=4000):
    if client is None:
        raise RuntimeError(
            "ANTHROPIC_API_KEY set aagala. .env file la unga real key-a paste panni app-a restart pannunga."
        )
    resp = client.messages.create(
        model=MODEL, max_tokens=max_tokens, system=system, messages=messages
    )
    log_usage(feature, resp)
    # Some models send a "thinking" block first, so join only the text blocks
    return "".join(b.text for b in resp.content if b.type == "text")


def extract_json(text):
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("Model JSON return pannala. Marupadi try pannunga.")
    return json.loads(match.group(0))


# ---------- Routes ----------
@app.route("/")
def home():
    return Response(HTML_PAGE, mimetype="text/html")


@app.route("/api/analyze", methods=["POST"])
def analyze():
    resume_text = request.form.get("resume_text", "").strip()
    job_desc = request.form.get("job_description", "").strip()

    pdf = request.files.get("resume_pdf")
    if pdf and pdf.filename:
        try:
            reader = PdfReader(pdf)
            resume_text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
        except Exception:
            return jsonify(error="PDF padikka mudiyala. Vera PDF try pannunga or text paste pannunga."), 400
        if not resume_text:
            return jsonify(error="PDF la text illa (scanned image PDF-a irukalam). Text paste pannunga."), 400

    if not resume_text or not job_desc:
        return jsonify(error="Resume (text / PDF) and job description rendum venum."), 400

    system = (
        "You are an expert recruiter and resume reviewer. Reply with ONLY valid JSON, "
        "no extra text, no markdown fences, in exactly this shape: "
        '{"match_score": <integer 0-100>, "summary": "<2-3 sentences>", '
        '"matching_skills": ["..."], "missing_skills": ["..."], '
        '"improvements": ["<specific, actionable suggestion>"]}'
    )
    prompt = (
        f"JOB DESCRIPTION:\n{job_desc[:MAX_TEXT_CHARS]}\n\n"
        f"RESUME:\n{resume_text[:MAX_TEXT_CHARS]}"
    )
    try:
        text = ask_claude("analyzer", system, [{"role": "user", "content": prompt}])
        result = extract_json(text)
        save_report(result)
        return jsonify(result)
    except Exception as e:
        return jsonify(error=friendly_error(e)), 500


@app.route("/api/chat", methods=["POST"])
def chat():
    messages = (request.get_json(silent=True) or {}).get("messages", [])
    if not messages:
        return jsonify(error="No messages"), 400
    system = (
        "You are a friendly career assistant. Help with resumes, interviews, and job "
        "search. Keep answers short and practical. If the user writes in Tanglish "
        "(Tamil in English letters), reply in Tanglish."
    )
    try:
        return jsonify(reply=ask_claude("chatbot", system, messages[-20:], max_tokens=2000))
    except Exception as e:
        return jsonify(error=friendly_error(e)), 500


@app.route("/api/test-key", methods=["POST"])
def test_key():
    try:
        ask_claude("key-test", "Reply with the single word OK.",
                   [{"role": "user", "content": "ping"}], max_tokens=100)
        return jsonify(ok=True, message=f"Key work aagudhu! Model: {MODEL}")
    except Exception as e:
        return jsonify(ok=False, message=friendly_error(e)), 200


@app.route("/api/usage")
def usage():
    data = load_usage()
    total_in = sum(d["input_tokens"] for d in data)
    total_out = sum(d["output_tokens"] for d in data)
    total_cost = cost(total_in, total_out)

    by_feature = {}
    by_day = defaultdict(lambda: {"calls": 0, "input": 0, "output": 0})
    for d in data:
        f = by_feature.setdefault(d["feature"], {"calls": 0, "input": 0, "output": 0})
        f["calls"] += 1
        f["input"] += d["input_tokens"]
        f["output"] += d["output_tokens"]
        day = by_day[d["time"][:10]]
        day["calls"] += 1
        day["input"] += d["input_tokens"]
        day["output"] += d["output_tokens"]

    days = [
        {"day": k, **v, "cost": cost(v["input"], v["output"])}
        for k, v in sorted(by_day.items(), reverse=True)[:7]
    ]
    return jsonify(
        key_configured=client is not None,
        key_masked=mask_key(API_KEY),
        model=MODEL,
        total_calls=len(data),
        total_input_tokens=total_in,
        total_output_tokens=total_out,
        estimated_cost_usd=total_cost,
        budget_usd=BUDGET,
        budget_used_pct=round(total_cost / BUDGET * 100, 1) if BUDGET > 0 else None,
        by_feature=by_feature,
        by_day=days,
        recent=data[-10:][::-1],
    )


# ---------- CSV downloads ----------
REPORTS_FILE = os.path.join(BASE_DIR, "reports_log.json")


def _join(value, sep):
    if isinstance(value, list):
        return sep.join(str(x) for x in value)
    return "" if value is None else str(value)


def load_reports():
    if os.path.exists(REPORTS_FILE):
        try:
            with open(REPORTS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            return []
    return []


def save_report(result):
    entry = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "match_score": result.get("match_score", ""),
        "summary": result.get("summary", ""),
        "matching_skills": _join(result.get("matching_skills"), "; "),
        "missing_skills": _join(result.get("missing_skills"), "; "),
        "improvements": _join(result.get("improvements"), " | "),
    }
    with lock:
        data = load_reports()
        data.append(entry)
        with open(REPORTS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f)


def csv_response(filename, header, rows):
    import csv
    import io

    def safe(v):
        # stop Excel from running text that starts with = + - @ as a formula
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@") else v

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for r in rows:
        writer.writerow([safe(c) for c in r])
    # BOM at the start so Excel shows UTF-8 text correctly
    return Response(
        "\ufeff" + buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.route("/download/usage.csv")
def download_usage():
    rows = []
    for d in load_usage():
        i, o = d["input_tokens"], d["output_tokens"]
        rows.append([d["time"].replace("T", " "), d["feature"], i, o, i + o, cost(i, o)])
    return csv_response(
        f"api_usage_{datetime.now():%Y-%m-%d}.csv",
        ["time", "feature", "input_tokens", "output_tokens", "total_tokens", "estimated_cost_usd"],
        rows,
    )


@app.route("/download/reports.csv")
def download_reports():
    rows = [
        [r["time"].replace("T", " "), r["match_score"], r["summary"],
         r["matching_skills"], r["missing_skills"], r["improvements"]]
        for r in load_reports()
    ]
    return csv_response(
        f"resume_reports_{datetime.now():%Y-%m-%d}.csv",
        ["time", "match_score", "summary", "matching_skills", "missing_skills", "improvements"],
        rows,
    )


# ---------- Frontend (HTML is inside this file, no templates folder needed) ----------
HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Resume Matcher</title>
<style>
  :root {
    --ink:#0E1126;
    --panel:#161A33;
    --panel-2:#1E2342;
    --line:#2B3158;
    --text:#EEF0FA;
    --muted:#9AA1C7;
    --gold:#F2B84B;
    --gold-soft:#FFD98A;
    --mint:#5ED6C0;
    --coral:#FF7A7A;
    --serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;
    --sans:"Segoe UI Variable","Segoe UI",system-ui,-apple-system,Roboto,sans-serif;
  }
  * { box-sizing:border-box; }
  [hidden] { display:none !important; }
  html { color-scheme:dark; }
  body {
    margin:0; font-family:var(--sans); color:var(--text); line-height:1.55;
    background:
      radial-gradient(900px 500px at 85% -10%, rgba(242,184,75,.10), transparent 60%),
      var(--ink);
    background-attachment:fixed;
  }
  button, input, textarea { font:inherit; color:inherit; }
  :focus-visible { outline:2px solid var(--gold); outline-offset:2px; }

  /* ---------- Layout ---------- */
  .app { display:grid; grid-template-columns:240px minmax(0,1fr); min-height:100vh; }
  .rail {
    position:sticky; top:0; height:100vh; padding:26px 16px;
    display:flex; flex-direction:column; gap:30px;
    background:rgba(22,26,51,.65); border-right:1px solid var(--line);
  }
  .brand { display:flex; align-items:center; gap:12px; padding:0 8px; }
  .mark {
    width:38px; height:38px; border-radius:11px; display:grid; place-items:center;
    font-family:var(--serif); font-size:22px; font-weight:700; color:#1A1405;
    background:linear-gradient(135deg,var(--gold-soft),var(--gold));
  }
  .brand-name { font-family:var(--serif); font-size:19px; line-height:1.15; }
  .nav { display:flex; flex-direction:column; gap:4px; }
  .nav-btn {
    display:flex; align-items:center; gap:12px; width:100%; padding:11px 12px;
    background:none; border:0; border-radius:10px; cursor:pointer; color:var(--muted);
    text-align:left; transition:background .15s, color .15s;
  }
  .nav-btn svg { width:19px; height:19px; flex:none; stroke:currentColor; fill:none; stroke-width:1.7; stroke-linecap:round; stroke-linejoin:round; }
  .nav-btn:hover { background:var(--panel-2); color:var(--text); }
  .nav-btn.active { background:var(--panel-2); color:var(--text); box-shadow:inset 3px 0 0 var(--gold); }
  .status { margin-top:auto; display:flex; align-items:center; gap:10px; padding:10px 12px; font-size:13px; color:var(--muted); }
  .dot { width:9px; height:9px; border-radius:50%; background:var(--muted); flex:none; }
  .dot.on { background:var(--mint); box-shadow:0 0 0 4px rgba(94,214,192,.15); }
  .dot.off { background:var(--coral); box-shadow:0 0 0 4px rgba(255,122,122,.15); }

  .stage { padding:36px 44px 56px; max-width:1180px; width:100%; }
  .page-head { margin-bottom:26px; }
  .page-head h1 { margin:0 0 6px; font-family:var(--serif); font-weight:600; font-size:32px; letter-spacing:-.01em; }
  .page-head p { margin:0; color:var(--muted); max-width:60ch; }

  .panel { background:var(--panel); border:1px solid var(--line); border-radius:16px; padding:24px; }
  .split { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); gap:22px; align-items:start; }

  /* ---------- Form controls ---------- */
  label.field { display:block; margin:0 0 8px; font-size:14px; font-weight:600; }
  .gap { height:18px; }
  textarea, input[type=text] {
    width:100%; padding:13px 14px; border-radius:12px; border:1px solid var(--line);
    background:var(--ink); transition:border-color .15s, box-shadow .15s;
  }
  textarea { min-height:150px; resize:vertical; }
  textarea::placeholder, input::placeholder { color:#6B7299; }
  textarea:focus, input[type=text]:focus { outline:none; border-color:var(--gold); box-shadow:0 0 0 3px rgba(242,184,75,.18); }
  .filerow { display:flex; align-items:center; gap:12px; margin-top:10px; flex-wrap:wrap; }
  .hint { font-size:13px; color:var(--muted); }

  .btn {
    display:inline-flex; align-items:center; justify-content:center; gap:10px;
    padding:12px 22px; border-radius:12px; border:1px solid transparent; cursor:pointer;
    font-weight:600; transition:transform .12s, filter .15s, background .15s;
  }
  .btn:active { transform:translateY(1px); }
  .btn:disabled { opacity:.6; cursor:wait; }
  .btn-primary { color:#1A1405; background:linear-gradient(135deg,var(--gold-soft),var(--gold)); }
  .btn-primary:hover:not(:disabled) { filter:brightness(1.06); }
  .btn-ghost { background:transparent; border-color:var(--line); color:var(--text); }
  .btn-ghost:hover:not(:disabled) { background:var(--panel-2); }
  .btn-small { padding:8px 14px; font-size:14px; border-radius:10px; }
  .spin { width:16px; height:16px; border-radius:50%; border:2px solid rgba(26,20,5,.3); border-top-color:#1A1405; animation:spin .7s linear infinite; }
  .spin.light { border-color:rgba(238,240,250,.25); border-top-color:var(--text); }
  @keyframes spin { to { transform:rotate(360deg); } }

  /* ---------- Result ---------- */
  .result { background:linear-gradient(180deg,rgba(242,184,75,.06),transparent 120px), var(--panel); }
  .scorebar { display:flex; align-items:center; gap:24px; margin-bottom:22px; }
  .ring { position:relative; width:150px; height:150px; flex:none; }
  .ring svg { width:100%; height:100%; transform:rotate(-90deg); }
  .ring .track { fill:none; stroke:var(--line); stroke-width:9; }
  .ring .fill { fill:none; stroke:var(--ring,var(--gold)); stroke-width:9; stroke-linecap:round; transition:stroke-dashoffset 1.1s cubic-bezier(.2,.7,.2,1); }
  .ring .num { position:absolute; inset:0; display:grid; place-content:center; text-align:center; }
  .ring .num b { font-family:var(--serif); font-size:46px; line-height:1; font-weight:600; }
  .ring .num span { font-size:12px; color:var(--muted); margin-top:4px; }
  .verdict { font-family:var(--serif); font-size:22px; margin:0 0 6px; }
  .summary { margin:0; color:var(--muted); }
  .block { margin-top:20px; }
  .block h3 { margin:0 0 10px; font-size:15px; font-weight:600; }
  .chips { display:flex; flex-wrap:wrap; gap:8px; }
  .chip { padding:5px 12px; border-radius:99px; font-size:13px; border:1px solid; }
  .chip.good { color:var(--mint); border-color:rgba(94,214,192,.4); background:rgba(94,214,192,.08); }
  .chip.miss { color:var(--coral); border-color:rgba(255,122,122,.4); background:rgba(255,122,122,.08); }
  .fixes { margin:0; padding:0; list-style:none; display:grid; gap:10px; }
  .fixes li { position:relative; padding:10px 12px 10px 38px; border-radius:10px; background:var(--panel-2); font-size:14.5px; }
  .fixes li::before { content:""; position:absolute; left:14px; top:17px; width:9px; height:9px; border-radius:50%; background:var(--gold); }
  .empty { text-align:center; padding:34px 10px; color:var(--muted); }
  .empty .ring { margin:0 auto 18px; opacity:.55; }
  .empty p { margin:0; }
  .error { color:var(--coral); margin:0; }

  /* ---------- Chat ---------- */
  .chat { display:flex; flex-direction:column; height:min(680px, calc(100vh - 230px)); min-height:430px; padding:0; overflow:hidden; }
  .msgs { flex:1; overflow-y:auto; padding:22px; display:flex; flex-direction:column; gap:12px; }
  .msg { max-width:78%; padding:11px 15px; border-radius:16px; white-space:pre-wrap; word-wrap:break-word; }
  .msg.bot { align-self:flex-start; background:var(--panel-2); border-bottom-left-radius:5px; }
  .msg.user { align-self:flex-end; color:#1A1405; background:linear-gradient(135deg,var(--gold-soft),var(--gold)); border-bottom-right-radius:5px; }
  .msg.fail { color:var(--coral); border:1px solid rgba(255,122,122,.4); background:rgba(255,122,122,.07); }
  .typing { display:inline-flex; gap:5px; padding:4px 0; }
  .typing i { width:7px; height:7px; border-radius:50%; background:var(--muted); animation:blink 1.1s infinite ease-in-out; }
  .typing i:nth-child(2) { animation-delay:.15s; }
  .typing i:nth-child(3) { animation-delay:.3s; }
  @keyframes blink { 0%,80%,100% { opacity:.25; } 40% { opacity:1; } }
  .starters { display:flex; flex-wrap:wrap; gap:8px; padding:0 22px 14px; }
  .starter { padding:8px 14px; border-radius:99px; border:1px solid var(--line); background:transparent; cursor:pointer; color:var(--muted); font-size:13.5px; transition:all .15s; }
  .starter:hover { color:var(--text); border-color:var(--gold); }
  .composer { display:flex; gap:10px; padding:14px; border-top:1px solid var(--line); background:rgba(14,17,38,.5); }
  .composer input { flex:1; }

  /* ---------- Usage ---------- */
  .keyrow { display:flex; align-items:center; gap:14px; flex-wrap:wrap; margin-bottom:22px; }
  .keyrow code { padding:4px 10px; border-radius:8px; background:var(--ink); border:1px solid var(--line); font-size:13px; }
  .keyrow .grow { flex:1; }
  .good-text { color:var(--mint); }
  .strip { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); }
  .strip > div { padding:6px 22px; border-left:1px solid var(--line); }
  .strip > div:first-child { border-left:0; padding-left:0; }
  .strip b { display:block; font-family:var(--serif); font-size:32px; font-weight:600; line-height:1.15; }
  .strip span { font-size:13px; color:var(--muted); }
  .budget { margin-top:22px; }
  .budget .meter { height:8px; border-radius:99px; background:var(--ink); overflow:hidden; margin-top:8px; }
  .budget .meter i { display:block; height:100%; background:linear-gradient(90deg,var(--mint),var(--gold)); border-radius:99px; transition:width .6s; }
  .budget .meter i.hot { background:linear-gradient(90deg,var(--gold),var(--coral)); }
  .tables { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:22px; margin-top:22px; }
  .tables .wide { grid-column:1 / -1; }
  .panel h2 { margin:0 0 14px; font-family:var(--serif); font-size:20px; font-weight:600; }
  .tablewrap { overflow-x:auto; }
  table { width:100%; border-collapse:collapse; font-size:14px; }
  th { text-align:left; font-weight:600; color:var(--muted); font-size:13px; }
  th, td { padding:10px 8px; border-bottom:1px solid var(--line); white-space:nowrap; }
  tr:last-child td { border-bottom:0; }

  /* ---------- Responsive ---------- */
  @media (max-width: 1000px) {
    .split { grid-template-columns:1fr; }
    .tables { grid-template-columns:1fr; }
    .strip { grid-template-columns:repeat(2,minmax(0,1fr)); row-gap:18px; }
    .strip > div:nth-child(3) { border-left:0; padding-left:0; }
  }
  @media (max-width: 860px) {
    .app { grid-template-columns:1fr; }
    .rail { position:static; height:auto; flex-direction:row; align-items:center; gap:14px; padding:12px 14px; overflow-x:auto; border-right:0; border-bottom:1px solid var(--line); }
    .brand-name { display:none; }
    .nav { flex-direction:row; }
    .nav-btn { white-space:nowrap; padding:9px 12px; }
    .nav-btn.active { box-shadow:inset 0 -3px 0 var(--gold); }
    .status { display:none; }
    .stage { padding:22px 16px 40px; }
    .page-head h1 { font-size:26px; }
    .scorebar { flex-direction:column; align-items:flex-start; }
    .msg { max-width:90%; }
  }
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation-duration:.01ms !important; animation-iteration-count:1 !important; transition-duration:.01ms !important; }
  }
</style>
</head>
<body>
<div class="app">
  <aside class="rail">
    <div class="brand">
      <span class="mark" aria-hidden="true">R</span>
      <span class="brand-name">Resume Matcher</span>
    </div>
    <nav class="nav" aria-label="Main">
      <button class="nav-btn active" id="nav-analyzer" data-view="analyzer" aria-current="page">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M9 13h6M9 17h4"/></svg>
        Resume analyzer
      </button>
      <button class="nav-btn" id="nav-chatbot" data-view="chatbot">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.5A8 8 0 1 1 21 12z"/></svg>
        Career chat
      </button>
      <button class="nav-btn" id="nav-usage" data-view="usage">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/></svg>
        API usage
      </button>
    </nav>
    <div class="status" id="status">
      <span class="dot" id="statusDot"></span>
      <span id="statusText">Checking key</span>
    </div>
  </aside>

  <main class="stage">
    <!-- Resume analyzer -->
    <section id="view-analyzer">
      <div class="page-head">
        <h1>Match your resume to a job</h1>
        <p>Paste the job description and your resume. Claude scores the fit and shows what to fix before you apply.</p>
      </div>
      <div class="split">
        <div class="panel">
          <label class="field" for="jd">Job description</label>
          <textarea id="jd" placeholder="Paste the full job posting here"></textarea>
          <div class="gap"></div>
          <label class="field" for="resume">Your resume</label>
          <textarea id="resume" placeholder="Paste your resume text here"></textarea>
          <div class="filerow">
            <label class="btn btn-ghost btn-small" for="pdf" style="cursor:pointer">Upload PDF</label>
            <input type="file" id="pdf" accept=".pdf" hidden>
            <span class="hint" id="fileName">A PDF replaces the pasted text.</span>
          </div>
          <div class="gap"></div>
          <button class="btn btn-primary" id="analyzeBtn">Analyze resume</button>
        </div>
        <div class="panel result" id="result" aria-live="polite"></div>
      </div>
    </section>

    <!-- Chat -->
    <section id="view-chatbot" hidden>
      <div class="page-head">
        <h1>Career chat</h1>
        <p>Ask about resumes, interviews or job search. Tanglish works too.</p>
      </div>
      <div class="panel chat">
        <div class="msgs" id="chatbox" aria-live="polite"></div>
        <div class="starters" id="starters">
          <button class="starter">Improve my resume summary</button>
          <button class="starter">Common interview questions for freshers</button>
          <button class="starter">What is an ATS?</button>
        </div>
        <div class="composer">
          <input type="text" id="chatInput" placeholder="Type your question" aria-label="Your question" autocomplete="off">
          <button class="btn btn-primary" id="sendBtn">Send</button>
          <button class="btn btn-ghost" id="clearBtn">Clear</button>
        </div>
      </div>
    </section>

    <!-- Usage -->
    <section id="view-usage" hidden>
      <div class="page-head">
        <h1>API usage</h1>
        <p>Every call this app makes is logged here, with tokens and an estimated cost.</p>
        <div class="filerow">
          <a class="btn btn-ghost btn-small" style="text-decoration:none" href="/download/usage.csv">Download usage CSV</a>
          <a class="btn btn-ghost btn-small" style="text-decoration:none" href="/download/reports.csv">Download reports CSV</a>
        </div>
      </div>
      <div class="panel">
        <div class="keyrow">
          <span>Key <code id="keyMasked">not set</code></span>
          <span>Model <code id="keyModel">-</code></span>
          <span class="grow"></span>
          <span class="hint" id="testOut"></span>
          <button class="btn btn-ghost btn-small" id="testBtn">Test key</button>
        </div>
        <div class="strip" id="stats"></div>
        <div class="budget" id="budget" hidden></div>
      </div>
      <div class="tables">
        <div class="panel"><h2>By feature</h2><div class="tablewrap"><table id="byFeature"></table></div></div>
        <div class="panel"><h2>Last 7 days</h2><div class="tablewrap"><table id="byDay"></table></div></div>
        <div class="panel wide"><h2>Recent calls</h2><div class="tablewrap"><table id="recent"></table></div></div>
      </div>
    </section>
  </main>
</div>

<script>
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const CIRC = 2 * Math.PI * 52;

// ---------- Navigation ----------
const VIEWS = ['analyzer', 'chatbot', 'usage'];
function show(name) {
  VIEWS.forEach(v => {
    $('view-' + v).hidden = v !== name;
    const b = $('nav-' + v);
    b.classList.toggle('active', v === name);
    if (v === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
  });
  if (name === 'usage') loadUsage();
  if (name === 'chatbot') $('chatInput').focus();
}
document.querySelectorAll('.nav-btn').forEach(b => b.onclick = () => show(b.dataset.view));

// ---------- Sidebar key status ----------
async function refreshStatus() {
  try {
    const d = await (await fetch('/api/usage')).json();
    $('statusDot').className = 'dot ' + (d.key_configured ? 'on' : 'off');
    $('statusText').textContent = d.key_configured ? 'Claude connected' : 'API key missing';
  } catch (e) {
    $('statusDot').className = 'dot off';
    $('statusText').textContent = 'Server not reachable';
  }
}

// ---------- Resume analyzer ----------
function ringHTML(score, color) {
  return `<div class="ring" style="--ring:${color}">
    <svg viewBox="0 0 120 120" aria-hidden="true">
      <circle class="track" cx="60" cy="60" r="52"></circle>
      <circle class="fill" id="ringFill" cx="60" cy="60" r="52" stroke-dasharray="${CIRC}" stroke-dashoffset="${CIRC}"></circle>
    </svg>
    <div class="num"><b>${score === null ? '-' : score}</b><span>out of 100</span></div>
  </div>`;
}

function renderEmpty() {
  $('result').innerHTML = `<div class="empty">${ringHTML(null, 'var(--line)')}
    <p>Your match score appears here after you analyze a resume.</p></div>`;
}

function renderResult(d) {
  const score = Math.max(0, Math.min(100, Math.round(Number(d.match_score) || 0)));
  const color = score >= 75 ? 'var(--mint)' : score >= 50 ? 'var(--gold)' : 'var(--coral)';
  const verdict = score >= 75 ? 'Strong match' : score >= 50 ? 'Partial match' : 'Weak match';
  const chips = (arr, cls) => (arr && arr.length)
    ? arr.map(x => `<span class="chip ${cls}">${esc(x)}</span>`).join('')
    : '<span class="hint">Nothing listed</span>';
  const fixes = (d.improvements || []).map(x => `<li>${esc(x)}</li>`).join('');
  $('result').innerHTML = `
    <div class="scorebar">
      ${ringHTML(score, color)}
      <div>
        <p class="verdict">${verdict}</p>
        <p class="summary">${esc(d.summary)}</p>
      </div>
    </div>
    <div class="block"><h3>Skills you already show</h3><div class="chips">${chips(d.matching_skills, 'good')}</div></div>
    <div class="block"><h3>Skills the job asks for that are missing</h3><div class="chips">${chips(d.missing_skills, 'miss')}</div></div>
    <div class="block"><h3>What to improve</h3>${fixes ? `<ul class="fixes">${fixes}</ul>` : '<span class="hint">No suggestions returned</span>'}</div>
    <div class="block"><a class="btn btn-ghost btn-small" style="text-decoration:none" href="/download/reports.csv">Download reports CSV</a></div>`;
  requestAnimationFrame(() => requestAnimationFrame(() => {
    const c = $('ringFill');
    if (c) c.style.strokeDashoffset = CIRC * (1 - score / 100);
  }));
}

$('pdf').onchange = () => {
  const f = $('pdf').files[0];
  $('fileName').textContent = f ? f.name + ' (replaces pasted text)' : 'A PDF replaces the pasted text.';
};

$('analyzeBtn').onclick = async () => {
  const btn = $('analyzeBtn');
  const fd = new FormData();
  fd.append('job_description', $('jd').value);
  fd.append('resume_text', $('resume').value);
  if ($('pdf').files[0]) fd.append('resume_pdf', $('pdf').files[0]);
  btn.disabled = true;
  btn.innerHTML = '<span class="spin"></span>Analyzing';
  $('result').innerHTML = '<div class="empty"><p>Reading your resume against the job. This takes a few seconds.</p></div>';
  try {
    const r = await fetch('/api/analyze', { method: 'POST', body: fd });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || 'Analysis failed');
    renderResult(d);
  } catch (e) {
    $('result').innerHTML = `<p class="error">${esc(e.message)}</p>`;
  }
  btn.disabled = false;
  btn.textContent = 'Analyze resume';
};

// ---------- Chat ----------
let history = [];
function addMsg(text, cls) {
  const div = document.createElement('div');
  div.className = 'msg ' + cls;
  div.textContent = text;
  $('chatbox').appendChild(div);
  $('chatbox').scrollTop = $('chatbox').scrollHeight;
  return div;
}
function greet() {
  addMsg('Vanakkam! Ask me anything about your resume, interviews or job search.', 'bot');
}
greet();

async function send(textOverride) {
  const text = (typeof textOverride === 'string' ? textOverride : $('chatInput').value).trim();
  if (!text) return;
  $('chatInput').value = '';
  $('starters').hidden = true;
  addMsg(text, 'user');
  history.push({ role: 'user', content: text });
  $('sendBtn').disabled = true;
  const wait = addMsg('', 'bot');
  wait.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>';
  try {
    const r = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ messages: history })
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || 'Chat failed');
    history.push({ role: 'assistant', content: d.reply });
    wait.textContent = d.reply;
  } catch (e) {
    history.pop();
    wait.textContent = e.message;
    wait.classList.add('fail');
  }
  $('chatbox').scrollTop = $('chatbox').scrollHeight;
  $('sendBtn').disabled = false;
  $('chatInput').focus();
}
$('sendBtn').onclick = () => send();
$('chatInput').onkeydown = e => { if (e.key === 'Enter') send(); };
$('clearBtn').onclick = () => {
  history = [];
  $('chatbox').innerHTML = '';
  $('starters').hidden = false;
  greet();
};
document.querySelectorAll('.starter').forEach(b => b.onclick = () => send(b.textContent));

// ---------- API usage ----------
$('testBtn').onclick = async () => {
  const btn = $('testBtn'), out = $('testOut');
  btn.disabled = true;
  out.className = 'hint';
  out.textContent = 'Testing key';
  try {
    const d = await (await fetch('/api/test-key', { method: 'POST' })).json();
    out.textContent = d.message;
    out.className = d.ok ? 'hint good-text' : 'hint error';
    if (d.ok) { loadUsage(); refreshStatus(); }
  } catch (e) {
    out.textContent = e.message;
    out.className = 'hint error';
  }
  btn.disabled = false;
};

const rows = (arr, empty, cols) => arr.length ? arr.join('') : `<tr><td colspan="${cols}">${empty}</td></tr>`;

async function loadUsage() {
  let d;
  try { d = await (await fetch('/api/usage')).json(); }
  catch (e) { $('stats').innerHTML = '<p class="error">Could not load usage. Check that the server is running.</p>'; return; }

  $('keyMasked').textContent = d.key_configured ? (d.key_masked || 'set') : 'not set';
  $('keyModel').textContent = d.model;

  $('stats').innerHTML = `
    <div><b>${d.total_calls}</b><span>API calls</span></div>
    <div><b>${d.total_input_tokens.toLocaleString()}</b><span>Input tokens</span></div>
    <div><b>${d.total_output_tokens.toLocaleString()}</b><span>Output tokens</span></div>
    <div><b>$${d.estimated_cost_usd}</b><span>Estimated cost</span></div>`;

  const bud = $('budget');
  if (d.budget_usd > 0) {
    const pct = Math.min(d.budget_used_pct || 0, 100);
    bud.hidden = false;
    bud.innerHTML = `<div class="hint">Budget used: $${d.estimated_cost_usd} of $${d.budget_usd} (${d.budget_used_pct}%)</div>
      <div class="meter"><i class="${pct >= 80 ? 'hot' : ''}" style="width:${pct}%"></i></div>`;
  } else {
    bud.hidden = true;
  }

  $('byFeature').innerHTML = '<tr><th>Feature</th><th>Calls</th><th>Input</th><th>Output</th></tr>' +
    rows(Object.entries(d.by_feature).map(([k, v]) =>
      `<tr><td>${esc(k)}</td><td>${v.calls}</td><td>${v.input}</td><td>${v.output}</td></tr>`), 'No calls yet', 4);
  $('byDay').innerHTML = '<tr><th>Date</th><th>Calls</th><th>Tokens</th><th>Cost</th></tr>' +
    rows(d.by_day.map(x =>
      `<tr><td>${esc(x.day)}</td><td>${x.calls}</td><td>${x.input + x.output}</td><td>$${x.cost}</td></tr>`), 'No calls yet', 4);
  $('recent').innerHTML = '<tr><th>Time</th><th>Feature</th><th>Input</th><th>Output</th></tr>' +
    rows(d.recent.map(x =>
      `<tr><td>${esc(String(x.time).replace('T', ' '))}</td><td>${esc(x.feature)}</td><td>${x.input_tokens}</td><td>${x.output_tokens}</td></tr>`), 'No calls yet', 4);
}

renderEmpty();
refreshStatus();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    app.run(debug=True)
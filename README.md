# AI-Powered Resume Analyzer and Job Matcher

A web application that helps users review how well a resume matches a job description. Upload a resume in PDF format, enter a job description, and review the analysis to identify relevant skills and keywords as well as areas that may need improvement.

## Live Demo

https://resume-ai-analyzer-fh1k.onrender.com/

## Features

- Upload a resume in PDF format.
- Extract resume text for analysis.
- Compare resume content with a provided job description.
- Generate a resume-to-job match score.
- Identify skills and keywords found in the resume.
- Highlight missing or relevant keywords to help users improve their resume.
- Present analysis results through a web interface.

## Tech Stack

- **Backend:** Python, Flask
- **PDF Processing:** PyMuPDF
- **AI:** Claude (Anthropic API)
- **Frontend:** HTML, CSS, JavaScript
- **Charts:** Chart.js
- **Database:** SQLite

## How It Works

1. Open the application.
2. Upload your resume as a PDF.
3. Paste the job description for the role you are interested in.
4. Submit the details for analysis.
5. Review the match score, extracted skills, and missing keywords.
6. Use the results as guidance when tailoring your resume to the role.

## Run Locally

### 1. Clone the repository

```bash
git clone <your-github-repository-url>
cd <your-project-folder>
```

### 2. Create and activate a virtual environment

```bash
python -m venv venv
```

Windows:

```bash
venv\\Scripts\\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file and add the API key required by your project:

```env
ANTHROPIC_API_KEY=your_api_key_here
```

Keep API keys private. Do not commit your `.env` file to GitHub.

### 5. Start the application

Use the Flask entry-point filename from your project. For example:

```bash
python app.py
```

Then open the local address shown in your terminal (commonly `http://127.0.0.1:5000/`).

## Project Structure

The exact filenames may differ in your repository. A typical structure is:

```text
resume-ai-analyzer/
├── app.py
├── requirements.txt
├── templates/
├── static/
├── resumeai.db
├── .env
└── README.md
```

## Future Improvements

- Add more detailed resume feedback.
- Support additional resume file formats.
- Improve job-role-specific skill recommendations.
- Enhance the user interface and analysis visualizations.

## Note

The match score and keyword analysis are intended as guidance. They should not be treated as a guarantee of selection or a substitute for reviewing a job description carefully.

## Author

**Ramu Soundarya R.**

Built as a hands-on project to explore Python web development, AI-powered text analysis, PDF processing, and database integration.


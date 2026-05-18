# SDS OCR Processor

A small internal Streamlit tool that converts scanned SDS PDFs into searchable, text-based PDF/A files using [ocrmypdf](https://ocrmypdf.readthedocs.io/).

## Prerequisites

- Python 3.10+
- System dependencies required by `ocrmypdf`:
  - **Tesseract OCR**
  - **Ghostscript**

### macOS (Homebrew)

```bash
brew install tesseract ghostscript
```

### Windows

Install the following, then ensure both are on your `PATH`:

- Tesseract: <https://github.com/UB-Mannheim/tesseract/wiki>
- Ghostscript: <https://ghostscript.com/releases/gsdnld.html>

### Linux (Debian/Ubuntu)

```bash
sudo apt-get install tesseract-ocr ghostscript
```

## Install

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Run locally

```bash
streamlit run app.py
```

The app will open in your browser at <http://localhost:8501>.

## Deploy to Streamlit Cloud

1. Push this repository to GitHub.
2. Go to <https://share.streamlit.io> and create a new app pointing at the repo.
3. Set the main file path to `app.py`.
4. Streamlit Cloud will install `requirements.txt` automatically. The platform image includes Tesseract and Ghostscript, so no additional setup is needed.

## Usage

1. Drag and drop one or more scanned PDF files into the upload zone.
2. Click **Process Files**.
3. Download individual processed files, or grab the full ZIP.

Files that already contain a text layer are passed through unchanged (ocrmypdf exit code 6). Files that finish with warnings are flagged so you can review them before relying on the OCR output.

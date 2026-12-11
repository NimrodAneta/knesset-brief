"""Download Knesset documents and turn them into text.

* .doc / .docx files on fs.knesset.gov.il are in fact DOCX: read with python-docx.
* PDFs with a text layer: pdftotext (Hebrew comes out in visual order with -raw, so we use
  the default mode and strip bidi control marks).
* Scanned PDFs (no text layer, e.g. committee decisions): status 'scanned'; page images are
  returned so a vision-capable model can read them. We never pretend we read them.
"""
import io, os, subprocess, tempfile, unicodedata, urllib.request, zipfile
from . import db


def _clean(t):
    return "".join(c for c in t if unicodedata.category(c) != "Cf").replace("\r", "")


def _download(url):
    with urllib.request.urlopen(url.replace("\\", "/"), timeout=120) as r:
        return r.read()


def _docx_text(data):
    import docx
    d = docx.Document(io.BytesIO(data))
    return "\n".join(p.text for p in d.paragraphs)


def _pdf_text(data):
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data); f.flush()
        out = subprocess.run(["pdftotext", f.name, "-"], capture_output=True, text=True, timeout=120).stdout
    return _clean(out)


def pdf_page_images(url, dpi=150, max_pages=6):
    """PNG bytes of the first pages of a PDF, for a vision model."""
    data = _download(url)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "f.pdf")
        open(p, "wb").write(data)
        subprocess.run(["pdftoppm", "-r", str(dpi), "-png", "-l", str(max_pages), p, os.path.join(d, "pg")], check=True, timeout=180)
        return [open(os.path.join(d, n), "rb").read() for n in sorted(os.listdir(d)) if n.endswith(".png")]


def get_text(con, url):
    """Returns (status, text). status: ok | scanned | failed."""
    url = url.replace("\\", "/")
    r = con.execute("SELECT status, text FROM documents WHERE url=?", (url,)).fetchone()
    if r:
        return r["status"], r["text"]
    try:
        data = _download(url)
        if data[:2] == b"PK" and zipfile.is_zipfile(io.BytesIO(data)):
            text, kind = _docx_text(data), "docx"
        elif data[:4] == b"%PDF":
            text, kind = _pdf_text(data), "pdf"
        else:
            text, kind = "", "unknown"
        status = "ok" if len(text.split()) > 20 else ("scanned" if kind == "pdf" else "failed")
    except Exception as e:
        kind, text, status = "error", repr(e)[:300], "failed"
    con.execute("INSERT OR REPLACE INTO documents VALUES(?,?,?,?,?)", (url, kind, text if status == "ok" else "", status, db.now()))
    con.commit()
    return status, (text if status == "ok" else "")


def explanatory_notes(text):
    """The דברי הסבר part of a bill document, if present."""
    i = text.find("דברי הסבר")
    if i < 0:
        return ""
    end = text.find("-----", i)
    return text[i:end if end > 0 else i + 8000].strip()

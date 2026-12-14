"""Brief-file intake for ScopeIQ.

Extracts plain text from the file types a real client brief actually
arrives in: .txt / .md (plain text), .docx (Word) and .pdf.

Kept in its own module (no Streamlit import) so it can be tested
headlessly. Optional dependencies are imported lazily inside the
functions that need them, so a missing PDF or Word library fails with
a clear message instead of breaking the whole app at import time.
"""
import io
import os

SUPPORTED_EXTENSIONS = ("txt", "md", "docx", "pdf")


def _ext(filename: str) -> str:
    return os.path.splitext(filename or "")[1].lower().lstrip(".")


def extract_docx(data: bytes) -> str:
    """Word (.docx): paragraphs in order, then table cells row by row."""
    try:
        import docx
    except ImportError as exc:  # pragma: no cover - environment message
        raise ImportError(
            "python-docx is not installed — run: pip install python-docx"
        ) from exc
    doc = docx.Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def extract_pdf(data: bytes) -> tuple[str, str]:
    """PDF: text layer of every page, in order.

    Returns (text, note). The note warns when a PDF has no extractable
    text at all — usually a scanned image — so the user knows to paste
    the text or use an OCR'd copy instead of getting a silent 0%.
    """
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - environment message
        raise ImportError("pypdf is not installed — run: pip install pypdf") from exc
    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            pages.append("")
    text = "\n".join(p for p in pages if p.strip())
    note = ""
    if not text.strip():
        note = (
            "This PDF has no extractable text (it looks like a scanned image). "
            "ScopeIQ cannot read it — paste the brief text instead, or use an "
            "OCR'd / text-based copy of the PDF. It has NOT been scored as an "
            "empty brief."
        )
    elif len(reader.pages) > 1:
        note = f"Read {len(reader.pages)} PDF pages."
    return text, note


def extract_brief_text(filename: str, data: bytes) -> tuple[str, str]:
    """Return (plain_text, note) for an uploaded brief file.

    Raises ValueError for an unsupported extension and ImportError when
    the library for that format is missing.
    """
    ext = _ext(filename)
    if ext in ("txt", "md"):
        return data.decode("utf-8", errors="replace"), ""
    if ext == "docx":
        return extract_docx(data), ""
    if ext == "pdf":
        return extract_pdf(data)
    raise ValueError(
        f"Unsupported brief format '.{ext}'. Supported: "
        + ", ".join(f".{e}" for e in SUPPORTED_EXTENSIONS)
    )


# --------------------------------------------------------------------------
# Intake guards (Phase 3): refuse empty / scanned / unsupported-language
# briefs explicitly instead of silently scoring them as zero.
# --------------------------------------------------------------------------
class BriefIntakeError(ValueError):
    """Brief cannot be analysed as supplied; message is user-facing."""


def detect_language(text: str) -> dict:
    """Detect Bangla (Bengali script) content.

    ScopeIQ's element/feature patterns are English-only. Romanised Bangla
    is NOT detected by this check and is not claimed to be.
    """
    text = text or ""
    # Count alphabetic Bengali chars only (vowel signs are not isalpha()),
    # so the ratio against all letters stays within [0, 1].
    bengali = sum(1 for ch in text if "\u0980" <= ch <= "\u09ff" and ch.isalpha())
    letters = sum(1 for ch in text if ch.isalpha())
    ratio = (bengali / letters) if letters else 0.0
    if bengali >= 20 and ratio > 0.50:
        status = "unsupported_bangla"
        message = ("This brief is primarily in Bangla (Bengali script). ScopeIQ's "
                   "detection patterns are English-only, so it is flagged as "
                   "unsupported rather than scored as an empty/zero brief. "
                   "Please supply an English version (a translation is fine) "
                   "for analysis; keep the Bangla original as the source record.")
    elif bengali >= 20 and ratio > 0.10:
        status = "mixed_bangla_english"
        message = ("This brief mixes Bangla (Bengali script) with English. ScopeIQ's "
                   "patterns are English-only: Bangla passages will be missed, so "
                   "coverage/verdict would understate what the brief actually says. "
                   "Flagged as unsupported for scoring — please supply an English "
                   "version of the Bangla passages before relying on the analysis.")
    else:
        status = "supported"
        message = ""
    return {"status": status, "supported": status == "supported",
            "bengali_chars": bengali, "letter_chars": letters,
            "bengali_ratio": round(ratio, 4), "message": message}


def classify_extracted_text(text: str, page_count: int = 0, source: str = "") -> dict:
    """Classify extracted text: ok / empty / scanned_no_text / language."""
    if not (text or "").strip() or not any(ch.isalnum() for ch in text or ""):
        if page_count:
            return {"status": "scanned_no_text", "ok": False,
                    "message": ("This PDF has no extractable text (it looks like a scanned "
                                "image). ScopeIQ cannot read it — paste the brief text "
                                "instead, or use an OCR'd / text-based copy of the PDF. "
                                "It has NOT been scored as an empty brief.")}
        return {"status": "empty", "ok": False,
                "message": ("The brief is empty. Paste or upload the client brief text "
                            "before analysis — an empty brief is refused, not scored.")}
    lang = detect_language(text)
    if not lang["supported"]:
        return {"status": lang["status"], "ok": False, "message": lang["message"],
                "language": lang}
    return {"status": "ok", "ok": True, "message": "", "language": lang}


def validate_brief_intake(text: str, page_count: int = 0) -> dict:
    """Return intake classification, raising BriefIntakeError if unusable."""
    result = classify_extracted_text(text, page_count=page_count)
    if not result["ok"]:
        raise BriefIntakeError(result["message"])
    return result

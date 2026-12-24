from __future__ import annotations

import io
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.core.errors import InvalidInputError

MAX_PAGES = 500


@dataclass(slots=True)
class Page:
    number: int | None
    text: str


def extract(filename: str, data: bytes) -> list[Page]:
    """Decide by content as well as by name, so a renamed file is refused instead of being indexed as noise."""
    if filename.lower().endswith(".pdf"):
        if not data.startswith(b"%PDF-"):
            raise InvalidInputError("This file is named .pdf but is not a PDF")
        return _pdf(data)
    if filename.lower().endswith((".txt", ".md")):
        if b"\x00" in data:
            raise InvalidInputError("This file is not plain text")
        try:
            return [Page(None, data.decode("utf-8-sig"))]
        except UnicodeDecodeError:
            return [Page(None, data.decode("cp1252", errors="replace"))]
    raise InvalidInputError("Only PDF, TXT and MD files can be uploaded")


def pdf_title(data: bytes) -> str | None:
    """The title saved in the PDF, if someone set a useful one."""
    try:
        metadata = PdfReader(io.BytesIO(data)).metadata
        title = (metadata.title or "").strip() if metadata else ""
    except (PyPdfError, ValueError, KeyError):
        return None
    return title if title and title.lower() not in ("untitled", "(anonymous)", "unspecified") else None


def _pdf(data: bytes) -> list[Page]:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise InvalidInputError("This PDF is password protected")
        if len(reader.pages) > MAX_PAGES:
            raise InvalidInputError(f"This PDF has more than {MAX_PAGES} pages")
        pages = [Page(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
    except (PyPdfError, ValueError, KeyError) as exc:
        raise InvalidInputError("This PDF cannot be read") from exc
    if not any(p.text.strip() for p in pages):
        raise InvalidInputError("This PDF has no text. Scanned pages need OCR first")
    return pages


def clean(pages: list[Page]) -> list[Page]:
    """Normalise characters, rejoin hyphenated words, and drop headers and footers repeated on most pages."""
    texts = []
    for page in pages:
        text = (
            unicodedata.normalize("NFKC", page.text)
            .replace("\r\n", "\n")
            .replace("\r", "\n")
            .replace("\u00ad", "")
        )
        text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c)[0] != "C")
        texts.append(re.sub(r"(\w)-\n(\w)", r"\1\2", text))
    repeated: set[str] = set()
    if len(pages) >= 3:
        edges = Counter(line for text in texts for line in {ln.strip() for ln in _edges(text) if ln.strip()})
        repeated = {line for line, n in edges.items() if n >= len(pages) * 0.6}
    out = []
    for page, text in zip(pages, texts, strict=True):
        lines = [ln.rstrip() for ln in text.split("\n")]
        lines = [
            ln
            for ln in lines
            if ln.strip() not in repeated and not re.fullmatch(r"\s*(page\s+)?\d+(\s+of\s+\d+)?\s*", ln, re.I)
        ]
        out.append(Page(page.number, re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()))
    return out


def _edges(text: str) -> list[str]:
    lines = [ln for ln in text.split("\n") if ln.strip()]
    return lines[:2] + lines[-2:]

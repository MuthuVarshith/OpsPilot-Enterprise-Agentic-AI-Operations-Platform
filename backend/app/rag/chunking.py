"""Structure-aware chunking: follow headings first, then paragraphs, then sentences."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.rag.extract import Page

# Raise this whenever extraction, cleaning or chunking changes in a way that makes old vectors stale.
PIPELINE_VERSION = 1
TARGET_TOKENS = 220
MAX_TOKENS = 340  # leaves room for the heading inside the 512-token limit of common small models

_MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_NUMBERED = re.compile(r"^\d+(\.\d+)*[.)]?\s+[A-Z][^.!?]{2,70}$")


@dataclass(slots=True)
class Chunk:
    position: int
    heading: str | None
    page: int | None
    content: str
    tokens: int

    @property
    def embedding_text(self) -> str:
        return f"{self.heading}\n{self.content}" if self.heading else self.content


def estimate_tokens(text: str) -> int:
    """Close enough for sizing, without loading a tokenizer: technical text runs at about 3.6 characters a token."""
    return max(1, round(len(text) / 3.6))


def _heading(line: str) -> tuple[int, str] | None:
    line = line.strip()
    if m := _MD_HEADING.match(line):
        return len(m.group(1)), m.group(2)
    if _NUMBERED.match(line):
        return 2, line
    if 4 <= len(line) <= 70 and line.isupper() and any(c.isalpha() for c in line):
        return 2, line.title()
    return None


def _split_long(block: str) -> list[str]:
    if estimate_tokens(block) <= MAX_TOKENS:
        return [block]
    pieces = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|\n", block)
    out: list[str] = []
    current = ""
    for piece in pieces:
        while estimate_tokens(piece) > MAX_TOKENS:  # one enormous line, such as a pasted trace
            cut = int(MAX_TOKENS * 3.6)
            out.extend([current] if current else [])
            current = ""
            out.append(piece[:cut])
            piece = piece[cut:]
        if current and estimate_tokens(current + " " + piece) > TARGET_TOKENS:
            out.append(current)
            current = piece
        else:
            current = f"{current} {piece}".strip()
    return out + ([current] if current else [])


def chunk(pages: list[Page]) -> list[Chunk]:
    chunks: list[Chunk] = []
    path: list[tuple[int, str]] = []
    buffer: list[str] = []
    start_page: int | None = None

    def flush(*, overlap: bool = False) -> None:
        nonlocal buffer
        content = "\n\n".join(buffer).strip()
        if content:
            heading = " > ".join(t for _, t in path)[:300] or None
            chunks.append(Chunk(len(chunks), heading, start_page, content, estimate_tokens(content)))
        # Repeat a short last paragraph, so a sentence that refers back still has its context.
        keep = buffer[-1:] if overlap and buffer and estimate_tokens(buffer[-1]) <= 60 else []
        buffer = keep

    for page in pages:
        paragraph: list[str] = []

        def add_paragraph(number: int | None = page.number, lines: list[str] = paragraph) -> None:
            nonlocal start_page
            text = "\n".join(lines).strip()
            lines.clear()
            for piece in _split_long(text) if text else []:
                if buffer and estimate_tokens("\n\n".join([*buffer, piece])) > TARGET_TOKENS:
                    flush(overlap=True)
                    start_page = number
                if not buffer:
                    start_page = number
                buffer.append(piece)

        for line in page.text.split("\n"):
            if found := _heading(line):
                add_paragraph()
                flush()
                level, title = found
                while path and path[-1][0] >= level:
                    path.pop()
                path.append((level, title))
            elif line.strip():
                paragraph.append(line)
            else:
                add_paragraph()
        add_paragraph()
    flush()
    return chunks

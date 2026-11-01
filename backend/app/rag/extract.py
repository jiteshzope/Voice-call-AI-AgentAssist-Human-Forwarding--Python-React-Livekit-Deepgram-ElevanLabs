"""Text extraction into heading-scoped sections, preserving page numbers where the format has them."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass


@dataclass
class Section:
    heading: str | None
    text: str
    page: int | None = None


class ExtractionError(Exception):
    pass


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_markdown(text: str) -> list[Section]:
    sections: list[Section] = []
    trail: list[tuple[int, str]] = []  # heading hierarchy
    buffer: list[str] = []

    def flush() -> None:
        body = _clean("\n".join(buffer))
        if body:
            heading = " > ".join(h for _, h in trail) or None
            sections.append(Section(heading=heading, text=body))
        buffer.clear()

    for line in text.splitlines():
        match = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if match:
            flush()
            level = len(match.group(1))
            trail[:] = [(lvl, h) for lvl, h in trail if lvl < level]
            trail.append((level, match.group(2).strip()))
        else:
            buffer.append(line)
    flush()
    return sections


def extract_text(text: str) -> list[Section]:
    body = _clean(text)
    return [Section(heading=None, text=body)] if body else []


def extract_pdf(data: bytes) -> list[Section]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Could not read PDF: {exc}") from exc
    sections: list[Section] = []
    for number, page in enumerate(reader.pages, start=1):
        try:
            raw = page.extract_text() or ""
        except Exception:
            raw = ""
        body = _clean(raw)
        if not body:
            continue
        first_line = body.split("\n", 1)[0].strip()
        # Treat a short first line without sentence punctuation as the page's heading.
        heading = first_line if 3 <= len(first_line) <= 80 and not first_line.endswith((".", ",", ":")) else None
        sections.append(Section(heading=heading, text=body, page=number))
    return sections


def extract_docx(data: bytes) -> list[Section]:
    from docx import Document

    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise ExtractionError(f"Could not read Word document: {exc}") from exc

    sections: list[Section] = []
    heading: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        body = _clean("\n".join(buffer))
        if body:
            sections.append(Section(heading=heading, text=body))
        buffer.clear()

    for paragraph in doc.paragraphs:
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        text = paragraph.text.strip()
        if not text:
            buffer.append("")
            continue
        if style.startswith("Heading") or style == "Title":
            flush()
            heading = text
        else:
            buffer.append(text)
    flush()

    for table in doc.tables:
        rows = [" | ".join(cell.text.strip() for cell in row.cells) for row in table.rows]
        body = _clean("\n".join(r for r in rows if r.strip(" |")))
        if body:
            sections.append(Section(heading="Table", text=body))
    return sections


def extract(content_type: str, data: bytes) -> list[Section]:
    if content_type.startswith("application/pdf"):
        return extract_pdf(data)
    if "wordprocessingml" in content_type:
        return extract_docx(data)
    text = data.decode("utf-8", errors="replace")
    if content_type.startswith("text/markdown"):
        return extract_markdown(text)
    return extract_text(text)

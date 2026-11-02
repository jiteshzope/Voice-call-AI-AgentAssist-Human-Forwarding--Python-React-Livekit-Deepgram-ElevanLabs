"""Structure-aware chunking: split by sections, then into overlapping token windows with a contextual header.

Each chunk starts with `Document: <title> | Section: <heading>` so that both the embedding and the keyword index know
where the passage comes from (a cheap form of "contextual retrieval").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import tiktoken

from app.rag.extract import Section

MAX_CHUNK_TOKENS = 400
OVERLAP_TOKENS = 60
MAX_HEADER_CHARS = 160


@dataclass
class Chunk:
    index: int
    content: str
    heading: str | None
    page: int | None
    token_count: int


@lru_cache(maxsize=1)
def _encoding() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    return len(_encoding().encode(text))


def _units(text: str) -> list[str]:
    """Paragraphs, with long paragraphs split into sentences."""
    units: list[str] = []
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if count_tokens(paragraph) <= MAX_CHUNK_TOKENS // 2:
            units.append(paragraph)
        else:
            units.extend(s.strip() for s in re.split(r"(?<=[.!?])\s+", paragraph) if s.strip())
    return units


def _hard_split(unit: str, limit: int) -> list[str]:
    tokens = _encoding().encode(unit)
    return [_encoding().decode(tokens[i : i + limit]) for i in range(0, len(tokens), limit)]


def header_for(title: str, heading: str | None) -> str:
    header = f"Document: {title}"
    if heading:
        header += f" | Section: {heading}"
    return header[:MAX_HEADER_CHARS]


def chunk_sections(
    title: str, sections: list[Section], max_tokens: int = MAX_CHUNK_TOKENS, overlap: int = OVERLAP_TOKENS
) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section in sections:
        header = header_for(title, section.heading)
        budget = max_tokens - count_tokens(header) - 1
        units: list[str] = []
        for unit in _units(section.text):
            units.extend(_hard_split(unit, budget) if count_tokens(unit) > budget else [unit])

        window: list[str] = []
        window_tokens = 0

        for unit in units:
            unit_tokens = count_tokens(unit)
            if window and window_tokens + unit_tokens > budget:
                _emit(chunks, header, section, window)
                # carry trailing units (≤ overlap tokens) into the next window for continuity
                carried: list[str] = []
                carried_tokens = 0
                for previous in reversed(window):
                    t = count_tokens(previous)
                    if carried_tokens + t > overlap:
                        break
                    carried.insert(0, previous)
                    carried_tokens += t
                window, window_tokens = carried, carried_tokens
            window.append(unit)
            window_tokens += unit_tokens
        _emit(chunks, header, section, window)
    return chunks


def _emit(chunks: list[Chunk], header: str, section: Section, window: list[str]) -> None:
    body = "\n".join(window).strip()
    if body:
        content = f"{header}\n{body}"
        chunks.append(
            Chunk(
                index=len(chunks),
                content=content,
                heading=section.heading,
                page=section.page,
                token_count=count_tokens(content),
            )
        )

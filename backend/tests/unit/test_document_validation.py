from __future__ import annotations

import pytest

from app.services.documents import UnsupportedFile, sanitize_filename, sniff_kind
from tests.fixtures_files import MARKDOWN_FAQ, make_docx, make_pdf


def test_accepts_each_supported_kind() -> None:
    assert sniff_kind("faq.pdf", make_pdf(["hello"])).name == "pdf"
    assert sniff_kind("faq.docx", make_docx([("Normal", "hello")])).name == "docx"
    assert sniff_kind("faq.txt", b"plain text").name == "txt"
    assert sniff_kind("faq.md", MARKDOWN_FAQ.encode()).name == "md"
    assert sniff_kind("FAQ.MARKDOWN", b"# heading").name == "md"


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("evil.pdf", b"MZ\x90\x00 this is an exe"),  # spoofed extension
        ("notes.docx", b"PK\x03\x04not really a zip"),
        ("archive.docx", b"%PDF-1.4 pdf renamed to docx"),
        ("image.png", b"\x89PNG\r\n"),
        ("script.exe", b"MZ"),
        ("binary.txt", b"abc\x00def"),
        ("latin1.txt", "Müller".encode("latin-1")),
        ("noext", b"hello"),
        ("empty.txt", b""),
    ],
)
def test_rejects_unsupported_or_spoofed(filename: str, data: bytes) -> None:
    with pytest.raises(UnsupportedFile):
        sniff_kind(filename, data)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd.txt", "passwd.txt"),
        ("C:\\Users\\me\\Preise 2026.pdf", "Preise 2026.pdf"),
        ('quo"te<>.md', "quote.md"),
        ("   ", "document"),
        ("a" * 300 + ".pdf", "a" * 196 + ".pdf"),
    ],
)
def test_sanitize_filename(raw: str, expected: str) -> None:
    assert sanitize_filename(raw) == expected

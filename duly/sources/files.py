"""Text out of course files (PDF, Word, PowerPoint), and what of it Gemma reads.

Gemma reads a file in full: slides, a syllabus, an assignment sheet. A book (more than 60 pages, or
150,000 characters) is different: a textbook does not hold a course's deadlines, and reading all of it
would take many minutes, so Gemma reads only its passages around words like "deadline", "submit" or
"exam" that also contain a date.
"""

from __future__ import annotations

import io
import re
import zipfile

import logging

from pypdf import PdfReader

logging.getLogger("pypdf").setLevel(logging.ERROR)  # font warnings from lecture PDFs are noise

DOC_TYPES = {"pdf", "docx", "pptx", "txt", "md"}
BOOK_PAGES, BOOK_CHARS = 60, 150_000
KEYWORDS = re.compile(
    r"\b(deadline|due|submit\w*|submission|hand(ed)? in|no later than|exam\w*|quiz\w*|midterm|final exam|"
    r"defen[cs]e|срок\w*|сдать|сдача|дедлайн|экзамен\w*|muddat\w*|topshir\w*|imtihon\w*)\b", re.I)
# a month name, whole or shortened ("Dec", "Dec.", "December"), but not a word that starts like one ("marks", "decide")
MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?![a-z])"
DATEISH = re.compile(
    r"\b(\d{1,2}[./]\d{1,2}([./]\d{2,4})?|\d{1,2}(st|nd|rd|th)?\s+(of\s+)?" + MONTH + "|"
    + MONTH + r"\.?\s+\d{1,2}|monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday|tomorrow|tonight|today|next week|end of (the )?week)\b", re.I)


def document(data: bytes, extension: str) -> tuple[str, int]:
    """Plain text of a file and its number of pages (slides for PowerPoint); empty when not readable."""
    ext = extension.lower().lstrip(".")
    try:
        if ext == "pdf":
            pages = PdfReader(io.BytesIO(data)).pages
            return "\n".join(page.extract_text() or "" for page in pages[:400]), len(pages)
        if ext in ("docx", "pptx"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = [n for n in z.namelist() if (n.startswith("word/document") if ext == "docx" else n.startswith("ppt/slides/slide"))]
                xml = " ".join(z.read(n).decode("utf-8", "ignore") for n in sorted(names))
            xml = re.sub(r"</w:p>|</a:p>", "\n", xml)
            text = re.sub(r"<[^>]+>", "", xml)
            return text, len(names) if ext == "pptx" else len(text) // 3000 + 1
        if ext in ("txt", "md"):
            text = data.decode("utf-8", "ignore")
            return text, len(text) // 3000 + 1
    except Exception:
        return "", 0
    return "", 0


def for_gemma(text: str, pages: int) -> str:
    """What Gemma reads of a file: all of it, or, for a book, only the passages that mention deadlines."""
    text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()
    if pages > BOOK_PAGES or len(text) > BOOK_CHARS:
        return deadline_passages(text, limit=6000)
    return text


def deadline_passages(text: str, width: int = 260, limit: int = 2500) -> str:
    """Passages that mention graded work together with a date, joined; empty if there are none."""
    text = re.sub(r"[ \t]+", " ", text)
    spans = []
    for m in KEYWORDS.finditer(text):
        a, b = max(0, m.start() - width), min(len(text), m.end() + width)
        if DATEISH.search(text[a:b]) and not re.fullmatch(r"[\d.,:\s]+", m.group(0)):
            if spans and a <= spans[-1][1]:
                spans[-1][1] = b
            else:
                spans.append([a, b])
    out = "\n…\n".join(text[a:b].strip() for a, b in spans)
    return out[:limit]

"""Text out of course files (PDF, Word, PowerPoint), and the parts of a long text that may hold a deadline.

Lecture slides are long and mostly not about deadlines, so Gemma only reads the passages around
words like "deadline", "submit" or "exam" that also contain a date or a weekday.
"""

from __future__ import annotations

import io
import re
import zipfile

import logging

from pypdf import PdfReader

logging.getLogger("pypdf").setLevel(logging.ERROR)  # font warnings from lecture PDFs are noise

DOC_TYPES = {"pdf", "docx", "pptx", "txt", "md"}
KEYWORDS = re.compile(
    r"\b(deadline|due|submit\w*|submission|hand(ed)? in|no later than|exam\w*|quiz\w*|midterm|final exam|"
    r"defen[cs]e|срок\w*|сдать|сдача|дедлайн|экзамен\w*|muddat\w*|topshir\w*|imtihon\w*)\b", re.I)
DATEISH = re.compile(
    r"\b(\d{1,2}[./]\d{1,2}([./]\d{2,4})?|\d{1,2}(st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|"
    r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}|monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday|tomorrow|tonight|today|next week|end of (the )?week)\b", re.I)


def has_deadline_words(text: str) -> bool:
    """A strong deadline word and a real date somewhere in the text: worth Gemma's time."""
    return bool(KEYWORDS.search(text) and DATEISH.search(text))


def text_of(data: bytes, extension: str) -> str:
    """Plain text of a file; empty when the type is not readable."""
    ext = extension.lower().lstrip(".")
    try:
        if ext == "pdf":
            return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages[:80])
        if ext in ("docx", "pptx"):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = [n for n in z.namelist() if (n.startswith("word/document") if ext == "docx" else n.startswith("ppt/slides/slide"))]
                xml = " ".join(z.read(n).decode("utf-8", "ignore") for n in sorted(names))
            xml = re.sub(r"</w:p>|</a:p>", "\n", xml)
            return re.sub(r"<[^>]+>", "", xml)
        if ext in ("txt", "md"):
            return data.decode("utf-8", "ignore")
    except Exception:
        return ""
    return ""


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

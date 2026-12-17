"""Find graded work in one announcement or file with Gemma 4, running on this computer through Ollama.

Nothing leaves the machine: the text goes to the local Ollama server (127.0.0.1:11434).
Gemma reads all of it: a long text in parts of about 6,000 characters that overlap a little, so a
sentence on a boundary is not lost. Gemma answers in a fixed JSON shape; dates are checked here
(a small model can count weekdays wrongly, so it gets a calendar, and its date must match the
words it quotes).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta

from .sources.files import DATEISH, MONTH

OLLAMA = os.environ.get("DULY_OLLAMA", "http://127.0.0.1:11434")
MODEL = os.environ.get("DULY_MODEL", "gemma4:e2b")

SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "course": {"type": "string", "description": "course code and name, e.g. CS321 Theory of Computation"},
            "task": {"type": "string", "description": "short name of the graded work, at most 6 words"},
            "kind": {"type": "string", "enum": ["assignment", "project", "quiz", "exam", "presentation", "other"]},
            "due": {"type": "string", "description": "deadline as YYYY-MM-DD HH:MM"},
            "quote": {"type": "string", "description": "the exact words of the message that give the deadline"},
        },
        "required": ["course", "task", "kind", "due", "quote"]}}},
    "required": ["items"],
}

SYSTEM = """You read announcements that university students receive (LMS, email, Google Classroom, Telegram).
Find every piece of graded work with a deadline: assignments, problem sets, labs, reports, projects,
quizzes, exams, presentations. Ignore everything else (opening hours, events, services): then return no items.
For an exam or quiz, the deadline is when it starts or closes. Use the calendar to turn words like
"this Sunday" into a date. If no time is given, use 23:59. Answer only with the JSON."""

CODE = re.compile(r"\b([A-Z]{2,5})[ -]?(\d{3})\b")
CHUNK, OVERLAP = 6000, 300  # characters Gemma reads at a time (well inside its 8,192-token window)


@dataclass
class Found:
    course: str
    code: str  # e.g. CS321, or the course name when there is no code
    task: str
    kind: str
    due: datetime
    quote: str


def calendar(today: datetime, days: int = 21) -> str:
    lines = []
    for i in range(-2, days):
        d = today + timedelta(days=i)
        note = " (today)" if i == 0 else ""
        lines.append(f"{d:%A} {d:%d %B %Y} = {d:%Y-%m-%d}{note}")
    return "\n".join(lines)


def course_code(*texts: str) -> str:
    for t in texts:
        m = CODE.search(t or "")
        if m:
            return f"{m.group(1)}{m.group(2)}"
    return " ".join(re.findall(r"[a-z0-9]+", (texts[0] or "").lower()))


def ollama_up() -> bool:
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=2):
            return True
    except Exception:
        return False


def ensure_ollama(wait: float = 60) -> bool:
    """Gemma runs in Ollama: start it if it is not running (the Ollama app, hidden), and wait until it answers."""
    if ollama_up():
        return True
    if sys.platform == "darwin" and subprocess.run(["open", "-g", "-j", "-a", "Ollama"], capture_output=True).returncode == 0:
        pass
    elif shutil.which("ollama"):
        subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    deadline = time.time() + wait
    while time.time() < deadline:
        if ollama_up():
            return True
        time.sleep(1)
    return False


def _ask(messages: list[dict]) -> dict:
    body = {"model": MODEL, "stream": False, "format": SCHEMA, "messages": messages, "think": False,  # no hidden reasoning: 5x faster
            "options": {"temperature": 0, "num_ctx": 8192}, "keep_alive": "30m"}
    req = urllib.request.Request(f"{OLLAMA}/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(json.loads(r.read())["message"]["content"])


MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + MONTH + r"|\b" + MONTH + r"\.?\s+(\d{1,2})\b")
CLOCK = re.compile(r"\b(\d{1,2})[:.](\d{2})\b")


def _date(item: dict, sent: datetime) -> datetime | None:
    """Gemma's date, corrected by what the quoted words say (day and month, weekday, time)."""
    try:
        due = datetime.fromisoformat(item.get("due", "").strip().replace("T", " ")[:16])
    except ValueError:
        due = None
    quote = item.get("quote", "").lower()
    wd = next((i for i, name in enumerate(WEEKDAYS) if name in quote), None)
    if m := DAY_MONTH.search(quote):  # "13 December", "December 14", "Dec 14"
        day = int(m.group(1) or m.group(4))
        month = MONTHS.index((m.group(2) or m.group(3))[:3]) + 1
        try:
            due = datetime(sent.year, month, day, *((due.hour, due.minute) if due else (23, 59)))
            if due < sent - timedelta(days=183):  # half a year back: the date is next year ("3 June", written in December)
                due = due.replace(year=sent.year + 1)
        except ValueError:
            pass
    elif wd is not None:  # "this Sunday"
        due = (sent + timedelta(days=(wd - sent.weekday()) % 7)).replace(
            hour=due.hour if due else 23, minute=due.minute if due else 59, second=0, microsecond=0)
    elif "tomorrow" in quote or "tonight" in quote or "today" in quote:
        base = sent + timedelta(days=1 if "tomorrow" in quote else 0)
        due = base.replace(hour=due.hour if due else 23, minute=due.minute if due else 59, second=0, microsecond=0)
    times = [(int(h), int(m)) for h, m in CLOCK.findall(quote) if int(h) < 24 and int(m) < 60]
    if due and times and (due.hour, due.minute) not in times:  # Gemma's time is not in the quote: use the last one
        due = due.replace(hour=times[-1][0], minute=times[-1][1])
    if due and not times and not re.search(r"\b\d{1,2}\s?(am|pm)\b|noon|midnight", quote):
        due = due.replace(hour=23, minute=59)  # no time given: the end of that day
    return due


def chunks(text: str, size: int = CHUNK, overlap: int = OVERLAP) -> list[str]:
    """The text in parts of at most `size` characters, cut at a paragraph or sentence end, overlapping."""
    text = text.strip()
    parts, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = max(text.rfind("\n\n", start + size // 2, end), text.rfind(". ", start + size // 2, end))
            end = cut + 1 if cut > start else end
        parts.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [p for p in parts if p]


def extract(text: str, channel: str, source: str, sent: datetime) -> list[Found]:
    """Every piece of graded work in the text, read part by part; the same work found twice counts once."""
    found, seen = [], set()
    for part in chunks(text):
        for f in _extract_part(part, channel, source, sent, text):
            if (f.task.lower(), f.due) not in seen:
                seen.add((f.task.lower(), f.due))
                found.append(f)
    return found


def _extract_part(text: str, channel: str, source: str, sent: datetime, whole: str) -> list[Found]:
    messages = [
        {"role": "system", "content": SYSTEM + "\n\nCalendar:\n" + calendar(sent)},
        {"role": "user", "content": f"Source: {source}, {channel}\nSent: {sent:%A %Y-%m-%d %H:%M}\n\n{text}"},
    ]
    found = []
    for item in _ask(messages).get("items", []):
        if not DATEISH.search(item.get("quote", "")):  # "Week 14" alone: the date would be a guess, so no deadline
            continue
        due = _date(item, sent)
        if due is None or due < sent - timedelta(days=1):
            continue
        course = (item.get("course") or channel).strip()
        code = course_code(course, channel, whole)
        task = (item.get("task") or "").strip()[:80]
        found.append(Found(course=course, code=code, task=task[:1].upper() + task[1:],
                           kind=item.get("kind") or "other", due=due, quote=(item.get("quote") or "").strip()))
    return found

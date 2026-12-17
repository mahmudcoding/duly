"""Gmail and Google Classroom, read-only, with one Google sign-in (OAuth for installed apps).

Google needs an OAuth client of the student's own (Google Cloud Console, "Desktop app"): its JSON
file goes to data/google_client.json. Signing in opens Google's page in the browser; Google sends
the browser back to Duly (127.0.0.1:8010/api/google/callback) with a code that becomes tokens,
kept in the Keychain. While the Cloud project is in "Testing", Google ends the sign-in after 7 days.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import re
import secrets as pysecrets
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import secrets
from ..store import DATA

CLIENT_FILE = DATA / "google_client.json"
REDIRECT = "http://127.0.0.1:{port}/api/google/callback"
SCOPES = [
    "openid", "email",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.me.readonly",
    "https://www.googleapis.com/auth/classroom.announcements.readonly",
]
# every email of the last 30 days; Gmail's own Promotions and Social tabs and Classroom's notification
# emails (Duly reads Classroom directly) are left out
GMAIL_QUERY = "newer_than:30d -category:promotions -category:social -from:classroom.google.com"
_pending: dict[str, str] = {}  # state -> PKCE verifier, while a sign-in is open


class NotSignedIn(Exception):
    pass


def client() -> dict | None:
    if not CLIENT_FILE.exists():
        return None
    data = json.loads(CLIENT_FILE.read_text())
    return data.get("installed") or data.get("web")


def save_client(text: str) -> None:
    data = json.loads(text)
    if not (data.get("installed") or data.get("web") or {}).get("client_id"):
        raise ValueError("This is not a Google OAuth client file (it has no client_id)")
    CLIENT_FILE.parent.mkdir(parents=True, exist_ok=True)
    CLIENT_FILE.write_text(json.dumps(data))
    CLIENT_FILE.chmod(0o600)


def sign_in_url(port: int) -> str:
    c = client()
    if not c:
        raise NotSignedIn("Add your Google OAuth client file first")
    verifier = pysecrets.token_urlsafe(64)
    state = pysecrets.token_urlsafe(16)
    _pending[state] = verifier
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": REDIRECT.format(port=port), "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def _token_request(fields: dict) -> dict:
    c = client()
    body = urllib.parse.urlencode({"client_id": c["client_id"], "client_secret": c.get("client_secret", ""), **fields}).encode()
    with urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=body), timeout=30) as r:
        return json.loads(r.read())


def finish_sign_in(code: str, state: str, port: int) -> dict:
    verifier = _pending.pop(state, None)
    if not verifier:
        raise NotSignedIn("This sign-in link is old; start again from Duly")
    tok = _token_request({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT.format(port=port),
                          "code_verifier": verifier})
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600)) - 60
    email = ""
    if tok.get("id_token"):
        payload = tok["id_token"].split(".")[1]
        email = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("email", "")
    tok["email"] = email
    tok["signed_in_at"] = time.time()
    secrets.put_json("google_token", tok)
    return status()


def _access_token() -> str:
    tok = secrets.get_json("google_token")
    if not tok:
        raise NotSignedIn("Not signed in to Google")
    if time.time() > tok.get("expires_at", 0):
        if not tok.get("refresh_token"):
            raise NotSignedIn("Google sign-in ended")
        try:
            fresh = _token_request({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
        except urllib.error.HTTPError:
            raise NotSignedIn("Google sign-in ended: sign in again") from None
        tok.update(access_token=fresh["access_token"], expires_at=time.time() + int(fresh.get("expires_in", 3600)) - 60)
        secrets.put_json("google_token", tok)
    return tok["access_token"]


def _get(url: str, **params) -> dict:
    query = urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(url + ("?" + query if query else ""), headers={"Authorization": f"Bearer {_access_token()}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def disconnect() -> None:
    secrets.delete("google_token")


def status() -> dict:
    tok = secrets.get_json("google_token") or {}
    ends = None
    if tok.get("signed_in_at"):  # a Cloud project in "Testing" mode: Google ends the sign-in after 7 days
        ends = datetime.fromtimestamp(tok["signed_in_at"]) + timedelta(days=7)
    return {"connected": bool(tok), "account": tok.get("email", ""), "client": bool(client()),
            "expires": ends.strftime("%Y-%m-%d %H:%M") if ends else None}


# ---- reading ---------------------------------------------------------------------------------------
def _plain(payload: dict) -> str:
    """The text of a Gmail message: its text/plain part, else its HTML without tags."""
    parts, stack = {}, [payload]
    while stack:
        p = stack.pop()
        stack.extend(p.get("parts") or [])
        data = (p.get("body") or {}).get("data")
        if data and p.get("mimeType") in ("text/plain", "text/html"):
            parts.setdefault(p["mimeType"], base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "ignore"))
    if "text/plain" in parts:
        return parts["text/plain"]
    return html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"(?is)<(style|script).*?</\1>", " ", parts.get("text/html", ""))))


def collect_gmail(seen: set[str], limit: int = 300) -> list[dict]:
    out, refs, page = [], [], None
    while len(refs) < limit:  # Gmail answers in pages
        listing = _get("https://gmail.googleapis.com/gmail/v1/users/me/messages", q=GMAIL_QUERY, maxResults=100,
                       **({"pageToken": page} if page else {}))
        refs += listing.get("messages", [])
        page = listing.get("nextPageToken")
        if not page:
            break
    for ref in refs[:limit]:
        ext_id = f"gmail:{ref['id']}"
        if ext_id in seen:
            continue
        m = _get(f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{ref['id']}", format="full")
        headers = {h["name"].lower(): h["value"] for h in m["payload"].get("headers", [])}
        sender = re.sub(r"\s*<[^>]+>", "", headers.get("from", "")).strip('" ') or headers.get("from", "")
        sent = datetime.fromtimestamp(int(m.get("internalDate", "0")) / 1000)
        body = re.sub(r"<?https?://\S+>?", "", _plain(m["payload"]))  # links are noise for reading
        body = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", body)).strip()
        out.append({"source": "email", "channel": sender, "sender": headers.get("subject", "(no subject)"),
                    "sent_at": sent.strftime("%Y-%m-%d %H:%M"), "text": f"Subject: {headers.get('subject', '')}\n\n{body[:60000]}",
                    "url": f"https://mail.google.com/mail/u/0/#all/{m.get('threadId', ref['id'])}", "external_id": ext_id})
    return out


def _recent(stamp: str | None, days: int = 30) -> bool:
    try:
        return datetime.fromisoformat((stamp or "").replace("Z", "+00:00")) > datetime.now(timezone.utc) - timedelta(days=days)
    except ValueError:
        return False


def _current(work: dict) -> bool:
    """Coursework worth reading: due from yesterday to half a year ahead (a due date further away is almost
    always a typo in the year), or, without a due date, posted in the last 30 days."""
    d = work.get("dueDate")
    if d:
        due = datetime(d["year"], d["month"], d["day"])
        return datetime.now() - timedelta(days=1) <= due <= datetime.now() + timedelta(days=183)
    return _recent(work.get("updateTime") or work.get("creationTime"))


def _turned_in(course_id: str, work_id: str) -> bool:
    """The student already handed this work in (or it was returned): no reminder needed."""
    try:
        subs = _get(f"https://classroom.googleapis.com/v1/courses/{course_id}/courseWork/{work_id}/studentSubmissions",
                    userId="me").get("studentSubmissions", [])
    except Exception:
        return False
    return any(s.get("state") in ("TURNED_IN", "RETURNED") for s in subs)


def collect_classroom(seen: set[str]) -> list[dict]:
    out = []
    for course in _get("https://classroom.googleapis.com/v1/courses", studentId="me", courseStates="ACTIVE").get("courses", []):
        name = course.get("name", "Classroom")
        for w in _get(f"https://classroom.googleapis.com/v1/courses/{course['id']}/courseWork", pageSize=50).get("courseWork", []):
            ext_id = f"classroom:work:{w['id']}:{w.get('updateTime', '')}"
            if ext_id in seen or not _current(w) or _turned_in(course["id"], w["id"]):
                continue
            due = None
            if w.get("dueDate"):
                d, t = w["dueDate"], w.get("dueTime", {})
                if t:  # Classroom gives the due time in UTC
                    due = datetime(d["year"], d["month"], d["day"], t.get("hours", 0), t.get("minutes", 0),
                                   tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
                else:
                    due = datetime(d["year"], d["month"], d["day"], 23, 59)
            created = w.get("creationTime", "")[:16].replace("T", " ") or datetime.now().strftime("%Y-%m-%d %H:%M")
            out.append({"source": "classroom", "channel": name, "sender": w.get("workType", "Assignment").title().replace("_", " "),
                        "sent_at": created, "text": f"{w.get('title', '')}. {w.get('description', '')}".strip()[:60000],
                        "url": w.get("alternateLink", "https://classroom.google.com"), "external_id": ext_id,
                        "course": name, "task": w.get("title", "Assignment"), "due_at": due.strftime("%Y-%m-%d %H:%M") if due else None})
        for a in _get(f"https://classroom.googleapis.com/v1/courses/{course['id']}/announcements", pageSize=30).get("announcements", []):
            ext_id = f"classroom:post:{a['id']}"
            if ext_id in seen or not a.get("text") or not _recent(a.get("updateTime") or a.get("creationTime")):
                continue
            out.append({"source": "classroom", "channel": name, "sender": "Announcement",
                        "sent_at": a.get("creationTime", "")[:16].replace("T", " "), "text": a["text"][:60000],
                        "url": a.get("alternateLink", "https://classroom.google.com"), "external_id": ext_id})
    return out

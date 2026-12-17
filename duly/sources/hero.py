"""HeRo LMS (newuzbekistan.hero.study): the files professors put on lectures and labs, and announcements.

Logging in: HeRo checks every login with Google reCAPTCHA, so Duly does not post the password
itself. The student logs in on HeRo's own page in a Duly.app window (the app can fill in a login
saved in the Keychain), and the app hands Duly the session token HeRo gives the browser. Duly
uses HeRo's own API with it. A HeRo session lasts 72 hours; while Duly runs, it renews the session
itself with HeRo's own login-by-token call (the one the website uses), before it ends. No password
and no captcha are involved, so the student logs in again only if Duly was not running for 3 days.

What is read (the same calls HeRo's website makes):
  /subject/my-list            the student's subjects
  /subject/get-by-id?id=      one subject: its lessons (lectures, labs, practices) and materials
  /lesson/get-by-id?id=       one lesson and its files
  /notification/get-notification            the announcements a student gets (exams, sessions, no-class days)
  /blog/list?category_url[]=announcements   university news (the last 30 days)
Every call carries lang=en, as HeRo's own site does: without it, texts come back empty.
Files that were read before are skipped. Gemma reads each file in full; a book (over 60 pages) only
where it mentions deadlines (see files.py).
"""

from __future__ import annotations

import base64
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from .. import secrets
from . import files

SITE = "https://newuzbekistan.hero.study"
API = "https://api.newuzbekistan.hero.study/v1"
FILES_HOST = "https://api.newuzbekistan.hero.study"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15 Duly/0.1"
MAX_FILE = 25 * 1024 * 1024
PARALLEL = 8  # requests at a time


class LoggedOut(Exception):
    """HeRo ended the session: log in again."""


def token() -> str | None:
    return secrets.get("hero_token")


def _request(url: str, tok: str | None = None, raw: bool = False):
    headers = {"User-Agent": UA, "Accept": "application/json, */*", "Origin": SITE, "Referer": SITE + "/"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
            data = r.read(MAX_FILE + 1)
            return data if raw else json.loads(data or b"null")
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            raise LoggedOut("HeRo ended the session") from None
        raise


def get(path: str, **params):
    tok = token()
    if not tok:
        raise LoggedOut("Not logged in to HeRo")
    query = urllib.parse.urlencode({"lang": "en", **params}, doseq=True)  # texts in English, like HeRo's site
    return _request(f"{API}{path}?{query}", tok)


def expires(tok: str) -> datetime | None:
    """When the session ends, if HeRo's token says so (a JWT with an exp claim)."""
    try:
        payload = tok.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return datetime.fromtimestamp(int(claims["exp"])) if "exp" in claims else None
    except Exception:
        return None


def save_token(tok: str) -> dict:
    """Keep the session the app captured, after checking it works; returns who is logged in."""
    user = _request(f"{API}/users/current", tok)
    # HeRo names follow the Russian order: sur_name = surname, first_name = given name, last_name = patronymic
    name = " ".join(x for x in (user.get("first_name_en") or user.get("first_name"), user.get("sur_name_en") or user.get("sur_name")) if x) \
        if isinstance(user, dict) else ""
    secrets.put("hero_token", tok)
    secrets.put_json("hero_account", {"name": name or (user.get("email") if isinstance(user, dict) else "") or "HeRo account",
                                      "email": user.get("email", "") if isinstance(user, dict) else ""})
    return status()


RENEW_WITHIN = 60 * 3600  # renew when less than 60 of the session's 72 hours are left


def renew(force: bool = False) -> bool:
    """A fresh session from the current one (GET /users/login-by-token), before it ends; True if renewed."""
    tok = token()
    ends = expires(tok) if tok else None
    if not ends or ends <= datetime.now():
        return False
    if not force and (ends - datetime.now()).total_seconds() > RENEW_WITHIN:
        return False
    answer = _request(f"{API}/users/login-by-token", tok)
    new = answer.get("token") if isinstance(answer, dict) else None
    if new and (expires(new) or ends) > ends:
        secrets.put("hero_token", new)
        return True
    return False


def disconnect() -> None:
    secrets.delete("hero_token")
    secrets.delete("hero_account")


def status() -> dict:
    tok = token()
    account = secrets.get_json("hero_account") or {}
    ends = expires(tok) if tok else None
    return {"connected": bool(tok), "account": account.get("name", ""), "expires": ends.strftime("%Y-%m-%d %H:%M") if ends else None,
            "expired": bool(ends and ends < datetime.now())}


# ---- reading ---------------------------------------------------------------------------------------
def _items(value) -> list:
    """HeRo answers with a list, {data: [...]}, {result: [...]} or {items: [...]}."""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in ("data", "result", "items", "list"):
            if isinstance(value.get(key), list):
                return value[key]
    return []


def _name(obj: dict, *keys) -> str:
    for k in keys + ("name_en", "name", "title_en", "title", "name_ru", "title_ru", "full_name"):
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, dict):
            for lang in ("en", "ru", "uz", "kz"):
                if isinstance(v.get(lang), str) and v[lang].strip():
                    return v[lang].strip()
    return ""


def _when(obj: dict) -> str:
    for k in ("updated_at", "created_at", "date", "publication", "date_start", "start_date"):
        v = obj.get(k)
        if v in (None, "", 0):
            continue
        try:
            moment = datetime.fromtimestamp(int(v)) if str(v).isdigit() else datetime.fromisoformat(str(v).replace("Z", "")[:19])
            return moment.strftime("%Y-%m-%d %H:%M")
        except (ValueError, OSError):
            continue
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _walk(value, found: list, kind: str) -> None:
    """Every nested object that looks like a lesson ("lesson") or a downloadable file ("file")."""
    if isinstance(value, dict):
        if kind == "file":
            link = next((value[k] for k in ("fileFullUrl", "link", "url", "file", "path", "file_url", "src") if isinstance(value.get(k), str)), None)
            name = next((value[k] for k in ("fileName", "file_name", "original_name", "name", "title") if isinstance(value.get(k), str)), "")
            ext = (value.get("fileExtension") or value.get("file_extension") or value.get("extension") or "").lower().lstrip(".")
            if link and not ext:
                ext = (re.search(r"\.([a-z0-9]{2,5})(?:\?|$)", (name or link).lower()) or [None, ""])[1]
            if link and ext in files.DOC_TYPES:
                found.append({"link": link, "name": name or link.rsplit("/", 1)[-1], "ext": ext, "when": _when(value),
                              "lesson": value.get("lesson_id")})
        elif kind == "lesson" and value.get("id") and ("lessonType" in value or "lesson_type_id" in value or "lessonTypeId" in value):
            found.append(value)
        for v in value.values():
            _walk(v, found, kind)
    elif isinstance(value, list):
        for v in value:
            _walk(v, found, kind)


def _plain(markup: str) -> str:
    """Text out of HeRo's HTML: paragraphs kept, tags and entities gone."""
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", markup)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t\xa0]+", " ", text)).strip()


def _absolute(link: str) -> str:
    return link if link.startswith("http") else FILES_HOST + "/" + link.lstrip("/")


def collect(seen: set[str], progress=lambda text: None, full: bool = True) -> list[dict]:
    """New announcements, and (when `full`) new lecture / lab files, as messages. `seen`: external ids already read."""
    out: list[dict] = []
    notices = get("/notification/get-notification")  # what the student is told: exams, review sessions, no-class days
    for n in (notices.get("all") or []) if isinstance(notices, dict) else []:
        ext_id = f"notice:{n.get('id')}"
        title = (n.get("title") or "").strip()
        body = _plain(n.get("body") or "")
        if ext_id in seen or not (title or body):
            continue
        out.append({"source": "hero", "channel": "HeRo announcements", "sender": title or "Announcement",
                    "sent_at": _when({"date": n.get("publicate_at") or n.get("created_at")}),
                    "text": f"{title}\n\n{body}".strip()[:60000], "url": f"{SITE}/dashboard", "external_id": ext_id})

    month_ago = datetime.now() - timedelta(days=30)
    for post in _items(get("/blog/list", **{"category_url[]": "announcements", "order": "DESC", "sort_field": "publication", "limit": 20})):
        if not isinstance(post, dict):
            continue
        ext_id = f"blog:{post.get('id')}"
        published = datetime.fromtimestamp(int(post.get("publication") or 0))
        title = (post.get("name") or "").strip()
        text = f"{title}\n\n{_plain(post.get('content') or post.get('small') or '')}".strip()
        if ext_id not in seen and published > month_ago and text:  # university news: only the recent posts
            out.append({"source": "hero", "channel": "University news", "sender": title or "News",
                        "sent_at": published.strftime("%Y-%m-%d %H:%M"), "text": text[:60000],
                        "url": f"{SITE}/news", "external_id": ext_id})

    listing = get("/subject/my-list") if full else {}
    subjects = [x for x in ((listing.get("currentSubject") or []) if isinstance(listing, dict) else _items(listing))
                if isinstance(x, dict) and x.get("id")]  # this semester's courses
    if not subjects:
        return out
    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:  # several requests at a time, like a browser
        progress(f"HeRo: reading {len(subjects)} courses")
        places = []  # (course, where, files, page)
        lessons = []  # (course, subject id, lesson)
        for subj, detail in zip(subjects, pool.map(lambda x: get("/subject/get-by-id", id=x["id"]), subjects)):
            course = _name(subj, "subject_name", "subjectName") or "HeRo"
            found, docs = [], []
            _walk(detail, found, "lesson")
            _walk(detail.get("subjectMaterial") if isinstance(detail, dict) else None, docs, "file")
            places.append((course, "Course materials", docs, f"{SITE}/subjects/{subj['id']}"))
            lessons += [(course, subj["id"], lesson) for lesson in {l["id"]: l for l in found}.values()]
        done = 0

        def lesson_files(item):
            nonlocal done
            course, sid, lesson = item
            found: list = []
            _walk(get("/lesson/get-by-id", id=lesson["id"]), found, "file")
            done += 1
            if done % 20 == 0:
                progress(f"HeRo: {done} of {len(lessons)} lectures and labs")
            return course, _name(lesson) or "Lesson", found, f"{SITE}/subjects/{sid}/lesson/{lesson['id']}"
        places += list(pool.map(lesson_files, lessons))

        new = [(course, where, f, page) for course, where, found, page in places for f in found if f"file:{f['link']}" not in seen]
        progress(f"HeRo: downloading {len(new)} new files")

        def read_file(item):
            course, where, f, page = item
            try:
                data = _request(_absolute(f["link"]), token(), raw=True)
            except Exception:
                return None
            return {"source": "hero", "channel": course, "sender": f"{where} · {f['name']}", "sent_at": f["when"],
                    "text": files.for_gemma(*files.document(data, f["ext"])), "url": page, "external_id": f"file:{f['link']}"}
        for message in pool.map(read_file, new):
            if message and message["external_id"] not in seen:
                seen.add(message["external_id"])
                out.append(message)
    return out

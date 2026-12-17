"""Duly's pipeline: collect announcements, let Gemma find graded work, merge repeats, remind.

Sources (duly/sources/): HeRo (lecture and lab files, announcements), Gmail and Google Classroom,
and the Telegram groups and channels the student picks. Until one is connected, a demo inbox
(duly/demo_inbox.json) stands in; connecting a real source clears the demo data.
Classroom assignments carry their own due date and skip Gemma; everything else is read by Gemma
on this computer. Every 30 minutes Duly reads what is new by itself.
"""

from __future__ import annotations

import json
import re
import secrets as pysecrets
import threading
import time
import traceback
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path

from . import extract, notify
from .sources import google, hero, telegram
from .store import Store

SOURCES = {
    "hero": {"name": "HeRo LMS", "detail": "lecture and lab files, announcements"},
    "email": {"name": "University email", "detail": "your Gmail inbox"},
    "classroom": {"name": "Google Classroom", "detail": "assignments and announcements"},
    "telegram": {"name": "Telegram", "detail": "groups and channels you choose"},
}
DEMO_INBOX = Path(__file__).with_name("demo_inbox.json")
REMIND = [("3d", timedelta(days=3)), ("1d", timedelta(days=1)), ("3h", timedelta(hours=3))]
FMT = "%Y-%m-%d %H:%M"
EVERY = 30 * 60  # seconds between automatic reads
RETRY = 3 * 60  # after a source could not be reached: the next try


def ts(value: str) -> datetime:
    return datetime.strptime(value, FMT)


def strip_code(course: str) -> str:
    """'CS321 Theory of Computation' -> 'Theory of Computation'."""
    return extract.CODE.sub("", course).strip(" -:·,")


def until(due: datetime, now: datetime) -> str:
    mins = int((due - now).total_seconds() // 60)
    if mins < 0:
        return "overdue"
    if mins < 60:
        return f"in {mins} min"
    if mins < 24 * 60:
        return f"in {mins // 60} h" + (f" {mins % 60:02d} min" if mins < 6 * 60 else "")
    days = (due.date() - now.date()).days
    return "tomorrow" if days == 1 else f"in {days} days"


class Duly:
    def __init__(self, store: Store, clock=datetime.now):
        self.store, self.clock = store, clock
        self.state = {"running": False, "total": 0, "done": 0, "current": None, "finished_at": None, "error": None,
                      "step": "", "problems": {}}
        self._lock = threading.Lock()
        self._remind_lock = threading.Lock()
        self.login_needed: set[str] = set()  # sources whose login ended
        self.failures: dict[str, int] = {}  # reads in a row that could not reach a source
        self.retry_soon = False
        for m in json.loads(DEMO_INBOX.read_text()):  # demo messages already read: keep their links current
            self.store.run("update messages set url = ? where source = ? and channel = ? and sent_at = ? and text = ?",
                           m.get("url", ""), m["source"], m["channel"], m["sent_at"], m["text"])

    # ---- sources -----------------------------------------------------------------------------------
    def demo(self) -> bool:
        return self.store.setting("demo", "1") == "1"

    def connected(self) -> None:
        """A real source was connected: the made-up demo data goes."""
        if self.demo():
            self.store.reset()
            self.store.set_setting("demo", "0")

    def sources(self) -> list[dict]:
        counts = {r["source"]: r["n"] for r in self.store.rows("select source, count(*) n from messages group by source")}
        state = {"hero": hero.status(), "telegram": telegram.status()}
        g = google.status()
        state["email"] = state["classroom"] = g
        problems = dict(self.state["problems"])
        login = set(self.login_needed)
        if state["hero"].get("expired"):
            login.add("hero")
            problems["hero"] = "HeRo ended the session. Log in again."
        if login & {"email", "classroom"}:  # one Google sign-in for both
            login |= {"email", "classroom"}
        return [{"id": k, **v, **state[k], "messages": counts.get(k, 0), "problem": problems.get(k), "needs_login": k in login}
                for k, v in SOURCES.items()]

    # ---- collecting ------------------------------------------------------------------------------
    def _add(self, m: dict) -> None:
        """Keep a new message; one marked 'refetch' (read before only in part) gets its full text and is read again."""
        self.store.run(
            "insert into messages (source, channel, sender, sent_at, text, url, external_id, course, task, due_at) "
            "values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "on conflict (source, external_id) where external_id <> '' do update set text = excluded.text, status = 'new' "
            "where messages.status = 'refetch' "
            "on conflict do nothing",
            m["source"], m["channel"], m.get("sender", ""), m["sent_at"], m["text"], m.get("url", ""),
            m.get("external_id", ""), m.get("course"), m.get("task"), m.get("due_at"))

    def collect(self) -> None:
        seen = {r["k"] for r in self.store.rows(
            "select source || '|' || external_id k from messages where external_id <> '' and status <> 'refetch'")}
        seen_ids = {k.split("|", 1)[1] for k in seen}
        problems = self.state["problems"]
        steps = []
        self.keep_sessions()
        if hero.token():  # every course, lecture and lab at most every 3 hours; announcements every time
            full = time.time() - float(self.store.setting("hero_full_at", "0")) > 3 * 3600

            def read_hero():
                found = hero.collect(seen_ids, lambda text: self.state.update(step=text), full=full)
                if full:
                    self.store.set_setting("hero_full_at", str(time.time()))
                return found
            steps.append(("hero", read_hero))
        if google.status()["connected"]:
            steps.append(("email", lambda: google.collect_gmail(seen_ids)))
            steps.append(("classroom", lambda: google.collect_classroom(seen_ids)))
        if telegram.status()["connected"] and telegram.chosen():
            steps.append(("telegram", lambda: telegram.collect(seen_ids)))
        for source, step in steps:
            self.state["step"] = f"Reading {SOURCES[source]['name']}"
            try:
                for m in step():
                    self._add(m)
                problems.pop(source, None)
                self.login_needed.discard(source)
                self.failures.pop(source, None)
            except (hero.LoggedOut, google.NotSignedIn) as exc:
                problems[source] = f"{exc}. Log in again."
                self.login_needed.add(source)
            except Exception as exc:  # the network, or the service itself: try again in a few minutes
                traceback.print_exc()
                self.failures[source] = self.failures.get(source, 0) + 1
                self.retry_soon = True
                if self.failures[source] >= 2:  # once is common (the Mac just woke up): say so only when it lasts
                    name = SOURCES[source]["name"]
                    offline = isinstance(exc, OSError) and not isinstance(exc, urllib.error.HTTPError)
                    problems[source] = f"Can't reach {name} right now. Duly keeps trying." if offline \
                        else f"{name} is not answering right now. Duly keeps trying."
        if self.demo():
            for m in json.loads(DEMO_INBOX.read_text()):
                self._add(m)

    # ---- reading -----------------------------------------------------------------------------------
    def sync_async(self) -> bool:
        with self._lock:
            if self.state["running"]:
                return False
            self.state.update(running=True, error=None, total=0, done=0, step="Starting")
        threading.Thread(target=self.sync, daemon=True).start()
        return True

    def keep_sessions(self) -> None:
        """Renew the HeRo session before it ends, so the student does not have to log in again."""
        try:
            if hero.renew():
                print(f"HeRo session renewed, now until {hero.status()['expires']}", flush=True)
        except Exception as exc:
            print(f"HeRo session not renewed: {exc}", flush=True)

    def read_by_itself(self) -> None:
        """Read every source a minute after Duly starts, then every 30 minutes, and soon after the Mac wakes up
        (the clock is checked every minute, so time asleep counts)."""
        def loop():
            time.sleep(60)  # after login: let the network and Ollama come up first
            while True:
                self.keep_sessions()
                if (self.stale(EVERY) or (self.retry_soon and self.stale(RETRY))) and not self.demo():
                    self.retry_soon = False
                    self.sync_async()
                time.sleep(60)
        threading.Thread(target=loop, daemon=True).start()

    def stale(self, seconds: float) -> bool:
        last = self.state.get("finished_at")
        return not self.state["running"] and (not last or (self.clock() - ts(last)).total_seconds() >= seconds)


    def sync(self) -> None:
        self.state.update(running=True)
        try:
            self.collect()
            todo = self.store.rows("select * from messages where status in ('new', 'reading', 'failed') order by sent_at")
            if any(not m["due_at"] and m["text"].strip() for m in todo) and not extract.ensure_ollama():
                self.state["error"] = "Gemma (Ollama) is not running; the new messages are read next time"
                todo = [m for m in todo if m["due_at"]]  # exact Classroom dates need no Gemma
            self.state.update(total=len(todo), done=0, step="Reading with Gemma")
            for m in todo:
                self.state["current"] = m["id"]
                self.store.run("update messages set status = 'reading' where id = ?", m["id"])
                try:
                    found = self._read(m)
                except Exception as exc:
                    self.store.run("update messages set status = 'failed' where id = ?", m["id"])
                    self.state["error"] = f"Gemma could not read a message: {exc}"
                    continue
                for f in found:
                    self._merge(f, m)
                self.store.run("update messages set status = 'done' where id = ?", m["id"])
                self.state["done"] += 1
            self.consolidate()
            self.remind()
        except Exception as exc:
            self.state["error"] = str(exc)
            traceback.print_exc()
        finally:
            self.state.update(running=False, current=None, step="", finished_at=self.clock().strftime(FMT))

    def _read(self, m: dict) -> list[extract.Found]:
        if m.get("due_at"):  # an exact deadline from the source (a Classroom assignment): no AI needed
            code = extract.course_code(m["course"] or m["channel"]) or (m["course"] or m["channel"])
            return [extract.Found(course=m["course"] or m["channel"], code=code, task=m["task"] or "Assignment",
                                  kind="assignment", due=ts(m["due_at"]), quote=m["task"] or "")]
        if not m["text"].strip():  # a file without text (a scan, an image)
            return []
        return extract.extract(m["text"], m["channel"], SOURCES[m["source"]]["name"], ts(m["sent_at"]))

    GENERIC = {"exam", "presentation", "assignment", "submission", "submit", "report", "project", "deadline", "due",
               "task", "work", "quiz", "test", "lab", "homework", "final", "the", "a", "an", "and", "of", "for", "on",
               "in", "to", "upload", "course", "class", "pitch", "slides", "video"}

    @classmethod
    def same_task(cls, a: str, b: str) -> bool:
        """Two names for one piece of work: the same numbered item ("Lab 13" / "Lab 13 report"), or a shared
        distinctive word ("Pre-final exam" / "Pre-final presentation")."""
        a, b = a.lower().replace("№", ""), b.lower().replace("№", "")
        nums = lambda t: set(re.findall(r"\b[a-z]+\s*#?\d+\b", t))
        words = lambda t: {w for w in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", t) if w not in cls.GENERIC and not w.isdigit()}
        return a == b or bool(nums(a) & nums(b)) or bool(words(a) & words(b))

    def _merge(self, f: extract.Found, m: dict) -> None:
        """The same work announced in several places becomes one deadline with all its sources."""
        same = [d for d in self.store.rows("select * from deadlines where code = ?", f.code)
                if abs(ts(d["due_at"]) - f.due) <= timedelta(hours=3)
                or (ts(d["due_at"]).date() == f.due.date() and self.same_task(d["task"], f.task))]
        if same:
            d = same[0]
            if m["source"] in ("hero", "classroom"):  # official wording wins
                self.store.run("update deadlines set task = ?, course = ? where id = ?", f.task, f.course, d["id"])
            if f.due < ts(d["due_at"]):  # the earlier, more exact time ("10:00" over a day's end)
                self.store.run("update deadlines set due_at = ? where id = ?", f.due.strftime(FMT), d["id"])
            did = d["id"]
        else:
            did = self.store.run("insert into deadlines (code, course, task, kind, due_at, found_at) values (?, ?, ?, ?, ?, ?)",
                                 f.code, f.course, f.task, f.kind, f.due.strftime(FMT), self.clock().strftime(FMT))
        self.store.run("insert or ignore into evidence (deadline_id, message_id, quote) values (?, ?, ?)", did, m["id"], f.quote)

    def consolidate(self) -> int:
        """Merge deadlines found before the rules above knew they were the same; returns how many merged."""
        merged = 0
        rows = self.store.rows("select * from deadlines order by due_at")
        gone = set()
        for i, a in enumerate(rows):
            for b in rows[i + 1:]:
                if a["id"] in gone or b["id"] in gone or a["code"] != b["code"]:
                    continue
                if ts(a["due_at"]).date() == ts(b["due_at"]).date() and self.same_task(a["task"], b["task"]):
                    self.store.run("update or ignore evidence set deadline_id = ? where deadline_id = ?", a["id"], b["id"])
                    self.store.run("delete from evidence where deadline_id = ?", b["id"])
                    # the reminders already sent stay sent: none is repeated for the merged deadline
                    self.store.run("update or ignore reminders set deadline_id = ? where deadline_id = ?", a["id"], b["id"])
                    self.store.run("delete from deadlines where id = ?", b["id"])  # a is the earlier: its time stays
                    gone.add(b["id"])
                    merged += 1
        return merged

    # ---- reminders ---------------------------------------------------------------------------------
    def remind(self) -> int:
        """Remind 3 days, 1 day and 3 hours before each deadline: in the app, and in Telegram once linked.
        A deadline found further ahead is announced once as soon as it is found ("New deadline")."""
        with self._remind_lock:
            now, sent = self.clock(), 0
            chat = self.store.setting("telegram_chat")
            since = self.store.setting("announce_new_since")
            if not since:  # deadlines known before announcing began are not news
                since = now.strftime(FMT)
                self.store.set_setting("announce_new_since", since)
            fresh = []
            for d in self.deadlines():
                due = ts(d["due_at"])
                if due < now:
                    continue
                kind = next((k for k, gap in reversed(REMIND) if due - now <= gap), None)
                if kind is None:  # more than 3 days away: only news, once
                    if d["found_at"] >= since and not self.store.rows(
                            "select 1 from reminders where deadline_id = ? and kind = 'new'", d["id"]):
                        fresh.append(d)
                    continue
                if self.store.rows("select 1 from reminders where deadline_id = ? and kind = ?", d["id"], kind):
                    continue
                seen = ", ".join(dict.fromkeys(SOURCES[s["source"]]["name"] for s in d["sources"]))
                when = "today" if due.date() == now.date() else "tomorrow" if due.date() == now.date() + timedelta(days=1) else f"{due:%A}"
                text = f"Due {when} at {due:%H:%M} ({until(due, now)})\n{d['name']} · {d['task']}\nAnnounced in: {seen}"
                channels = ["Duly app"]
                if chat:
                    if not notify.send(chat, self._bot_reminder(d, when, now)):
                        continue  # Telegram did not take it: try again at the next check
                    channels.insert(0, "Telegram")
                self.store.run("insert or ignore into reminders (deadline_id, kind, channels, text, sent_at) values (?, ?, ?, ?, ?)",
                               d["id"], kind, ", ".join(channels), text, now.strftime(FMT))
                sent += 1
            if fresh:  # all deadlines found since the last check, in one message
                head = "<b>New deadline</b>" if len(fresh) == 1 else f"<b>{len(fresh)} new deadlines</b>"
                channels = ["Duly app"]
                if chat:
                    if not notify.send(chat, "\n\n".join([head] + [self._bot_line(d) for d in fresh])):
                        return sent  # Telegram did not take it: try again at the next check
                    channels.insert(0, "Telegram")
                for d in fresh:
                    due = ts(d["due_at"])
                    text = f"New deadline: {d['task']}\n{d['name']} · due {due:%a} {due.day} {due:%b}, {due:%H:%M} ({until(due, now)})"
                    self.store.run("insert or ignore into reminders (deadline_id, kind, channels, text, sent_at) values (?, 'new', ?, ?, ?)",
                                   d["id"], ", ".join(channels), text, now.strftime(FMT))
                sent += 1
            return sent

    # ---- the Telegram bot --------------------------------------------------------------------------
    def bot_status(self) -> dict:
        info, code = notify.bot(), self.store.setting("telegram_link_code")
        return {"connected": bool(notify.token()), "username": info.get("username", ""),
                "linked": bool(self.store.setting("telegram_chat")), "chat_name": self.store.setting("telegram_chat_name"),
                "link": f"https://t.me/{info['username']}?start={code}" if info.get("username") and code else "",
                "problem": self.state["problems"].get("bot")}

    def connect_bot(self, tok: str) -> dict:
        offset = notify.save(tok)
        self.store.set_setting("telegram_offset", str(offset))
        self.store.set_setting("telegram_link_code", pysecrets.token_urlsafe(12))  # only whoever opens Duly's link is linked
        self.store.set_setting("telegram_connected_at", str(time.time()))
        self.store.run("delete from settings where key in ('telegram_chat', 'telegram_chat_name')")
        self.state["problems"].pop("bot", None)
        return self.bot_status()

    def disconnect_bot(self) -> None:
        notify.disconnect()
        self.store.run("delete from settings where key in ('telegram_chat', 'telegram_chat_name', 'telegram_link_code', 'telegram_offset', "
                       "'telegram_connected_at')")
        self.state["problems"].pop("bot", None)

    def listen(self) -> None:
        """Answer the bot as soon as a message arrives, and check reminders every minute."""
        def loop():
            checked, menu, failures = 0.0, None, 0
            while True:
                if time.time() - checked >= 60:
                    checked = time.time()
                    try:
                        self.remind()
                    except Exception:
                        traceback.print_exc()
                tok = notify.token()
                if not tok:
                    time.sleep(5)
                    continue
                if menu != tok:  # the bot's command menu, as this version of Duly has it
                    try:
                        notify.set_commands()
                        menu = tok
                    except Exception:
                        pass
                try:
                    batch = notify.updates(int(self.store.setting("telegram_offset", "0")))
                    self.state["problems"].pop("bot", None)
                    failures = 0
                except notify.BadToken as exc:
                    self.state["problems"]["bot"] = f"{exc}. Add the token again."
                    time.sleep(30)
                    continue
                except Exception as exc:  # the network dropped the connection, or Telegram is slow: try again
                    failures += 1
                    print(f"Telegram bot: {exc} (attempt {failures})", flush=True)
                    if failures >= 4:  # only say so when it lasts, not for one dropped connection
                        self.state["problems"]["bot"] = "Can't reach Telegram right now. Duly keeps trying."
                    time.sleep(min(30, 3 * failures))
                    continue
                if notify.token() != tok:  # a new bot was added meanwhile: these belong to the old one
                    continue
                for u in batch:
                    self.store.set_setting("telegram_offset", str(u["update_id"] + 1))
                    try:
                        self._bot_message(u.get("message") or {})
                    except Exception:
                        traceback.print_exc()
        threading.Thread(target=loop, daemon=True).start()

    def _bot_message(self, msg: dict) -> None:
        chat = str((msg.get("chat") or {}).get("id") or "")
        text = (msg.get("text") or "").strip()
        if not chat:
            return
        linked = self.store.setting("telegram_chat")
        if text.startswith("/start"):
            code = text[len("/start"):].strip()
            # the link's code; or a plain Start soon after the bot was added (some Telegram apps drop the code)
            fresh = not linked and time.time() - float(self.store.setting("telegram_connected_at", "0")) < 30 * 60
            if (code and code == self.store.setting("telegram_link_code")) or (not code and fresh):
                who = msg.get("from") or {}
                self.store.set_setting("telegram_chat", chat)
                self.store.set_setting("telegram_chat_name", " ".join(x for x in (who.get("first_name"), who.get("last_name")) if x)
                                       or who.get("username") or "you")
                notify.send(chat, "Duly is connected. Reminders come here 3 days, 1 day and 3 hours before each deadline.\n\n"
                            + self._bot_list())
            elif chat == linked:
                notify.send(chat, self._bot_list())
            else:
                notify.send(chat, "To connect, open this bot from Duly › Reminders.")
            return
        if chat != linked:  # only the student's own chat
            return
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        if command == "/upcoming":
            notify.send(chat, self._bot_list())
        elif command:
            notify.send(chat, "Send /upcoming to see what's due.")
        else:
            self._bot_read(msg, chat)

    def _bot_read(self, msg: dict, chat: str) -> None:
        """A message the student sent or forwarded to the bot: read it now and answer with what was found."""
        a = notify.as_announcement(msg)
        if not a:
            notify.send(chat, "Send or forward a text message, and Duly will look for deadlines in it.")
            return
        a["external_id"] = f"bot:{chat}:{msg.get('message_id')}"
        self._add(a)
        m = self.store.rows("select * from messages where (source = 'telegram' and external_id = ?) "
                            "or (source = 'telegram' and channel = ? and sent_at = ? and text = ?) order by id limit 1",
                            a["external_id"], a["channel"], a["sent_at"], a["text"])[0]
        if m["status"] != "done":
            notify.typing(chat)
            self.store.run("update messages set status = 'reading' where id = ?", m["id"])
            try:
                for f in self._read(m):
                    self._merge(f, m)
            except Exception:
                self.store.run("update messages set status = 'failed' where id = ?", m["id"])
                notify.send(chat, "Gemma could not read it just now. Duly will try again.")
                return
            self.store.run("update messages set status = 'done' where id = ?", m["id"])
            self.consolidate()
        ids = {r["deadline_id"] for r in self.store.rows("select deadline_id from evidence where message_id = ?", m["id"])}
        found = [d for d in self.deadlines(past=True) if d["id"] in ids]
        notify.send(chat, "\n\n".join(["<b>Found</b>"] + [self._bot_line(d) for d in found]) if found
                    else "No deadline in this message.")

    def _bot_line(self, d: dict) -> str:
        """One deadline for the bot: when, then the task (linked to where it was announced) and the course."""
        due, now = ts(d["due_at"]), self.clock()
        link = next((s["url"] for s in d["sources"] if s["url"]), "")
        task = notify.esc(d["task"])
        task = f'<a href="{notify.esc(link)}">{task}</a>' if link else task
        return f"<b>{due:%a} {due.day} {due:%b}, {due:%H:%M}</b> · {until(due, now)}\n{task} · {notify.esc(d['name'])}"

    def _bot_list(self) -> str:
        items = self.deadlines()[:12]
        return "\n\n".join(["<b>Coming up</b>"] + [self._bot_line(d) for d in items]) if items else "No upcoming deadlines."

    def _bot_reminder(self, d: dict, when: str, now: datetime) -> str:
        due = ts(d["due_at"])
        links = {}
        for s in d["sources"]:
            links.setdefault(SOURCES[s["source"]]["name"], s["url"])
        where = " · ".join(f'<a href="{notify.esc(u)}">{notify.esc(n)}</a>' if u else notify.esc(n) for n, u in links.items())
        return (f"<b>Due {when} at {due:%H:%M}</b> ({until(due, now)})\n"
                f"{notify.esc(d['task'])} · {notify.esc(d['name'])}\n{where}")

    # ---- reading the data -------------------------------------------------------------------------
    def course_names(self) -> dict[str, str]:
        """Course code -> name, from what Gemma read and from the official sources' course channels."""
        names: dict[str, str] = {}
        rows = self.store.rows("select code, course as name from deadlines union all "
                               "select d.code, m.channel from evidence e join deadlines d on d.id = e.deadline_id "
                               "join messages m on m.id = e.message_id where m.source in ('hero', 'classroom')")
        for r in rows:
            name = strip_code(r["name"]) if extract.course_code(r["name"]) == r["code"] else ""
            if len(name) > len(names.get(r["code"], "")):
                names[r["code"]] = name
        return names

    def deadlines(self, past: bool = False) -> list[dict]:
        """Upcoming deadlines (from now on); with past=True, all of them."""
        now = self.clock()
        names = self.course_names()
        out = []
        start = "0000" if past else now.strftime(FMT)
        for d in self.store.rows("select * from deadlines where due_at >= ? order by due_at", start):
            d["name"] = names.get(d["code"]) or strip_code(d["course"]) or d["code"]
            d["sources"] = self.store.rows(
                "select m.id, m.source, m.channel, m.sender, m.sent_at, m.text, m.url, e.quote from evidence e "
                "join messages m on m.id = e.message_id "
                "where e.deadline_id = ? order by m.sent_at", d["id"])
            d["until"] = until(ts(d["due_at"]), now)
            out.append(d)
        return out

    def inbox(self) -> list[dict]:
        msgs = self.store.rows("select id, source, channel, sender, sent_at, substr(text, 1, 600) text, url, status "
                               "from messages where text <> '' order by sent_at desc limit 400")  # the start is enough to show
        found, names = {}, {d["id"]: d["name"] for d in self.deadlines(past=True)}
        for r in self.store.rows("select e.message_id, d.id, d.code, d.task, d.due_at from evidence e join deadlines d on d.id = e.deadline_id"):
            r["name"] = names.get(r["id"], r["code"])
            found.setdefault(r["message_id"], []).append(r)
        for m in msgs:
            m["found"] = found.get(m["id"], [])
        return msgs

    def overview(self) -> dict:
        files_read = self.store.rows("select count(*) n from messages where source = 'hero' and external_id like 'file:%'")[0]["n"]
        return {
            "sources": self.sources(),
            "demo": self.demo(),
            "files_read": files_read,
            "model": extract.MODEL,
            "bot": self.bot_status(),
            "sync": self.state,
            "now": self.clock().strftime(FMT),
        }

"""SQLite storage: messages read from the sources, the deadlines found in them, reminders sent."""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

DATA = Path(os.environ.get("DULY_DATA", Path(__file__).resolve().parent.parent / "data"))

SCHEMA = """
create table if not exists messages (
    id integer primary key,
    source text not null,               -- hero | email | classroom | telegram
    channel text not null,              -- course, mailbox, chat
    sender text not null default '',
    sent_at text not null,              -- YYYY-MM-DD HH:MM
    text text not null,
    url text not null default '',       -- the original message (or its platform)
    status text not null default 'new', -- new | reading | done | failed
    unique (source, channel, sent_at, text)
);
create table if not exists deadlines (
    id integer primary key,
    code text not null,                 -- CS321
    course text not null,               -- CS321 Theory of Computation
    task text not null,
    kind text not null,
    due_at text not null,
    found_at text not null
);
create table if not exists evidence (   -- which messages announced a deadline
    deadline_id integer not null references deadlines(id) on delete cascade,
    message_id integer not null references messages(id) on delete cascade,
    quote text not null default '',
    primary key (deadline_id, message_id)
);
create table if not exists reminders (
    id integer primary key,
    deadline_id integer not null references deadlines(id) on delete cascade,
    kind text not null,                 -- 3d | 1d | 3h
    channels text not null,             -- where it went, e.g. "Telegram, app"
    text text not null,
    sent_at text not null,
    unique (deadline_id, kind)
);
create table if not exists settings (key text primary key, value text not null);
"""


class Store:
    def __init__(self, path: Path | None = None):
        path = path or DATA / "duly.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma foreign_keys = on")
        self.db.executescript(SCHEMA)
        have = {r[1] for r in self.db.execute("pragma table_info(messages)")}
        for column, kind in (("url", "text not null default ''"),        # the original message (or its platform)
                             ("external_id", "text not null default ''"),  # the source's own id: read each message once
                             ("course", "text"), ("task", "text"), ("due_at", "text")):  # exact deadlines (Classroom work)
            if column not in have:
                self.db.execute(f"alter table messages add column {column} {kind}")
        self.db.execute("create unique index if not exists messages_external on messages (source, external_id) where external_id <> ''")
        self.db.commit()
        self.lock = threading.Lock()

    def rows(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def run(self, sql: str, *args) -> int:
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.lastrowid

    def setting(self, key: str, default: str = "") -> str:
        r = self.rows("select value from settings where key = ?", key)
        return r[0]["value"] if r else default

    def set_setting(self, key: str, value: str) -> None:
        self.run("insert into settings (key, value) values (?, ?) on conflict (key) do update set value = excluded.value", key, value)

    def reset(self) -> None:
        with self.lock:
            self.db.executescript("delete from reminders; delete from evidence; delete from deadlines; delete from messages;")
            self.db.commit()

"""Telegram, logged in as the student (Telethon / MTProto): reads only the groups and channels they pick.

Needs an api_id and api_hash from https://my.telegram.org (the student's own). Login: phone number,
the code Telegram sends, and the cloud password if one is set. The session lives in the Keychain.
Telethon is asyncio-based, so it runs on its own event loop in a background thread.
"""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timedelta, timezone

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.sessions import StringSession

from .. import secrets

_loop = asyncio.new_event_loop()
threading.Thread(target=_loop.run_forever, daemon=True, name="telegram").start()
_client: TelegramClient | None = None
_login: dict = {}


def _run(coro, timeout: float = 120):
    return asyncio.run_coroutine_threadsafe(coro, _loop).result(timeout)


def keys() -> tuple[int, str] | None:
    k = secrets.get_json("telegram_keys")
    return (int(k["api_id"]), k["api_hash"]) if k else None


def save_keys(api_id: str, api_hash: str) -> None:
    if not str(api_id).strip().isdigit() or len(api_hash.strip()) < 20:
        raise ValueError("api_id is a number and api_hash a long code, both from my.telegram.org")
    secrets.put_json("telegram_keys", {"api_id": int(api_id), "api_hash": api_hash.strip()})


async def _make_client() -> TelegramClient:
    global _client
    if _client is None:
        api_id, api_hash = keys()
        _client = TelegramClient(StringSession(secrets.get("telegram_session") or ""), api_id, api_hash,
                                 device_model="Duly (Mac)", app_version="0.1")
    if not _client.is_connected():
        await _client.connect()
    return _client


def send_code(phone: str) -> None:
    async def go():
        c = await _make_client()
        sent = await c.send_code_request(phone)
        _login.update(phone=phone, hash=sent.phone_code_hash)
    _run(go())


def sign_in(code: str = "", password: str = "") -> dict:
    """Returns {"needs_password": True} when the account has a cloud password."""
    async def go():
        c = await _make_client()
        try:
            if password:
                await c.sign_in(password=password)
            else:
                await c.sign_in(phone=_login.get("phone"), code=code.strip(), phone_code_hash=_login.get("hash"))
        except SessionPasswordNeededError:
            return {"needs_password": True}
        secrets.put("telegram_session", c.session.save())
        me = await c.get_me()
        secrets.put_json("telegram_account", {"name": " ".join(x for x in (me.first_name, me.last_name) if x) or me.username or "Telegram"})
        return {"needs_password": False}
    return _run(go())


def disconnect() -> None:
    global _client
    if _client is not None:
        try:
            _run(_client.log_out(), timeout=20)
        except Exception:
            pass
        _client = None
    for name in ("telegram_session", "telegram_account", "telegram_chats"):
        secrets.delete(name)


def status() -> dict:
    account = secrets.get_json("telegram_account") or {}
    return {"connected": bool(secrets.get("telegram_session") and account), "account": account.get("name", ""),
            "keys": bool(keys()), "waiting_for_code": bool(_login.get("hash")), "chats": len(chosen())}


def chosen() -> list[int]:
    return (secrets.get_json("telegram_chats") or {}).get("ids", [])


def choose(ids: list[int]) -> None:
    secrets.put_json("telegram_chats", {"ids": [int(i) for i in ids]})


def chats() -> list[dict]:
    """The student's groups and channels, most recently active first."""
    async def go():
        c = await _make_client()
        out = []
        async for d in c.iter_dialogs(limit=300):
            if d.is_group or d.is_channel:
                out.append({"id": d.id, "title": d.title, "kind": "channel" if d.is_channel and not d.is_group else "group",
                            "username": getattr(d.entity, "username", None) or ""})
        return out
    picked = set(chosen())
    return [{**chat, "chosen": chat["id"] in picked} for chat in _run(go())]


def collect(seen: set[str], days: int = 14, per_chat: int = 200) -> list[dict]:
    """New text messages from the chosen chats (the last two weeks on the first run)."""
    async def go():
        c = await _make_client()
        since = datetime.now(timezone.utc) - timedelta(days=days)
        out = []
        for chat_id in chosen():
            try:
                entity = await c.get_entity(chat_id)
            except Exception:
                continue
            title = getattr(entity, "title", None) or "Telegram"
            username = getattr(entity, "username", None)
            async for m in c.iter_messages(entity, limit=per_chat):
                if m.date < since:
                    break
                ext_id = f"tg:{chat_id}:{m.id}"
                if ext_id in seen or not (m.message or "").strip():
                    continue
                sender = ""
                try:
                    s = await m.get_sender()
                    sender = getattr(s, "title", None) or " ".join(x for x in (getattr(s, "first_name", ""), getattr(s, "last_name", "")) if x)
                except Exception:
                    pass
                internal = str(chat_id).removeprefix("-100")
                url = f"https://t.me/{username}/{m.id}" if username else f"https://t.me/c/{internal}/{m.id}"
                out.append({"source": "telegram", "channel": title, "sender": sender or title,
                            "sent_at": m.date.astimezone().strftime("%Y-%m-%d %H:%M"), "text": m.message[:60000],
                            "url": url, "external_id": ext_id})
        return out
    return _run(go(), timeout=600)

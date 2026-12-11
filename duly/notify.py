"""Duly's Telegram bot (Telegram Bot API): reminders out, and announcements the student sends it in.

The student makes a bot with @BotFather and pastes its token into Duly (kept in the Keychain).
Then they open the bot from Duly and press Start: that link carries a one-time code, so only their
own chat is linked. Duly listens to the bot all the time (long polling), so it answers at once.
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from . import secrets

API = "https://api.telegram.org/bot{token}/{method}"
TOKEN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")  # 123456789:AAH...
esc = html.escape  # the bot's messages are Telegram HTML
COMMANDS = [{"command": "upcoming", "description": "What's due next"}]  # the bot's menu


class BadToken(Exception):
    """Telegram does not accept the bot token."""


def token() -> str:
    return secrets.get("telegram_bot_token") or os.environ.get("DULY_TELEGRAM_TOKEN", "").strip()


def bot() -> dict:
    """The bot's username and name, saved with its token."""
    return secrets.get_json("telegram_bot") or {}


def _call(method: str, tok: str | None = None, wait: int = 0, **params):
    data = urllib.parse.urlencode({k: v if isinstance(v, str) else json.dumps(v) for k, v in params.items()}).encode()
    try:
        with urllib.request.urlopen(API.format(token=tok or token(), method=method), data=data, timeout=wait + 20) as r:
            return json.loads(r.read())["result"]
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 404):  # 404: not a token Telegram knows
            raise BadToken("Telegram does not accept this bot token") from None
        detail = json.loads(exc.read() or b"{}").get("description")
        raise RuntimeError(detail or str(exc)) from None


def save(tok: str) -> int:
    """Check the token with Telegram and keep it; returns where to start reading the bot's messages."""
    tok = tok.strip()
    if not TOKEN.match(tok):
        raise BadToken("This is not a bot token. @BotFather gives one like 123456789:AAH…")
    me = _call("getMe", tok)
    old = _call("getUpdates", tok, offset=-1, timeout=0)  # forget what was sent before Duly listened
    set_commands(tok)
    secrets.put("telegram_bot_token", tok)
    secrets.put_json("telegram_bot", {"username": me.get("username", ""), "name": me.get("first_name", "")})
    return old[-1]["update_id"] + 1 if old else 0


def set_commands(tok: str | None = None) -> None:
    _call("setMyCommands", tok, commands=COMMANDS)


def disconnect() -> None:
    secrets.delete("telegram_bot_token")
    secrets.delete("telegram_bot")


def send(chat_id: str, text: str) -> bool:
    """Send an HTML message; False if there is no bot or Telegram did not take it."""
    if not (token() and chat_id):
        return False
    for attempt in range(2):  # once more if the network dropped the first try
        try:
            _call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", link_preview_options={"is_disabled": True})
            return True
        except BadToken:
            return False
        except Exception:
            if attempt == 0:
                time.sleep(2)
    return False


def typing(chat_id: str) -> None:
    try:
        _call("sendChatAction", chat_id=chat_id, action="typing")
    except Exception:
        pass


def updates(offset: int, wait: int = 25) -> list[dict]:
    """Messages to the bot from `offset` on; waits up to `wait` seconds for one to arrive."""
    return _call("getUpdates", wait=wait, offset=offset, timeout=wait, allowed_updates=["message"])


def as_announcement(msg: dict) -> dict | None:
    """A message sent or forwarded to the bot, as an announcement to read (None without text)."""
    text = msg.get("text") or msg.get("caption") or ""
    if not text.strip():
        return None
    origin = msg.get("forward_origin") or {}
    chat = origin.get("chat") or origin.get("sender_chat") or {}
    user = origin.get("sender_user") or {}
    channel = chat.get("title") or origin.get("sender_user_name") or " ".join(
        x for x in (user.get("first_name"), user.get("last_name")) if x) or "Sent to the Duly bot"
    when = datetime.fromtimestamp(origin.get("date") or msg.get("date") or 0)
    url = f"https://t.me/{chat['username']}/{origin['message_id']}" if chat.get("username") and origin.get("message_id") else ""
    return {"source": "telegram", "channel": channel, "sender": "Forwarded" if origin else "You",
            "sent_at": f"{when:%Y-%m-%d %H:%M}", "text": text, "url": url}

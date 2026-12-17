"""Duly's web app: the API and the dashboard (web/)."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .service import Duly
from .sources import google, hero, telegram
from .store import Store

WEB = Path(__file__).resolve().parent.parent / "web"
PORT = int(os.environ.get("DULY_PORT", "8010"))
DONE_PAGE = """<!doctype html><meta charset="utf-8"><title>Duly</title><body style="font:16px -apple-system,system-ui;display:grid;
place-items:center;height:90vh;color:#15161a"><div style="text-align:center"><h2>{title}</h2><p style="color:#6a6c76">{text}</p></div>"""


class TokenIn(BaseModel):
    token: str


class TextIn(BaseModel):
    text: str


class KeysIn(BaseModel):
    api_id: str
    api_hash: str


class PhoneIn(BaseModel):
    phone: str


class CodeIn(BaseModel):
    code: str = ""
    password: str = ""


class ChatsIn(BaseModel):
    ids: list[int]


def create_app(store: Store | None = None, background: bool = True) -> FastAPI:
    duly = Duly(store or Store())
    if background:  # the server, not a test: read by itself, listen to the Telegram bot
        duly.read_by_itself()
        duly.listen()
    app = FastAPI(title="Duly")
    app.state.duly = duly

    def fail(exc: Exception, code: int = 400):
        raise HTTPException(code, str(exc) or exc.__class__.__name__)

    @app.get("/api/overview")
    def overview():
        return duly.overview()

    @app.get("/api/deadlines")
    def deadlines():
        return duly.deadlines()

    @app.get("/api/inbox")
    def inbox():
        return duly.inbox()

    @app.get("/api/reminders")
    def reminders():
        return duly.store.rows("select r.*, d.code, d.task, d.due_at from reminders r join deadlines d on d.id = r.deadline_id "
                               "order by r.sent_at desc, d.due_at")

    @app.post("/api/sync")
    def sync():
        return {"started": duly.sync_async(), **duly.state}

    @app.post("/api/reset")
    def reset():
        if duly.state["running"]:
            raise HTTPException(409, "Wait until reading finishes")
        duly.store.reset()
        return {"ok": True}

    # ---- HeRo: Duly.app captures the session after the student logs in on HeRo's page ------------------
    @app.post("/api/hero/token")
    def hero_token(body: TokenIn):
        try:
            result = hero.save_token(body.token.strip())
        except Exception as exc:
            fail(exc)
        duly.connected()
        duly.sync_async()
        return result

    @app.delete("/api/hero")
    def hero_disconnect():
        hero.disconnect()
        return {"ok": True}

    # ---- Google: Gmail and Classroom ------------------------------------------------------------------
    @app.post("/api/google/client")
    def google_client(body: TextIn):
        try:
            google.save_client(body.text)
        except Exception as exc:
            fail(exc)
        return google.status()

    @app.get("/api/google/start")
    def google_start():
        try:
            return {"url": google.sign_in_url(PORT)}
        except Exception as exc:
            fail(exc)

    @app.get("/api/google/callback")
    def google_callback(request: Request):
        q = request.query_params
        if q.get("error"):
            return HTMLResponse(DONE_PAGE.format(title="Google sign-in was cancelled", text=q["error"]))
        try:
            google.finish_sign_in(q.get("code", ""), q.get("state", ""), PORT)
        except Exception as exc:
            return HTMLResponse(DONE_PAGE.format(title="Google sign-in did not work", text=str(exc)), status_code=400)
        duly.connected()
        duly.sync_async()
        return HTMLResponse(DONE_PAGE.format(title="Duly is connected to Google",
                                             text="Gmail and Classroom are being read. You can close this tab."))

    @app.delete("/api/google")
    def google_disconnect():
        google.disconnect()
        return {"ok": True}

    # ---- Telegram: the student's own account ----------------------------------------------------------
    @app.post("/api/telegram/keys")
    def telegram_keys(body: KeysIn):
        try:
            telegram.save_keys(body.api_id, body.api_hash)
        except Exception as exc:
            fail(exc)
        return telegram.status()

    @app.post("/api/telegram/code")
    def telegram_code(body: PhoneIn):
        try:
            telegram.send_code(body.phone.strip())
        except Exception as exc:
            fail(exc)
        return telegram.status()

    @app.post("/api/telegram/login")
    def telegram_login(body: CodeIn):
        try:
            result = telegram.sign_in(body.code, body.password)
        except Exception as exc:
            fail(exc)
        return {**telegram.status(), **result}

    @app.get("/api/telegram/chats")
    def telegram_chats():
        try:
            return telegram.chats()
        except Exception as exc:
            fail(exc)

    @app.put("/api/telegram/chats")
    def telegram_choose(body: ChatsIn):
        telegram.choose(body.ids)
        duly.connected()
        duly.sync_async()
        return telegram.status()

    @app.delete("/api/telegram")
    def telegram_disconnect():
        telegram.disconnect()
        return {"ok": True}

    # ---- the Telegram bot: reminders out, announcements in ----------------------------------------------
    @app.post("/api/bot")
    def bot_connect(body: TokenIn):
        try:
            return duly.connect_bot(body.token)
        except Exception as exc:
            fail(exc)

    @app.delete("/api/bot")
    def bot_disconnect():
        duly.disconnect_bot()
        return {"ok": True}

    @app.get("/")
    def index():
        duly.refresh_if_stale()  # the app was opened: fresh data without pressing anything
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=WEB), name="web")
    return app

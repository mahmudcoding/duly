"""Record Duly's demo video (about 40 seconds, with a voiceover and music) from a copy of the app's data.

    .venv/bin/python tools/record_video.py out/duly-demo.mp4

It never touches the running app, its data or the Telegram bot: it copies data/duly.db to a
scratch folder, runs a second Duly server on port 8020 over that copy (it reads no source and
sends nothing to Telegram), and drives it in a headless Chrome. Gemma (Ollama) really reads the
messages again on camera (that part is sped up). The Telegram scene shows the bot's real replies,
made by Duly's own code. The voiceover is Kokoro, an open-source neural voice, when its environment
exists (out/tts, see tools/tts_kokoro.py; DULY_VOICE picks the voice, af_heart by default); otherwise
the Mac's own say. Every scene lasts at least as long as its line. tools/soundtrack.py adds quiet music and interface
sounds under the voice; ffmpeg joins them.
Private mail stays out: only the university's official emails are shown.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = Path(tempfile.mkdtemp(prefix="duly-video-"))
os.environ["DULY_DATA"] = str(WORK / "data")  # before Duly is imported: the copy, never the real data
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

from duly import notify, service  # noqa: E402
from duly.app import create_app  # noqa: E402
from duly.store import Store  # noqa: E402

PORT = 8020
BASE = f"http://127.0.0.1:{PORT}"
W, H, SCALE, FPS = 1600, 900, 1.2, 30
OFFICIAL_MAIL = ("Registrar Office",)
TTS_PYTHON = os.environ.get("DULY_TTS_PYTHON") or next((str(p) for p in [ROOT / "out" / "tts" / "bin" / "python"] if p.exists()), "")
VOICE = os.environ.get("DULY_VOICE") or ("af_heart" if TTS_PYTHON else "Samantha")
NARRATION = {  # one line per scene, said with energy ("Hero" is how HeRo is said)
    "title": "Meet Duly!",
    "sources": "Just log in once: Hero, your university email, Classroom, and Telegram!",
    "reading": "Gemma, an AI right on your laptop, reads every announcement and lecture file, and finds your deadlines!",
    "deadlines": "Every deadline, in one simple list. Posted twice? Merged into one!",
    "reminders": "Duly reminds you three days, one day, and three hours before!",
    "bot": "And in Telegram, just forward any announcement, and the bot finds the deadline for you!",
    "end": "Duly. Never miss a deadline again!",
}
SPEED = os.environ.get("DULY_VOICE_SPEED", "1.12")  # Kokoro, a little faster than normal: livelier
VOICEOVER = os.environ.get("DULY_VOICEOVER") == "1"  # off: the video has music only
SOUNDS = os.environ.get("DULY_SOUNDS") == "1"  # interface clicks and pops, off by default

OVERLAY_JS = """
window.cap = (html, note) => {
  let el = document.getElementById('cap');
  if (!el) {
    el = document.createElement('div'); el.id = 'cap';
    el.style.cssText = 'position:fixed;left:50%;bottom:34px;transform:translateX(-50%);background:rgba(21,22,26,.93);color:#fff;'
      + 'padding:15px 26px;border-radius:15px;font:600 23px/1.3 -apple-system,system-ui;letter-spacing:-.01em;z-index:99;'
      + 'box-shadow:0 12px 32px rgba(0,0,0,.18);transition:opacity .3s;white-space:nowrap;text-align:center;pointer-events:none';
    document.documentElement.appendChild(el);
  }
  el.style.opacity = html ? 1 : 0;
  if (html) el.innerHTML = html + (note ? `<div style="font-size:14px;font-weight:500;opacity:.6;margin-top:3px">${note}</div>` : '');
};
window.pointer = (x, y, click) => {
  let p = document.getElementById('ptr');
  if (!p) {
    p = document.createElement('div'); p.id = 'ptr';
    p.style.cssText = 'position:fixed;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;background:rgba(21,22,26,.55);'
      + 'border:2px solid #fff;box-shadow:0 2px 8px rgba(0,0,0,.25);z-index:100;transition:left .6s ease,top .6s ease,transform .15s;left:1500px;top:700px;pointer-events:none';
    document.documentElement.appendChild(p);
  }
  p.style.left = x + 'px'; p.style.top = y + 'px';
  if (click) { setTimeout(() => p.style.transform = 'scale(.7)', 620); setTimeout(() => p.style.transform = 'none', 800); }
};
const MARK = `<svg viewBox="0 0 24 24" style="width:60%;height:60%;fill:none;stroke:#fff;stroke-width:2.1;stroke-linecap:round;stroke-linejoin:round">
  <path d="M3.2 12.5 9 18.3 20.8 6.5" stroke-width="4.4"/></svg>`;
window.titleCard = (show, end) => {  // not card(): the app has its own
  let c = document.getElementById('card');
  if (!c) {
    c = document.createElement('div'); c.id = 'card';
    c.style.cssText = 'position:fixed;inset:0;z-index:101;display:flex;flex-direction:column;align-items:center;justify-content:center;'
      + 'gap:18px;background:#fff;transition:opacity .45s;font-family:-apple-system,system-ui';
    document.documentElement.appendChild(c);
  }
  c.innerHTML = `<div style="display:flex;align-items:center;gap:16px;font-size:64px;font-weight:800;letter-spacing:-.04em;color:#15161a">
      <span style="width:76px;height:76px;border-radius:20px;background:linear-gradient(135deg, #7c6cff, #4338ca);display:grid;place-items:center">${MARK}</span>Duly</div>
    <div style="font-size:28px;color:#6a6c76;font-weight:500">${end ? 'Every deadline, wherever it was announced.' : 'Never miss graded work, wherever it was announced.'}</div>
    ${end ? '<div style="margin-top:14px;font-size:18px;color:#a3a5ae;font-weight:600">Group 41 · MGMT401 Entrepreneurship · NewUU</div>' : ''}`;
  c.style.opacity = show ? 1 : 0; c.style.pointerEvents = show ? 'auto' : 'none';
};
window.botScene = (bot) => {
  const o = document.createElement('div'); o.id = 'bot';
  o.style.cssText = 'position:fixed;inset:0;z-index:98;background:linear-gradient(135deg,#eef0ff,#f6f6f8 60%);opacity:0;'
    + 'transition:opacity .45s;font-family:-apple-system,system-ui;color:#15161a';
  o.innerHTML = `
    <style>
      #bot .b { max-width: 84%; padding: 10px 14px; border-radius: 18px 18px 18px 6px; background: #fff; font-size: 15.5px; line-height: 1.42;
        white-space: pre-line; box-shadow: 0 1px 2px rgba(0,0,0,.06); animation: botin .32s ease both; overflow-wrap: anywhere; }
      #bot .b.me { align-self: flex-end; background: #4f46e5; color: #fff; border-radius: 18px 18px 6px 18px; }
      #bot .b a { color: #4f46e5; text-decoration: none; font-weight: 600; }
      #bot .b .fwd { font-size: 13px; font-weight: 600; opacity: .8; margin-bottom: 3px; }
      #bot .line { font-size: 26px; font-weight: 600; color: #3b3d45; opacity: 0; transform: translateY(8px); transition: all .45s; }
      #bot .line.on { opacity: 1; transform: none; }
      #bot .line b { color: #4f46e5; }
      @keyframes botin { from { opacity: 0; transform: translateY(10px) scale(.98); } to { opacity: 1; transform: none; } }
    </style>
    <div style="position:absolute;left:580px;top:40px;width:440px;height:820px;border-radius:46px;background:#fff;border:1px solid #e1e2ea;
      box-shadow:0 30px 80px rgba(40,40,90,.16);overflow:hidden;display:flex;flex-direction:column">
      <div style="display:flex;align-items:center;gap:12px;padding:22px 22px 14px;border-bottom:1px solid #f1f1f5">
        <span style="width:40px;height:40px;border-radius:12px;background:linear-gradient(135deg, #7c6cff, #4338ca);display:grid;place-items:center">${MARK}</span>
        <div><div style="font-weight:700;font-size:17px">Duly</div><div style="font-size:13px;color:#6a6c76">bot · @${bot}</div></div></div>
      <div id="msgs" style="flex:1;display:flex;flex-direction:column;justify-content:flex-end;gap:10px;padding:16px;background:#f1f2f7;overflow:hidden"></div>
      <div style="display:flex;align-items:center;gap:10px;padding:12px 16px 20px;border-top:1px solid #f1f1f5">
        <div style="flex:1;padding:10px 16px;border-radius:999px;background:#f1f2f7;color:#a3a5ae;font-size:15px">Message</div>
        <span style="width:38px;height:38px;border-radius:50%;background:#4f46e5"></span></div>
    </div>
</div>`;
  document.documentElement.appendChild(o);
  requestAnimationFrame(() => (o.style.opacity = 1));
};
window.botLine = (id) => document.getElementById(id)?.classList.add('on');
window.zoomTo = (sel, scale, top) => {  // move the camera onto one part of the app
  const el = document.querySelector(sel); if (!el) return;
  const r = el.getBoundingClientRect(), b = document.body;
  const cx = r.left + r.width / 2, cy = top ? r.top + Math.min(r.height, innerHeight / scale) / 2 : r.top + r.height / 2;
  const tx = Math.min(0, Math.max(innerWidth * (1 - scale), innerWidth / 2 - cx * scale));
  const ty = Math.min(0, Math.max(innerHeight * (1 - scale), innerHeight / 2 - cy * scale));
  b.style.transition = 'transform 1s cubic-bezier(.4,0,.2,1)'; b.style.transformOrigin = '0 0';
  b.style.transform = `translate(${tx}px, ${ty}px) scale(${scale})`;
};
window.unzoom = () => { document.body.style.transform = 'none'; };
window.botSay = (html, me, fwd) => {
  const b = document.createElement('div');
  b.className = 'b' + (me ? ' me' : '');
  b.innerHTML = (fwd ? `<div class="fwd">Forwarded from ${fwd}</div>` : '') + html;
  document.getElementById('msgs').appendChild(b);
};
window.botClose = () => { const o = document.getElementById('bot'); if (o) o.style.opacity = 0; };
"""


def prepare() -> Store:
    """A copy of the app's data, with the deadlines taken away so Gemma finds them again on camera."""
    (WORK / "data").mkdir(parents=True)
    src = sqlite3.connect(ROOT / "data" / "duly.db")
    dst = sqlite3.connect(WORK / "data" / "duly.db")
    src.backup(dst)  # a consistent copy, even while the app writes
    src.close()
    dst.close()
    store = Store(WORK / "data" / "duly.db")
    marks = ",".join("?" * len(OFFICIAL_MAIL))
    store.run(f"delete from messages where source = 'email' and channel not in ({marks})", *OFFICIAL_MAIL)
    store.run("delete from deadlines")  # their evidence and reminders go with them
    store.run("update messages set status = 'new'")
    return store


SENT: list[str] = []


def start_server(store: Store):
    service.Duly.collect = lambda self: None  # the copy reads no real source
    notify.send = lambda chat, text: SENT.append(text) or True  # and sends nothing to Telegram
    notify.typing = lambda chat: None
    app = create_app(store, background=False)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            urllib.request.urlopen(BASE + "/api/overview", timeout=2)
            return app.state.duly, server
        except Exception:
            time.sleep(0.1)
    raise RuntimeError("the video's Duly server did not start")


def narrate() -> dict[str, tuple[Path, float]]:
    """Each line spoken, as 48 kHz WAV without the silence around it: {scene: (file, seconds)}."""
    import wave
    out, raws = {}, {}
    if TTS_PYTHON:  # Kokoro, in its own Python environment
        subprocess.run([TTS_PYTHON, str(ROOT / "tools" / "tts_kokoro.py"), VOICE, str(WORK / "kokoro"), SPEED],
                       input=json.dumps(NARRATION), text=True, check=True)
        raws = {key: WORK / "kokoro" / f"{key}.wav" for key in NARRATION}
    else:  # the Mac's own voices
        for key, line in NARRATION.items():
            raws[key] = WORK / f"voice-{key}.aiff"
            subprocess.run(["say", "-v", VOICE, "-r", "178", "-o", str(raws[key]), line], check=True)
    for key, raw in raws.items():
        wav = WORK / f"voice-{key}.wav"
        trim = "silenceremove=start_periods=1:start_threshold=-50dB"
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw), "-af",
                        f"{trim},areverse,{trim},areverse", "-ar", "48000", "-ac", "1", str(wav)], check=True)
        with wave.open(str(wav)) as w:
            out[key] = (wav, w.getnframes() / w.getframerate())
        print(f"  voice {key}: {out[key][1]:.1f} s", flush=True)
    return out


def overview() -> dict:
    return json.loads(urllib.request.urlopen(BASE + "/api/overview", timeout=30).read())


def snippet(text: str, quote: str, size: int = 170) -> str:
    """The part of an announcement around the words that give its deadline."""
    text, quote = " ".join(text.split()), " ".join(quote.split())
    at = text.lower().find(quote.lower()[:40]) if quote else -1
    start = 0 if at < 70 else text.rfind(" ", 0, at - 50) + 1
    end = start + size
    if end < len(text):
        end = text.rfind(" ", start, end)
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")


def bot_messages(duly) -> dict:
    """What the bot really says: a reminder, its answer to a forwarded announcement, and /upcoming."""
    items = duly.deadlines()
    d = next((x for x in items if x["sources"][0]["source"] == "telegram" and len(x["sources"]) > 1), None) \
        or next((x for x in items if x["sources"][0]["source"] == "telegram"), items[0])
    now = datetime.now()
    due = service.ts(d["due_at"])
    when = "today" if due.date() == now.date() else "tomorrow" if due.date() == now.date() + timedelta(days=1) else f"{due:%A}"
    reminder = duly._bot_reminder(d, when, now)
    chat = duly.store.setting("telegram_chat") or "1"
    for m in d["sources"]:  # forward the announcement whose answer is all upcoming work
        forward = {"message_id": 1, "date": int(now.timestamp()), "chat": {"id": chat}, "text": m["text"],
                   "forward_origin": {"type": "channel", "date": int(service.ts(m["sent_at"]).timestamp()), "chat": {"title": m["channel"]}}}
        duly._bot_read(forward, chat)
        found = SENT[-1]
        if "overdue" not in found:
            break
    upcoming = "\n\n".join(duly._bot_list().split("\n\n")[:4])
    return {"reminder": reminder, "forward": notify.esc(snippet(m["text"], m.get("quote", ""))),
            "channel": notify.esc(m["channel"]), "found": found, "upcoming": upcoming, "bot": notify.bot().get("username") or "duly_bot"}


async def record(frames_dir: Path, duly, voice: dict) -> tuple[list, list]:
    """Drive the app; returns speed segments [(real time, speed)] and sounds [(real time, kind[, file])]."""
    frames: list[tuple[float, Path]] = []
    segments: list[tuple[float, float]] = []
    sounds: list[tuple[float, str]] = []
    state = {"gap": 1 / 60, "last": -1.0}

    def segment(speed: float) -> None:
        segments.append((time.monotonic(), speed))
        state["gap"] = min(0.9, speed / FPS) if speed > 1 else 1 / 60

    def sound(kind: str, delay: float = 0.0) -> None:
        sounds.append((time.monotonic() + delay, kind))

    starts: dict[str, float] = {}

    def scene(key: str) -> None:
        """A scene starts: its line is spoken from here."""
        print(f"scene: {key}", flush=True)
        starts[key] = time.monotonic()
        if voice[key][0]:
            sounds.append((starts[key] + 0.25, "voice", str(voice[key][0])))

    async def hold(key: str, at_least: float) -> None:
        """Stay on the scene until it has lasted `at_least` seconds of video and its line has been spoken."""
        need = max(at_least, 0.25 + voice[key][1] + 0.45)
        while True:
            now = time.monotonic()
            done = video_time(now, segments + [(now, 0.0)]) - video_time(starts[key], segments + [(now, 0.0)])
            if done >= need:
                return
            await page.wait_for_timeout(max(20, int((need - done) * 1000)))

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        ctx = await browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=SCALE)
        page = await ctx.new_page()
        await page.add_init_script(OVERLAY_JS)
        cdp = await ctx.new_cdp_session(page)

        def on_frame(params):
            asyncio.ensure_future(cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]}))
            now = time.monotonic()
            if now - state["last"] < state["gap"]:
                return
            state["last"] = now
            path = frames_dir / f"{len(frames):06d}.jpg"
            path.write_bytes(base64.b64decode(params["data"]))
            frames.append((now, path))
            if len(frames) % 150 == 0:
                print(f"  {len(frames)} frames captured", flush=True)

        async def go(name: str) -> None:
            box = await (await page.query_selector(f'nav a[data-page="{name}"]')).bounding_box()
            await page.evaluate(f"pointer({box['x'] + 40}, {box['y'] + box['height'] / 2}, true)")
            sound("click", 0.62)
            await page.wait_for_timeout(750)
            await page.click(f'nav a[data-page="{name}"]')

        cdp.on("Page.screencastFrame", on_frame)
        await page.goto(BASE + "/#/sources")
        await page.wait_for_load_state("networkidle")
        await page.evaluate("titleCard(true, false)")
        await page.wait_for_timeout(300)
        segment(1.0)  # before the screencast starts, so its first frame (the title card) is kept
        await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 92, "maxWidth": int(W * SCALE), "maxHeight": int(H * SCALE)})
        scene("title")
        await hold("title", 2.6)
        sound("whoosh")
        await page.evaluate("titleCard(false, false)")
        scene("sources")  # HeRo, Gmail and Classroom, Telegram: connected
        await page.wait_for_timeout(600)
        await page.evaluate("zoomTo('.sources', 1.45)")
        await hold("sources", 3.8)
        await page.evaluate("unzoom()")
        await page.wait_for_timeout(900)

        scene("reading")  # Gemma reads everything again (sped up), deadlines appear in the inbox
        await go("deadlines")
        btn = await page.wait_for_selector("#sync")
        box = await btn.bounding_box()
        await page.evaluate(f"pointer({box['x'] + box['width'] / 2}, {box['y'] + box['height'] / 2}, true)")
        sound("click", 0.62)
        await page.wait_for_timeout(900)
        await page.click("#sync")
        await page.wait_for_timeout(800)
        await go("inbox")
        await page.wait_for_timeout(600)
        await page.evaluate("zoomTo('.page', 1.3, true)")
        await page.wait_for_timeout(1100)
        segment(20.0)
        started, last = time.monotonic(), -10.0
        while overview()["sync"]["running"]:
            await page.wait_for_timeout(1000)
            if time.monotonic() - last >= 10:
                s, last = overview()["sync"], time.monotonic()
                print(f"  Gemma reading: {s['done']}/{s['total']} messages, {time.monotonic() - started:.0f} s", flush=True)
        await page.wait_for_timeout(1500)
        talk = bot_messages(duly)  # the bot's replies, made now while the video runs fast
        segment(1.0)
        await page.wait_for_timeout(1600)  # the finished inbox, at normal speed
        await hold("reading", 0)
        await page.evaluate("unzoom()")
        await page.wait_for_timeout(900)

        scene("deadlines")  # one list; the same task from two places is one deadline
        await go("deadlines")
        await page.wait_for_timeout(900)
        await page.evaluate("zoomTo('.page', 1.25, true)")
        await page.wait_for_timeout(1300)
        merged = await page.evaluate("""(() => { const r = [...document.querySelectorAll('.dl')].find(x => x.querySelectorAll('.src').length > 1)
            || document.querySelector('.dl'); if (!r) return null; const b = r.querySelector('.srcs').getBoundingClientRect();
            return [b.x + b.width / 2, b.y + b.height / 2]; })()""")
        if merged:
            await page.evaluate(f"pointer({merged[0]}, {merged[1] + 22}, false)")
        await hold("deadlines", 5.2)
        await page.evaluate("unzoom(); pointer(1700, 1000, false)")

        scene("bot")  # the Telegram bot: a reminder, a forwarded announcement, /upcoming
        sound("whoosh")
        await page.evaluate(f"botScene({json.dumps(talk['bot'])})")
        await page.wait_for_timeout(700)
        await page.evaluate(f"botSay({json.dumps(talk['reminder'])})")
        sound("pop")
        await page.wait_for_timeout(2200)
        await page.evaluate(f"botSay({json.dumps(talk['forward'])}, true, {json.dumps(talk['channel'])})")
        sound("pop")
        await page.wait_for_timeout(1300)
        await page.evaluate(f"botSay({json.dumps(talk['found'])})")
        sound("pop")
        await page.wait_for_timeout(2000)
        await page.evaluate("botSay('/upcoming', true)")
        sound("pop")
        await page.wait_for_timeout(800)
        await page.evaluate(f"botSay({json.dumps(talk['upcoming'])})")
        sound("pop")
        await hold("bot", 9.6)

        scene("end")
        sound("whoosh")
        await page.evaluate("titleCard(true, true)")
        await hold("end", 3.3)
        segments.append((time.monotonic(), 0.0))
        await cdp.send("Page.stopScreencast")
        await browser.close()
    record.frames = frames  # type: ignore[attr-defined]
    return segments, sounds


def video_time(t: float, segments: list[tuple[float, float]]) -> float:
    out = 0.0
    for (start, speed), (end, _) in zip(segments, segments[1:]):
        if t <= start:
            break
        out += (min(t, end) - start) / speed
    return out


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "out/duly-demo.mp4").resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    frames_dir = WORK / "frames"
    frames_dir.mkdir()
    print(f"working in {WORK}", flush=True)
    if VOICEOVER:
        print(f"voiceover: {'Kokoro' if TTS_PYTHON else 'say'}, voice {VOICE}", flush=True)
        voice = narrate()
    else:
        print("music only: no voiceover, no captions", flush=True)
        voice = {key: (None, 0.0) for key in NARRATION}
    duly, server = start_server(prepare())
    print(f"video server on {BASE}, over a copy of the data", flush=True)
    segments, sounds = asyncio.run(record(frames_dir, duly, voice))
    server.should_exit = True
    frames = [(video_time(t, segments), path) for t, path in record.frames if t >= segments[0][0]]  # type: ignore[attr-defined]
    total = video_time(segments[-1][0], segments)
    print(f"{len(frames)} frames, video length {total:.1f} s; encoding", flush=True)
    lines, k, i = [], 0, 0
    while k / FPS < total:  # constant frame rate: the latest frame at each tick
        while i + 1 < len(frames) and frames[i + 1][0] <= k / FPS:
            i += 1
        lines += [f"file '{frames[i][1].resolve()}'", f"duration {1 / FPS:.6f}"]
        k += 1
    (frames_dir / "list.txt").write_text("\n".join(lines) + "\n")
    silent = WORK / "video.mp4"
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-stats", "-f", "concat", "-safe", "0",
                    "-i", str(frames_dir / "list.txt"), "-vf", f"fps={FPS},scale=1920:1080:flags=lanczos,format=yuv420p",
                    "-c:v", "libx264", "-preset", "slow", "-crf", "18", str(silent)], check=True)
    events = [[round(video_time(t, segments), 3), *rest] for t, *rest in sounds if rest[0] == "voice" or SOUNDS]
    (WORK / "events.json").write_text(json.dumps(events))
    subprocess.run([sys.executable, str(ROOT / "tools" / "soundtrack.py"), str(WORK / "sound.wav"), f"{total:.3f}",
                    str(WORK / "events.json")], check=True)
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(silent), "-i", str(WORK / "sound.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
                    "-movflags", "+faststart", str(out)], check=True)
    shutil.rmtree(WORK, ignore_errors=True)
    print(f"saved {out}", flush=True)


if __name__ == "__main__":
    main()

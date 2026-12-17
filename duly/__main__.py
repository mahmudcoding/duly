"""python -m duly: start Duly on http://127.0.0.1:8010 (settings from .env)."""

import os
from pathlib import Path

import uvicorn

env = Path(__file__).resolve().parent.parent / ".env"
if env.exists():
    for line in env.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())

from . import net  # noqa: E402
from .app import create_app  # noqa: E402  (after .env is read)

net.install()  # when this network's DNS cannot find a server, ask a public DNS


def exit_with_app() -> None:
    """Started by Duly.app: stop when the app is gone, even if it crashed."""
    import threading
    import time

    pid = int(os.environ.get("DULY_APP_PID") or 0)
    if not pid:
        return

    def watch() -> None:
        while True:
            time.sleep(2)
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                os._exit(0)

    threading.Thread(target=watch, daemon=True).start()


if __name__ == "__main__":
    exit_with_app()
    port = int(os.environ.get("DULY_PORT", "8010"))
    print(f"Duly running on http://127.0.0.1:{port}  (AI: {os.environ.get('DULY_MODEL', 'gemma4:e2b')} on this computer)", flush=True)
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")

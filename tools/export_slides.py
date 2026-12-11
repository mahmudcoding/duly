"""Export the slides to PDF (and PNG previews), with a fresh screenshot of the running app.

    .venv/bin/python tools/export_slides.py out/Duly-Group41-final.pdf
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
SLIDES = ROOT / "slides" / "index.html"


async def main(out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        app = await browser.new_page(viewport={"width": 1440, "height": 720}, device_scale_factor=2)
        await app.goto("http://127.0.0.1:8010/#/")
        await app.wait_for_selector(".dl")
        await app.wait_for_timeout(600)
        await app.screenshot(path=str(SLIDES.with_name("shot-deadlines.png")))
        print("app screenshot saved", flush=True)

        page = await browser.new_page(viewport={"width": 1920, "height": 1080})
        await page.goto(SLIDES.as_uri())
        await page.wait_for_load_state("networkidle")
        ids = SLIDES.with_name("team-ids.json")  # kept out of the public repo
        if ids.exists():
            await page.evaluate("""ids => document.querySelectorAll('td[data-id]').forEach(td => td.textContent = ids[td.dataset.id] || '')""",
                                json.loads(ids.read_text()))
        else:
            print("slides/team-ids.json is missing: the team slide has no student IDs", flush=True)
        await page.pdf(path=str(out), width="1920px", height="1080px", print_background=True)
        print(f"PDF saved: {out}", flush=True)
        previews = out.parent / "slides"
        previews.mkdir(exist_ok=True)
        for i, slide in enumerate(await page.query_selector_all(".slide"), 1):
            await slide.screenshot(path=str(previews / f"slide-{i:02d}.png"))
        print(f"previews saved in {previews}", flush=True)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1] if len(sys.argv) > 1 else "out/Duly-Group41-final.pdf")))

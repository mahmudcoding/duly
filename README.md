# Duly

Never miss graded work, wherever it was announced. Group 41, MGMT401 Entrepreneurship (NewUU × Uzum).

Duly reads what a student receives from **HeRo LMS** (lecture and lab files, announcements), the
university **Gmail**, **Google Classroom** and the **Telegram** groups and channels they choose.
**Gemma 4 (E2B), running on the student's own Mac**, finds the graded work in it: course, task
and deadline. The same task announced in several places becomes one deadline, and Duly reminds
the student 3 days, 1 day and 3 hours before it, in the app and through a Telegram bot.

## What works

| Part | How |
|---|---|
| HeRo LMS | log in once on HeRo's own page inside Duly.app; Duly reads every file on this semester's lectures and labs, and the announcements |
| Gmail and Google Classroom | one Google sign-in (read-only); Classroom assignments come with their exact due time |
| Telegram | log in with your account, then tick the groups and channels to read |
| Finding deadlines | Gemma 4 on this Mac through Ollama; dates are checked against the words quoted, so a small model's slips are corrected |
| Merging | the same task from several sources, or two names for one event, become one deadline |
| Reminders | 3 days, 1 day and 3 hours before, in the app and from your own Telegram bot |
| Telegram bot | `/upcoming` lists what's due; forward any announcement to it and it answers with the deadline it found |

Logins and tokens stay in the macOS Keychain; messages and deadlines in `data/` (never committed).
Nothing is sent to an AI service on the internet.

## Mac app

Duly runs in the background from login on: it reads every source a minute after it starts, then
every 30 minutes (and soon after the Mac wakes up), starts Ollama when Gemma is needed, keeps the
HeRo session alive and sends the Telegram reminders, with no window open. **Duly.app** (in
Applications) only shows it; opening it reads again if the last read is more than 10 minutes old.

`./macos/build.sh` builds and installs the app and the background service (`./macos/agent.sh
install | restart | uninstall | status`; keep this folder where it is, both run the code from here).
Logs: Duly menu › Show Server Log, or `~/Library/Logs/Duly/server.log`. After changing the code:
`./macos/agent.sh restart`.

## Run it from Terminal

Needs [Ollama](https://ollama.com) with Gemma 4 (`ollama pull gemma4:e2b`) and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run python -m duly          # http://127.0.0.1:8010
```

Then connect the sources on the **Sources** page:

- **Google**: Duly needs an OAuth client of your own. In Google Cloud Console create a project,
  turn on the Gmail API and Google Classroom API, add yourself as a test user, create an OAuth
  client ID of type *Desktop app* and choose its JSON file in Duly.
- **Telegram**: your `api_id` and `api_hash` from my.telegram.org, then your phone and the code.

For reminders in Telegram, make a bot with @BotFather, paste its token on the **Reminders** page and
press Start in the bot.

Optional, in `.env` (never committed): `DULY_MODEL=gemma4:e4b` for a larger Gemma 4, `DULY_PORT`.

Demo video: `uv run python tools/record_video.py out/duly-demo.mp4`.
Slides: `uv run python tools/export_slides.py out/Duly-Group41-final.pdf`.

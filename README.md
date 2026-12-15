# TDS Project 2 - 24/7 Telegram agent

An autonomous agent that runs (as the student's Telegram account) on GitHub Actions,
24/7, independent of the student's laptop.

What it does:
- Logs in with Telethon (a Telegram user session stored only as an encrypted repo secret).
- Watches messages from `@tdsiitmbot` in the private chat and in the `TDS-P2` group.
- For each task message it runs an LLM + shell tool loop (Google Gemini free tier,
  with a no-key Pollinations fallback) to compute the exact answer.
- Replies to the bot's task message, and retries if the bot says the answer was wrong.
- Periodically sends `/games` to surface new games.

Runs continuously: each job lasts ~5h50m and queues its own successor, and a watchdog
re-dispatches within 5 minutes if no run is active.

Secrets (set in Settings -> Secrets and variables -> Actions):
- `TG_API_ID`, `TG_API_HASH` - a Telegram API application created at https://my.telegram.org/apps
- `TG_SESSION` - Telethon StringSession created by logging in once
- `GEMINI_API_KEY` - free key from https://aistudio.google.com/apikey

No passwords, login codes, session strings or emails are stored in this repository.

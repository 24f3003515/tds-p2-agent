"""24/7 TDS Project 2 Telegram agent.

Listens (as the student's Telegram account) to messages from @tdsiitmbot in the
private chat and in the TDS-P2 group. For each task message it runs an LLM +
shell tool loop (GitHub Models) to compute the exact answer, replies to the bot,
and retries if the bot says the answer was wrong.

Secrets come from environment variables only (GitHub Actions secrets):
  TG_API_ID, TG_API_HASH, TG_SESSION
  GITHUB_TOKEN  (built-in token with models: read)
Nothing secret is ever printed.
"""
import asyncio, os, re, sys, time
from datetime import datetime, timezone
from telethon import TelegramClient, events
from telethon.sessions import StringSession
import solver

API_ID = int(os.environ.get("TG_API_ID", "0") or 0)
API_HASH = os.environ.get("TG_API_HASH", "").strip()
SESSION = os.environ.get("TG_SESSION", "").strip()
BOT_USERNAME = os.environ.get("TG_BOT_USERNAME", "tdsiitmbot").strip()
GROUP_ID = int(os.environ.get("TG_GROUP_ID", "-5854661337"))
RUN_SECONDS = int(os.environ.get("RUN_SECONDS", str(5 * 3600 + 50 * 60)))
GAMES_EVERY = int(os.environ.get("GAMES_EVERY", "1800"))

SKIP_SUBSTR = [
    "Total marks earned", "We will add new questions to Project 2",
    "That game or action is unavailable", "Open the bot privately",
    "Graded ·", "Your answer is unchanged", "Answer recorded:",
    "notifications sent", "Group: 3/3 confirmed", "Participation Guess 2 checkpoint:",
    "Welcome", "/test_agent HASH within",
]
RETRY_WORDS = ["incorrect", "wrong", "try again", "not correct", "no answer", "invalid",
               "not accepted", "mistake", "rejected", "failed", "error in"]
DONE_WORDS = ["recorded", "graded", "accepted", "submitted", "well done"]

lock = asyncio.Lock()
pending = {}  # chat_id -> {"task", "task_msg_id", "t"}
BOT_ID = None
GROUP_CHAT_ID = None
client = None


def log(*a):
    print(datetime.now(timezone.utc).strftime("%H:%M:%S"), *a, flush=True)


def wants_reply(text):
    low = text.lower()
    if "reply to this message" in low:
        return True
    return True


async def resolve_group(c):
    candidates = [GROUP_ID]
    s = str(GROUP_ID)
    if s.startswith("-") and not s.startswith("-100"):
        candidates.append(int("-100" + s[1:]))
    for cand in candidates:
        try:
            e = await c.get_entity(cand)
            if e is not None:
                return e
        except Exception:
            pass
    try:
        async for d in c.iter_dialogs():
            if d.is_group and re.search(r"TDS[- ]?P2", d.name or "", re.I):
                return d.entity
    except Exception:
        pass
    return None


async def handler(event):
    try:
        sender = await event.get_sender()
        if getattr(sender, "id", None) != BOT_ID:
            return
        chat_id = event.chat_id
        if chat_id not in (BOT_ID, GROUP_CHAT_ID):
            return
        text = (event.raw_text or "").strip()
        if not text:
            return
        low = text.lower()

        async with lock:
            # 1) Is this feedback on our last answer?
            if chat_id in pending and time.time() - pending[chat_id]["t"] < 1800:
                if any(w in low for w in RETRY_WORDS) and "reply to this message" not in low:
                    log("feedback looks negative; retrying", chat_id)
                    prev = pending[chat_id]
                    res = await asyncio.to_thread(solver.solve, prev["task"], text)
                    if res.get("action") == "answer" and res.get("text"):
                        await send(chat_id, res["text"], reply_to=prev["task_msg_id"])
                        prev["t"] = time.time()
                    return
                if any(w in low for w in DONE_WORDS) and "reply to this message" not in low:
                    log("feedback positive; clearing pending", chat_id)
                    pending.pop(chat_id, None)
                    return

            # 2) Ignore clearly informational messages.
            if any(s in text for s in SKIP_SUBSTR):
                log("skip informational message", chat_id, "len", len(text))
                return

            log("task candidate", "dm" if chat_id == BOT_ID else "group", "len", len(text))
            res = await asyncio.to_thread(solver.solve, text)
            action = res.get("action")
            if action == "ignore":
                log("model says IGNORE")
                return
            if action != "answer" or not res.get("text"):
                log("no answer produced:", action)
                return
            ans = res["text"]
            reply_to = None if ans.startswith("/") else event.id
            await send(chat_id, ans, reply_to=reply_to)
            pending[chat_id] = {"task": text, "task_msg_id": event.id, "t": time.time()}
    except Exception as e:
        log("handler error", type(e).__name__, str(e)[:160])


async def send(chat_id, text, reply_to=None):
    await client.send_message(chat_id, text, reply_to=reply_to)
    log("sent", "reply" if reply_to else "message", "len", len(text))


async def games_loop(start, bot):
    while time.time() - start < RUN_SECONDS:
        await asyncio.sleep(min(GAMES_EVERY, max(1, RUN_SECONDS - (time.time() - start))))
        if time.time() - start >= RUN_SECONDS:
            break
        try:
            await client.send_message(bot, "/games")
            log("sent /games")
        except Exception as e:
            log("games error", type(e).__name__)


async def main():
    global client, BOT_ID, GROUP_CHAT_ID
    if not (API_ID and API_HASH and SESSION):
        log("telegram secrets missing; exiting")
        return 1
    client = TelegramClient(StringSession(SESSION), API_ID, API_HASH)
    await client.connect()
    if not await client.is_user_authorized():
        log("session is not authorized; exiting")
        await client.disconnect()
        return 1
    me = await client.get_me()
    log("logged in as", getattr(me, "username", None) or me.id)
    bot = await client.get_entity(BOT_USERNAME)
    BOT_ID = bot.id
    group = await resolve_group(client)
    GROUP_CHAT_ID = group.id if group else None
    log("bot id", BOT_ID, "group", GROUP_CHAT_ID)
    client.add_event_handler(handler, events.NewMessage())
    start = time.time()
    gt = asyncio.create_task(games_loop(start, bot)) if GAMES_EVERY > 0 else None
    log("agent online for", RUN_SECONDS, "s")
    await asyncio.sleep(RUN_SECONDS)
    log("run window ended")
    if gt:
        gt.cancel()
    await client.disconnect()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

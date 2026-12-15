"""Solve one task message with an LLM + shell tool loop.

Providers (first available is used):
  1. Google Gemini REST API   (GEMINI_API_KEY secret, free tier) - fast
  2. Pollinations text API    (no key, rate-limited) - fallback
"""
import json, os, re, subprocess, time, urllib.error, urllib.parse, urllib.request

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_MODELS = [m.strip() for m in os.environ.get(
    "GEMINI_MODELS", "gemini-flash-latest,gemini-2.5-flash,gemini-2.0-flash").split(",") if m.strip()]
POLLI_MODEL = os.environ.get("POLLINATIONS_MODEL", "openai").strip()
WORKDIR = os.environ.get("AGENT_WORKDIR", "/tmp/work")
MAX_STEPS = int(os.environ.get("MAX_STEPS", "12"))
CMD_TIMEOUT = int(os.environ.get("CMD_TIMEOUT", "60"))

SYSTEM_PROMPT = """You are an autonomous agent controlling an IITM TDS (Tools in Data Science) student's \
Telegram account for Project 2. You are given one message from the course bot @tdsiitmbot (it may be a \
private message or from the student's TDS-P2 group).

If the message is NOT an actionable task (e.g. a status update, a result, an announcement, a greeting), \
reply with exactly:
IGNORE

If it IS a task, solve it and produce the exact text that should be sent back to the bot.

You have a Linux shell. To run a command, reply with exactly:
<cmd>shell command here</cmd>
The system runs it and returns the output in the next message. You may send up to 12 commands, one per turn.
Commands run in /tmp/work with bash; python3, git, curl, jq are available. Each command times out after 60s.

When you have the final reply, send it with:
<answer>exact text to send to the bot</answer>

Critical rules:
- Copy any random tokens / strings EXACTLY, character for character.
- "Git blob hash" means `git hash-object <file>`; to create a file with an exact line and NO trailing newline \
use: printf '%s' 'the exact line' > file.txt
- Verify your work with commands instead of guessing.
- If the task asks to send a command like `/test_agent HASH`, the <answer> must be the full command line.
- The <answer> is the complete Telegram message to send: no explanations, no markdown code fences, no quotes.
- For a plain question (e.g. "What is the name of the game that..."), answer the question directly.
- Never invent facts; if needed, compute or fetch with a command first.
- Work fast: these tasks often have a 10-minute deadline.
"""


def _post_json(url, body, headers, timeout=90):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode("utf-8", "ignore")
        except Exception:
            return e.code, ""
    except Exception as e:
        return -1, f"{type(e).__name__}: {e}"


def _gemini(messages):
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    contents = []
    for m in messages:
        if m["role"] == "system":
            continue
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})
    body = {"contents": contents,
            "generationConfig": {"temperature": 0, "maxOutputTokens": 2048}}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    last = None
    for model in GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        code, raw = _post_json(url, body, {"Content-Type": "application/json",
                                           "Accept": "application/json",
                                           "x-goog-api-key": GEMINI_KEY})
        if code == 200:
            try:
                d = json.loads(raw)
                parts = d["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts).strip()
                if text:
                    return text
                last = f"{model}: empty response"
            except Exception as e:
                last = f"{model}: parse {type(e).__name__}"
        else:
            last = f"{model} HTTP {code}: {raw[:200]}"
    raise RuntimeError("gemini failed: " + str(last))


def _pollinations(messages):
    body = {"model": POLLI_MODEL, "messages": messages, "temperature": 0}
    for attempt in range(4):
        code, raw = _post_json("https://text.pollinations.ai/openai", body,
                               {"Content-Type": "application/json", "Accept": "application/json"}, timeout=90)
        if code == 200:
            try:
                d = json.loads(raw)
                text = d["choices"][0]["message"]["content"].strip()
                if text:
                    return text
            except Exception:
                if raw.strip() and not raw.lstrip().startswith("<"):
                    return raw.strip()
            raise RuntimeError("pollinations bad response")
        m = re.search(r"Retry after (\d+)\s*s", raw) or re.search(r'"timestamp"', raw)
        wait = int(m.group(1)) + 3 if (m and m.lastindex) else 50
        time.sleep(min(wait, 60))
    raise RuntimeError("pollinations rate limited")


def chat(messages):
    last = None
    if GEMINI_KEY:
        try:
            return _gemini(messages)
        except Exception as e:
            last = e
    try:
        return _pollinations(messages)
    except Exception as e:
        last = e
    raise RuntimeError("all LLM providers failed: " + str(last))


def _safe_env():
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": "/tmp", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}


def run_cmd(cmd):
    os.makedirs(WORKDIR, exist_ok=True)
    try:
        r = subprocess.run(["bash", "-lc", cmd], cwd=WORKDIR, capture_output=True, text=True,
                           timeout=CMD_TIMEOUT, env=_safe_env())
        out = (r.stdout or "") + (("\n[stderr]\n" + r.stderr) if r.stderr else "")
        return f"exit={r.returncode}\n" + out[-6000:]
    except subprocess.TimeoutExpired:
        return f"TIMEOUT after {CMD_TIMEOUT}s"
    except Exception as e:
        return f"ERROR {type(e).__name__}: {e}"


def _parse(resp):
    t = (resp or "").strip()
    if re.search(r"<ignore\s*/?>", t, re.I) and not re.search(r"<cmd>|<answer>", t, re.I):
        return "ignore", None
    m = re.search(r"<cmd>(.*?)</cmd>", t, re.S | re.I)
    if m:
        return "cmd", m.group(1).strip()
    m = re.search(r"<answer>(.*?)</answer>", t, re.S | re.I)
    if m:
        return "answer", m.group(1).strip()
    m = re.search(r"^\s*(?:CMD|COMMAND)\s*:\s*(.+)$", t, re.M | re.I)
    if m:
        return "cmd", m.group(1).strip()
    m = re.search(r"^\s*ANSWER\s*:\s*(.+)$", t, re.S | re.I)
    if m:
        return "answer", m.group(1).strip()
    if re.fullmatch(r"(?i)\s*(IGNORE|NONE|NO_ACTION|SKIP)\s*[.!]?\s*", t):
        return "ignore", None
    return "unknown", t


def solve(task_text, feedback=None):
    content = "MESSAGE FROM BOT:\n" + task_text
    if feedback:
        content += ("\n\nYour previous answer was not accepted. Feedback from the bot:\n" + feedback +
                    "\nSolve the task again and give a corrected <answer>.")
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": content}]
    for _ in range(MAX_STEPS):
        resp = chat(messages)
        kind, val = _parse(resp)
        if kind == "ignore":
            return {"action": "ignore", "text": ""}
        if kind == "answer":
            return {"action": "answer", "text": val}
        if kind == "cmd":
            out = run_cmd(val)
            messages.append({"role": "assistant", "content": resp})
            messages.append({"role": "user", "content": "TOOL OUTPUT:\n" + out +
                             "\n\nContinue with another <cmd>...</cmd>, or finish with <answer>...</answer>, or IGNORE."})
            continue
        messages.append({"role": "assistant", "content": resp})
        messages.append({"role": "user",
                         "content": "Reply using exactly one of: <cmd>...</cmd>, <answer>...</answer>, or IGNORE."})
    return {"action": "error", "text": ""}

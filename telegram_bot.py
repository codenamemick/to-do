"""Telegram bot for the to-do app.

Polls Telegram for new messages (no public URL needed) and forwards them to the app's /api/bot/message
endpoint. Only answers the Telegram user IDs listed in the config.

Config comes from environment variables, or from instance/telegram.json:
  TELEGRAM_BOT_TOKEN        the token from @BotFather
  TELEGRAM_ALLOWED_USERS    comma-separated Telegram user IDs allowed to use the bot
  TODO_APP_URL              defaults to http://127.0.0.1:5050
  TELEGRAM_MORNING_TIME     when to send the morning message, as HH:MM (default 07:30)

Run it next to the app:  venv/bin/python telegram_bot.py
"""

from collections import defaultdict, deque
from datetime import date, datetime
from itertools import count
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import json
import logging
import os
import re
import time

CONFIG_PATH = Path(__file__).parent / "instance" / "telegram.json"
STATE_PATH = Path(__file__).parent / "instance" / "telegram_state.json"
MORNING_DEADLINE = "12:00"  # If the Mac was asleep at the morning time, still send the message until midday.
POLL_SECONDS = 50
MAX_VOICE_SECONDS = 60  # The app's Whisper transcription stops at 60 seconds.
MAX_VOICE_BYTES = 8 * 1024 * 1024
UNDO_WORDS = {"undo", "/undo"}
HELP = (
    "Tell me how your habits went, in your own words, and I’ll log them.\n\n"
    "Examples:\n• just had a cold shower\n• took creatine and hit 150g protein\n"
    "• vaped yesterday, sorry\n\n"
    "Voice notes work too.\n\n"
    "Each morning I’ll send what’s scheduled for the day and ask what you’re working on. I’ll match your plans "
    "to your tasks and schedule them for today.\n\n"
    "/plan tell me what you’re working on today\n/morning see today’s scheduled tasks now\n"
    "/undo remove what I last logged\n\nAnything else goes to the app’s assistant."
)
COMMANDS = [
    {"command": "plan", "description": "Tell me what you’re working on today"},
    {"command": "morning", "description": "See today’s scheduled tasks"},
    {"command": "undo", "description": "Remove the habits I last logged"},
    {"command": "help", "description": "What I can do"},
]
NO_TASKS = ("Good morning! No tasks are scheduled for today, so your list might be out of date.\n\n"
            "What are you working on today?")

log = logging.getLogger("telegram_bot")


def load_config():
    file_config = json.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.exists() else {}
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or file_config.get("token")
    users = os.environ.get("TELEGRAM_ALLOWED_USERS")
    users = users.split(",") if users is not None else file_config.get("allowed_user_ids", [])
    app_url = os.environ.get("TODO_APP_URL") or file_config.get("app_url") or "http://127.0.0.1:5050"
    morning = os.environ.get("TELEGRAM_MORNING_TIME") or file_config.get("morning_time") or "07:30"
    if not token:
        raise SystemExit(f"Set TELEGRAM_BOT_TOKEN or add a token to {CONFIG_PATH}.")
    try:
        morning = datetime.strptime(morning, "%H:%M").strftime("%H:%M")
    except ValueError:
        raise SystemExit(f"Give the morning time as HH:MM, such as 07:30, not {morning!r}.")
    return token, {int(user) for user in users if str(user).strip()}, app_url.rstrip("/"), morning


DONE_PHRASES = {"thats it", "thats all", "that is it", "that is all", "no", "nope", "nothing", "nothing else",
                "no thats it", "no thats all", "no nothing else", "done", "im done", "all done", "no more",
                "thats it for today", "thats everything", "nah", "no thanks"}


# Messages that read like plans for today go to the plan matcher, even outside the morning planning chat.
PLAN_WORDS = re.compile(r"\b(going to|gonna|plan(ning)? to|my plan|today i|i will|i[’']ll)\b", re.I)


def sounds_like_plan(text):
    return bool(PLAN_WORDS.search(text))


def finished_planning(text):
    return re.sub(r"[^a-z ]", "", text.casefold().replace("’", "'")).strip() in DONE_PHRASES


def load_state():
    try:
        return json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state):
    STATE_PATH.write_text(json.dumps(state, indent=2) + "\n")


def morning_text(tasks):
    if not tasks:
        return NO_TASKS
    sections = {"overdue": "Overdue", "due_today": "Due today", "scheduled": "Scheduled for today",
                "carried_over": "Not done yet from earlier days"}
    lines = ["Good morning! Here’s what’s on for today:"]
    for kind, heading in sections.items():
        rows = [task for task in tasks if task["kind"] == kind]
        if not rows:
            continue
        lines.append(f"\n{heading}:")
        for task in rows:
            detail = ""
            if task["fixed_time"]:
                detail = f" at {task['fixed_time']}"
            elif kind == "overdue":
                detail = f" (due {date.fromisoformat(task['deadline'][:10]):%a %d %b})"
            elif kind == "carried_over":
                detail = f" (planned {date.fromisoformat(task['scheduled']):%a %d %b})"
            lines.append(f"• {task['title']}{detail}")
    lines.append("\nAnything else you’re doing today?")
    return "\n".join(lines)


def plain_text(text):
    """Telegram shows Markdown symbols literally in plain messages, so tidy the assistant's formatting."""
    text = re.sub(r"\[([^\]]+)\]\((?:task|goal):\s*\d+\)", r"\1", text, flags=re.I)  # [Title](task:12) -> Title
    text = re.sub(r"\s*[\[(](?:task|goal):\s*\d+[\])]", "", text, flags=re.I)  # stray [Goal:519] citations
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"^\s*[*-]\s+", "• ", text, flags=re.M)
    return re.sub(r"^#+\s*", "", text, flags=re.M)


def call(url, payload=None, *, method=None, timeout=30, data=None, content_type=None):
    body = json.dumps(payload).encode() if payload is not None else data
    headers = {"Content-Type": content_type or "application/json"} if body else {}
    with urlopen(Request(url, body, headers, method=method), timeout=timeout) as response:
        text = response.read()
        return json.loads(text) if text else None


def download(url, limit, timeout=30):
    with urlopen(url, timeout=timeout) as response:
        audio = response.read(limit + 1)
    if len(audio) > limit:
        raise ValueError("too large")
    return audio


def command(text):
    # Voice transcripts arrive as "Undo." or "Help!", so ignore case and end punctuation.
    return text.casefold().strip(" .!?")


class Bot:
    def __init__(self, token, allowed, app_url, morning_time):
        self.api = f"https://api.telegram.org/bot{token}"
        self.files = f"https://api.telegram.org/file/bot{token}"
        self.allowed = allowed
        self.app_url = app_url
        self.morning_time = morning_time
        self.state = load_state()
        self.history = defaultdict(lambda: deque(maxlen=8))
        self.last_logged = {}
        # Chat ID -> the date we're planning. Saved, so a restart doesn't lose an unfinished plan.
        self.planning = {int(chat): date.fromisoformat(day) for chat, day in self.state.get("planning", {}).items()}
        self.choices = {}  # button ID -> what that button does
        self.choice_ids = count(1)

    def send(self, chat_id, text, buttons=None):
        """Send a message. buttons is a list of (label, action) pairs, shown one per row."""
        chunks = [text[start:start + 4000] for start in range(0, len(text), 4000)] or [""]
        for index, chunk in enumerate(chunks):
            payload = {"chat_id": chat_id, "text": chunk}
            if buttons and index == len(chunks) - 1:
                question = next(self.choice_ids)
                rows = []
                for label, action in buttons:
                    key = f"{question}.{len(rows)}"
                    self.choices[key] = {**action, "question": question, "chat": chat_id}
                    rows.append([{"text": label, "callback_data": key}])
                payload["reply_markup"] = {"inline_keyboard": rows}
            call(f"{self.api}/sendMessage", payload)

    def typing(self, chat_id):
        try:
            call(f"{self.api}/sendChatAction", {"chat_id": chat_id, "action": "typing"})
        except (HTTPError, URLError, TimeoutError):
            pass

    def app_error(self, error):
        not_running = "The to-do app isn’t running on the Mac. Start it with: venv/bin/python app.py"
        if isinstance(error, HTTPError):
            try:
                message = json.loads(error.read()).get("error")
            except (ValueError, AttributeError):
                message = None
            # The app always explains its errors in JSON. Anything else came from another program on the port.
            return message or not_running
        if isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError):
            return "The app took too long to answer. Try again."
        return not_running

    def undo(self, chat_id):
        entries = self.last_logged.pop(chat_id, [])
        if not entries:
            return "There’s nothing to undo."
        undone = []
        for entry in entries:
            try:
                call(f"{self.app_url}/task/{entry['task_id']}/habit-completion/{entry['request_id']}", method="DELETE")
                undone.append(entry["title"])
            except (HTTPError, URLError, TimeoutError) as error:
                return f"Couldn’t undo {entry['title']}: {self.app_error(error)}"
        return "Removed: " + ", ".join(undone)

    def transcribe(self, chat_id, voice):
        """Return the voice note's text, or None after telling the user what went wrong."""
        if voice.get("file_size", 0) > MAX_VOICE_BYTES:
            self.send(chat_id, "That voice note is too large. Try a shorter one.")
            return None
        self.typing(chat_id)
        try:
            path = call(f"{self.api}/getFile", {"file_id": voice["file_id"]})["result"]["file_path"]
            audio = download(f"{self.files}/{path}", MAX_VOICE_BYTES)
        except (HTTPError, URLError, TimeoutError, KeyError, ValueError):
            self.send(chat_id, "I couldn’t download that voice note from Telegram. Try sending it again.")
            return None
        try:
            # Telegram voice notes are Ogg Opus, which the app's transcription accepts.
            text = call(f"{self.app_url}/api/ai/transcribe", data=audio, content_type="audio/ogg", timeout=90)["text"]
        except (HTTPError, URLError, TimeoutError) as error:
            self.send(chat_id, self.app_error(error))
            return None
        note = " (only the first 60 seconds)" if voice.get("duration", 0) > MAX_VOICE_SECONDS else ""
        self.send(chat_id, f"🎙 Heard{note}: “{text}”")
        return text

    def save_planning(self):
        self.state["planning"] = {str(chat): day.isoformat() for chat, day in self.planning.items()
                                  if day == date.today()}
        save_state(self.state)

    def ask_for_plan(self, chat_id, text="What are you working on today?"):
        self.planning[chat_id] = date.today()
        self.save_planning()
        self.send(chat_id, text)

    def ask_anything_else(self, chat_id):
        self.send(chat_id, "Anything else you’re doing today?", [("That’s it for today", {"type": "finish_plan"})])

    def finish_planning(self, chat_id):
        self.planning.pop(chat_id, None)
        self.save_planning()
        tasks = [task for task in call(f"{self.app_url}/api/bot/morning")["tasks"]
                 if task["kind"] in ("scheduled", "due_today", "overdue")]
        open_questions = {choice["question"] for choice in self.choices.values()
                          if choice["chat"] == chat_id and choice["type"] in ("schedule", "create")}
        if open_questions:
            count = len(open_questions)
            ending = (f"{count} question{'s are' if count > 1 else ' is'} still waiting above. "
                      "Tap a button on each to add or skip it.")
        else:
            ending = "Have a good day!"
        if tasks:
            plan = "\n".join(f"• {task['title']}" + (f" at {task['fixed_time']}" if task["fixed_time"] else "")
                              for task in tasks)
            self.send(chat_id, f"Great, here’s your plan for today so far:\n{plan}\n\n{ending}")
        else:
            self.send(chat_id, f"Got it. Nothing is scheduled for today yet.\n\n{ending}"
                      if open_questions else "Got it. Nothing is scheduled for today yet. Send /plan if anything comes up.")

    def send_morning(self, chat_id):
        tasks = call(f"{self.app_url}/api/bot/morning")["tasks"]
        self.ask_for_plan(chat_id, morning_text(tasks))

    def check_morning(self):
        now = datetime.now()
        today = now.date().isoformat()
        deadline = MORNING_DEADLINE if self.morning_time < MORNING_DEADLINE else "23:59"
        if self.state.get("morning_sent") == today or not self.morning_time <= now.strftime("%H:%M") < deadline:
            return
        try:
            for chat_id in self.allowed:  # In a private chat, the chat ID is the user's ID.
                self.send_morning(chat_id)
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            log.warning("Couldn’t send the morning message yet (%s). Will retry.", error)
            return
        self.state["morning_sent"] = today
        save_state(self.state)
        log.info("Sent the morning message.")

    def handle_plan(self, chat_id, text, planning=True):
        """Match the user's plans to tasks. Returns False if the message wasn't about plans.

        Outside the morning planning chat (planning=False) it answers the one message and doesn't ask for more."""
        self.typing(chat_id)
        result = call(f"{self.app_url}/api/bot/plan", {"text": text}, timeout=180)
        if result.get("not_plan"):
            return False
        if result.get("finished") and len(result) == 1 and not planning:
            return False
        if result.get("finished") and len(result) == 1:  # Only "that's it", with no new items.
            self.finish_planning(chat_id)
            return True
        lines = []
        if result["already"]:
            lines.append("Already on today’s plan:")
            lines.extend(f"📌 {item['task_title']}" for item in result["already"])
        for item in result["events"]:
            lines.append(f"🗓 {item['task_title']} is a fixed-time event"
                         + (f" ({item['when']})" if item.get("when") else "") + ", so I’ve left its time as it is.")
        for item in result["habits"]:
            lines.append(f"🔁 {item['task_title']} is one of your habits. Tell me when it’s done and I’ll log it.")
        if lines:
            self.send(chat_id, "\n".join(lines))
        for item in result["confirm"]:
            question = (f"You said “{item['said']}”. Schedule “{item['task_title']}” for today?" if item["clear"]
                        else f"You said “{item['said']}”. Do you mean “{item['task_title']}”?")
            self.send(chat_id, question, [
                ("Yes, schedule it for today", {"type": "schedule", "task_id": item["task_id"]}),
                (f"No, create “{item['title']}”", {"type": "create", "title": item["title"]}),
                ("Skip", {"type": "skip"}),
            ])
        for item in result.get("habit_confirm", ()):
            self.send(chat_id, f"You said “{item['said']}”. Do you mean your “{item['task_title']}” habit?", [
                ("Yes, that habit", {"type": "habit", "title": item["task_title"]}),
                (f"No, create “{item['title']}”", {"type": "create", "title": item["title"]}),
                ("Skip", {"type": "skip"}),
            ])
        for item in result["missing"]:
            self.send(chat_id, f"I can’t see “{item['said']}” in your tasks. Create “{item['title']}” for today?", [
                ("Create it", {"type": "create", "title": item["title"]}),
                ("Skip", {"type": "skip"}),
            ])
        if not (lines or result["confirm"] or result["missing"] or result.get("habit_confirm")):
            self.send(chat_id, "I couldn’t pick out any plans from that.")
        if planning and result.get("finished"):
            self.finish_planning(chat_id)
        elif planning:
            self.ask_anything_else(chat_id)
        return True

    def handle_choice(self, query):
        call(f"{self.api}/answerCallbackQuery", {"callback_query_id": query["id"]})
        message = query.get("message") or {}
        chat_id = message.get("chat", {}).get("id")
        if query.get("from", {}).get("id") not in self.allowed or chat_id is None:
            return
        action = self.choices.get(query.get("data"))
        if action is None:
            result = "That question has expired, because the bot restarted. Send /plan to plan again."
        else:
            # One answer per question: forget all of its buttons.
            for key in [key for key, other in self.choices.items() if other["question"] == action["question"]]:
                del self.choices[key]
            try:
                if action["type"] == "schedule":
                    task = call(f"{self.app_url}/api/bot/plan/schedule", {"task_id": action["task_id"]})
                    result = {"scheduled": f"📌 Scheduled “{task['title']}” for today.",
                              "already": f"📌 “{task['title']}” is already on today’s plan.",
                              "event": f"🗓 “{task['title']}” is a fixed-time event, so I’ve left it as it is."}[task["outcome"]]
                elif action["type"] == "apply":
                    result = "✅ " + call(f"{self.app_url}/api/bot/apply", {"calls": action["calls"]})["reply"]
                elif action["type"] == "habit":
                    result = f"🔁 “{action['title']}” is one of your habits. Tell me when it’s done and I’ll log it."
                elif action["type"] == "finish_plan":
                    result = "That’s it for today."
                elif action["type"] == "cancel":
                    result = "Cancelled. Nothing was changed."
                elif action["type"] == "create":
                    task = call(f"{self.app_url}/api/bot/plan/create", {"title": action["title"]})
                    result = f"✅ Created “{task['title']}” and scheduled it for today."
                else:
                    result = "Skipped."
            except (HTTPError, URLError, TimeoutError) as error:
                result = self.app_error(error)
        call(f"{self.api}/editMessageText", {
            "chat_id": chat_id, "message_id": message.get("message_id"),
            "text": f"{message.get('text', '')}\n\n{result}",
        })
        if action and action["type"] == "finish_plan" and chat_id in self.planning:
            self.finish_planning(chat_id)

    def handle(self, update):
        if "callback_query" in update:
            self.handle_choice(update["callback_query"])
            return
        message = update.get("message") or {}
        chat_id = message.get("chat", {}).get("id")
        user_id = message.get("from", {}).get("id")
        text = (message.get("text") or "").strip()
        if chat_id is None or user_id is None:
            return
        if user_id not in self.allowed:
            log.warning("Ignored message from Telegram user %s", user_id)
            if not self.allowed:
                self.send(chat_id, f"Your Telegram user ID is {user_id}. Add it to the bot’s allowed users, "
                                   "then restart the bot.")
            return
        voice = message.get("voice") or message.get("audio")
        if not text and voice and (message.get("voice") or voice.get("mime_type") == "audio/ogg"):
            text = self.transcribe(chat_id, voice)
            if not text:
                return
        if not text:
            self.send(chat_id, "I can read text messages and voice notes.")
            return
        if command(text) in {"/start", "/help", "help"}:
            self.send(chat_id, HELP)
            return
        if command(text) in UNDO_WORDS:
            self.send(chat_id, self.undo(chat_id))
            return
        if command(text) == "/plan":
            self.ask_for_plan(chat_id)
            return
        if command(text) == "/morning":
            try:
                self.send_morning(chat_id)
            except (HTTPError, URLError, TimeoutError) as error:
                self.send(chat_id, self.app_error(error))
            return
        if self.planning.get(chat_id) == date.today():
            try:
                if finished_planning(text):
                    self.finish_planning(chat_id)
                    return
                if self.handle_plan(chat_id, text):
                    return
            except (HTTPError, URLError, TimeoutError) as error:
                self.send(chat_id, self.app_error(error))
                return
        elif sounds_like_plan(text):
            try:
                if self.handle_plan(chat_id, text, planning=False):
                    self.history[chat_id].extend([{"role": "user", "content": text},
                                                  {"role": "assistant", "content": "I matched those plans to your tasks and habits."}])
                    return
            except (HTTPError, URLError, TimeoutError) as error:
                self.send(chat_id, self.app_error(error))
                return

        self.typing(chat_id)
        history = self.history[chat_id]
        try:
            result = call(f"{self.app_url}/api/bot/message", {
                "message_id": f"{chat_id}:{message.get('message_id')}", "text": text, "history": list(history),
            }, timeout=180)
        except (HTTPError, URLError, TimeoutError) as error:
            self.send(chat_id, self.app_error(error))
            return

        if "proposal" in result:
            preview = plain_text(result["proposal"]["preview"])
            reply = f"Confirm this change?\n\n{preview}"
            history.append({"role": "user", "content": text})
            history.append({"role": "assistant", "content": reply})
            self.send(chat_id, reply, [("Confirm", {"type": "apply", "calls": result["proposal"]["calls"]}),
                                       ("Cancel", {"type": "cancel"})])
            return
        if "logged" in result:
            logged = result["logged"]
            lines = [f"{'✅' if item['outcome'] == 'completed' else '❌'} {item['title']}"
                     + ("" if item["date"] == time.strftime("%Y-%m-%d") else f" ({item['date']})") for item in logged]
            if logged:
                self.last_logged[chat_id] = logged
                lines.insert(0, "Logged:")
            lines.extend(result.get("problems", ()))
            if logged:
                lines.append("\nSend “undo” if that’s wrong.")
            reply = "\n".join(lines)
        else:
            reply = plain_text(result.get("reply", ""))
        history.append({"role": "user", "content": text})
        history.append({"role": "assistant", "content": reply})
        self.send(chat_id, reply)

    def run(self):
        me = call(f"{self.api}/getMe")["result"]
        log.info("Running as @%s. Allowed users: %s. Morning message at %s.",
                 me["username"], sorted(self.allowed) or "none yet", self.morning_time)
        try:
            call(f"{self.api}/setMyCommands", {"commands": COMMANDS})
        except (HTTPError, URLError, TimeoutError):
            log.warning("Couldn’t update the bot’s command menu.")
        offset = None
        while True:
            self.check_morning()
            try:
                params = {"timeout": POLL_SECONDS, "allowed_updates": ["message", "callback_query"]}
                if offset is not None:
                    params["offset"] = offset
                updates = call(f"{self.api}/getUpdates", params, timeout=POLL_SECONDS + 10)["result"]
            except (HTTPError, URLError, TimeoutError, OSError) as error:
                log.warning("Polling failed (%s). Retrying in 5 seconds.", error)
                time.sleep(5)
                continue
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    self.handle(update)
                except Exception:
                    log.exception("Failed to handle update %s", update.get("update_id"))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    Bot(*load_config()).run()

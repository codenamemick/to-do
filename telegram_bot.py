"""Telegram bot for the to-do app.

Polls Telegram for new messages (no public URL needed) and forwards them to the app's /api/bot/message
endpoint. Only answers the Telegram user IDs listed in the config.

Config comes from environment variables, or from instance/telegram.json:
  TELEGRAM_BOT_TOKEN        the token from @BotFather
  TELEGRAM_ALLOWED_USERS    comma-separated Telegram user IDs allowed to use the bot
  TODO_APP_URL              defaults to http://127.0.0.1:5050

Run it next to the app:  venv/bin/python telegram_bot.py
"""

from collections import defaultdict, deque
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import json
import logging
import os
import re
import time

CONFIG_PATH = Path(__file__).parent / "instance" / "telegram.json"
POLL_SECONDS = 50
MAX_VOICE_SECONDS = 60  # The app's Whisper transcription stops at 60 seconds.
MAX_VOICE_BYTES = 8 * 1024 * 1024
UNDO_WORDS = {"undo", "/undo"}
HELP = (
    "Tell me how your habits went, in your own words, and I’ll log them.\n\n"
    "Examples:\n• just had a cold shower\n• took creatine and hit 150g protein\n"
    "• vaped yesterday, sorry\n\n"
    "Voice notes work too.\n\n"
    "Send “undo” to remove what I last logged. Anything else goes to the app’s assistant."
)

log = logging.getLogger("telegram_bot")


def load_config():
    file_config = json.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.exists() else {}
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or file_config.get("token")
    users = os.environ.get("TELEGRAM_ALLOWED_USERS")
    users = users.split(",") if users is not None else file_config.get("allowed_user_ids", [])
    app_url = os.environ.get("TODO_APP_URL") or file_config.get("app_url") or "http://127.0.0.1:5050"
    if not token:
        raise SystemExit(f"Set TELEGRAM_BOT_TOKEN or add a token to {CONFIG_PATH}.")
    return token, {int(user) for user in users if str(user).strip()}, app_url.rstrip("/")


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
    def __init__(self, token, allowed, app_url):
        self.api = f"https://api.telegram.org/bot{token}"
        self.files = f"https://api.telegram.org/file/bot{token}"
        self.allowed = allowed
        self.app_url = app_url
        self.history = defaultdict(lambda: deque(maxlen=8))
        self.last_logged = {}

    def send(self, chat_id, text):
        for start in range(0, len(text), 4000):
            call(f"{self.api}/sendMessage", {"chat_id": chat_id, "text": text[start:start + 4000]})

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

    def handle(self, update):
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

        self.typing(chat_id)
        history = self.history[chat_id]
        try:
            result = call(f"{self.app_url}/api/bot/message", {
                "message_id": f"{chat_id}:{message.get('message_id')}", "text": text, "history": list(history),
            }, timeout=180)
        except (HTTPError, URLError, TimeoutError) as error:
            self.send(chat_id, self.app_error(error))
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
        log.info("Running as @%s. Allowed users: %s", me["username"], sorted(self.allowed) or "none yet")
        offset = None
        while True:
            try:
                params = {"timeout": POLL_SECONDS, "allowed_updates": ["message"]}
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

# To do list app

A personal task and project management app built with Flask. Manage complex projects with dependency tracking, visualise task relationships, and plan your schedule — all in one place.

## Features

### Task Management
- **Kanban Board** — Tasks are automatically sorted into six status columns: Actions, Blocked, Awaiting, Goals, Recurring, and Complete
- **Dependency Tracking** — Link tasks together; blocked tasks surface automatically when their dependencies are incomplete
- **Recurring Tasks** — Set daily, weekly, monthly, or yearly schedules with custom intervals and end conditions
- **Fixed-Time Events** — Schedule tasks to specific dates and times
- **Deadlines** — Attach deadlines and track overdue tasks
- **Soft Delete with Undo** — Delete tasks with a toast notification and one-click undo

### Views
- **Kanban** — Color-coded columns for at-a-glance project status
- **Calendar** — FullCalendar view of events and recurring tasks with drag-and-drop rescheduling
- **Flowchart** — Dependency graph with automatic layout and optional temporary node moves and edge bends

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.9+, Flask 3.1, Flask-SQLAlchemy |
| Database | SQLite (via SQLAlchemy) |
| Frontend | Vanilla JS, HTML5, CSS3 |
| Calendar | FullCalendar 6.1.8 |
| Graph | D3.js v7 |
| Fonts | Inter (Google Fonts) |

## Getting Started

**1. Clone the repo and navigate to the project directory:**
```bash
git clone https://github.com/codenamemick/to-do.git
cd project_manager
```

**2. Create and activate a virtual environment:**
```bash
python3 -m venv venv
source venv/bin/activate
```

**3. Install dependencies:**
```bash
pip install flask flask-sqlalchemy
```

**4. Run the app:**
```bash
python app.py
```

**5. Open your browser to `http://localhost:5050`**

The SQLite database (`instance/project.db`) is created automatically on first run.

## Chat dictation

The mic button records up to 60 seconds and puts the English transcript into the chat draft for review. Whisper runs on the app server. Audio is discarded after transcription.

On macOS, install the transcription tools and download the model from the project directory:

```bash
brew install whisper.cpp ffmpeg
mkdir -p instance
curl -fL https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin -o instance/ggml-base.en.bin
```

Set `WHISPER_MODEL` to use a model stored elsewhere. The browser can use the microphone on localhost or over HTTPS. For mobile access, serve the app over HTTPS and install the transcription tools and model on its server.

## Telegram bot

Message the app from your phone to log habits in plain language, for example “just had a cold shower” or
“vaped yesterday”. Qwen matches the message to your active habits and records a pass or fail for the right day.
Messages that aren’t habit reports go to the app’s assistant. Send “undo” to remove the last entries it logged.

Voice notes work too. The bot transcribes them on the Mac with the same Whisper setup as chat dictation
(see above), replies with what it heard, then handles the text as if you had typed it. Only the first 60
seconds are transcribed.

The bot polls Telegram, so the app doesn’t need a public URL. It only answers the Telegram users you allow.

1. In Telegram, message @BotFather, send `/newbot`, and copy the token it gives you.
2. Create `instance/telegram.json` (the `instance/` folder is not committed):
   ```json
   {"token": "123456:ABC...", "allowed_user_ids": []}
   ```
3. With the app running, start the bot in a second terminal: `venv/bin/python telegram_bot.py`
4. Message your bot. While no users are allowed, it replies with your Telegram user ID. Add that number to
   `allowed_user_ids`, then restart the bot.

`TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS` (comma-separated) and `TODO_APP_URL` override the file.
The bot only works while the app, Ollama and the bot are all running.

### Running the app and bot

The bot needs the app and Ollama running. Use two terminals:

```bash
# Terminal 1: the app, at http://localhost:5050
cd ~/to-do && venv/bin/python app.py

# Terminal 2: the Telegram bot
cd ~/to-do && venv/bin/python telegram_bot.py
```

Ollama runs in the background once installed. Check it with `ollama list`, which should show `qwen3.5:9b`.
Stop either process with Ctrl+C. Run only one copy of the bot: a second copy makes Telegram return
“409 Conflict”.

If you use Python from python.org and the bot fails with `CERTIFICATE_VERIFY_FAILED`, run
`"/Applications/Python 3.14/Install Certificates.command"` once.

## Project Structure

```
project_manager/
├── app.py                  # Flask routes and API endpoints
├── models.py               # SQLAlchemy models
├── templates/
│   ├── index.html          # Main single-page app
│   └── task_modal.html     # Task detail/edit modal
└── instance/
    └── project.db          # SQLite database (auto-created)
```

## Data Models

- **Task** — Core task with status, scheduling, recurrence, and dependency relationships
- **TaskDependency** — Many-to-many join table linking tasks to their dependencies
- **CompletionRecord** — Time-tracked completion entries per task

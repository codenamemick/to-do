"""Live context and Wiki notes for the local accountability coach."""

from datetime import date, timedelta
from pathlib import Path
import re

from flask import current_app

from habits import task_rows
from models import Task, db
from wiki import WikiError, read_file, save_bytes, wiki_path


PLAYBOOK = "System/Accountability coach.md"
DEFAULT_PLAYBOOK = Path(__file__).with_name("accountability_coach.md")
NOTE_TOOLS = {"wiki_read", "wiki_draft"}


def coaching_enabled(messages):
    for message in reversed(messages):
        if message["role"] != "user":
            continue
        text = message["content"].strip().lower()
        if re.fullmatch(r"(?:stop|end) coaching[.!]?", text):
            return False
        if re.match(r"^(?:coach\s*:|coach check[ -]?in\b|start (?:an? )?(?:accountability )?check[ -]?in\b)", text):
            return True
    return False


def initialize_coach_playbook():
    try:
        target, _ = wiki_path(PLAYBOOK)
        if not target.exists():
            save_bytes(PLAYBOOK, DEFAULT_PLAYBOOK.read_bytes())
    except WikiError as error:
        if error.status != 409:
            current_app.logger.warning("Could not initialize the coaching playbook: %s", error)
    except OSError:
        current_app.logger.warning("Could not initialize the coaching playbook.", exc_info=True)


def read_note(path, limit):
    try:
        note = read_file(path)
        if note["editable"]:
            return note["content"].strip()[:limit]
    except WikiError as error:
        if error.status != 404:
            current_app.logger.warning("Could not read coaching note: %s", error)
    except OSError:
        current_app.logger.warning("Could not read coaching note.", exc_info=True)
    return ""


def load_playbook():
    return read_note(PLAYBOOK, 12000) or DEFAULT_PLAYBOOK.read_text(encoding="utf-8")


def goal_brief_path(goal_id):
    return f"Goals/Goal {goal_id}.md"


def daily_note_path(day):
    return f"Coaching/Daily/{day.isoformat()}.md"


def is_coaching_note(arguments):
    """Keep implicitly enabled Wiki tools scoped to dated logs and goal briefs."""
    path = arguments.get("path") if isinstance(arguments, dict) else None
    if not isinstance(path, str):
        return False
    goal = re.fullmatch(r"Goals/Goal ([1-9][0-9]{0,17})\.md", path)
    if goal:
        task = db.session.get(Task, int(goal[1]))
        return task is not None and not task.deleted and task.base_status == "Goal"
    daily = re.fullmatch(r"Coaching/Daily/(\d{4}-\d{2}-\d{2})\.md", path)
    if daily:
        try:
            date.fromisoformat(daily[1])
            return True
        except ValueError:
            pass
    return False


def coach_snapshot(now, actions, goals, generate_recurrences, compact=False):
    """Live app data for the assistant. compact (the Telegram bot's overview) leaves out each habit's
    day-by-day entries, keeping the 7-day counts and today's outcome, so Qwen has less to read."""
    today = now.date()
    today_key = today.isoformat()
    first_day = today - timedelta(days=6)
    sources = {}

    def task_info(task):
        sources[task.id] = task.title
        return {"id": task.id, "title": task.title}

    def goal_info(task):
        return {**task_info(task), "brief_path": goal_brief_path(task.id)}

    def action_info(rank, task):
        return {
            **task_info(task), "kanban_position": rank, "status": task.status,
            "deadline": task.deadline.isoformat(timespec="minutes") if task.deadline else None,
            "scheduled_for": task.scheduled_datetime.isoformat(timespec="minutes") if task.scheduled_datetime else None,
            "open_dependents": task.downstream_count,
            "linked_goals": [goal_info(goal) for goal in task.get_downstream_goals()[:3]],
            "unfinished_prerequisites": [task_info(item) for item in task.incomplete_dependencies[:3]],
        }

    ready, urgent_waiting = [], []
    for rank, task in enumerate(actions, 1):
        if not task.fixed_time and task.status == "Free" and not task.incomplete_dependencies and (
            task.scheduled_datetime is None or task.scheduled_datetime <= now
        ):
            if len(ready) < 4:
                ready.append(action_info(rank, task))
        elif len(urgent_waiting) < 3 and task.deadline and task.deadline <= now + timedelta(days=1):
            urgent_waiting.append(action_info(rank, task))

    habits = []
    tomorrow = (today + timedelta(days=1)).isoformat()
    for row in task_rows(first_day, today + timedelta(days=1), generate_recurrences):
        if not row["active"]:
            continue
        entries = row["completed"]
        logs = [
            {"date": day, "outcome": log.outcome, "note": log.description[:200]}
            for day, day_logs in sorted(entries.items(), reverse=True)
            for log in day_logs if day <= today_key
        ]
        due_today = today_key in row["planned"]
        due_tomorrow = tomorrow in row["planned"]
        if not (due_today or due_tomorrow or logs):
            continue
        task = db.session.get(Task, row["id"])
        habits.append({
            **task_info(task), "due_today": due_today, "due_tomorrow": due_tomorrow,
            "scheduled_time": task.scheduled_datetime.strftime("%H:%M") if task.scheduled_datetime else None,
            "today_outcome": entries[today_key][0].outcome if entries.get(today_key) else "unlogged",
            **({} if compact else {"recent_entries": logs[:7]}),
            # Counted here so the model doesn't have to: days with no entry are unlogged, not missed.
            "last_7_days": {"completed": sum(log["outcome"] == "completed" for log in logs),
                            "missed": sum(log["outcome"] == "missed" for log in logs),
                            "unlogged": 7 - len({log["date"] for log in logs})},
            "linked_goals": [goal_info(goal) for goal in task.get_downstream_goals()[:3]],
        })
    habits.sort(key=lambda item: (not item["due_today"], item["today_outcome"] != "unlogged"))
    recent_notes = []
    for day in (today, today - timedelta(days=1)):
        path = daily_note_path(day)
        if content := read_note(path, 1000):
            recent_notes.append({"path": path, "content": content})

    return {
        "local_time": now.isoformat(timespec="minutes"),
        "daily_note_path": daily_note_path(today),
        "ready_actions_in_kanban_order": ready,
        "urgent_actions_needing_attention": urgent_waiting,
        "goals": [goal_info(task) for task in goals[:12]],
        "habits_shown": habits[:20],
        "tracked_habits_in_period": len(habits),
        "recent_daily_notes": recent_notes,
    }, sources

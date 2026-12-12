"""Build the date grid for recurring tasks and their recorded outcomes."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta

from flask import Blueprint, jsonify, render_template, request

from models import HabitCompletion, Task


DEFAULT_DAYS = 14
MAX_DAYS = 93
WARNING_WINDOW = timedelta(hours=24)


def habit_warning(now=None):
    """True when active habits exist but none was marked pass or fail in the last 24 hours."""
    now = now or datetime.now()
    recent = HabitCompletion.query.filter(HabitCompletion.completed_at.between(now - WARNING_WINDOW, now)).first()
    if recent is not None:
        return False
    habits = Task.query.filter(Task.deleted.is_(False), Task.recurring.is_(True))
    return any(not task.is_complete for task in habits)


def task_rows(start, end, generate_recurrences):
    start_at = datetime.combine(start, time.min)
    end_at = datetime.combine(end, time.max)
    by_task = defaultdict(lambda: defaultdict(list))
    logs = HabitCompletion.query.filter(HabitCompletion.completed_at.between(start_at, end_at)).order_by(
        HabitCompletion.completed_at.desc(), HabitCompletion.id.desc(),
    )
    for entry in logs:
        by_task[entry.task_id][entry.completed_at.date().isoformat()].append(entry)

    tasks = Task.query.filter(
        Task.deleted.is_(False), Task.recurring.is_(True) | Task.id.in_(list(by_task)),
    ).order_by(Task.title.collate("NOCASE"), Task.id).all()
    # Same ranking as the Kanban: most dependents first, then fewest dependencies, then title.
    tasks.sort(key=lambda task: (-task.downstream_count, task.upstream_count, task.title.lower()))
    units = {"daily": "day", "weekly": "week", "monthly": "month", "yearly": "year"}
    rows = []
    for task in tasks:
        active = task.recurring and not task.is_complete
        interval = task.recurrence_interval or 1
        unit = units.get(task.recurrence_frequency, "day")
        schedule = f"Every {unit}" if interval == 1 else f"Every {interval} {unit}s"
        planned = (
            generate_recurrences(task, start_at, end_at, fallback_start=task.created_datetime or start_at)
            if active else ()
        )
        rows.append({
            "id": task.id, "title": task.title, "active": active, "schedule": schedule if active else "Inactive",
            "planned": {occurrence.date().isoformat() for occurrence in planned}, "completed": by_task[task.id],
            "upstream": task.upstream_count, "downstream": task.downstream_count,
        })
    return rows


def make_habits_blueprint(generate_recurrences):
    blueprint = Blueprint("habits", __name__)

    @blueprint.get("/habits-partial")
    def habits_grid():
        today = date.today()
        try:
            end = date.fromisoformat(request.args["end"]) if request.args.get("end") else today
            start = date.fromisoformat(request.args["start"]) if request.args.get("start") else end - timedelta(days=DEFAULT_DAYS - 1)
            days = (end - start).days + 1
        except (ValueError, OverflowError):
            return jsonify(error="Choose valid start and end dates."), 400
        if not 1 <= days <= MAX_DAYS:
            return jsonify(error=f"Choose a date range of 1–{MAX_DAYS} days."), 400

        rows = task_rows(start, end, generate_recurrences)
        dates = [start + timedelta(days=index) for index in range(days)]
        return render_template("habits_grid.html", rows=rows, dates=dates, start=start, end=end, today=today)

    @blueprint.get("/api/habit-warning")
    def habit_warning_status():
        return jsonify(warning=habit_warning())

    return blueprint

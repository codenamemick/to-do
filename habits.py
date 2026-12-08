"""The habit grid combines current task tracking with a view of the legacy tracker."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta

from flask import Blueprint, jsonify, render_template, request
from sqlalchemy import inspect, text

from models import HabitCompletion, Task, db


DEFAULT_DAYS = 14
MAX_DAYS = 93


def legacy_tracker_exists():
    schema = inspect(db.session.connection())
    return (
        schema.has_table("habit")
        and schema.has_table("habit_completion")
        and {"habit_id", "completed_date"} <= {
            column["name"] for column in schema.get_columns("habit_completion")
        }
    )


def legacy_rows(start, end):
    completed = defaultdict(set)
    for habit_id, completed_date in db.session.execute(text("""
        SELECT habit_id, completed_date FROM habit_completion
        WHERE completed_date BETWEEN :start AND :end
    """), {"start": start.isoformat(), "end": end.isoformat()}):
        completed[habit_id].add(completed_date)

    rows = db.session.execute(text("""
        SELECT id, name, category, schedule, occurrences, active, archived FROM habit
        ORDER BY archived, active DESC, name COLLATE NOCASE
    """))
    return [
        {
            "id": row.id, "title": row.name, "category": row.category,
            "schedule": f"{row.occurrences or 1}× {row.schedule or 'daily'}",
            "active": row.active and not row.archived, "completed": completed[row.id],
        }
        for row in rows
    ]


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
    ).order_by(Task.title.collate("NOCASE"), Task.id)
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
        })
    return rows


def make_habits_blueprint(generate_recurrences):
    blueprint = Blueprint("habits", __name__)

    @blueprint.get("/habits-partial")
    def habits_grid():
        today = date.today()
        legacy = request.args.get("mode") == "legacy"
        has_legacy = legacy_tracker_exists()
        last_date = today
        if legacy and has_legacy and not request.args.get("end"):
            last_completion = db.session.execute(text("SELECT MAX(completed_date) FROM habit_completion")).scalar()
            if last_completion:
                last_date = date.fromisoformat(last_completion)
        try:
            end = date.fromisoformat(request.args["end"]) if request.args.get("end") else last_date
            start = date.fromisoformat(request.args["start"]) if request.args.get("start") else end - timedelta(days=DEFAULT_DAYS - 1)
            days = (end - start).days + 1
        except (ValueError, OverflowError):
            return jsonify(error="Choose valid start and end dates."), 400
        if not 1 <= days <= MAX_DAYS:
            return jsonify(error=f"Choose a date range of 1–{MAX_DAYS} days."), 400

        if legacy:
            rows = legacy_rows(start, end) if has_legacy else []
        else:
            rows = task_rows(start, end, generate_recurrences)
        dates = [start + timedelta(days=index) for index in range(days)]
        return render_template("habits_grid.html", rows=rows, dates=dates, start=start, end=end, today=today,
                               legacy=legacy, has_legacy=has_legacy)

    return blueprint

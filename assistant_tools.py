"""Assistant tools that need the app's own helpers: listing tasks, and changing a habit's log for a day."""

from datetime import date, datetime, time, timedelta
from uuid import uuid4

from models import Category, CompletionRecord, HabitCompletion, Task, db
from task_tools import (APP_TOOL_RUNNERS, TaskActionError, completed_on, repeat_text, resolve_task, task_brief,
                        task_reference)


MAX_ITEMS = 30
MAX_DAYS = 92


def parse_day(value, default):
    if value in (None, ""):
        return default
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise TaskActionError("Give dates as YYYY-MM-DD.")


def day_range(arguments, back, forward):
    today = date.today()
    start = parse_day(arguments.get("start"), today - timedelta(days=back))
    end = parse_day(arguments.get("end"), today + timedelta(days=forward))
    if end < start:
        start, end = end, start
    if (end - start).days > MAX_DAYS:
        raise TaskActionError(f"Ask for {MAX_DAYS} days or fewer at a time.")
    return start, end


def register_assistant_tools(ordered_kanban_actions, add_habit_entry, habit_entries_on):

    def in_category(tasks, name):
        if not name:
            return tasks
        category = Category.query.filter_by(name_key=str(name).strip().casefold()).first()
        if category is None:
            names = sorted(category.name for category in Category.query.all())
            raise TaskActionError(f"No category called {name}. Categories: {', '.join(names)}.")
        return [task for task in tasks if category in task.categories]

    def listed(items, total, **extra):
        result = {"items": items[:MAX_ITEMS], **extra}
        if total > MAX_ITEMS:
            result["more"] = f"{total - MAX_ITEMS} more not shown. Narrow the dates or category."
        return result

    def list_tasks(arguments):
        kind = arguments.get("kind")
        tasks = Task.query.filter_by(deleted=False).all()
        if kind == "categories":
            return {"categories": sorted(category.name for category in Category.query.all())}
        tasks = in_category(tasks, arguments.get("category"))

        if kind == "scheduled":
            start, end = day_range(arguments, 0, 6)
            first, last = datetime.combine(start, time.min), datetime.combine(end, time.max)
            # Habits repeat every day or week and would crowd this out; kind "habits" lists them.
            rows = sorted(({**task_brief(task), "done": task.is_complete} for task in tasks
                           if not task.recurring and task.scheduled_datetime and first <= task.scheduled_datetime <= last),
                          key=lambda row: (row["scheduled"], row["title"].casefold()))
            return listed(rows, len(rows), start=start.isoformat(), end=end.isoformat())

        if kind == "due":
            start, end = day_range(arguments, 0, 13)
            rows = sorted((task for task in tasks if task.deadline and not task.is_complete
                           and start <= task.deadline.date() <= end), key=lambda task: task.deadline)
            # Overdue tasks matter whatever the range, so they come first.
            overdue = sorted((task for task in tasks if task.deadline and not task.is_complete
                              and task.deadline.date() < min(start, date.today())), key=lambda task: task.deadline)
            items = [{**task_brief(task), "overdue": True} for task in overdue] + list(map(task_brief, rows))
            return listed(items, len(items), start=start.isoformat(), end=end.isoformat())

        if kind == "completed":
            start, end = day_range(arguments, 6, 0)
            first, last = datetime.combine(start, time.min), datetime.combine(end, time.max)
            done, ids = {}, {task.id for task in tasks}
            for record in CompletionRecord.query.filter(CompletionRecord.end_time.between(first, last)):
                task = db.session.get(Task, record.task_id) if record.task_id in ids else None
                if task is not None:
                    done[task.id] = {**task_brief(task), "completed": completed_on(task)}
            items = sorted(done.values(), key=lambda item: item["completed"] or "", reverse=True)
            return listed(items, len(items), start=start.isoformat(), end=end.isoformat())

        if kind == "todo":
            now = datetime.now()
            open_tasks = [task for task in tasks if not task.is_complete]
            actions = ordered_kanban_actions(open_tasks, now + timedelta(hours=24))
            items = [{**task_brief(task), "position": rank} for rank, task in enumerate(actions, 1)]
            return listed(items, len(items))

        if kind == "goals":
            goals = sorted((task for task in tasks if task.status == "Goal"), key=lambda task: task.title.casefold())
            items = [{**task_brief(task), "objectives": [objective.title for objective in task.objectives],
                      "open_prerequisites": len(task.incomplete_dependencies)} for task in goals]
            return listed(items, len(items))

        if kind == "objectives":
            objectives = sorted((task for task in tasks if task.status == "Objective"), key=lambda task: task.title.casefold())
            items = [{**task_brief(task), "goals": [goal.title for goal in task.objective_goals]} for task in objectives]
            return listed(items, len(items))

        if kind == "habits":
            start, end = day_range(arguments, 6, 0)
            habits = [task for task in tasks if task.recurring and not task.is_complete]
            if arguments.get("habit"):
                habit = resolve_task(arguments["habit"], approximate=True)
                habits = [habit] if habit.recurring else []
                if not habits:
                    raise TaskActionError(f"“{habit.title}” isn’t a habit.")
            logs = HabitCompletion.query.filter(
                HabitCompletion.task_id.in_([habit.id for habit in habits]),
                HabitCompletion.completed_at.between(datetime.combine(start, time.min), datetime.combine(end, time.max)),
            ).order_by(HabitCompletion.completed_at).all()
            by_habit = {}
            for log in logs:
                by_habit.setdefault(log.task_id, []).append(
                    {"date": log.completed_at.date().isoformat(), "outcome": log.outcome,
                     **({"note": log.description[:200]} if log.description else {})})
            items = [{**task_reference(habit), "repeats": repeat_text(habit), "logged": by_habit.get(habit.id, [])}
                     for habit in sorted(habits, key=lambda task: task.title.casefold())]
            return listed(items, len(items), start=start.isoformat(), end=end.isoformat(),
                          note="Days not listed have nothing logged.")

        raise TaskActionError("Choose scheduled, due, completed, todo, goals, habits or categories.")

    def change_habit_log(arguments):
        habit = resolve_task(arguments.get("habit"), approximate=True)
        if not habit.recurring:
            raise TaskActionError(f"“{habit.title}” isn’t a habit.")
        day = parse_day(arguments.get("date"), None)
        if day is None or day > date.today():
            raise TaskActionError("Give a date up to today, as YYYY-MM-DD.")
        outcome = arguments.get("outcome")
        if outcome not in ("completed", "missed", "clear"):
            raise TaskActionError("Choose completed, missed or clear.")
        existing = habit_entries_on(habit.id, day)
        before = existing.first()
        label = f"{day:%a %d %b}"
        word = {"completed": "done", "missed": "failed"}  # How outcomes read, matching the app.
        if outcome == "clear":
            if before is None:
                return {"message": f"Nothing is logged for “{habit.title}” on {label}.",
                        "references": [task_reference(habit)], "changed": False}
            existing.delete(synchronize_session=False)
            return {"message": f"Cleared “{habit.title}” on {label}.", "references": [task_reference(habit)],
                    "changed": True}
        if before is not None and before.outcome == outcome:
            return {"message": f"“{habit.title}” is already {word[outcome]} on {label}.",
                    "references": [task_reference(habit)], "changed": False}
        existing.delete(synchronize_session=False)
        note = arguments.get("note") if isinstance(arguments.get("note"), str) else ""
        at = datetime.combine(day, datetime.now().time()) if day != date.today() else datetime.now()
        add_habit_entry(habit, str(uuid4()), at, outcome, note[:500])
        return {"message": f"Logged “{habit.title}” as {word[outcome]} on {label}"
                           + (f" (was {word.get(before.outcome, before.outcome)})." if before else "."),
                "references": [task_reference(habit)], "changed": True}

    APP_TOOL_RUNNERS.update(list_tasks=list_tasks, change_habit_log=change_habit_log)

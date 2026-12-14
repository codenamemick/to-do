"""Browser actions and proposals that require a user click before changing app data."""

from datetime import date
import re

from models import AIChat, db
from task_tools import TASK_REFERENCE, TaskActionError, resolve_task, task_reference, task_tool
from wiki import WikiError, wiki_path


def coordinate(value):
    if type(value) not in (int, float) or not -1000000 <= value <= 1000000:
        raise TaskActionError("Supply a finite DAG coordinate between -1,000,000 and 1,000,000.")
    return value


POINT = {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}}, "required": ["x", "y"]}
DAG_TOOLS = [
    task_tool("set_dag_node", "Temporarily position a DAG task at explicit x and y coordinates, or reset it to auto-layout.", {
        "task": TASK_REFERENCE, "x": {"type": "number"}, "y": {"type": "number"}, "reset": {"type": "boolean"},
    }, ["task"]),
    task_tool("set_dag_edge", "Temporarily set connection ports or waypoints on a DAG dependency, or reset its route.", {
        "task": TASK_REFERENCE, "prerequisite": TASK_REFERENCE, "reset": {"type": "boolean"},
        "source_port": {"type": "string", "enum": ["top", "bottom", "left", "right"]},
        "target_port": {"type": "string", "enum": ["top", "bottom", "left", "right"]},
        "waypoints": {"type": "array", "items": POINT},
    }, ["task", "prerequisite"]),
]
DAG_TOOL_NAMES = {tool["function"]["name"] for tool in DAG_TOOLS}

VIEW_TOOLS = [
    task_tool("show_app_view", "Open a page in this app. The To do page shows the task list beside the calendar; calendar opens it. "
                  "Optionally set the calendar's view or date, or switch the DAG's edge display or zoom.", {
        "view": {"type": "string", "enum": ["todo", "goals", "habits", "calendar", "flowchart", "wiki"]},
        "calendar_view": {"type": "string", "enum": ["month", "week", "day"]},
        "calendar_date": {"type": "string", "description": "YYYY-MM-DD, only if requested."},
        "edge_filter": {"type": "string", "enum": ["all", "transitive"]},
        "zoom": {"type": "string", "enum": ["in", "out", "fit"]},
    }, ["view"]),
    task_tool("show_task", "Open an existing task's details in the app.", {"task": TASK_REFERENCE}, ["task"]),
    task_tool("show_task_filters", "Change the To do / Goals completion filter, or filter those pages and the DAG to tasks linked to exact task, habit or goal names.", {
        "completion": {"type": "string", "enum": ["todo", "done", "all"]},
        "goals": {"type": "array", "items": TASK_REFERENCE,
                  "description": "Tasks, habits or goals to filter by. An empty array clears the filter."},
    }, []),
    task_tool("show_wiki_item", "Open or download a Wiki file, open a folder, or show the browser's upload picker.", {
        "operation": {"type": "string", "enum": ["open_file", "open_folder", "download", "upload"]},
        "path": {"type": "string", "description": "Relative Wiki path. Use an empty path for the root folder."},
    }, ["operation"]),
    task_tool("manage_chat", "Open a saved chat, start a blank chat, or ask for confirmation to delete a chat.", {
        "operation": {"type": "string", "enum": ["open", "new", "delete"]},
        "title": {"type": "string", "description": "Exact saved chat title, or ‘current’ for this chat."},
    }, ["operation"]),
    task_tool("prepare_task_action", "Offer a review button to duplicate, reopen, move to trash, or restore a task.", {
        "task": TASK_REFERENCE,
        "operation": {"type": "string", "enum": ["duplicate", "reopen", "delete", "restore"]},
    }, ["task", "operation"]),
]
VIEW_TOOL_NAMES = {tool["function"]["name"] for tool in VIEW_TOOLS}


def requested_view_tools(text):
    match = re.match(
        r"\A\s*(?:(?:ok(?:ay)?|yes|now)[,.:]?\s+)*(?:(?:please|can you|could you|would you)\s+)*"
        r"(open|show|display|go|switch|filter|clear|hide|zoom|fit|start|new|delete|upload|download|"
        r"move|position|reset|route|set|duplicate|copy|clone|reopen|undo|trash|restore)\b", text, re.I,
    )
    if not match:
        return set()
    verb = match[1].lower()
    names = set()
    if verb in ("move", "position", "reset", "route", "set") and re.search(
        r"\b(?:node|coordinates?|routing|route|waypoints?|ports?)\b", text, re.I
    ):
        names.add("set_dag_edge" if re.search(r"\b(?:edge|port|route|routing|waypoint)\w*\b", text, re.I)
                  else "set_dag_node")
    if verb in ("open", "show", "display", "go", "switch", "zoom", "fit", "set") and re.search(
        r"\b(?:kanban|to[- ]?do page|goals page|calendar|dag|flowchart|wiki|habits|zoom|edges?)\b", text, re.I
    ):
        names.add("show_app_view")
    if verb in ("open", "show", "display") and re.search(r"\btasks?\b|#[0-9]+", text, re.I):
        names.add("show_task")
    if verb in ("show", "display", "clear", "filter", "hide", "set", "switch") and re.search(
        r"\b(?:filter|related goals|(?:to[- ]?do|done|completed|missed|all) tasks|missed habits)\b", text, re.I
    ):
        names.add("show_task_filters")
    if verb in ("open", "go", "upload", "download") and re.search(r"\b(?:wiki|files?|folders?)\b|\.(?:md|csv)\b", text, re.I):
        names.add("show_wiki_item")
    if verb in ("open", "switch", "start", "new", "delete") and re.search(r"\b(?:chat|conversation)\b", text, re.I):
        names.add("manage_chat")
    if verb in ("duplicate", "copy", "clone", "reopen", "undo", "delete", "trash", "restore") and not re.search(
        r"\b(?:chat|conversation|wiki|folder|file|dependenc\w*)\b", text, re.I
    ):
        names.add("prepare_task_action")
    return names


def run_dag_tool(name, args):
    task = resolve_task(args.get("task"))
    reset = args.get("reset") is True
    if name == "set_dag_node":
        coordinates = () if reset else (coordinate(args.get("x")), coordinate(args.get("y")))
        action = {"type": "dag_node_change", "task_id": task.id, "title": task.title, "reset": reset}
        if not reset:
            action.update(x=coordinates[0], y=coordinates[1])
        layout = "automatic layout" if reset else f"position ({coordinates[0]}, {coordinates[1]})"
        return {"message": f'Proposed {layout} for “{task.title}”.', "ui_action": action}

    prerequisite = resolve_task(args.get("prerequisite"))
    if not any(edge.depends_on_id == prerequisite.id for edge in task.dependencies):
        raise TaskActionError("Those tasks don’t have that dependency.")
    values = None
    if not reset:
        values = {key: args[key] for key in ("source_port", "target_port", "waypoints") if key in args}
        if not values:
            raise TaskActionError("Specify at least one port or a list of waypoints.")
        for key in ("source_port", "target_port"):
            if key in values and values[key] not in ("top", "bottom", "left", "right"):
                raise TaskActionError("Choose top, bottom, left, or right for each port.")
        if "waypoints" in values:
            points = values["waypoints"]
            if not isinstance(points, list) or len(points) > 30 or any(not isinstance(point, dict) for point in points):
                raise TaskActionError("Supply a list of up to 30 waypoint coordinates.")
            values["waypoints"] = [{"x": coordinate(point.get("x")), "y": coordinate(point.get("y"))} for point in points]
    action = {"type": "dag_edge_change", "from_id": prerequisite.id, "to_id": task.id,
              "title": f"{prerequisite.title} → {task.title}", "reset": reset, **(values or {})}
    details = "automatic routing" if reset else ", ".join(
        f"{key.replace('_', ' ')}: {value}" if key != "waypoints" else
        "waypoints: " + (", ".join(f"({p['x']}, {p['y']})" for p in value) or "none")
        for key, value in values.items()
    )
    return {"message": f'Proposed {details} for the route from “{prerequisite.title}” to “{task.title}”.',
            "ui_action": action}


def run_view_tool(name, args, context):
    if name == "prepare_task_action":
        operation = args.get("operation")
        if operation not in ("duplicate", "reopen", "delete", "restore"):
            raise TaskActionError("Choose duplicate, reopen, move to trash, or restore.")
        task = resolve_task(args.get("task"), deleted=operation == "restore")
        label = {"duplicate": "Duplicate", "reopen": "Reopen", "delete": "Move to trash", "restore": "Restore"}[operation]
        return {"message": f'Review the action to {label.lower()} “{task.title}”.',
                "ui_action": {"type": "task_lifecycle", "operation": operation, "id": task.id,
                              "title": task.title, "label": label}}
    if name == "show_task":
        task = resolve_task(args.get("task"))
        return {"message": f'Opening “{task.title}”.', "ui_action": {"type": name, "id": task.id}}
    if name == "show_task_filters":
        values = {}
        if "completion" in args:
            completion = args["completion"]
            if completion not in ("todo", "done", "all"):
                raise TaskActionError("Choose To do, Done, or All.")
            values["completion"] = completion
        if "goals" in args:
            if not isinstance(args["goals"], list):
                raise TaskActionError("Give a list of task, habit or goal titles or IDs.")
            goals = list(map(resolve_task, args["goals"]))
            if any(goal.status == "Complete" for goal in goals):
                raise TaskActionError("Only open tasks, habits and goals can be selected in the filter.")
            values["goals"] = [goal.id for goal in goals]
        if not values:
            raise TaskActionError("Choose a completion filter or tasks to filter by.")
        return {"message": "Applying the requested filters.", "ui_action": {"type": name, **values}}
    if name == "show_app_view":
        view = args.get("view")
        if view not in ("todo", "goals", "habits", "calendar", "flowchart", "wiki"):
            raise TaskActionError("Choose To do, Goals, Habits, Calendar, DAG, or Wiki.")
        if "calendar_date" in args:
            try:
                args = {**args, "calendar_date": date.fromisoformat(args["calendar_date"]).isoformat()}
            except (TypeError, ValueError) as error:
                raise TaskActionError("Use YYYY-MM-DD for the Calendar date.") from error
        labels = {"flowchart": "DAG", "wiki": "Wiki", "todo": "To do"}
        return {"message": f'Opening {labels.get(view, view.title())}.',
                "ui_action": {"type": name, **{key: args[key] for key in (
                    "view", "calendar_view", "calendar_date", "edge_filter", "zoom",
                ) if key in args}}}
    if name == "show_wiki_item":
        operation = args.get("operation")
        if operation not in ("open_file", "open_folder", "download", "upload"):
            raise TaskActionError("Choose a Wiki file operation.")
        path = args.get("path", "")
        try:
            target, relative = wiki_path(path, allow_root=operation in ("open_folder", "upload"))
        except WikiError as error:
            raise TaskActionError(str(error)) from error
        if (operation in ("open_folder", "upload") and not target.is_dir()) or (
            operation in ("open_file", "download") and not target.is_file()
        ):
            raise TaskActionError("I couldn’t find that Wiki file or folder.")
        message = "Choose a file to upload." if operation == "upload" else (
            f"Download {relative}." if operation == "download" else f"Opening {relative or 'the Wiki root'}."
        )
        return {"message": message,
                "ui_action": {"type": name, "operation": operation, "path": relative}}

    operation = args.get("operation")
    if operation == "new":
        return {"message": "Starting a new chat.", "ui_action": {"type": "start_chat"}}
    if operation not in ("open", "delete"):
        raise TaskActionError("Choose open, new, or delete.")
    title = args.get("title", "current")
    if not isinstance(title, str):
        raise TaskActionError("Give the saved chat’s title.")
    if title.casefold() in ("current", "this chat", "this conversation"):
        chat = db.session.get(AIChat, context.get("active_chat_id")) if context.get("active_chat_id") else None
    else:
        matches = [chat for chat in AIChat.query.all() if chat.title.casefold() == title.casefold()]
        if len(matches) > 1:
            raise TaskActionError("More than one chat has that title. Use its three-dot menu to pick the right one.")
        chat = matches[0] if matches else None
    if chat is None:
        raise TaskActionError("I couldn’t find that saved chat.")
    message = f'Opening “{chat.title}”.' if operation == "open" else f'Confirm if you want to delete “{chat.title}”.'
    return {"message": message, "ui_action": {"type": operation + "_chat", "id": chat.id, "title": chat.title}}

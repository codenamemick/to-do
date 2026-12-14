# Defines the DB structure

from flask_sqlalchemy import SQLAlchemy
from datetime import datetime

db = SQLAlchemy()


STATUS_LABELS = {"Free": "To do", "Complete": "Done"}


def status_label(status):
    """The name a status is shown under: Free reads "To do" and Complete reads "Done"."""
    return STATUS_LABELS.get(status, status)


class StatusCache:
    """Request-scoped cache for computed statuses and counts."""
    _instance = None

    def __init__(self):
        self.statuses = {}
        self.upstream_counts = {}
        self.downstream_counts = {}
        self.downstream_goals = {}
        self.completion_counts = {}

    @classmethod
    def get(cls):
        """Get or create the cache instance."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def clear(cls):
        """Clear the cache (call at start of each request)."""
        cls._instance = None


task_category = db.Table(
    "task_category",
    db.Column("task_id", db.Integer, db.ForeignKey("task.id"), primary_key=True),
    db.Column("category_id", db.Integer, db.ForeignKey("category.id"), primary_key=True),
)


CATEGORY_PALETTE = {
    "#e3f2fd": "Powder blue", "#f3e5f5": "Lilac", "#fff3e0": "Cream",
    "#eeeeee": "Pearl grey", "#ffebee": "Pale rose", "#e8f5e9": "Soft green",
    "#dbeafe": "Cornflower", "#e0f2fe": "Sky blue", "#e0f7fa": "Ice blue",
    "#d9f3ec": "Seafoam", "#dcfce7": "Mint", "#ecfccb": "Lime",
    "#fef9c3": "Butter yellow", "#ffe8d6": "Apricot", "#ffe4dc": "Peach",
    "#fce7f3": "Blush", "#fee2e2": "Coral pink", "#ede9fe": "Lavender",
    "#e0e7ff": "Periwinkle", "#f0e7db": "Sand", "#e2e8f0": "Blue grey",
}
CATEGORY_COLORS = tuple(CATEGORY_PALETTE)


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    name_key = db.Column(db.String(240), nullable=False, unique=True)
    color = db.Column(db.String(7))

    @property
    def display_color(self):
        if self.color in CATEGORY_PALETTE:
            return self.color
        if self.color:
            def rgb(color):
                return tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))

            channels = rgb(self.color)
            pastel = tuple(255 - (255 - channel) * 0.18 for channel in channels) if min(channels) < 190 else channels
            return min(CATEGORY_COLORS, key=lambda color: sum(
                (target - candidate) ** 2 for target, candidate in zip(pastel, rgb(color))
            ))
        color_index = 0
        for character in self.name.lower():
            color_index = (31 * color_index + ord(character)) & 0xffffffff
        return CATEGORY_COLORS[color_index % len(CATEGORY_COLORS)]

    @property
    def chip_colors(self):
        return self.display_color, "#000000"


# Task table
class Task(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    estimated_duration = db.Column(db.Float)
    unknown_dependencies = db.Column(db.Boolean, default=False)
    recurring = db.Column(db.Boolean, default=False)
    scheduled_datetime = db.Column(db.DateTime)
    fixed_time = db.Column(db.Boolean, default=False)  # If True, task is blocked until scheduled_datetime
    deadline = db.Column(db.DateTime)
    created_datetime = db.Column(db.DateTime)
    deleted = db.Column(db.Boolean, default=False)  # Soft delete flag
    awaiting = db.Column(db.Boolean, default=False)  # Someone else to complete

    # Recurring schedule fields
    recurrence_frequency = db.Column(db.String(20))  # daily, weekly, monthly, yearly
    recurrence_interval = db.Column(db.Integer, default=1)  # every N days/weeks/months/years
    recurrence_days = db.Column(db.String(20))  # for weekly: "0,1,2,3,4" (Mon-Fri), comma-separated
    recurrence_month_type = db.Column(db.String(20))  # 'day_of_month' or 'day_of_week'
    recurrence_end_type = db.Column(db.String(20))  # 'never', 'after', 'on_date'
    recurrence_end_count = db.Column(db.Integer)  # number of occurrences if end_type='after'
    recurrence_end_date = db.Column(db.Date)  # end date if end_type='on_date'

    # Relationships - use 'select' (eager) instead of 'dynamic' for better performance
    dependencies = db.relationship(
        'TaskDependency',
        foreign_keys='TaskDependency.task_id',
        backref='task',
        lazy='select',
        cascade='all, delete-orphan'
    )
    dependents = db.relationship(
        'TaskDependency',
        foreign_keys='TaskDependency.depends_on_id',
        backref='depends_on_task',
        lazy='select',
        cascade='all, delete-orphan'
    )
    completion_records = db.relationship(
        'CompletionRecord',
        backref='task',
        lazy='select',
        cascade='all, delete-orphan'
    )
    habit_completions = db.relationship(
        "HabitCompletion",
        back_populates="task",
        order_by=lambda: (HabitCompletion.completed_at.desc(), HabitCompletion.id.desc()),
        cascade="all, delete-orphan",
    )
    categories = db.relationship("Category", secondary=task_category, order_by="Category.name_key")
    # An objective is a task type above goals: it depends on the goals that serve it.
    is_objective = db.Column(db.Boolean, nullable=False, default=False, server_default="0")

    @property
    def objectives(self):
        """The objectives that depend on this goal, by title."""
        found = [edge.task for edge in self.dependents if edge.task.is_objective and not edge.task.deleted]
        return sorted(found, key=lambda task: task.title.casefold())

    @property
    def objective_goals(self):
        """An objective's open goals: the goals it depends on."""
        found = [edge.depends_on_task for edge in self.dependencies
                 if not edge.depends_on_task.deleted and edge.depends_on_task.status == "Goal"]
        return sorted(found, key=lambda task: task.title.casefold())

    @property
    def is_complete(self):
        """Check if task is complete, using cache."""
        cache = StatusCache.get()
        if self.id not in cache.completion_counts:
            cache.completion_counts[self.id] = len(self.completion_records) > 0
        return cache.completion_counts[self.id]

    @property
    def failed(self):
        """Closed as failed: its latest completion record says so."""
        if not self.is_complete:
            return False
        latest = max(self.completion_records, key=lambda record: (record.end_time, record.id or 0))
        return latest.outcome == "failed"

    @property
    def display_status(self):
        """Status as shown: a failed task reads Failed rather than Complete."""
        return "Failed" if self.failed else self.status

    @property
    def status(self):
        """Get status with caching."""
        cache = StatusCache.get()
        if self.id in cache.statuses:
            return cache.statuses[self.id]

        result = self._compute_status(set())
        cache.statuses[self.id] = result
        return result

    def _compute_status(self, seen):
        """Compute status based on task state, with cycle protection."""
        cache = StatusCache.get()

        # Check cache first
        if self.id in cache.statuses:
            return cache.statuses[self.id]

        # Cycle guard
        if self.id in seen:
            return 'Blocked'

        seen.add(self.id)

        # Check if completed (has any completion records)
        if self.is_complete:
            cache.statuses[self.id] = 'Complete'
            return 'Complete'

        status = self.base_status
        if status == 'Free' and self._has_awaiting_in_chain(set()):
            status = 'Blocked'
        cache.statuses[self.id] = status
        return status

    @property
    def base_status(self):
        """Task status before completion and blocking are applied."""
        if self.is_objective:
            return 'Objective'
        if self.fixed_time:
            return 'Event'
        if self.unknown_dependencies:
            return 'Goal'
        for dependency in self.dependencies:
            task = dependency.depends_on_task
            if not task.deleted and task.recurring and task.recurrence_end_type not in ('after', 'on_date'):
                return 'Goal'
        if self.awaiting:
            return 'Awaiting'
        return 'Free'

    def _has_awaiting_in_chain(self, visited):
        """Check if any dependency (recursively) is Awaiting."""
        if self.id in visited:
            return False
        visited.add(self.id)

        for dep in self.dependencies:
            dep_task = dep.depends_on_task
            if dep_task.deleted:
                continue
            # Skip completed tasks
            if dep_task.is_complete:
                continue
            # Check if this dependency is Awaiting
            if dep_task.awaiting:
                return True
            # Recursively check the dependency's dependencies
            if dep_task._has_awaiting_in_chain(visited):
                return True

        return False


    @property
    def incomplete_dependencies(self):
        """Return list of incomplete, non-deleted dependency tasks."""
        return [
            dep.depends_on_task for dep in self.dependencies
            if not dep.depends_on_task.deleted and dep.depends_on_task.status != 'Complete'
        ]

    def get_downstream_count(self, visited=None):
        """Count all tasks that depend on this task (recursively), excluding Complete and deleted."""
        cache = StatusCache.get()

        # Only use cache for top-level calls (visited is None)
        if visited is None:
            if self.id in cache.downstream_counts:
                return cache.downstream_counts[self.id]
            visited = set()
            is_top_level = True
        else:
            is_top_level = False

        count = 0
        for dep in self.dependents:
            dependent_task = dep.task
            if dependent_task.id in visited or dependent_task.deleted:
                continue
            visited.add(dependent_task.id)
            # Count non-Complete tasks (including Goals)
            if dependent_task.status != 'Complete':
                count += 1
            # Recursively count downstream tasks
            count += dependent_task.get_downstream_count(visited)

        if is_top_level:
            cache.downstream_counts[self.id] = count
        return count

    def get_upstream_count(self, visited=None):
        """Count all tasks this task depends on (recursively), excluding Complete and deleted."""
        cache = StatusCache.get()

        # Only use cache for top-level calls (visited is None)
        if visited is None:
            if self.id in cache.upstream_counts:
                return cache.upstream_counts[self.id]
            visited = set()
            is_top_level = True
        else:
            is_top_level = False

        count = 0
        for dep in self.dependencies:
            dep_task = dep.depends_on_task
            if dep_task.id in visited or dep_task.deleted:
                continue
            visited.add(dep_task.id)
            # Count non-Complete tasks
            if dep_task.status != 'Complete':
                count += 1
            # Recursively count upstream tasks
            count += dep_task.get_upstream_count(visited)

        if is_top_level:
            cache.upstream_counts[self.id] = count
        return count

    @property
    def upstream_count(self):
        """Property wrapper for get_upstream_count() for use in Jinja2."""
        return self.get_upstream_count()

    @property
    def downstream_count(self):
        """Property wrapper for get_downstream_count() for use in Jinja2 sorting."""
        return self.get_downstream_count()

    def get_upstream_goal_count(self, visited=None):
        """Count all Goal tasks this task depends on (recursively), excluding deleted."""
        if visited is None:
            visited = set()

        count = 0
        for dep in self.dependencies:
            dep_task = dep.depends_on_task
            if dep_task.id in visited or dep_task.deleted:
                continue
            visited.add(dep_task.id)
            if dep_task.status == 'Goal':
                count += 1
            count += dep_task.get_upstream_goal_count(visited)

        return count

    def get_downstream_goal_count(self, visited=None):
        """Count all Goal tasks that depend on this task (recursively), excluding deleted."""
        if visited is None:
            visited = set()

        count = 0
        for dep in self.dependents:
            dependent_task = dep.task
            if dependent_task.id in visited or dependent_task.deleted:
                continue
            visited.add(dependent_task.id)
            if dependent_task.status == 'Goal':
                count += 1
            count += dependent_task.get_downstream_goal_count(visited)

        return count

    def get_downstream_goals(self, visited=None):
        """Get all Goal tasks that depend on this task (directly or indirectly).

        Stops traversing at the first Goal in each chain - does not include
        goals that depend on other goals.
        """
        cache = StatusCache.get()

        # Only use cache for top-level calls (visited is None)
        if visited is None:
            if self.id in cache.downstream_goals:
                return cache.downstream_goals[self.id]
            visited = set()
            is_top_level = True
        else:
            is_top_level = False

        goals = []
        for dep in self.dependents:
            dependent_task = dep.task
            if dependent_task.id in visited:
                continue
            visited.add(dependent_task.id)

            # Skip deleted tasks
            if dependent_task.deleted:
                continue

            # Skip completed tasks
            if dependent_task.status == 'Complete':
                continue

            # If this dependent is a Goal, add it and stop this branch
            if dependent_task.status == 'Goal':
                goals.append(dependent_task)
                # Don't recurse further - stop at the first goal in the chain
            else:
                # Not a goal, so continue traversing
                goals.extend(dependent_task.get_downstream_goals(visited))

        if is_top_level:
            cache.downstream_goals[self.id] = goals
        return goals


# Task dependencies table
class TaskDependency(db.Model):
    """Junction table for task dependencies."""
    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey('task.id'), nullable=False)
    depends_on_id = db.Column(db.Integer, db.ForeignKey('task.id'), nullable=False)

    __table_args__ = (
        db.UniqueConstraint('task_id', 'depends_on_id', name='unique_dependency'),
    )


# Completion records table
class CompletionRecord(db.Model):
    """Tracks when and how a task was completed."""
    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey('task.id'), nullable=False)
    start_time = db.Column(db.DateTime, nullable=False)
    end_time = db.Column(db.DateTime, nullable=False)
    interval_number = db.Column(db.Integer, default=1)
    # "completed", or "failed" when the task was closed without succeeding. Both close the task.
    outcome = db.Column(db.String(9), nullable=False, default="completed", server_default="completed")


class HabitCompletion(db.Model):
    __tablename__ = "task_habit_completion"

    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey("task.id"), nullable=False, index=True)
    request_id = db.Column(db.String(36), nullable=False, unique=True)
    habit_title = db.Column(db.String(200), nullable=False)
    completed_at = db.Column(db.DateTime, nullable=False)
    description = db.Column(db.Text, nullable=False)
    outcome = db.Column(db.String(9), nullable=False, server_default="completed")
    task = db.relationship("Task", back_populates="habit_completions")

    @staticmethod
    def format_title(habit_title, completed_at):
        return f"{habit_title} ({completed_at:%d %b %Y})"

    @property
    def title(self):
        name = self.task.title if self.task is not None else self.habit_title
        return self.format_title(name, self.completed_at)


class AIChat(db.Model):
    id = db.Column(db.String(36), primary_key=True)
    title = db.Column(db.String(72), nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, index=True)
    turns = db.relationship("AIChatTurn", order_by="AIChatTurn.id", cascade="all, delete-orphan")


class AIChatTurn(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    chat_id = db.Column(db.String(36), db.ForeignKey("ai_chat.id"), nullable=False, index=True)
    request_id = db.Column(db.String(36), nullable=False, unique=True)
    prompt = db.Column(db.Text, nullable=False)
    wiki_context = db.Column(db.JSON, nullable=False)
    reply = db.Column(db.JSON)
    error = db.Column(db.Text)

"""The commands adapter: any tracker with no adapter of its own, through the project's commands (backlog.md, section
4). Each operation is a command in `[tracker.commands]`, run in the repo's root with its request as JSON on stdin; it
prints JSON on stdout: a task is the model's fields by name (task.to_dict), its comments as `comments`
([{author, at, body}, …], oldest first), anything else under `extra`.

    tasks    {}                                  → [task, …]
    get      {"key": "12"}                       → task
    create   {"draft": {title, body, kind, …}}   → task
    update   {"key": "12", "change": {…}}        → task
    changes  {"since": "<cursor>"}               → {"tasks": [task, …], "cursor": "…"}
    buckets  {}                                  → [{"name", "due", "state"}, …]
    setup    {"settings": {kinds, order, parked}} → ["what it made", …]

A task's `status` is one of open, approved, in_progress, done, dropped; `update` moves it.

What the project's commands can do is what they declare: an operation without a command is refused, and `[tracker]
can` lists the links it keeps (parent, blocked_by, closes_on_merge). A command that exits non-zero refuses with its
last line of output; exit 4 means no such task.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from ... import runner
from ..model import Change, Draft, Task, change_problems, draft_problems
from ..port import Adapter, Bucket, NotFound, Option, Refused, TrackerError, register
from ..settings import TaskSettings

OPERATIONS = ("tasks", "get", "create", "update", "changes", "buckets", "setup")
LINKS = ("parent", "blocked_by", "closes_on_merge", "rank")
# source: the commands protocol in this module's docstring: exit 4 means no such task
NOT_FOUND = 4


class CommandsTracker:
    kind = "commands"
    pace = 0.0  # each command runs to its end before the next: the project's own command keeps its tracker's limits

    def __init__(self, settings: TaskSettings, root: Path) -> None:
        self.settings = settings
        self.root = root
        commands = settings.tracker.get("commands", {})
        self.commands: dict[str, str] = dict(commands) if isinstance(commands, dict) else {}
        declared = settings.tracker.get("can", [])
        links = {c for c in declared if c in LINKS} if isinstance(declared, list) else set()
        self.can = frozenset({op for op in ("create", "update", "changes", "setup") if op in self.commands} | links)

    def where(self) -> str:
        return str(self.settings.tracker.get("name", "") or "The project's commands")

    def link(self) -> str:
        return str(self.settings.tracker.get("url", ""))

    def check(self) -> list[str]:
        problems = []
        commands = self.settings.tracker.get("commands")
        if not isinstance(commands, dict) or not all(isinstance(v, str) and v.strip() for v in commands.values()):
            problems.append("[tracker.commands] names a command (text) for each operation it supports")
        problems += [f"[tracker.commands] {k}: not an operation ({', '.join(OPERATIONS)})" for k in self.commands
                     if k not in OPERATIONS]
        problems += [f"[tracker.commands] needs `{k}`" for k in ("tasks", "get") if k not in self.commands]
        declared = self.settings.tracker.get("can", [])
        if not isinstance(declared, list) or any(c not in LINKS for c in declared):
            problems.append(f"[tracker] can: a list of {', '.join(LINKS)}")
        problems += [f"[tracker] {k}: not a commands setting (commands, can, name, url)"
                     for k in sorted(set(self.settings.tracker) - {"commands", "can", "name", "url"})]
        return problems

    def _run(self, operation: str, request: dict[str, Any]) -> Any:
        if operation not in self.commands:
            raise Refused(f"{self.where()} has no `{operation}` command")
        try:
            done = subprocess.run(["sh", "-c", self.commands[operation]], cwd=self.root, input=json.dumps(request),
                                  capture_output=True, text=True, timeout=runner.liveness_bound())
        except (OSError, subprocess.TimeoutExpired) as e:
            raise TrackerError(f"{operation}: could not run: {e}") from None
        if done.returncode:
            last = ((done.stderr or done.stdout).strip().splitlines() or ["no reason given"])[-1]
            raise (NotFound if done.returncode == NOT_FOUND else Refused)(f"{operation}: {last}")
        try:
            return json.loads(done.stdout)
        except json.JSONDecodeError:
            raise TrackerError(f"{operation}: printed no JSON") from None

    def _task(self, data: Any) -> Task:
        if not isinstance(data, dict) or not data.get("key") or not data.get("title"):
            raise TrackerError("a task is an object with at least `key` and `title`")
        return Task.from_dict({**data, "key": str(data["key"])})

    def tasks(self) -> list[Task]:
        return [self._task(t) for t in self._run("tasks", {})]

    def get(self, key: str) -> Task:
        return self._task(self._run("get", {"key": key}))

    def buckets(self) -> list[Bucket]:
        if "buckets" not in self.commands:
            return [Bucket(name=n) for n in sorted({t.bucket for t in self.tasks() if t.bucket})]
        return [Bucket(name=str(b["name"]), due=str(b.get("due", "")), state=str(b.get("state", "open")))
                for b in self._run("buckets", {})]

    def create(self, draft: Draft) -> Task:
        if problems := draft_problems(draft, self.settings.kind_ids or None):
            raise Refused("; ".join(problems))
        return self._task(self._run("create", {"draft": {**draft.values(), "blocked_by": list(draft.blocked_by)}}))

    def update(self, key: str, change: Change) -> Task:
        if problems := change_problems(change, self.settings.kind_ids or None):
            raise Refused("; ".join(problems))
        values = {k: list(v) if isinstance(v, tuple) else v for k, v in change.values.items()}
        return self._task(self._run("update", {"key": key, "change": values}))

    def changes(self, since: str) -> tuple[list[Task], str]:
        if "changes" not in self.commands:
            return self.tasks(), since
        got = self._run("changes", {"since": since})
        return [self._task(t) for t in got["tasks"]], str(got["cursor"])

    def setup(self) -> list[str]:
        if "setup" not in self.commands:
            return []
        s = self.settings
        return [str(x) for x in self._run("setup", {"settings": {
            "kinds": [{"id": k.id, "department": k.department} for k in s.kinds], "order": list(s.order),
            "parked": list(s.parked)}})]

    def reference(self, key: str, closing: bool) -> str:
        return f"Closes {key}" if closing and "closes_on_merge" in self.can else f"Part of {key}"


@register(Adapter("commands", "The project's commands", (
    Option("name", "Name", "what the tracker is called on pages"), Option("url", "Link", "its own page of tasks")), {},
    "each operation is a command in [tracker.commands] that prints JSON"))
def make(settings: TaskSettings, root: Path, project: str = "") -> CommandsTracker:
    return CommandsTracker(settings, root)

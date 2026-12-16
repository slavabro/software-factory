"""What the task blocks run (`factory task step NAME`), inside a flow run: the only code that changes a task. Each
reads its run from the environment the runner gives every step (sfactory/flow.py `_env`): FACTORY_RUN, FACTORY_PROJECT,
FACTORY_TARGET and FACTORY_SUBJECT (the run's task), and what the action was given as FACTORY_DATA_<NAME>.

    apply        the run's action (FACTORY_DATA_ACTION) on the tracker: task.create, task.update or task.drop
    start        the run's task in progress
    settle       the run's task moved by the run's last decision (approved → done, changes → open,
                 rejected → dropped, no answer → open)
    name-in-pr   the tracker's closing reference for the task added to the run's open PR
    intake-context, intake-check, intake-create
                 a task from the person's words (FACTORY_DATA_ASK; tasks/intake.py): what the drafting agent reads,
                 the check of its draft, and the task made from the approved one

The settings are read as the default branch has them (a run follows what is merged, D-14). Each step writes what the
tracker returned into the projection at once, and leaves the `task.*` event its change makes in its result file for
the runner to deliver (sfactory/outputs.py `read_events`), so flows that follow tasks start.
"""

from __future__ import annotations

import json
import os
import subprocess
import tomllib
from collections.abc import Mapping
from pathlib import Path

from .. import config as config_mod
from .. import identity, outputs, runlog, targets
from ..engine import SETTINGS as ENGINE_SETTINGS
from . import intake
from .model import CHANGEABLE, Change, Draft, Task
from .port import Tracker, TrackerError, open_tracker
from .settings import SettingsError, TaskSettings, load
from .store import TaskStore

OUTCOME_STATUS = {"approved": "done", "changes": "open", "rejected": "dropped", "timeout": "open"}


class StepError(Exception):
    """The step can't do its work; the message says why (the step fails with it)."""


def repo_root(project: str, cwd: Path) -> Path:
    """The project's checkout: where the step runs when that is one (a session, a run's worktree), else the engine's
    registered repo of that project (a light run has no checkout of its own)."""
    if outputs.is_repo(cwd):
        return cwd
    try:
        repos = tomllib.loads(ENGINE_SETTINGS.read_text()).get("repos", []) if ENGINE_SETTINGS.is_file() else []
    except (OSError, tomllib.TOMLDecodeError):
        repos = []
    for entry in repos:
        path = Path(entry).expanduser()
        if path.is_dir() and identity.of(path) == project:
            return path
    raise StepError(f"no checkout of {project} here or among the engine's repos")


def context(env: Mapping[str, str], cwd: Path) -> tuple[runlog.Run, Path, TaskSettings, Tracker]:
    run_id = env.get("FACTORY_RUN", "")
    run = runlog.get(run_id) if run_id else None
    if run is None:
        raise StepError("a task step runs inside a flow run (no FACTORY_RUN)")
    root = repo_root(run.project, cwd)
    cfg = config_mod.load(root, run.project)
    try:
        settings = load(cfg, ref=f"origin/{cfg.default_branch}") or load(cfg)
    except SettingsError as e:
        raise StepError(str(e)) from None
    if settings is None:
        raise StepError(f"{run.project} has no {cfg.sdlc.dir}/tasks.toml on {cfg.default_branch}: no tracker")
    return run, root, settings, open_tracker(settings, root, run.project)


def data(env: Mapping[str, str]) -> dict[str, str]:
    return {k.removeprefix("FACTORY_DATA_").lower(): v for k, v in env.items() if k.startswith("FACTORY_DATA_")}


def _keys(text: str) -> tuple[str, ...]:
    return tuple(k.strip().lstrip("#") for k in text.replace(",", " ").split() if k.strip())


def draft_from(given: Mapping[str, str]) -> Draft:
    return Draft(title=given.get("title", "").strip(), body=given.get("body", ""), kind=given.get("kind", ""),
                 bucket=given.get("bucket", ""), priority=given.get("priority", ""), size=given.get("size", ""),
                 parent=given.get("parent", "").lstrip("#"), blocked_by=_keys(given.get("blocked_by", "")),
                 status=given.get("status", "") or "open", marker=given.get("marker", ""))


def change_from(given: Mapping[str, str]) -> Change:
    """The fields an update was given: a blank field is left as it is; `-` clears it."""
    values: dict[str, object] = {}
    for key in CHANGEABLE:
        if key in given and given[key] != "":
            value = "" if given[key] == "-" else given[key]
            values[key] = _keys(value) if key == "blocked_by" else value.lstrip("#") if key == "parent" else value
    return Change(values)


def record(run: runlog.Run, tracker: Tracker, task: Task, env: Mapping[str, str]) -> list[str]:
    """The task as the tracker returned it, into the projection now; its event left for the runner to deliver."""
    moved = TaskStore().apply(run.project, tracker.where(), [task])
    events = [{"event": m.event, "data": {"task": m.task.key}} for m in moved if m.event]
    result = env.get("FACTORY_RESULT")
    if result:
        Path(result).write_text(json.dumps({"summary": f"{task.key} {task.title}: {task.status.replace('_', ' ')}",
                                            "links": [{"label": f"Task {task.key}", "url": task.url}]
                                            if task.url.startswith(("https://", "http://")) else [],
                                            "events": events}))
    return [e["event"] for e in events]


def apply(env: Mapping[str, str], cwd: Path) -> str:
    run, _, settings, tracker = context(env, cwd)
    given = data(env)
    action = given.get("action", "")
    if action == "task.create":
        task = tracker.create(draft_from(given))
        runlog.set_subject(run.id, "task", task.key)
    elif action in ("task.update", "task.drop"):
        key = run.on("task") or given.get("task", "")
        if not key:
            raise StepError(f"{action} needs the run's task")
        change = Change({"status": "dropped"}) if action == "task.drop" else change_from(given)
        if not change:
            return f"{key}: nothing to change"
        task = tracker.update(key, change)
    else:
        raise StepError(f"apply runs task.create, task.update or task.drop, not `{action or 'nothing'}` "
                        "(FACTORY_DATA_ACTION)")
    record(run, tracker, task, env)
    return f"{task.key} {task.title}: {task.status.replace('_', ' ')}"


def _move(env: Mapping[str, str], cwd: Path, status_of: str | None) -> str:
    run, _, _, tracker = context(env, cwd)
    key = run.on("task")
    if not key:
        raise StepError("the run has no task")
    status = status_of or OUTCOME_STATUS.get(next((s.result for s in reversed(run.steps)
                                                   if s.result in OUTCOME_STATUS), ""), "open")
    task = tracker.get(key)
    if task.status != status:
        task = tracker.update(key, Change({"status": status}))
    record(run, tracker, task, env)
    return f"{task.key} {task.title}: {status.replace('_', ' ')}"


def start(env: Mapping[str, str], cwd: Path) -> str:
    return _move(env, cwd, "in_progress")


def settle(env: Mapping[str, str], cwd: Path) -> str:
    return _move(env, cwd, None)


def name_in_pr(env: Mapping[str, str], cwd: Path, gh: str = "gh") -> str:
    run, _, _, tracker = context(env, cwd)
    key = run.on("task")
    if not key:
        raise StepError("the run has no task")
    line = tracker.reference(key, closing=True)
    got = subprocess.run([gh, "pr", "view", "--json", "number,body"], cwd=cwd, capture_output=True, text=True)
    if got.returncode:
        raise StepError("no open PR for this run's branch: open it before naming the task in it")
    pr = json.loads(got.stdout)
    if line in (pr.get("body") or ""):
        return f"PR #{pr['number']} already names {key}"
    body = (pr.get("body") or "").rstrip() + f"\n\n{line}\n"
    edited = subprocess.run([gh, "pr", "edit", str(pr["number"]), "--body", body], cwd=cwd, capture_output=True,
                            text=True)
    if edited.returncode:
        raise StepError(f"the PR's body could not be changed: {edited.stderr.strip()}")
    return f"PR #{pr['number']}: {line}"


def _moving(env: Mapping[str, str], cwd: Path, dry_run: bool) -> str:
    """The move job (D-41): the tasks in the run's file (FACTORY_DATA_FROM) into the tracker; with `dry_run`, only
    what it would make. A task already moved (its marker in the tracker) is skipped, so a rerun goes on."""
    from . import migrate

    run, _, _, tracker = context(env, cwd)
    source = data(env).get("from", "").strip()
    if not source:
        raise StepError("the move job needs the file to move from (its input `from`)")
    try:
        entries = migrate.read(Path(source).expanduser())
    except (OSError, ValueError) as e:
        raise StepError(str(e)) from None
    lines: list[str] = []
    done = migrate.run(tracker, entries, dry_run=dry_run, pace=0 if dry_run else MOVE_PACE, say=lines.append)
    if not dry_run:  # the board shows them at once; the feed's next full read agrees
        TaskStore().apply(run.project, tracker.where(), tracker.tasks(), buckets=tracker.buckets())
    word = "would make" if dry_run else "made"
    summary = (f"{word} {done['made']}, linked {done['linked']}, skipped {done['skipped']} already moved, "
               f"from {source}")
    out = env.get("FACTORY_OUT")
    if out:  # kept with the run: what the decision after it shows, task by task
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / ("move-plan.txt" if dry_run else "moved.txt")).write_text("\n".join(lines) + "\n")
    result = env.get("FACTORY_RESULT")
    if result:
        Path(result).write_text(json.dumps({"summary": summary}))
    return summary


def move_check(env: Mapping[str, str], cwd: Path) -> str:
    return _moving(env, cwd, dry_run=True)


def move(env: Mapping[str, str], cwd: Path) -> str:
    return _moving(env, cwd, dry_run=False)


def _choices(env: Mapping[str, str], cwd: Path) -> tuple[runlog.Run, Tracker, list[Task], list[str], list[str]]:
    """The run, its tracker, the tracker's tasks, and the kinds and plans a new task may name."""
    run, root, _, tracker = context(env, cwd)
    cfg = config_mod.load(root, run.project)
    try:
        kinds, buckets = ([v for v, _ in targets.CHOICE_BY_OF[of].options(cfg, "")] for of in ("kinds", "buckets"))
    except targets.TargetError as e:
        raise StepError(str(e)) from None
    return run, tracker, list(tracker.tasks()), kinds, buckets


def _keep(env: Mapping[str, str], files: Mapping[str, str], summary: str) -> str:
    out = env.get("FACTORY_OUT")
    if not out:
        raise StepError("this step runs inside a flow run (no FACTORY_OUT)")
    Path(out).mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (Path(out) / name).write_text(text)
    if result := env.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": summary}))
    return summary


def _open_prs(cwd: Path, gh: str) -> str:
    """The open pull requests and the files each changes; why they are missing, when they can't be read (a draft
    that says so is better than none)."""
    try:
        got = subprocess.run([gh, "pr", "list", "--state", "open", "--limit", "30", "--json", "number,title,files"],
                             cwd=cwd, capture_output=True, text=True, timeout=60)
        if got.returncode:
            return f"(could not be read: {got.stderr.strip()[:200]})"
        rows = json.loads(got.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return f"(could not be read: {e})"
    return "\n".join(f"- PR {r['number']}: {r['title']}\n  changes: "
                     + ", ".join(f["path"] for f in r.get("files", [])[:25]) for r in rows)


def intake_context(env: Mapping[str, str], cwd: Path, gh: str = "gh") -> str:
    ask = data(env).get("ask", "").strip()
    if not ask:
        raise StepError("say what the task is (the action's input `ask`)")
    run, _, tasks, kinds, buckets = _choices(env, cwd)
    waiting = [r.data.get("ask", "") for r in runlog.open_runs()
               if r.project == run.project and r.process == run.process and r.id != run.id]
    text = intake.backlog_text(ask, tasks, kinds, buckets, _open_prs(cwd, gh), waiting)
    return _keep(env, {"backlog.md": text}, f"{sum(not t.is_closed for t in tasks)} open tasks to compare with")


def _draft(env: Mapping[str, str]) -> dict[str, object]:
    path = env.get("FACTORY_IN_DRAFT", "")
    try:
        return intake.read(Path(path).read_text()) if path else intake.read("")
    except (OSError, ValueError) as e:
        raise StepError(str(e)) from None


def intake_check(env: Mapping[str, str], cwd: Path) -> str:
    draft = _draft(env)
    _, _, tasks, kinds, buckets = _choices(env, cwd)
    if problems := intake.check(draft, tasks, kinds, buckets):
        raise StepError("the draft: " + "; ".join(problems))
    said = f"{draft['title']} · {len(draft.get('duplicates', []))} possible duplicates, " \
           f"{len(draft.get('conflicts', []))} conflicts"
    return _keep(env, {"draft.json": json.dumps(draft, indent=2), "draft.md": intake.page(draft, tasks)}, said)


def intake_create(env: Mapping[str, str], cwd: Path) -> str:
    """The approved draft, made as a task: the run is about that task from here on."""
    run, _, _, tracker = context(env, cwd)
    task = tracker.create(draft_from(intake.fields(_draft(env))))
    runlog.set_subject(run.id, "task", task.key)
    record(run, tracker, task, env)
    return f"{task.key} {task.title}: created"


MOVE_PACE = 1.0  # seconds between writes: trackers rate-limit creation (GitHub's secondary limits)
STEPS = {"apply": apply, "start": start, "settle": settle, "name-in-pr": name_in_pr, "move-check": move_check,
         "move": move, "intake-context": intake_context, "intake-check": intake_check,
         "intake-create": intake_create}


def main(name: str, env: Mapping[str, str] | None = None, cwd: Path | None = None) -> int:
    import sys

    if name not in STEPS:
        print(f"factory task step: one of {', '.join(STEPS)}", file=sys.stderr)
        return 2
    try:
        print(STEPS[name](dict(os.environ) if env is None else env, cwd or Path.cwd()))
        return 0
    except (StepError, TrackerError) as e:
        print(f"factory task step {name}: {e}", file=sys.stderr)
        return 1

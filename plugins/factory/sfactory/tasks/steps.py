"""What the task blocks run (`factory task step NAME`), inside a flow run: the only code that changes a task. Each
reads its run from the environment the runner gives every step (sfactory/flow.py `_env`): FACTORY_RUN, FACTORY_PROJECT,
FACTORY_TARGET and FACTORY_SUBJECT (the run's task), and what the action was given as FACTORY_DATA_<NAME>.

    apply        the run's action (FACTORY_DATA_ACTION) on the tracker: task.create, task.update, task.drop,
                 task.approve or task.unapprove
    start        the run's task in progress; refused while a task it is blocked by is not done
    scope        the design step's last check: the run's task's design declares its scope (designscope.py), and the
                 tasks it names in `blocked_by` are added to the task's own; it leaves the step's result alone
    approved     the build's first action: the design's status line says it was approved (FACTORY_IN_DESIGN_DECISION,
                 the person's answer at the design gate), so the design lands saying so
    name-in-pr   the tracker's reference to the task added to the run's open PR (never a closing one: merging
                 does not close the task); with the input `left` (the bar step's kept left.json), what the
                 review left filed as one task, once, and named there too
    file-tasks   the tasks an agent step kept in its `tasks.md` (the input `tasks`), each filed once, outside the box
    close        the run's task done, once the lane has landed the run's change and the rollout that carries it is
                 healthy (or the project ships nothing): the one step that closes a task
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
import re
from collections.abc import Mapping
from pathlib import Path

from .. import config as config_mod
from .. import board, designscope, lenses, runlog, targets
from .. import gh as gh_mod
from ..engine import checkout_of
from ..look import spec as look_spec
from ..merge import queue as lane_queue
from ..merge import rollouts
from ..merge.model import TEMPFAIL
from . import intake
from .model import CHANGEABLE, MOVES, STATUS_WORDS, Change, Draft, Task, move_problems
from .port import NotFound, Tracker, TrackerError, open_tracker
from .settings import SettingsError, TaskSettings, load
from .store import TaskStore



class StepError(Exception):
    """The step can't do its work; the message says why (the step fails with it)."""


class WorldError(StepError):
    """The world kept the step from its work, not the run's change: it exits 75 and runs again (the catalog's
    `transient_exits`), never going back to the work before it."""


def context(env: Mapping[str, str], cwd: Path) -> tuple[runlog.Run, Path, TaskSettings, Tracker]:
    run_id = env.get("FACTORY_RUN", "")
    run = runlog.get(run_id) if run_id else None
    if run is None:
        raise StepError("a task step runs inside a flow run (no FACTORY_RUN)")
    try:
        root = checkout_of(run.project, cwd)
    except LookupError as e:
        raise StepError(str(e)) from None
    cfg = config_mod.governing(root, run.project, run.id)
    try:
        settings = load(cfg, ref=config_mod.governing_ref(root, cfg.default_branch, run.id)) or load(cfg)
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


def record(run: runlog.Run, tracker: Tracker, task: Task | list[Task], env: Mapping[str, str]) -> list[str]:
    """The task (or tasks) as the tracker returned it, into the projection now; their events left for the runner to
    deliver, all in the step's one result file."""
    tasks = task if isinstance(task, list) else [task]
    moved = TaskStore().apply(run.project, tracker.where(), tasks)
    events = [{"event": m.event, "data": {"task": m.task.key}} for m in moved if m.event]
    result = env.get("FACTORY_RESULT")
    if result:
        Path(result).write_text(json.dumps({"summary": "; ".join(f"{t.key} {t.title}: {t.status.replace('_', ' ')}"
                                                                 for t in tasks),
                                            "links": [{"label": f"Task {t.key}", "url": t.url} for t in tasks
                                                      if t.url.startswith(("https://", "http://"))],
                                            "events": events}))
    return [e["event"] for e in events]


def _found_or_made(tracker: Tracker, draft: Draft) -> Task:
    """The tracker's task that carries the draft's marker, or a new one."""
    made = next((t for t in tracker.tasks() if t.marker == draft.marker), None) if draft.marker else None
    return made or tracker.create(draft)


def create_once(run: runlog.Run, tracker: Tracker, draft: Draft, env: Mapping[str, str]) -> Task:
    """The tracker's task that carries the draft's marker, or a new one; recorded as `apply` records what it makes, so
    a step run again finds the task it made."""
    task = _found_or_made(tracker, draft)
    record(run, tracker, task, env)
    return task


def apply(env: Mapping[str, str], cwd: Path) -> str:
    run, _, settings, tracker = context(env, cwd)
    given = data(env)
    action = given.get("action", "")
    if action == "task.create":
        task = tracker.create(draft_from(given))
        runlog.set_subject(run.id, "task", task.key)
    elif action in MOVES:
        key = run.on("task")
        if not key:
            raise StepError(f"{action} needs the run's task")
        task = tracker.get(key)
        if problems := move_problems(task.key, task.status, action):
            raise StepError("; ".join(problems))
        if task.status != MOVES[action][1]:  # a rerun of this step finds the move made
            task = tracker.update(key, Change({"status": MOVES[action][1]}))
    elif action in ("task.update", "task.drop"):
        key = run.on("task") or given.get("task", "")
        if not key:
            raise StepError(f"{action} needs the run's task")
        change = Change({"status": "dropped"}) if action == "task.drop" else change_from(given)
        if not change:
            return f"{key}: nothing to change"
        task = tracker.update(key, change)
    else:
        raise StepError("apply runs task.create, task.update, task.drop, task.approve or task.unapprove, not "
                        f"`{action or 'nothing'}` (FACTORY_DATA_ACTION)")
    record(run, tracker, task, env)
    return f"{task.key} {task.title}: {task.status.replace('_', ' ')}"


def _open_blockers(tracker: Tracker, task: Task) -> list[str]:
    """The tasks `task` is blocked by that are not done or dropped, each in words."""
    found = []
    for key in task.blocked_by:
        try:
            other = tracker.get(key)
        except NotFound:
            found.append(f"{key} (not in the tracker)")
            continue
        if not other.is_closed:
            found.append(f"{key} ({other.title}, {STATUS_WORDS[other.status].lower()})")
    return found


def start(env: Mapping[str, str], cwd: Path) -> str:
    """The task in progress, unless a task it is blocked by is still open: then the run is refused here, before any
    work. Only `close` ends it, once its change landed and its rollout is healthy."""
    run, _, _, tracker = context(env, cwd)
    key = run.on("task")
    if not key:
        raise StepError("the run has no task")
    task = tracker.get(key)
    if blockers := _open_blockers(tracker, task):
        raise StepError(f"{key} is blocked by {' and '.join(blockers)}: it starts once "
                        f"{'that is' if len(blockers) == 1 else 'they are'} done")
    if task.status != "in_progress":
        task = tracker.update(key, Change({"status": "in_progress"}))
    record(run, tracker, task, env)
    return f"{task.key} {task.title}: in progress"


def scope(env: Mapping[str, str], cwd: Path) -> str:
    """The design's `## Scope` holds (designscope.read), and the tasks it is blocked by are links on the task: added to
    its `blocked_by` through the tracker, none taken away. A design whose files make a page (designscope.pages) declares
    a look. Run as the design step's check, so it writes no result."""
    run, root, settings, tracker = context(env, cwd)
    key = run.on("task")
    if not key:
        raise StepError("the run has no task")
    task = tracker.get(key)
    path = board.find_design(cwd, settings.designs, task)
    if not path:
        raise StepError(f"task {key} has no design file ({settings.designs})")
    text = (cwd / path).read_text()
    found, problems = designscope.read(text)
    if found is None:
        raise StepError(f"{path}: " + "; ".join(problems))
    cfg = config_mod.governing(root, run.project, run.id)
    if (shown := designscope.pages(cfg, found.files)) and not look_spec.read(text, cfg.look)[0]:
        raise StepError(f"{path}: `## Scope` changes page code ({', '.join(shown)}) and the design declares no look: "
                        "add a `## Looks` section with a [[look]] for each page it changes (`id`, `page` on the served "
                        "app), cite each as `look:ID` in an acceptance criterion, and check it with "
                        "`factory look --check DESIGN`")
    new = [b for b in found.blocked_by if b not in task.blocked_by]
    if key in new:
        raise StepError(f"{path}: `## Scope` names {key} in `blocked_by`, the task itself")
    said = f"{len(found.files)} files declared"
    if new:
        task = tracker.update(key, Change({"blocked_by": (*task.blocked_by, *new)}))
        TaskStore().apply(run.project, tracker.where(), [task])
        said += f"; {key} is now blocked by " + ", ".join(task.blocked_by)
    return said


def file_left(run: runlog.Run, tracker: Tracker, key: str, path: str, env: Mapping[str, str]) -> Task | None:
    """What the review left for a later task (the bar step's kept `left.json`, the step's input `left`: the findings
    below its bar, and those at it that came back the same after a build), filed as one task the first time and kept
    current after: the review runs in an agent's box, which cannot write the task store, so this step, outside the
    box, files them. None when nothing is left, or there is nothing to read. Filing that fails fails the step, which
    says where the findings are kept: they are never dropped in silence."""
    kept = lenses.read_report(Path(path))[0] if path else None
    found = lenses.lines(kept.get("findings", [])) if kept is not None else []
    if not found:
        return None
    body = "\n".join(found) + f"\n\nLeft by the review of run `{run.id}`.\n"
    try:
        draft = Draft(title=f"Left by the review of {tracker.get(key).title} (#{key})", body=body,
                      marker=f"review-left:{run.id}")
        task = create_once(run, tracker, draft, env)
        if task.body.strip() != body.strip():  # a later round of the review: the task holds what is left now
            task = tracker.update(task.key, Change({"body": body}))
            TaskStore().apply(run.project, tracker.where(), [task])
    except TrackerError as e:
        raise StepError(f"what the review left could not be filed ({e}); it is kept in {path}") from None
    return task


def file_tasks(env: Mapping[str, str], cwd: Path) -> str:
    """The tasks an agent step kept in its `tasks.md` (the step's input `tasks`), each filed once. The agent's box cannot
    write the task store, so it keeps them and this step, outside the box, files them. The file holds one `## <title>`
    section per task (the body under it; a first body line `Priority: <value>` sets the priority), or the line `Nothing
    to file.`. A task whose title an open task already has is skipped, and a run again files nothing twice (the marker).
    Filing that fails fails the step, which says where the file is kept."""
    path = env.get("FACTORY_IN_TASKS", "")
    found = Path(path).read_text() if path and Path(path).is_file() else ""
    sections = [s for s in re.split(r"^## +", found, flags=re.M)[1:] if s.strip()]
    if not sections:
        return "nothing to file"
    run, _, _, tracker = context(env, cwd)
    made: list[Task] = []
    try:
        known = list(tracker.tasks())
        open_titles = {t.title.strip().lower() for t in known if not t.is_closed}
        markers = {t.marker for t in known if t.marker}
        for section in sections:
            title, _, body = section.partition("\n")
            title, body = title.strip(), body.strip()
            priority = ""
            if m := re.match(r"Priority:\s*(\S+)\s*\n?", body, flags=re.I):
                priority, body = m.group(1), body[m.end():].strip()
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
            draft = Draft(title=title, body=body, priority=priority, marker=f"filed:{run.id}:{slug}")
            if title.lower() in open_titles and draft.marker not in markers:
                continue  # an earlier run filed it, and it is still open
            made.append(_found_or_made(tracker, draft))
    except TrackerError as e:
        if made:  # what was filed before the failure is in the tracker: the projection shows it too
            record(run, tracker, made, env)
        raise StepError(f"the tasks could not be filed ({e}); they are kept in {path}") from None
    if made:
        record(run, tracker, made, env)
    return "; ".join(f"{t.key} {t.title}" for t in made) or "nothing new to file"


STATUS_LINE = re.compile(r"(?m)^\*\*Design:\*\*.*$")  # a design's status line (design-task writes it under the title)
APPROVED = "**Design:** approved"


def approved(env: Mapping[str, str], cwd: Path) -> str:
    """The person's approval written on the design's status line, so the design lands saying it was approved: the
    build's first action, its input `design_decision` (FACTORY_IN_DESIGN_DECISION) being the answer at the design gate,
    from the run's record. The build's commit holds the change. A design with no status line gets one under its title."""
    run, root, settings, tracker = context(env, cwd)
    key = run.on("task")
    if not key:
        raise StepError("the run has no task")
    decision = env.get("FACTORY_IN_DESIGN_DECISION", "")
    if decision != "approved":
        raise StepError(f"the design is not approved (its decision: {decision or 'none given'}): give the step the "
                        "input `design_decision` from the design's approval")
    path = board.find_design(cwd, settings.designs, tracker.get(key))
    if not path:
        raise StepError(f"task {key} has no design file ({settings.designs})")
    file = cwd / path
    text = file.read_text()
    if STATUS_LINE.search(text):
        made = STATUS_LINE.sub(APPROVED, text, count=1)
    else:
        title, _, rest = text.partition("\n")
        made = f"{title}\n\n{APPROVED}\n\n{rest.lstrip(chr(10))}"
    if made != text:
        file.write_text(made)
    return f"{path}: {APPROVED}"


def name_in_pr(env: Mapping[str, str], cwd: Path, gh: str = "gh") -> str:
    """The run's task named in its PR, and the task filed from what its review gate left (`file_left`), when it left
    something, named there too."""
    run, _, _, tracker = context(env, cwd)
    key = run.on("task")
    if not key:
        raise StepError("the run has no task")
    left = file_left(run, tracker, key, env.get("FACTORY_IN_LEFT", ""), env)
    # the task closes when its rollout is healthy (`close`), not on merge
    lines = [tracker.reference(key, closing=False), *([f"Left by the review: {left.url or left.key}"] if left else [])]
    got = gh_mod.call(cwd, "pr", "view", "--json", "number,body", gh=gh, timeout=None)
    if got.returncode:
        raise StepError("no open PR for this run's branch: open it before naming the task in it")
    pr = json.loads(got.stdout)
    new = [line for line in lines if line not in (pr.get("body") or "")]
    if not new:
        return f"PR #{pr['number']} already names {key}" + (f" and {left.key}" if left else "")
    body = (pr.get("body") or "").rstrip() + "\n\n" + "\n".join(new) + "\n"
    edited = gh_mod.call(cwd, "pr", "edit", str(pr["number"]), "--body", body, gh=gh, timeout=None)
    if edited.returncode:
        raise StepError(f"the PR's body could not be changed: {edited.stderr.strip()}")
    return f"PR #{pr['number']}: " + "; ".join(lines)


def close(env: Mapping[str, str], cwd: Path) -> str:
    """The run's task done, when the lane's record says the run's change landed and its rollout is healthy (or the
    project ships nothing). A run with no task has nothing to close."""
    run = runlog.get(env.get("FACTORY_RUN", ""))
    if run is not None and not run.on("task"):
        return "the run has no task: nothing to close"
    run, _, _, tracker = context(env, cwd)
    key = run.on("task")
    ready = (rollouts.HEALTHY, rollouts.NONE)
    landed = next((e for e in lane_queue.entries(run.project)
                   if e.by == run.id and e.state == lane_queue.LANDED and e.rollout_state in ready), None)
    if landed is None:
        raise StepError(f"the lane has not landed this run's change with a healthy rollout: {key} stays open")
    try:
        task = tracker.get(key)
        if task.status != "done":  # a rerun of this step finds it closed
            task = tracker.update(key, Change({"status": "done"}))
        record(run, tracker, task, env)
    except TrackerError as e:  # the change is on the default branch: whatever the tracker says is not its fault
        raise WorldError(f"#{landed.pr} landed, but {key} could not be closed ({e}): the step runs again") from None
    how = "its rollout healthy" if landed.rollout_state == rollouts.HEALTHY else "the project ships nothing"
    return f"{task.key} {task.title}: done (#{landed.pr} landed as {landed.landed[:10]}, {how})"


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
    cfg = config_mod.governing(root, run.project, run.id)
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
    rows, unread = designscope.open_prs(cwd, gh)
    if unread:
        return f"(could not be read: {unread})"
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
STEPS = {"apply": apply, "start": start, "scope": scope, "approved": approved, "name-in-pr": name_in_pr,
         "file-tasks": file_tasks, "close": close, "move-check": move_check,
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
    except WorldError as e:
        print(f"factory task step {name}: {e}", file=sys.stderr)
        return TEMPFAIL
    except (StepError, TrackerError) as e:
        print(f"factory task step {name}: {e}", file=sys.stderr)
        return 1

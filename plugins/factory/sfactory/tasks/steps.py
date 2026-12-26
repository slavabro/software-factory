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
    file-tasks   every task the run's steps kept (KEPT_TASKS: the review's bar, an agent's), each filed once, outside
                 the agent's box: the one path a task left for later takes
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
from typing import Any

from .. import config as config_mod
from .. import board, designcheck, designscope, outputs, runlog, targets
from .. import practices as practices_mod
from ..engine import checkout_of
from ..look import spec as look_spec
from ..merge import queue as lane_queue
from ..merge import rollouts
from ..causes import TEMPFAIL
from . import intake
from .model import CHANGEABLE, MOVES, PRIORITIES, STATUS_WORDS, Change, Draft, Task, draft_problems, move_problems
from .port import NotFound, Tracker, TrackerError, open_tracker
from .settings import SettingsError, TaskSettings, load
from .store import TaskStore



class StepError(Exception):
    """The step can't do its work; the message says why (the step fails with it)."""


class NoTracker(StepError):
    """The project keeps its tasks in no tracker: a run's task, if it names one, is no tracker's."""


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
        raise NoTracker(f"{run.project} has no {cfg.sdlc.dir}/tasks.toml on {cfg.default_branch}: no tracker")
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


def record(run: runlog.Run, tracker: Tracker, task: Task | list[Task], env: Mapping[str, str]) -> list[dict[str, Any]]:
    """The task (or tasks) as the tracker returned it, into the projection now; their events left for the runner to
    deliver, all in the step's one result file (when it runs as a step), and returned."""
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
    return events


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


NO_TASK_DESIGN = "not a task's design: nothing to check"
DESIGN_CHECK = "design-check.md"  # what the design's check found, kept with the step that wrote the design


def principle_ids(cfg: config_mod.Config) -> list[str]:
    """The rules every design answers under `## Principles`: the `principles` practice's digest ids."""
    found = practices_mod.all_practices(cfg)[0].get("principles")
    return [rule for rule, _ in found.digest] if found else []


def scope(env: Mapping[str, str], cwd: Path) -> str:
    """The task's design holds, after every step that writes it (the design blocks' `after`): it is there, its looks
    are declared and cited right (look/spec.py, in the words `factory look` gives), its Files table and `## Scope` hold
    (designscope.read), its shape holds (designcheck: sections, status line, principles, the files the checklist and
    code examples change), a design whose files make a page (designscope.pages) declares a look, and the tasks it is
    blocked by are links on the task: added to its `blocked_by` through the tracker, none taken away. A run on no
    task, or in a project whose tasks live in no tracker, has no task's design: nothing to check. Writes no result;
    keeps what the shape check found (`design-check.md`, with the paths named but not in scope) in the step's folder."""
    run_id = env.get("FACTORY_RUN", "")
    found_run = runlog.get(run_id) if run_id else None
    if found_run is not None and not found_run.on("task"):
        return NO_TASK_DESIGN
    try:
        run, root, settings, tracker = context(env, cwd)
    except NoTracker:
        return NO_TASK_DESIGN
    key = run.on("task")
    task = tracker.get(key)
    path = board.find_design(cwd, settings.designs, task)
    if not path:
        raise StepError(f"task {key} has no design file ({settings.designs})")
    text = (cwd / path).read_text()
    cfg = config_mod.governing(root, run.project, run.id)
    looks, problems = look_spec.read(text, cfg.look)
    if problems:
        raise StepError(f"{path}: " + "; ".join(problems))
    found, problems = designscope.read(text, strict=True)  # a design written now: the table owns its files
    if found is None:
        raise StepError(f"{path}: " + "; ".join(problems))
    shape = designcheck.check(text, found.files, principle_ids(cfg))
    if out := env.get("FACTORY_OUT"):  # kept beside the step's work: the run's page, its API and CLI show it
        (Path(out) / DESIGN_CHECK).write_text(designcheck.said(shape, len(found.files)))
    if shape.problems:
        raise StepError(f"{path}: " + "; ".join(shape.problems))
    if (shown := designscope.pages(cfg, found.files)) and not looks:
        raise StepError(f"{path}: `## Scope` changes page code ({', '.join(shown)}) and the design declares no look: "
                        "add a `## Looks` section with a [[look]] for each page it changes (`id`, `page` on the served "
                        "app), cite each as `look:ID` in an acceptance criterion, and check it with "
                        "`factory look --check DESIGN`")
    new = [b for b in found.blocked_by if b not in task.blocked_by]
    if key in new:
        raise StepError(f"{path}: `## Scope` names {key} in `blocked_by`, the task itself")
    said = f"{len(found.files)} files declared" + (
        f"; named, not in scope: {', '.join(shape.named)}" if shape.named else "")
    if new:
        task = tracker.update(key, Change({"blocked_by": (*task.blocked_by, *new)}))
        TaskStore().apply(run.project, tracker.where(), [task])
        said += f"; {key} is now blocked by " + ", ".join(task.blocked_by)
    return said


def review_files(env: Mapping[str, str], cwd: Path) -> str:
    """REVIEW.md's file lists, drawn from the design's Files table (designscope.review_lists) after every step that
    writes the design, so the person approving reads the files the build will change and no agent's copy of them. The
    step's commit holds the change. Nothing to draw for a run on no task's design, a design with no REVIEW.md yet, or
    a Files table with problems (the design's check names them). Writes no result."""
    run_id = env.get("FACTORY_RUN", "")
    found_run = runlog.get(run_id) if run_id else None
    if found_run is not None and not found_run.on("task"):
        return NO_TASK_DESIGN
    try:
        run, root, settings, tracker = context(env, cwd)
    except NoTracker:
        return NO_TASK_DESIGN
    path = board.find_design(cwd, settings.designs, tracker.get(run.on("task")))
    review = (cwd / path).parent / "REVIEW.md" if path else None
    if review is None or not review.is_file():
        return "no REVIEW.md beside the design yet"
    rows, problems = designscope.table((cwd / path).read_text())
    if problems:
        return "the Files table has problems (the design's check names them): REVIEW.md left as it is"
    drawn = designscope.with_lists(review.read_text(), designscope.review_lists(rows))
    if drawn != review.read_text():
        review.write_text(drawn)
    return f"REVIEW.md lists the Files table's {len(rows)} files"


REVIEW_KEPT = ("review.json", "flags.json")  # what the design review keeps: its typed findings, the red flags it named


def _review_kept(review: Path, flags: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The design review's findings and red flags, as it kept them. The report is code's (`factory lenses --report`);
    what the review adds is checked here: each finding marked `applied` (true or false) by its id, and `flags.json`
    naming only the triage's red flags (dispatch.FLAGS), each with why. StepError says what is out of shape."""
    from .. import dispatch, lenses

    problems: list[str] = []
    report, why = lenses.read_report(review)
    if report is None:
        raise StepError(why)
    findings = [f for f in report.get("findings", []) if isinstance(f, dict)]
    problems += [f"finding {f.get('id', n)} ({f.get('place', '')}): set `applied` to true or false in "
                 f"{review.name}, and `why` when false" for n, f in enumerate(findings, 1)
                 if not isinstance(f.get("applied"), bool)]
    said, why = lenses.read_report(flags)
    if said is None:
        raise StepError(why)
    named = said.get("flags")
    if not isinstance(named, list) or not all(isinstance(f, dict) for f in named):
        problems.append("`flags` is a list of objects, each a `flag` and its `why`")
        named = []
    for item in named:
        if item.get("flag") not in dispatch.FLAGS:
            problems.append(f"`{item.get('flag')}` is not a red flag ({', '.join(dispatch.FLAGS)})")
        elif not (isinstance(item.get("why"), str) and item["why"].strip()):
            problems.append(f"red flag `{item['flag']}`: `why` says how the design has it")
    if problems:
        raise StepError(f"{review.parent}: " + "; ".join(problems))
    return findings, named


def review_kept(env: Mapping[str, str], cwd: Path) -> str:
    """The design review's check: what it keeps for the rule after it (`design-unasked`) is there and in shape, and
    its report is the one code builds from the lenses' answers with only the review's marks added (the agent ran
    `factory lenses --report` once, to apply what it found; this compares, so nothing runs it twice). Writes no
    result."""
    from .. import lenses

    out = Path(env.get("FACTORY_OUT", "."))
    review, flags_file = (out / name for name in REVIEW_KEPT)
    if (out / lenses.PLAN).is_file():
        try:
            built = lenses.build_report(config_mod.load(cwd), out, save=False)
        except ValueError as e:
            raise StepError(f"the review is not done: {e}") from None
        if lenses.read_report(review)[0] != built:
            raise StepError(f"{review.name} is not the report `factory lenses --report {out}` builds from the lenses' "
                            "answers: build it again, then mark each finding by its id (`applied`, and `why` when not)")
    findings, flags = _review_kept(review, flags_file)
    return f"{len(findings)} findings, {len(flags)} red flags kept"


def design_unasked(env: Mapping[str, str], cwd: Path) -> str:
    """After the design review: may the design be built unseen? Only when no blocking finding is left unapplied and no
    red flag applies to the design as it now reads (the review names the flags; this rule decides). Keeps `auto-ok.md`
    with the reason when it may, which the approval's `preapproved` reads together with the run's data; otherwise keeps
    nothing, and the person is asked."""
    findings, flags = _review_kept(Path(env.get("FACTORY_IN_REVIEW", "")), Path(env.get("FACTORY_IN_FLAGS", "")))
    left = [f for f in findings if f.get("severity") == "blocking" and not f.get("applied")]
    reasons = ([f"a blocking finding is left: {f['place']}: {f['finding']}" for f in left]
               + [f"red flag {f['flag']}: {f['why']}" for f in flags])
    if reasons:
        said = "the person sees the design: " + "; ".join(reasons)
    else:
        said = "it may be built unseen: no blocking finding is left and no red flag applies"
        (Path(env.get("FACTORY_OUT", ".")) / "auto-ok.md").write_text(said + "\n")
    _result(env, {"summary": said})
    return said


def widened(env: Mapping[str, str], cwd: Path) -> str:
    """After the build: the rules files the design's Files table lists now and the approved design did not (the build
    found it needs them, and the guard holds them until a person approves). Reports `widened`, naming them: the flow
    takes the run back to the design approval, and the build goes on once the person approves the wider scope. A
    file that is no rule needs no approval, so it is not named."""
    run, root, settings, tracker = context(env, cwd)
    key = run.on("task")
    if not key:
        raise StepError("the run has no task")
    path = board.find_design(cwd, settings.designs, tracker.get(key))
    if not path:
        raise StepError(f"task {key} has no design file ({settings.designs})")
    found, problems = designscope.read((cwd / path).read_text())
    if found is None:
        raise StepError(f"{path}: " + "; ".join(problems))
    cfg = config_mod.governing(root, run.project, run.id)
    opened = designscope.allowed(run.id, cwd, cfg.default_branch)
    new = [f for f in designscope.rules(cfg, found.files) if f not in opened]
    if not new:
        said = "the build stayed within the approved scope"
        _result(env, {"summary": said})
        return said
    named = ", ".join(f"`{f}`" for f in new)
    said = (f"the design's Files table now lists {named}, which the approved design did not: the person approves the wider "
            "scope, then the build writes " + ("it" if len(new) == 1 else "them") + " and what depends on "
            + ("it" if len(new) == 1 else "them") + "; the rest of its last attempt stands")
    _result(env, {"summary": said, "outcome": "widened"})
    return said


def _result(env: Mapping[str, str], result: Mapping[str, str]) -> None:
    if path := env.get("FACTORY_RESULT"):
        Path(path).write_text(json.dumps(dict(result)))


KEPT_TASKS = "tasks.json"  # what a step leaves for later: {"tasks": [{"title", "body", "priority"?}]}


def read_kept(path: Path) -> list[Draft]:
    """The tasks a step kept, as drafts; StepError naming the file when it is not of the shape."""
    try:
        found = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise StepError(f"{path}: not JSON ({str(e)[:200]})") from None
    items = found.get("tasks") if isinstance(found, dict) else None
    if not isinstance(items, list):
        raise StepError(f'{path}: {{"tasks": [{{"title", "body", "priority"}}, …]}}')
    drafts = []
    for n, item in enumerate(items, 1):
        title = item.get("title") if isinstance(item, dict) else None
        if not isinstance(title, str) or not title.strip():
            raise StepError(f"{path}: task #{n} has no title")
        draft = Draft(title=title.strip(), body=str(item.get("body") or "").strip(),
                      priority=str(item.get("priority") or ""))
        if problems := draft_problems(draft):
            raise StepError(f"{path}: task #{n}: " + "; ".join(problems))
        drafts.append(draft)
    return drafts


def kept_files(run: runlog.Run) -> list[Path]:
    """Each step's KEPT_TASKS as its latest attempt kept it, in the order the steps ran: a later round of a step
    replaces what its earlier round kept."""
    latest: dict[str, Path] = {}
    for o in runlog.outputs(run.id):
        if any(k.get("name") == KEPT_TASKS and k.get("bytes") for k in o.get("kept") or []):
            latest.pop(o["step"], None)
            latest[o["step"]] = outputs.folder(run.id, o["step"], o["attempt"]) / KEPT_TASKS
    return list(latest.values())


FILED = "filed:"  # a task's marker when a run filed it: FILED<run>:<its title's slug> (`_file`)
LEFT = "Left by the review of"  # the title of what a run's review left for later
BAR = "The bar: "  # the title of a reason the person gave for sending work back (practice-principles, "The habit")
BAR_TWICE = "P1"  # the priority of a bar reason given again: twice is the bar ("The habit")


def first_subject(cfg: config_mod.Config, run: runlog.Run) -> targets.Subject | None:
    """The work a run's subject came from: a task a run filed (its marker names that run) came from that run's subject,
    and so on back to one no run filed. None when the subject cannot be read."""
    found = targets.found(cfg, run.target, run.subject)
    seen = {run.id}
    while found is not None and (marker := found.fields.get("marker", "")).startswith(FILED):
        origin = runlog.get(marker.removeprefix(FILED).split(":", 1)[0])
        if origin is None or origin.id in seen:
            break
        seen.add(origin.id)
        found = targets.found(cfg, origin.target, origin.subject) or found
    return found


def left_title(cfg: config_mod.Config, run: runlog.Run) -> str:
    """The title of what the run's review left for later: the work it came from by its own title (`first_subject`: a
    leftover of a leftover is never named by prefixing again) and the run's subject as shown, which it was left by."""
    shown = targets.naming(cfg, run.target, run.subject)[0]
    first = first_subject(cfg, run)
    named = " ".join(p for p in (first.title if first else "", f"({shown})" if shown and first else shown) if p)
    return f"{LEFT} {named or f'run {run.id}'}"


def file_tasks(env: Mapping[str, str], cwd: Path) -> str:
    """The file-tasks step: every task the run's steps kept, filed (`file_kept`). Filing that fails fails the step."""
    run = runlog.get(env.get("FACTORY_RUN", ""))
    if run is None:
        raise StepError("this runs inside a flow run (no FACTORY_RUN)")
    return _file(run, env, cwd)[0]


def file_kept(run: runlog.Run, cwd: Path) -> list[dict[str, Any]]:
    """What the run's steps kept and no step filed, filed as its end does it (flow.close): the events of what it filed.
    StepError says what failed to file and where it is kept."""
    return _file(run, {"FACTORY_RUN": run.id}, cwd)[1]


def _file(run: runlog.Run, env: Mapping[str, str], cwd: Path) -> tuple[str, list[dict[str, Any]]]:
    """Every task the run's steps kept (`kept_files`), filed: the one path a task left for later takes. A step keeps
    its tasks typed, in KEPT_TASKS, because an agent's box cannot write the task store; this, outside it, files
    them. Each is filed once in the run (its marker: the run and its title), and a later round that keeps it again with
    another body changes the body of the one filed. A task an open one already has the title of is not filed again:
    the open one takes the higher of the two priorities (a reason given twice is raised). Filing that fails says where
    the tasks are kept (StepError); what was filed before is recorded. Returns what it says and the events."""
    paths = kept_files(run)
    kept = [(path, read_kept(path)) for path in paths]
    if not any(drafts for _, drafts in kept):
        return "nothing to file", []
    _, _, _, tracker = context(env, cwd)
    made: list[Task] = []
    try:
        known = list(tracker.tasks())
        mine = {t.marker: t for t in known if t.marker}
        open_ = {t.title.strip().lower(): t for t in known if not t.is_closed}
        for _, drafts in kept:
            for draft in drafts:
                marker = f"{FILED}{run.id}:" + re.sub(r"[^a-z0-9]+", "-", draft.title.lower()).strip("-")
                if (task := mine.get(marker)) is not None:
                    if task.body.strip() != draft.body:  # a later round: the task holds what is left now
                        made.append(tracker.update(task.key, Change({"body": draft.body})))
                elif (task := open_.get(draft.title.lower())) is not None:
                    if draft.priority and (task.priority not in PRIORITIES
                                           or PRIORITIES.index(draft.priority) < PRIORITIES.index(task.priority)):
                        made.append(tracker.update(task.key, Change({"priority": draft.priority})))
                else:
                    task = tracker.create(Draft(title=draft.title, body=draft.body, priority=draft.priority,
                                                marker=marker))
                    mine[marker] = open_[draft.title.lower()] = task
                    made.append(task)
    except TrackerError as e:
        if made:  # what was filed before the failure is in the tracker: the projection shows it too
            record(run, tracker, made, env)
        raise StepError(f"the tasks could not be filed ({e}); they are kept in {', '.join(map(str, paths))}") from None
    events = record(run, tracker, made, env) if made else []
    return "; ".join(f"{t.key} {t.title}" for t in made) or "nothing new to file", events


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


def close(env: Mapping[str, str], cwd: Path) -> str:
    """The run's task done, when the lane's record says the run's change landed and its rollout is healthy (or the
    project ships nothing). A run with no task has nothing to close."""
    run = runlog.get(env.get("FACTORY_RUN", ""))
    if run is not None and not run.on("task"):
        return "the run has no task: nothing to close"
    run, _, _, tracker = context(env, cwd)
    key = run.on("task")
    ready = (rollouts.HEALTHY, rollouts.NONE)
    landed = next(iter(lane_queue.entries(run.project, (lane_queue.LANDED,), by=run.id, rollout_in=ready)), None)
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
    done = migrate.run(tracker, entries, dry_run=dry_run, say=lines.append)  # paced as the tracker asks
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
    """The run, its tracker, its tasks, and the kinds and plans a new task may name. The tasks are the projection the
    feed keeps (tasks/store.py), not the whole tracker read again per draft; a project whose feed has not read this
    tracker yet is read once here, and the projection keeps it: only when the feed's own next read would be its first
    (engine/feedkinds.py), whose moves are a baseline that fires no event, so no `task.*` event is lost."""
    run, root, _, tracker = context(env, cwd)
    cfg = config_mod.governing(root, run.project, run.id)
    try:
        kinds, buckets = ([v for v, _ in targets.CHOICE_BY_OF[of].options(cfg, "")] for of in ("kinds", "buckets"))
    except targets.TargetError as e:
        raise StepError(str(e)) from None
    store = TaskStore()
    feed = store.feed(run.project)
    if feed is None or feed.source != tracker.where() or not feed.read_at:
        store.apply(run.project, tracker.where(), tracker.tasks(), full=True, buckets=tracker.buckets())
    return run, tracker, store.tasks(run.project), kinds, buckets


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


def _images(kept: str) -> tuple[list[tuple[str, str]], list[str]]:
    """The images the run was started with (the action's `images`): (name, path) of the files that still exist, and the
    names of those that are gone (a failed run run again finds its images forgotten when it closed: the draft says so)."""
    try:
        got = json.loads(kept) if kept else []
    except ValueError:
        return [], []
    named = [i for i in got if isinstance(i, dict) and "name" in i and isinstance(i.get("path"), str)] \
        if isinstance(got, list) else []
    here = [(str(i["name"]), str(i["path"])) for i in named if Path(i["path"]).is_file()]
    return here, [str(i["name"]) for i in named if not Path(i["path"]).is_file()]


def intake_context(env: Mapping[str, str], cwd: Path, gh: str = "gh") -> str:
    ask = data(env).get("ask", "").strip()
    if not ask:
        raise StepError("say what the task is (the action's input `ask`)")
    run, _, tasks, kinds, buckets = _choices(env, cwd)
    waiting = [r.data.get("ask", "") for r in runlog.open_runs()
               if r.project == run.project and r.process == run.process and r.id != run.id]
    shown, gone = _images(data(env).get("images", ""))
    text = intake.backlog_text(ask, tasks, kinds, buckets, _open_prs(cwd, gh), waiting, shown, gone)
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


STEPS = {"apply": apply, "start": start, "scope": scope, "widened": widened, "review-files": review_files,
         "review-kept": review_kept, "design-unasked": design_unasked, "approved": approved, "file-tasks": file_tasks,
         "close": close, "move-check": move_check, "move": move, "intake-context": intake_context,
         "intake-check": intake_check, "intake-create": intake_create}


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

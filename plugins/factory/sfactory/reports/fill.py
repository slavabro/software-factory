"""The engine's blocks of a report, built from the run that just changed. Nothing here searches: the engine calls `refresh` with
the run whose record changed, the blocks come from that run and the project as committed, and the step times a step is compared
with are those of the runs of its flow that started before it, in the record's window (`usual_of`), so the same events always
make the same report.

`engine_blocks` is pure (values in, blocks out). `refresh` is the engine's write, after every change to a run. A report is per
subject; only one run is open on a subject at a time, so the run that changed is the newest, and `runs` lists them by the order
the events came in. It states facts, and which of them are unusual (a step slower than its usual): no more.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import board, flow as flow_mod, org, runlog
from .. import engine as install
from ..tasks.store import TaskStore
from ..ui import fmt
from . import model, text

RESULT_STATE = {"ok": "done", "failed": "failed", "interrupted": "interrupted", "stopped": "stopped", "cancelled": "cancelled",
                "budget": "over", "refused": "failed", "timeout": "failed"}
ENDED_WORDS = {"done": "Done", "interrupted": "Interrupted", "stopped": "Stopped", "cancelled": "Cancelled", "over": "Stopped at its cost limit"}


def usual_of(run: Any) -> Callable[[str], fmt.Spread | None]:
    """What each step of the run's flow usually takes, in minutes (fmt.spread: none from fewer than four): its passed
    attempts in the runs of the flow that started before this one, as far back as the record keeps (engine.toml
    `retention_days`). Read once, from the run store; the same run always gets the same usuals."""
    before = runlog.parse_ts(run.started)
    if before is None:
        return lambda step: None
    since = before - dt.timedelta(days=install.shared().retention_days)
    times = runlog.step_times(run.project, run.process, since, before)
    usual = {step: fmt.spread([t / fmt.MINUTE for t in took]) for step, took in times.items()}
    return lambda step: usual.get(step)


def _minutes(start: dt.datetime, end: dt.datetime) -> float:
    return max((end - start).total_seconds() / fmt.MINUTE, 0.0)


def _say(minutes: float | None) -> str:
    return "no usual yet" if minutes is None else text.minutes(minutes)


def engine_blocks(run: Any, usual_of: Callable[[str], fmt.Spread | None], info: Any | None, names: dict[str, str],
                  hooks: list[dict[str, Any]], task: Any | None, now: dt.datetime) -> dict[str, Any]:
    """The blocks the engine owns, for `run`. `usual_of` gives a step's usual (or None), `info` is the flow as the board knows it
    (stages, step kinds), `names` the step ids to the words a person knows them by, `hooks` the run's checks. A block with
    nothing to say is None."""
    steps = run.steps
    name = lambda step: names.get(step, step)  # noqa: E731
    blocks: dict[str, Any] = {}
    open_step = run.open_step
    states: list[dict[str, str]] = []
    if run.ended:
        word = RESULT_STATE.get(run.result or "", "unknown")
        failed_at = next((r for r in reversed(steps) if r.result == "failed"), None)
        text = f"Failed at {name(failed_at.step)}" if word == "failed" and failed_at else ENDED_WORDS.get(word, (run.result or "Ended").capitalize())
        states.append({"word": word, "text": text})
    elif open_step and info and info.kinds.get(open_step.step) == "human":
        states.append({"word": "waiting", "text": f"Needs you: {name(open_step.step)}"})
    else:
        states.append({"word": "running", "text": f"Running: {name(open_step.step)}" if open_step else "Running"})
    if task is not None and task.status in ("done", "dropped"):
        states.append({"word": "done" if task.status == "done" else "cancelled", "text": "The task is " + ("done" if task.status == "done" else "dropped")})
    blocks["states"] = states

    if info is not None and info.stages:
        last = steps[-1].step if steps else ""
        failed = bool(run.ended and run.result == "failed")
        blocks["stages"] = {"items": [n for n, _ in info.stages], "at": info.stage_of(last) if last else 0, "failed": failed,
                            "note": f"step {name(next((r.step for r in reversed(steps) if r.result == 'failed'), last))}" if failed else ""}
    else:
        blocks["stages"] = None

    t0 = runlog.parse_ts(run.started) or (runlog.parse_ts(steps[0].begun) if steps else None)
    rows, total = [], 0.0
    for row in steps:
        begun, ended = runlog.parse_ts(row.begun), runlog.parse_ts(row.ended) or now
        if begun is None or t0 is None:
            continue
        start, duration = _minutes(t0, begun), _minutes(begun, ended)
        human = row.person or bool(info and info.kinds.get(row.step) == "human")
        u = None if human else usual_of(row.step)
        flag = "you" if human else ""
        if u is not None and u.outside(duration):
            flag = "slow"
        rows.append({"step": name(row.step) + (f" (attempt {row.attempt})" if row.attempt > 1 else ""), "start": round(start, 2),
                     "duration": round(duration, 2), "usual": round(u.median, 2) if u is not None else None, "flag": flag})
        total = max(total, start + duration)
    if rows:
        slow = next((r for r in rows if r["flag"] == "slow"), None)
        blocks["timeline"] = {
            "claim": (f"{slow['step']} took {_say(slow['duration'])} against a usual {_say(slow['usual'])}" if slow
                      else f"{len(rows)} step{'s' if len(rows) != 1 else ''} in {_say(total)}"),
            "usual_note": "Black tick: that step's usual, the median of its earlier runs; slow is past how far they stray. “no usual yet” means fewer than four.",
            "total": round(max(total, 0.1), 2), "rows": rows}
    else:
        blocks["timeline"] = None

    finished = [r for r in steps if r.ended]
    ok = sum(1 for r in finished if r.result in ("ok", "approved"))
    bad = sum(1 for r in finished if r.result in ("failed", "interrupted", "rejected"))
    bars = [{"label": "Steps that passed", "ok": ok, "bad": bad, "total": ok + bad, "note": f"{ok} of {ok + bad}"}] if ok + bad else []
    if hooks:
        passed = sum(1 for h in hooks if h.get("code") == 0)
        bars.append({"label": "Checks of the steps", "ok": passed, "bad": len(hooks) - passed, "total": len(hooks), "note": f"{passed} of {len(hooks)} passed"})
    blocks["proof"] = {"bars": bars} if bars else None
    blocks["details"] = [{"k": "Flow", "v": info.name if info else run.process}, {"k": "Run", "v": run.id},
                         {"k": "Started", "v": (run.started or "")[:16].replace("T", " ")}, {"k": "Started by", "v": run.who or run.trigger or "the factory"}]
    return blocks


def refresh(project: Any, run: Any) -> Path | None:
    """The engine's write: the report of the run's subject, from this run, after its record changed. None for a run with no subject."""
    kind, key = run.target, run.subject
    if not (kind and key and model.SUBJECT_KIND.fullmatch(kind) and model.SUBJECT_KEY.fullmatch(key)):
        return None
    path = model.path_of(run.project, kind, key)
    (path.parent / "_usual.json").unlink(missing_ok=True)  # the step times kept here before the run store gave them
    before = model.read(path) or {}
    known = before.get("runs", [])
    if run.id in known and known[0] != run.id:
        return path  # a late event of an older run never replaces the facts of the newest
    flows = board.flows_of(project, frozenset(d.id for d in org.load().departments))
    try:
        names = {e["id"]: e["name"] for e in flow_mod.plan(project, run.process)}
    except flow_mod.FlowError:
        names = {}
    task = TaskStore().get(run.project, key) if kind == "task" else None
    blocks = engine_blocks(run, usual_of(run), flows.get(run.process), names, runlog.checks(runlog.hooks(run.id)), task,
                           dt.datetime.now(dt.timezone.utc))
    blocks["runs"] = [run.id] + [r for r in before.get("runs", []) if r != run.id]  # the order the events came in, newest first
    model.set_blocks(path, blocks, create=(kind, key, task.title if task is not None else f"{kind.capitalize()} {key}"))
    return path

"""The engine's blocks of a report, built from the run that just changed. Nothing here searches: the engine calls `refresh` with
the run whose record changed, the blocks come from that run and the project as committed, and the step times a step is compared
with were recorded as earlier steps finished (`Usual`), so the same events always make the same report.

`engine_blocks` is pure (values in, blocks out). `refresh` is the engine's write, after every change to a run. A report is per
subject; only one run is open on a subject at a time, so the run that changed is the newest, and `runs` lists them by the order
the events came in. It states facts, and which of them are unusual (a step slower than its usual): no more.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import statistics
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import board, flow as flow_mod, org, runlog
from ..tasks.store import TaskStore
from . import model

USUAL_RUNS = 12  # how many of a step's last durations its usual is taken from
USUAL_MIN = 3  # fewer than this: there is no usual yet
SLOW_RATIO = 2.0  # a step is slow when it took this many times its usual...
SLOW_MARGIN = 1.0  # ...and at least this many minutes more
RESULT_STATE = {"ok": "done", "failed": "failed", "interrupted": "interrupted", "stopped": "stopped", "cancelled": "cancelled",
                "budget": "over", "refused": "failed", "timeout": "failed"}
ENDED_WORDS = {"done": "Done", "interrupted": "Interrupted", "stopped": "Stopped", "cancelled": "Cancelled", "over": "Stopped at its cost limit"}


class Usual:
    """What each step usually takes, kept per project as steps finish: `{process: {step: {"<run>:<seq>": minutes}}}`, the last
    USUAL_RUNS of each step. A step is recorded once (its key is the run and its place in the run), so recording it again, after a
    retry or a replay, changes nothing. The usual is the median once there are USUAL_MIN of them, else none: never 0."""

    def __init__(self, project: str) -> None:
        self.path = model.reports_dir(project) / "_usual.json"

    def _read(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def usual(self, process: str, step: str) -> float | None:
        seen = list(self._read().get(process, {}).get(step, {}).values())
        return round(statistics.median(seen), 2) if len(seen) >= USUAL_MIN else None

    def record(self, run: Any) -> None:
        """Remember how long each step this run passed took (a person's wait is not a step's time)."""
        passed = [r for r in run.steps if r.ended and r.result in ("ok", "approved") and not r.person]
        if not passed:
            return
        with model._locked(self.path):
            data = self._read()
            steps = data.setdefault(run.process, {})
            for row in passed:
                begun, ended = runlog.parse_ts(row.begun), runlog.parse_ts(row.ended)
                if begun is None or ended is None:
                    continue
                seen = steps.setdefault(row.step, {})
                seen.setdefault(f"{run.id}:{row.seq}", round(_minutes(begun, ended), 2))  # once: a repeat changes nothing
                for old in list(seen)[:-USUAL_RUNS]:
                    del seen[old]
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix="usual.", suffix=".tmp")
            with os.fdopen(fd, "w") as f:
                json.dump(data, f)
            os.replace(tmp, self.path)


def _minutes(start: dt.datetime, end: dt.datetime) -> float:
    return max((end - start).total_seconds() / 60, 0.0)


def _say(minutes: float | None) -> str:
    if minutes is None:
        return "no usual yet"
    seconds = round(minutes * 60)
    if seconds < 60:
        return f"{seconds} second{'' if seconds == 1 else 's'}"
    x = round(minutes, 1)
    return f"{x:g} minute{'' if x == 1 else 's'}"


def engine_blocks(run: Any, usual_of: Callable[[str], float | None], info: Any | None, names: dict[str, str],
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
        if u is not None and duration > SLOW_RATIO * u and duration - u >= SLOW_MARGIN:
            flag = "slow"
        rows.append({"step": name(row.step) + (f" (attempt {row.attempt})" if row.attempt > 1 else ""), "start": round(start, 2),
                     "duration": round(duration, 2), "usual": u, "flag": flag})
        total = max(total, start + duration)
    if rows:
        slow = next((r for r in rows if r["flag"] == "slow"), None)
        blocks["timeline"] = {
            "claim": (f"{slow['step']} took {_say(slow['duration'])} against a usual {_say(slow['usual'])}" if slow
                      else f"{len(rows)} step{'s' if len(rows) != 1 else ''} in {_say(total)}"),
            "usual_note": f"Black tick: that step's usual, the median of its last runs (at least {USUAL_MIN}). “no usual yet” means fewer than that.",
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
    blocks["proof"] = {"bars": bars, "facts": []} if bars else None
    blocks["details"] = [{"k": "Flow", "v": info.name if info else run.process}, {"k": "Run", "v": run.id},
                         {"k": "Started", "v": (run.started or "")[:16].replace("T", " ")}, {"k": "Started by", "v": run.who or run.trigger or "the factory"}]
    return blocks


def refresh(project: Any, run: Any) -> Path | None:
    """The engine's write: the report of the run's subject, from this run, after its record changed. None for a run with no subject."""
    kind, key = run.target, run.subject
    if not (kind and key and model.SUBJECT_KIND.fullmatch(kind) and model.SUBJECT_KEY.fullmatch(key)):
        return None
    usual = Usual(run.project)
    usual.record(run)  # every run's finished steps count towards a usual, whichever run is the newest
    path = model.path_of(run.project, kind, key)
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
    blocks = engine_blocks(run, lambda step: usual.usual(run.process, step), flows.get(run.process), names, runlog.hooks(run.id), task,
                           dt.datetime.now(dt.timezone.utc))
    blocks["runs"] = [run.id] + [r for r in before.get("runs", []) if r != run.id]  # the order the events came in, newest first
    model.set_blocks(path, "engine", blocks, create=(kind, key, task.title if task is not None else f"{kind.capitalize()} {key}"))
    return path

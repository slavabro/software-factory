"""Running a project's process step by step, the same way for every executor (docs/designs/flow-slice.md):

    plan(project, pid)                  the process's steps in order, each with its resolved settings and how it runs
    advance(project, run)               what the run does next, from what it has recorded (on_fail, human exits);
                                        the run's record in its PR kept up to date
    begin / end / execute / answer      record a step; the deterministic parts run here: an agent step's `before`
                                        and `after` actions, a script's commands
    close(project, run_id, result)      end the run: the one way every run ends, each part of an end done once
    spend(project, pid, records, runs)  tokens and cost per step: by recorded run first, by stage otherwise
    preview(project, pid, changes)      the process with settings changed (validated, nothing written), and each
                                        change with its old value
    apply(project, pid, changes)        the same, written through sdlc's one writer
    publish(cfg, pid, changes)          the same on a branch of origin's default branch, opened as one PR

The run itself lives in `runlog`; the settings and their meaning in `sdlc`. Nothing here keeps state of its own.
"""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import string
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import config as config_mod
from . import gh as gh_mod
from . import engine as engine_mod
from . import lenses
from . import agentsession, callflow, causes, closed, delivery, excerpt, flowstats, locks, outputs, runenv, runlog, runner, sdlc, sources, targets, templates
from .config import Config
from .merge import queue as lane_queue



class FlowError(ValueError):
    """A step that isn't the run's next, a kind the executor can't run, a setting that can't change."""


class Moved(Exception):
    """The run goes on in another engine workflow (`workflow`) than the one asking: a person's answer took it over
    (`answer`), so the one that drove it before moves nothing more and ends."""

    def __init__(self, run_id: str, workflow: str) -> None:
        super().__init__(f"run `{run_id}` goes on in workflow {workflow}")
        self.workflow = workflow


def _drives(run: runlog.Run, workflow: str) -> None:
    """Moved unless `workflow` is the engine's workflow the run's log names ("" asks for none: a session's run, or a
    run begun before workflows were named). Read under the run's lock (`_one`), as every take-over is written."""
    if workflow and run.workflow and run.workflow != workflow:
        raise Moved(run.id, run.workflow)


@contextlib.contextmanager
def driving(run_id: str, workflow: str) -> Iterator[runlog.Run]:
    """The run, as it is, while `workflow` is the engine's workflow that moves it (Moved once another took it over),
    under the run's lock: what is done to the run in the block, a take-over (`taking_over`) waits for."""
    with _one(run_id):
        run = _reload(run_id)
        _drives(run, workflow)
        yield run


@contextlib.contextmanager
def taking_over(run_id: str, workflow: str) -> Iterator[None]:
    """A change that takes the run over for the engine's `workflow` (a person's answer, a resume), made under the run's
    lock; once it is made, `workflow` is the run's, so the one that moved it before finds it gone on (Moved) at its
    next read, wait or clean-up (`driving`). A change refused (it raised) takes nothing over. "" takes nothing over."""
    with _one(run_id):
        yield
        if workflow:
            runlog.set_workflow(run_id, workflow)


# ---- the plan ------------------------------------------------------------------------------------------------------

def invoked(block: sdlc.Block) -> str:
    """The skill as a session invokes it: a factory skill under the plugin's name, a repo's own as is."""
    return f"factory:{block.skill}" if block.ref.startswith("factory:") and block.skill else block.skill


def _entry(project: sdlc.Project, step: dict[str, Any], group: str) -> dict[str, Any]:
    block = project.blocks.get(step.get("block", ""))
    if block is None:
        raise FlowError(f"step `{step.get('id')}`: block `{step.get('block')}` not found")
    values = sdlc.resolve(step, block, project.catalog)
    entry: dict[str, Any] = {
        "id": step["id"], "kind": block.kind, "block": block.ref, "role": block.role, "name": step.get("description") or (block.name if block.ref.startswith("repo:")
                                              else step["id"].rsplit(".", 1)[-1].replace("-", " ").capitalize()),
        "does": block.does, "group": group,
        "settings": {k: {"value": v, "from": src} for k, (v, src) in values.items()},
    }
    value = {k: v for k, (v, _) in values.items()}
    entry["face"] = sdlc.step_face(block, value)
    entry["touches"] = (f"{block.touches}: {value.get('env') or 'production'}" if block.touches == "deploy"
                        else sdlc.PRODUCTION if block.touches == sdlc.PRODUCTION else "")
    if block.production:  # the engine runs it itself, through the deploy record (engine/production.py)
        entry["production"] = block.production
    if step.get("when"):
        entry["when"] = step["when"]
    entry["side"] = step.get("side") is True  # entered only by a route (sdlc.following)
    entry["makes"] = list(value.get("makes", []))
    ways = [{k: ([v] if isinstance(v, str) else list(v)) for k, v in w.items()}
            for w in sdlc.requirement_ways(step.get("requires", {}))]
    entry["requires"] = {sdlc.ANY: ways} if sdlc.ANY in step.get("requires", {}) else (ways[0] if ways else {})
    entry["inputs"] = dict(value.get("inputs", {}))
    entry["takes"] = list(block.takes)
    if block.kind == "agent":
        # a model the step or its block names runs it on its own context in a session; without one it runs in
        # the conversation. The engine runs every step on the resolved model (the catalog's when none is named).
        own = values.get("model", (None, ""))[1] in ("step", "block")
        entry.update(skill=invoked(block), runs="subagent" if own else "conversation",
                     model=value.get("model", ""),
                     instructions=sdlc.with_guidance(project, block, value.get("instructions", "")),
                     guidance=sdlc.guidance_path(project, block), edits_rules=block.edits_rules,
                     read_only=block.read_only, merges_main=block.merges_main,
                     changes_code=block.changes_code,
                     before=value.get("before", []), after=value.get("after", []),
                     exits=dict(value.get("exits") or {}), resume=str(value.get("resume") or ""))
    elif block.kind == "script":
        commands = list(block.run) or list(getattr(project.cfg, block.run_from, None) or []) if block.run_from or block.run else []
        entry.update(commands=commands, run_from=block.run_from, on_fail=value.get("on_fail", "stop"), announce=value.get("announce", ""),
                     transient_exits=list(value.get("transient_exits", [])),
                     exits=dict(value.get("exits") or {}), outcomes=list(block.outcomes),
                     hands_over=list(block.hands_over), waits=list(block.waits))
    elif block.kind == "human":
        entry.update(asks=value.get("asks", "always"), exits=value.get("exits", {}), shows=value.get("shows", ""),
                     outcomes=[o for o in project.catalog.human_outcomes
                               if o != "revise" or "revise" in value.get("exits", {})],
                     trusted_since=value.get("trusted_since", ""),
                     binds=value.get("binds", "none"),
                     review=dict(value.get("review") or {}),
                     preapproved=dict(value.get("preapproved") or {}))
        entry["sees"] = sdlc.effective_review(project, entry)  # what it shows, with the project's defaults
    return entry


def plan(project: sdlc.Project, pid: str) -> list[dict[str, Any]]:
    """The steps in the order they run: calls expanded (callflow), a parallel step's steps one after another."""
    proc = project.processes.get(pid)
    if proc is None:
        raise FlowError(f"no process `{pid}` in {project.dir / 'processes'}")
    made = callflow.expand(project, pid, proc)
    if made.problems:
        raise FlowError("; ".join(made.problems))
    out = []
    for step in made.steps:
        if "steps" in step:
            out += [_entry(project, sub, step["id"]) for sub in step.get("steps", [])]
        else:
            out.append(_entry(project, step, ""))
    for entry in out:
        origin = made.origins[entry["id"]]
        entry["home"] = (origin.flow, origin.step)
        entry["calls"] = origin.calls  # () for the flow's own steps
        # D-8: a trusted step that lost its trust asks again; the trust a step lost is in a project's run log (the
        # library has none)
        if entry["kind"] == "human" and entry.get("trusted_since") and project.cfg.project:
            lost = runlog.trust_lost(project.cfg.project, *entry["home"])
            entry["trust_lost"] = lost if lost and lost["at"][:10] >= str(entry["trusted_since"]) else None
    return out


def session_problems(entries: list[dict[str, Any]]) -> list[str]:
    """What a developer's session can't run: a script that announces an event (the engine delivers events), or one
    that changes production (the engine runs it, through the deploy record)."""
    return [f"step `{e['id']}`: it announces `{e['announce']}`, and only the engine delivers events" for e in entries
            if e.get("announce")] + [
        f"step `{e['id']}`: it changes production, and only the engine does that" for e in entries
        if e.get("production")]


IN_FLOW = config_mod.FLOW_RUN  # set in every flow step's environment (its commands, actions and agent): the run's id


def inside_step() -> str:
    """The run whose step this process runs in ("" outside any): a flow step may neither answer a decision nor act
    on production, so the CLIs refuse both while the variable is there at all, even empty (clearing it is no way
    out). A command run by hand is outside any step."""
    if IN_FLOW not in os.environ:
        return ""
    return os.environ[IN_FLOW] or "unnamed"


def production_refusal(run: runlog.Run, kinds: dict[str, str]) -> str:
    """Why a production step may not run in this run, in words; "" when it may. It runs only in a run a person
    started by hand (trigger manual, a person's token or face), or once a person approved a human step of the run
    (the step row says a person answered: a self-approval, asks never or a trusted step, and a script's token are
    no person's yes). `kinds`: each step's kind, by id."""
    if run.trigger == "manual" and run.person:
        return ""
    if any(kinds.get(s.step) == "human" and s.result == "approved" and s.person and not s.auto for s in run.steps):
        return ""
    started = ("a script's token started this run" if run.trigger == "manual"
               else f"{'an event' if run.trigger == 'event' else 'a schedule'} started this run, not a person")
    return (f"it changes production, and {started}; it runs only in a run a person started, or after a person "
            "approved a step of it")


# ---- what runs next ------------------------------------------------------------------------------------------------

def _how(entry: dict[str, Any]) -> str:
    if entry["kind"] == "agent":
        return entry["runs"]
    return {"script": "exec", "human": "ask"}[entry["kind"]]


def _following(by: dict[str, dict[str, Any]], order: list[str], step: str) -> str | None:
    """The step a pass falls through to: the next, past the side steps from a step of the normal pass."""
    return sdlc.following(order, {i for i in order if by[i].get("side")}, step)


def _first(by: dict[str, dict[str, Any]], order: list[str]) -> str | tuple[str, str]:
    """Where a run starts: the first step of the normal pass (a side step is entered only by a route)."""
    return next((i for i in order if not by[i].get("side")), ("end", "ok"))


def _after(run: runlog.Run, by: dict[str, dict[str, Any]], order: list[str]) -> str | tuple[str, str]:
    """The step after the run's last ended step, or ("end", result). One table (`exits`) routes a person's answer, an
    agent's `ok` and a script's `ok` or the word its block reports, passed or failed; `on_fail` routes any other failure
    of a script. Nothing here counts tries: a failure whose cause the step already had in this run went to a person
    before its row ended (`_failed_again`) (`sdlc.back_notes` says when a way back has none)."""
    last = run.steps[-1]
    entry = by.get(last.step)
    if entry is None and (runlog.resumed(last.cause) or last.cause == runlog.ENGINE
                          or run.executor == "engine" and last.result in ("ok", "skipped")):
        # a resumed run reads the flow as merged now, which no longer has the step it stopped after: there is nothing
        # to run again, so it goes on from the last step done that the flow still has
        kept = next((s for s in reversed(run.steps) if s.step in by), None)
        if kept is None:
            return _first(by, order)
        last, entry = kept, by[kept.step]
    if entry is None:
        return ("end", "failed")  # the process changed under the run
    result, kind = last.result or "", entry["kind"]
    if runlog.resumed(last.cause):  # a person resumed a run the machine's sleep cut short: that step runs again
        return last.step
    if result == "interrupted":  # the machine slept, not the step: it runs again. Only a sleep the OS recorded within
        # the attempt ends it so, and the next attempt begins after that sleep: each is a new cause, never one seen before
        return last.step
    if result == "skipped":  # its `when` wasn't set: the run goes on
        return _following(by, order, last.step) or ("end", "ok")
    if last.cause == runlog.ENGINE:  # a resumed run: the step the engine failed under runs again
        return last.step
    routes = entry.get("exits") or {}
    if kind == "human":
        return _go(by, order, last.step, routes.get(result, "next" if result == "approved" else "end"),
                   "ok" if result == "approved" else result)
    if result == "ok":
        if last.cause and last.cause in routes:  # a word an ok step reports: the table says where
            return _go(by, order, last.step, routes[last.cause], "ok")
        return _go(by, order, last.step, routes.get("ok", "next"), "ok")
    if last.cause == runlog.WORLD:  # the world failed, not the change: the same step again, never back to earlier work
        return last.step
    if kind == "script" and last.cause and last.cause in routes:  # a word the block reports: the table says where
        return _go(by, order, last.step, routes[last.cause], "failed")
    if kind == "script":
        on_fail = entry.get("on_fail", "stop")
        if isinstance(on_fail, dict):
            return str(on_fail["back_to"])
        if on_fail == "continue":
            return _following(by, order, last.step) or ("end", "ok")
    return ("end", "failed")


def _runs_again(entry: dict[str, Any], cls: str) -> bool:
    """Whether a failure of this cause runs work again (the same step, or a step it goes back to): the world's always;
    the change's in a script whose `on_fail` goes back; a word its `exits` route to a step. Only such a failure can
    come again in the run."""
    target = (entry.get("exits") or {}).get(cls) if cls not in (runlog.WORLD, runlog.CHANGE) else None
    return cls == runlog.WORLD or (cls == runlog.CHANGE and entry["kind"] == "script"
                                   and isinstance(entry.get("on_fail"), dict)) or target not in (None, "end")


# What an agent step's own session is told when it goes on after the world failed it (flow_next, `after_world`)
WORLD_GO_ON = ("Your session was stopped by a failure outside the change (the machine slept, a network, the engine), "
               "not by your work. Go on with the step from where you stopped.")
SLEPT_GO_ON = ("Your session was cut off while the machine slept, not by your work. Go on with the step from where you "
               "stopped.")


# ---- the one rule for trying again: once per cause -------------------------------------------------------------------

# What differs between two tries of the same failure and is not the failure: a clock time, a temporary path, a random id
# (a UUID), a memory address, a number on its own or with its unit (a count, a pid, a duration: 3.2s, 12ms). An
# identifier with digits in it (test_3, v1.4) stays. The state a failure was against (main moved: a new conflict) is no
# word to guess at, since a commit can read as a number: the step says it as a fact (outputs.read_facts), which
# `cause_key` keeps as it is.
_VOLATILE = re.compile(r"\d{4}-\d\d-\d\d[T ][\d:.]+(?:Z|[+-]\d\d:?\d\d)?"
                       r"|(?:/private)?/(?:tmp|var/folders)/\S*"
                       r"|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"
                       r"|\b0x[0-9a-f]+\b"
                       r"|(?<![\w.])\d+(?:\.\d+)?(?:[a-zµ]{1,2})?(?![\w])", re.I)


def normal(text: str) -> str:
    """A failure's words with what differs between two tries of the same failure masked (`_VOLATILE`), each line
    trimmed and blank ones dropped: two tries that failed alike read alike, and two that failed apart do not."""
    lines = (_VOLATILE.sub("#", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def failure_cause(results: list[dict[str, Any]], problem: str = "", declared: str = "") -> str:
    """What failed, as two tries are told apart (`cause_key`): the step's own words for it when its command declared
    them (its result file's `cause`), else the blocking action that failed, its exit and the whole of what it printed
    (`said`: its normal form's digest, made as it ran), else the problem as the caller gave it."""
    if declared.strip():
        return declared.strip()
    failed = next((r for r in reversed(results) if r["code"] != 0 and r["blocking"]), None)
    if failed is not None:
        return f"`{failed['name']}` failed ({causes.said(failed['code'])}):\n{failed.get('said', '')}"
    return problem


def failure_text(results: list[dict[str, Any]], problem: str = "", declared: str = "") -> str:
    """What failed, as a person reads it: the step's own words for it when its command declared them (its result
    file's `cause`), else the blocking action that failed, its exit code and the end of what it printed, else the
    problem as the caller gave it (an agent's message, the world's error). Two tries are told apart by
    `failure_cause`."""
    if declared.strip():
        return declared.strip()
    failed = next((r for r in reversed(results) if r["code"] != 0 and r["blocking"]), None)
    if failed is not None:
        said = failed["excerpt"]
        return f"`{failed['name']}` failed ({causes.said(failed['code'])})" + (f":\n{said}" if said else "")
    return problem


def _cause_lines(run_id: str, step: str) -> list[dict[str, Any]]:
    """Everything kept about `step`'s failures in this run, oldest first: each failure, and each time a person said it
    goes on (`go_on`)."""
    found: list[dict[str, Any]] = []
    with contextlib.suppress(OSError):
        for line in outputs.causes_path(run_id, step).read_text().splitlines():
            with contextlib.suppress(ValueError):
                item = json.loads(line)
                if isinstance(item, dict):
                    found.append(item)
    return found


def cause_keys(runs: Iterable[runlog.Run]) -> dict[tuple[str, str, int], str]:
    """The cause each failed attempt of these runs was kept with (`_failed_again`): (run id, step, attempt) → its
    cause key, as this rule compares two (`cause_key`); what the ruler reads to tell a round that went back for the
    same cause (flowstats.lost)."""
    found: dict[tuple[str, str, int], str] = {}
    for run in runs:
        for step in {s.step for s in run.steps if s.result == "failed"}:
            for item in _cause_lines(run.id, step):
                if isinstance(item.get("cause"), str) and isinstance(item.get("attempt"), int):
                    found[(run.id, step, item["attempt"])] = item["cause"]
    return found


def _since_go_on(run_id: str, step: str) -> list[dict[str, Any]]:
    """The causes `step` failed with in this run since a person last said it goes on."""
    found: list[dict[str, Any]] = []
    for item in _cause_lines(run_id, step):
        found = [] if item.get("go_on") else [*found, item]
    return found


def _keep_cause(run_id: str, step: str, item: dict[str, Any]) -> None:
    path = outputs.causes_path(run_id, step)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(item) + "\n")


def said_digest(text: str) -> str:
    """Words as two tries of one failure compare them: their normal form (`normal`), as a digest of fixed size however
    much was said."""
    return hashlib.sha256(normal(text).encode()).hexdigest()


def cause_key(cls: str, text: str, facts: Mapping[str, str] | None = None) -> str:
    """A failure's cause, as the rule compares two: its class, its words normalised (`said_digest`), and the facts the
    step knows about it (outputs.read_facts: the commit it failed against) as they are: a mask is for free text, and a
    fact is the state it failed against, so two commits are two causes whatever their characters."""
    return f"{cls}\n{said_digest(text)}" + "".join(f"\n{name}: {value}" for name, value in sorted((facts or {}).items()))


def seen(run_id: str, step: str, cls: str, text: str) -> bool:
    """Whether `step` already failed with this cause in this run, since a person last said it goes on."""
    key = cause_key(cls, text)
    return any(c.get("cause") == key for c in _since_go_on(run_id, step))


def run_cause(run: runlog.Run) -> str:
    """A failed run's cause, as two runs are told apart: its class (flowstats.failure_class) and why it ended
    (runlog.why), normalised as a step's are (`cause_key`)."""
    return cause_key(flowstats.failure_class(run), runlog.why(run))


def failed_before(row: Sequence[runlog.Run | None]) -> runlog.Run | None:
    """The rule across runs, once for each cause: of failed runs in a row, newest first (None: one not on record), the
    earlier one the newest failed the way it did, or None while each new failure is a new cause. What leaves a task
    alone (dispatch) and pauses a flow's schedules (the engine's flow_close)."""
    if not row or row[0] is None:
        return None
    newest = run_cause(row[0])
    return next((r for r in row[1:] if r is not None and run_cause(r) == newest), None)


AGAIN = "again"  # an ask's kind (agentsession): the step failed the same way it did before in this run: go on or stop


NO_PROGRESS = "no-progress"  # a cause line's key: an agent step came back to the work exactly as its last attempt had it


def _no_progress(project: sdlc.Project, run_id: str, entry: dict[str, Any], row: runlog.StepRow) -> str:
    """The question when this attempt of an agent step reads exactly what its last attempt in the run read: the tree
    it starts on (the outputs record's `base`) and each of its `inputs` as that attempt saw it (`_reads`: an earlier
    step's kept file, such as the author's answer the review gate judges, a source, a template), with no answer since
    (at a human step, or to a question). The way round changed nothing it reads, so going on cannot change what it
    does. A loop that changes the work or what it is told each round is working (the ruler shows its repeated time);
    one that does not is stuck, decided exactly, with no count and no time. A rerun of the same attempt (the world
    failed it, or the machine slept through it) is no return. A failure whose route (`on_fail`, `exits`) aims at the
    step is an input it has not read until its first return there (`_aimed_at`), so that return runs, as any changed
    input does; once read, a new failure each round on unchanged work is no progress. Asked once per return, through the step's ask
    (`AGAIN`): continue runs the step, stop stops the run. "" when what it reads moved, or someone answered since.
    Called once the step's inputs are prepared (`prepare_inputs`), so a source made for it is what it reads."""
    run = _reload(run_id)
    earlier = [r for r in run.steps if r.step == row.step and r.seq < row.seq]
    if not earlier or earlier[-1].result == "interrupted" or causes.class_of(earlier[-1].cause) == runlog.WORLD:
        return ""
    last = earlier[-1]
    if _aimed_at(project, run, row) and not any(_aimed_at(project, run, r) for r in earlier):
        return ""
    bases = {o["seq"]: o.get("base") or "" for o in runlog.outputs(run_id)}
    if not bases.get(last.seq) or bases.get(last.seq) != bases.get(row.seq):
        return ""
    if _reads(project, run, entry, last) != _reads(project, run, entry, row):
        return ""
    kinds = {e["id"]: e["kind"] for e in plan(project, run.process)}
    if any(kinds.get(s.step) == "human" and not s.auto for s in run.steps if s.seq > last.seq) or \
            any(h["phase"] == runlog.WAITED and h["seq"] > last.seq for h in runlog.hooks(run_id)):  # answered since
        return ""
    question = (f"Came back to `{row.step}` with nothing changed since its last attempt (attempt {last.attempt}): "
                "the work and what it reads are exactly as that attempt had them.\nContinue (it runs again), or stop (the run stops "
                "here)?")
    # its own cause line, ending nothing: a person's continue forgives it and the step runs in its open row
    _keep_cause(run_id, row.step, {"cause": NO_PROGRESS, "class": runlog.CHANGE, "why": question.split("\n")[0],
                                   "attempt": row.attempt, "ends": ""})
    agentsession.ask(run_id, row.step, question, AGAIN)
    return question


def _aimed_at(project: sdlc.Project, run: runlog.Run, row: runlog.StepRow) -> bool:
    """Whether the step row `row` began because a failure or a routed word sent the work to that step: the row ended
    right before it sent the work back (`_sends_back`, `_routed`) and its route names this step."""
    prev = next((r for r in reversed(run.steps) if r.seq < row.seq and r.ended), None)
    if prev is None:
        return False
    by = {e["id"]: e for e in plan(project, run.process)}
    entry = by.get(prev.step) or {}
    if prev.result == "failed" and _sends_back(prev, by):
        back = entry.get("on_fail")
        target = (entry.get("exits") or {}).get(prev.cause) or (back.get("back_to") if isinstance(back, dict) else "")
    elif _routed(prev, by):
        target = (entry.get("exits") or {}).get(prev.cause)
    else:
        return False
    return target == row.step


def _reads(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], row: runlog.StepRow) -> dict[str, Any]:
    """Each of the step's `inputs` as the attempt `row` read it: a kept file's bytes as the latest attempt of its step
    before `row` kept it; a template or a source as written in the attempt's own inputs folder; any other value as
    given (a repo path is in the tree; the run's data and a decision are the run's record, and an answer since is
    seen apart). None for a file that was not there."""
    folder = inputs_folder(run.id, entry["id"], row.attempt)
    before = [o for o in produced(project, run) if o["seq"] < row.seq]
    got: dict[str, Any] = {}
    for name, item in entry.get("inputs", {}).items():
        kind = sdlc.input_kind(item)
        if kind == "from":
            path = next((outputs.folder(run.id, o["step"], o["attempt"]) / item["file"] for o in reversed(before)
                         if o["work"] == item["from"] and item["file"] in {k["name"] for k in o["kept"]}), None)
        elif kind in ("template", "source"):
            path = Path(_VALUE[kind](project, run, folder, item))
        else:
            got[name] = _VALUE[kind](project, run, folder, item)
            continue
        try:
            got[name] = path.read_bytes() if path else None
        except OSError:
            got[name] = None
    return got


def _gist(why: str) -> str:
    """A try's why in one line of the question that names it: its first line (what failed) and its last (where a
    command says why, at the end of what it printed), when they differ. The whole of it is the step's note."""
    lines = [line.strip() for line in why.splitlines() if line.strip()]
    return " … ".join(dict.fromkeys(lines[:1] + lines[-1:]))


def _failed_again(run_id: str, row: runlog.StepRow, cls: str, text: str, why: str, ends: str,
                  unbounded: str = "", facts: Mapping[str, str] | None = None) -> str:
    """Keep that `row` ended with this cause, one that runs work again (`_runs_again`). When the step already had it
    in this run, the question a person is asked instead of running the work again, naming both tries, their attempts
    and why; else "". `ends`: the result the row ends with once the person says go on (`failed`, or `ok` for a word a
    passing script routes back), or "" for an agent's check, whose session goes on. `unbounded`: the step the work
    goes back to, when no agent step or person is on the way round (`_scripts_round`): then any time round after the first asks,
    whatever its cause, since nothing else would end it. `facts`: what the step knows about it (`cause_key`)."""
    key = cause_key(cls, text, facts)
    earlier = next((c for c in _since_go_on(run_id, row.step) if c.get("cause") == key
                    or unbounded and c.get("unbounded") == unbounded), None)
    tries = sum(1 for c in _cause_lines(run_id, row.step) if not c.get("go_on")) + 1
    said = _gist(why or text)
    _keep_cause(run_id, row.step, {"cause": key, "class": cls, "why": said, "attempt": row.attempt, "try": tries,
                                   "ends": ends, "unbounded": unbounded})
    if earlier is None:
        return ""
    head = f"`{row.step}` failed the same way again." if earlier.get("cause") == key else \
        (f"`{row.step}` failed again, and its way back to `{unbounded}` has no agent step, whose return with nothing changed would ask you, "
         "nor a person: each time round after the first is yours to allow.")
    return (f"{head}\nTry {earlier['try']} (attempt {earlier['attempt']}): {earlier['why']}\nTry {tries} (attempt "
            f"{row.attempt}): {said}\nContinue (it runs again), or stop (the run stops here)?")


def _scripts_round(entries: list[dict[str, Any]], entry: dict[str, Any], cls: str) -> str:
    """The step a script's failure of this cause sends the work back to (itself for the world's), when no agent step
    and no person who asks is on the way round, so nothing else would end the loop (`_no_progress` asks at an agent
    step); "" when one is, or the route goes on."""
    order = [e["id"] for e in entries]
    target = entry["id"] if cls == runlog.WORLD else str(entry["on_fail"]["back_to"]) \
        if cls == runlog.CHANGE and isinstance(entry.get("on_fail"), dict) else str((entry.get("exits") or {}).get(cls, ""))
    if target not in order or order.index(target) > order.index(entry["id"]):
        return ""
    way = entries[order.index(target):order.index(entry["id"]) + 1]
    return "" if any(e["kind"] == "agent" or e["kind"] == "human" and not passes(e) for e in way) else target


def asks_again(run: runlog.Run) -> str:
    """The step an open run waits on with the question whether it goes on after failing the same way again; "" when
    it waits on no such question. Such a run works no more until it is answered: what a failed run was before."""
    step = run.open_step
    return step.step if not run.ended and step is not None and agentsession.waiting_kind(run.id, step.step) == AGAIN \
        else ""


def again_class(run_id: str, step: str) -> str:
    """The class (runlog.WORLD, CHANGE, ...) of the failure `step` was last asked about going on after."""
    return str((_since_go_on(run_id, step) or [{}])[-1].get("class", ""))


def _went_on(run_id: str, step: str) -> dict[str, Any] | None:
    """A person said `step` goes on after it failed the same way again: what it was asked about is forgiven from here.
    The failure it was asked about (what its row ends with, when that failure ends it), or None."""
    last = (_since_go_on(run_id, step) or [None])[-1]
    _keep_cause(run_id, step, {"go_on": True, "at": runlog.now()})
    return last


def world_retry_after(run: runlog.Run, step: str) -> str:
    """When the world's failure of `step`'s last try said it may be tried again (outputs.read_retry_after), or ""."""
    last = run.steps[-1] if run.steps else None
    return outputs.read_retry_after(outputs.folder(run.id, step, last.attempt)) if last and last.step == step else ""


def world_retry(run: runlog.Run, step: str) -> bool:
    """`step` runs again because the world failed its last try (not the change): what waits the engine's world pause
    first (engine.toml `world_pause_seconds`, or the failure's own `world_retry_after`)."""
    last = run.steps[-1] if run.steps else None
    return last is not None and last.step == step and last.result == "failed" and last.cause == runlog.WORLD


def slept_retry(run: runlog.Run, step: str) -> bool:
    """`step` runs again because its last try ended `interrupted` (the machine slept through it): its own session goes
    on from where it stopped, with no pause (nothing outside is failing)."""
    last = run.steps[-1] if run.steps else None
    return last is not None and last.step == step and last.result == "interrupted"


def _go(by: dict[str, dict[str, Any]], order: list[str], step: str, target: str,
        ended: str) -> str | tuple[str, str]:
    """An exit's target: `end` (the run ends `ended`), `next`, or a step id."""
    if target == "end":
        return ("end", ended)
    return (_following(by, order, step) or ("end", "ok")) if target == "next" else target


def cause(entry: dict[str, Any], results: list[dict[str, Any]], word: str = "") -> str:
    """Why a script step failed: the word its command reported, when its block declares it and the step's `exits` route
    it; else `world` when it ended with one of `transient_exits` or a signal from outside stopped it (the world failed:
    a shutdown, a restart, a stop); else `change` (`on_fail` routes it). The one place that names a failed script
    row's cause."""
    if word and word in entry.get("outcomes", ()) and word in (entry.get("exits") or {}):
        return word
    failed = next((r for r in reversed(results) if r["code"] != 0 and r["blocking"]), None)
    world = failed and (failed["code"] in entry.get("transient_exits", ()) or causes.stopped(failed["code"]))
    return runlog.WORLD if world else runlog.CHANGE


def _view(entry: dict[str, Any], attempt: int, opened: bool) -> dict[str, Any]:
    return {"state": "step", "how": _how(entry), "attempt": attempt, "open": opened, "step": entry}


def held_folder() -> Path:
    """Where the locks of step attempts are: each goes as its holder ends; one a crash left, the upkeep pass sweeps."""
    return runlog.db_path().parent / "locks"


def _one(run_id: str, step: str = "", attempt: int = 0) -> contextlib.AbstractContextManager[int]:
    """One worker at a time on a step attempt (or, with no step, on moving the run on): an engine tries again while the
    first try may still be running (a timeout the machine's sleep caused), and the second must wait, then find it done.
    So too the end of a try the server gave up on (`end`, `lost`): a try still running ends its own row first, and the
    step's next attempt begins only after that end. Its file goes as it ends (locks.held `gone`): a waiter then locks the path anew and finds the attempt done."""
    return locks.held(held_folder() / f"{run_id}.{step}.{attempt}", gone=True)


def _ended(run: runlog.Run, step: str, attempt: int) -> runlog.StepRow | None:
    """The step attempt's row once it has ended (0: no attempt named, so none): what a try of it run again returns."""
    return next((s for s in run.steps if s.step == step and s.attempt == attempt and s.ended), None)


def _recorded(run: runlog.Run, row: runlog.StepRow) -> dict[str, Any]:
    """What an ended step attempt did, from the run log: running it again changes nothing and says the same."""
    found = next((o for o in runlog.outputs(run.id) if o["seq"] == row.seq), {})
    return {"step": row.step, "ok": row.result == "ok", "result": row.result, "attempt": row.attempt, "already": True,
            "hooks": [], "outputs": found, "model": row.model}


def advance(project: sdlc.Project, run: runlog.Run, workflow: str = "") -> dict[str, Any]:
    """What the run does next. A step still open is returned again (a run resumes where it stopped); a human step
    that asks `never` passes on its own; the end of the process finishes the run. Once the run has a PR, it is
    given its body again (`keep_pr_body`): every executor asks this after every step ends. `workflow`:
    the engine's workflow asking, which moves the run only while it is the run's (Moved)."""
    with driving(run.id, workflow) as fresh:
        nxt = _advance(project, fresh)
    keep_pr_body(project, _reload(run.id))
    return nxt


def keep_pr_body(project: sdlc.Project, run: runlog.Run) -> bool:
    """The run's PR, once its Open the PR step opened one, given its body again from what the run recorded
    (`delivery.pr_body`): that step's `body` input is read as it stands now (a later review round's block replaces the
    earlier one). True when the forge was given a new body."""
    try:
        openers = {e["id"]: e for e in plan(project, run.process) if e.get("role") == "opens_pr"}
    except (FlowError, sdlc.SdlcError):
        return False
    url = delivery.run_pr(run, set(openers))
    if not url:
        return False
    row = next(s for s in reversed(run.steps) if s.step in openers)
    given = input_values(project, run, openers[row.step], row.attempt).get("body", "")
    return delivery.keep_body(project.cfg, run, url, delivery.given_text(given))


def _advance(project: sdlc.Project, run: runlog.Run) -> dict[str, Any]:
    entries = plan(project, run.process)
    by, order = {e["id"]: e for e in entries}, [e["id"] for e in entries]
    while True:
        if run.ended:  # ended before: what its end filed was told then
            return {"state": "done", "result": run.result, "run": run.id, "events": []}
        if (open_step := run.open_step) is not None:
            view = _view(instructions(by[open_step.step], run, open_step.attempt), open_step.attempt, True)
            if agentsession.waiting_kind(run.id, open_step.step) == AGAIN:  # failed the same way again: a person decides
                return {**view, "how": "ask", "question": agentsession.asked(run.id, open_step.step),
                        "outcomes": [CONTINUE, STOP]}
            return view
        target = _first(by, order) if not run.steps else _after(run, by, order)
        if isinstance(target, tuple):  # the end: what it filed goes with it, for the executor to send (once)
            closed = _close(project, run, target[1])
            return {"state": "done", "result": closed["result"], "run": run.id, "events": closed["events"]}
        entry = by[target]
        if entry.get("when") and not run.data.get(entry["when"]):  # not asked for in this run: passed over
            runlog.begin(run.id, target)
            runlog.end(run.id, "skipped")
            run = _reload(run.id)
            continue
        if entry["kind"] == "human" and (passes(entry) or preapproved(project, run, entry)):
            runlog.begin(run.id, target)
            runlog.end(run.id, "approved", auto=True, basis=version(run) if entry.get("binds") == "head" else "")
            run = _reload(run.id)
            continue
        attempt = run.attempts(target) + 1
        return _view(instructions(entry, run, attempt), attempt, False)


def start_ref(project: sdlc.Project, process: str, data: dict[str, str]) -> str | None:
    """What a run's worktree starts at: the branch its flow's `starts_at` data names, as origin has it; "" for the
    default branch; None when the flow names one and the run was given none."""
    named = project.processes[process].get("starts_at")
    if not named:
        return ""
    return f"origin/{data[named]}" if data.get(named) else None


def plan_kind(project: sdlc.Project, process: str, step: str) -> str:
    """The kind of a step of the flow as planned ("" when it has none)."""
    return next((str(e["kind"]) for e in plan(project, process) if e["id"] == step), "")


def passes(entry: dict[str, Any]) -> bool:
    """A human step that doesn't ask: `asks: never`, or `until-trusted` once the principal has trusted it (D-7) and
    it hasn't lost that trust since (D-8)."""
    return entry["asks"] == "never" or (entry["asks"] == "until-trusted" and bool(entry.get("trusted_since"))
                                        and not entry.get("trust_lost"))


def preapproved(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> bool:
    """A human step this run may pass: the step `preapproved.if_kept.from` kept that non-empty file in its latest
    attempt, and either the run's data holds the step's `preapproved.data` (who started the run said it may, and a
    step that read the work agreed), or there is no `data` and that step is a script (a rule the project set, applied
    by a command, says it may). No file, no pass: the person is asked. Once somebody has answered the step in this run,
    it always asks (who sent work back sees it again), unless the rule is a script's and the last answer was a yes:
    that script then says whether the yes still stands for the work as it is now. A `data` rule passes the step once
    in a run: a run that comes back to it (a build that widened the approved scope) asks, for what the step that
    agreed never saw."""
    rule = entry.get("preapproved") or {}
    if not rule:
        return False
    need = rule["if_kept"]
    answers = [s.result for s in run.steps if s.step == entry["id"] and not s.auto]
    if "data" in rule:
        if not run.data.get(rule["data"]) or any(s.step == entry["id"] for s in run.steps):
            return False
    elif plan_kind(project, run.process, need["from"]) != "script" or answers[-1:] not in ([], ["approved"]):
        return False
    last = next((o for o in reversed(produced(project, run)) if o["work"] == need["from"]), None)
    return last is not None and any(k["name"] == need["file"] and k["bytes"] > 0 for k in last["kept"])


NOT_A_MISS = ("ok", "stopped", "budget", "interrupted")  # a person stopping a run, or its cost cap, says nothing about a checkpoint


def close(project: sdlc.Project, run_id: str, result: str, *, workflow: str = "", says: str = "", cause: str = "",
          who: str = "") -> dict[str, Any]:
    """End the run: the one way every run ends (a routed end or failure, a person's stop, a place that cannot be made,
    the cost cap, the engine failing it). Only the run's own workflow ends it (`driving`: Moved for another); a run
    that has ended already is left as it is (`already`), so every part of an end is done once. `_close` says what."""
    with driving(run_id, workflow) as run:
        return _close(project, run, result, says=says, cause=cause, who=who)


def _close(project: sdlc.Project, run: runlog.Run, result: str, *, says: str = "", cause: str = "",
           who: str = "") -> dict[str, Any]:
    """`close`, under the run's lock. Its open step ends as the run does (its session settled), nothing holds it, the
    tasks its steps kept and did not file yet are filed (a filing that fails is said, never fails the end), the run
    ends with why, a trusted step that let it fail loses its trust (`miss`) and its work's report is written.
    Returns the end and the events of what it filed, for the executor to send."""
    if run.ended:
        return {"run": run.id, "result": run.result, "already": True, "events": []}
    if (row := run.open_step) is not None:
        agentsession.settle(run.id, row.step, row.seq)  # a question it still waited on was the person's wait
        runlog.end(run.id, result, who=who, cause=cause)
    runlog.hold(run.id, "")
    filed, events = _file_kept(run)
    ended = runlog.finish(run.id, result, says="\n".join(x for x in (says, filed) if x))
    try:
        by = {e["id"]: e for e in plan(project, run.process)}
    except FlowError:
        by = {}
    miss(ended, by)
    _report(project, ended)
    return {"run": run.id, "result": ended.result, "already": False, "events": events}


def _file_kept(run: runlog.Run) -> tuple[str, list[dict[str, Any]]]:
    """The tasks the run's steps kept and no step filed yet, filed now (`tasks.steps.file_kept`): what failed to
    file, said, and the events of what was filed."""
    from .tasks import steps as task_steps

    try:
        return "", task_steps.file_kept(run, Path(run.root))
    except task_steps.StepError as e:
        return str(e), []


def _report(project: sdlc.Project, run: runlog.Run) -> None:
    """The run's work's report, from its end (reports/fill.py). Never fails the end: a report is read, the run is over."""
    from .reports import fill

    try:
        fill.refresh(project, run)
    except Exception as e:  # noqa: BLE001
        print(f"factory: the report of run {run.id} was not written: {str(e)[:200]}", file=sys.stderr)


def miss(run: runlog.Run, by: dict[str, dict[str, Any]]) -> list[str]:
    """D-8: a run that ends anything but ok after a trusted step approved itself takes that trust away, at once:
    the checkpoint let through something that went wrong. Returns the steps that lost it."""
    if run.result in NOT_A_MISS:
        return []
    lost = []
    for row in run.steps:
        entry = by.get(row.step)
        if row.auto and entry and entry.get("asks") == "until-trusted" and row.step not in lost:
            runlog.lose_trust(run.project, *entry.get("home", (run.process, row.step)),
                              f"run {run.id} ended {run.result} after this step approved itself", run.id)
            lost.append(row.step)
    return lost


def _reload(run_id: str) -> runlog.Run:
    run = runlog.get(run_id)
    if run is None:
        raise FlowError(f"no run `{run_id}`")
    return run


def _expect(project: sdlc.Project, run: runlog.Run, step: str, kinds: Iterable[str]) -> dict[str, Any]:
    return _expected(advance(project, run), run, step, kinds)


def _expected(nxt: dict[str, Any], run: runlog.Run, step: str, kinds: Iterable[str]) -> dict[str, Any]:
    if nxt["state"] == "done":
        raise FlowError(f"run `{run.id}` has ended ({nxt['result']})")
    entry = nxt["step"]
    if entry["id"] != step:
        raise FlowError(f"the run's next step is `{entry['id']}`, not `{step}` (factory sdlc run next {run.id})")
    if entry["kind"] not in kinds:
        raise FlowError(f"step `{step}` is a {entry['kind']} step")
    return entry


# ---- the deterministic parts ---------------------------------------------------------------------------------------

def run_facts(run: runlog.Run, step: str, attempt: int) -> dict[str, str]:
    """The run's own facts as a step reads them: its commands as environment variables, its instructions as
    `$NAME` (`instructions`). One list, so an agent's words and a command's environment cannot disagree."""
    subject_data = targets.BY_KEY[run.target].data if run.target in targets.BY_KEY else ""
    data = {**run.data, **({subject_data: run.subject} if subject_data and run.subject else {})}
    return {"FACTORY_RUN": run.id, "FACTORY_PROCESS": run.process, "FACTORY_STEP": step,
            "FACTORY_TARGET": run.target, "FACTORY_SUBJECT": run.subject, "FACTORY_ATTEMPT": str(attempt),
            "FACTORY_PROJECT": run.project,
            **{f"FACTORY_DATA_{k.upper()}": str(v) for k, v in data.items() if INPUT_NAME.fullmatch(k)}}


def instructions(entry: dict[str, Any], run: runlog.Run, attempt: int) -> dict[str, Any]:
    """`entry` with the run's facts filled into its instructions (`$FACTORY_SUBJECT`, `${FACTORY_DATA_X}`); any other
    `$` is left as written. What `advance` gives a session and the engine alike; the plan itself is not changed."""
    said = entry.get("instructions")
    if not said or "$" not in said:
        return entry
    return {**entry, "instructions": string.Template(said).safe_substitute(run_facts(run, entry["id"], attempt))}


def _env(run: runlog.Run, step: str, phase: str, attempt: int,
         given: dict[str, str] | None = None) -> dict[str, str]:
    out = outputs.folder(run.id, step, attempt)
    env = dict(os.environ, **run_facts(run, step, attempt), **{IN_FLOW: run.id}, FACTORY_PHASE=phase,
                **({engine_mod.RUN_PYTHON: sys.executable} if run.executor == "engine" else {}),  # its own build's CLI
                FACTORY_OUT=str(out), FACTORY_RESULT=str(outputs.result_path(out)),
                **{f"FACTORY_IN_{k.upper()}": v for k, v in (given or {}).items()})
    # The run's environment, for a step's command and its before/after actions as for its agent: the repo's own tools
    # (`[worktree] path`, e.g. its virtualenv's bin) come first on PATH.
    try:
        cfg = config_mod.governing(Path(run.root), run=run.id)
    except (config_mod.ConfigError, ValueError):  # a repo whose config cannot be read keeps the environment it had
        return env
    return runenv.with_tools(cfg, Path(run.root), env)


def step_env(run: runlog.Run, step: str, phase: str, attempt: int, given: dict[str, str] | None = None) -> dict[str, str]:
    """The environment a flow step's commands, actions and checks run in (the one `factory doctor` also uses)."""
    return _env(run, step, phase, attempt, given)


INPUT_NAME = sdlc.INPUT  # what the run was given (an action's inputs, an event's data): $FACTORY_DATA_<NAME>


def step_needs_checkout(project: sdlc.Project, entry: dict[str, Any]) -> bool:
    """Whether a step needs the repo's code checked out: an agent step, or a script block that says so."""
    block = project.blocks.get(entry.get("block", ""))
    return entry["kind"] == "agent" or (block is not None and block.kind == "script" and block.checkout)


def used_checkout(project: sdlc.Project, run: runlog.Run) -> bool:
    """Whether a step that needs the code has run: only that proves the run's worktree was ever prepared."""
    needs = {e["id"] for e in plan(project, run.process) if step_needs_checkout(project, e)}
    return any(s.step in needs and s.result != "skipped" for s in run.steps)


def needs_checkout(project: sdlc.Project, pid: str) -> bool:
    """Whether a run of the flow ever needs a checkout. A flow that needs none (task blocks and decisions) is light."""
    return any(step_needs_checkout(project, entry) for entry in plan(project, pid))


def open_place(project: sdlc.Project, run: runlog.Run) -> runlog.Run:
    """A session run's worktree on a branch of its own, made and named by the code that makes an engine run's
    (`runner.run_place`, `runner.prepare_run`), so its steps work and commit there and never on the checkout's branch.
    The run's root becomes that worktree. A light flow needs none and keeps the checkout; a run whose place cannot be
    made ends failed, and FlowError says why."""
    if not needs_checkout(project, run.process):
        return run
    repo = Path(run.root)
    place = runner.run_place(engine_mod.state_dir(), run.project, run.process, run.id)
    ref = start_ref(project, run.process, run.data)
    if ref is None:
        said = (f"{run.process} starts at the branch in `{project.processes[run.process]['starts_at']}`, "
                "and it was given none")
        close(project, run.id, "failed", says=said)
        raise FlowError(said)
    cfg = config_mod.load_committed(repo, run.id)
    env = {**runenv.start(cfg, place.worktree, run.id, place.branch), IN_FLOW: run.id}
    code, said = runner.prepare_run(cfg, place, env, process=run.process, ref=ref)
    if code:
        close(project, run.id, "failed", says=said)
        raise FlowError(f"the run's worktree: {said}")
    runlog.set_root(run.id, str(place.worktree))
    return _reload(run.id)


def branch_of(run: runlog.Run) -> str:
    """The branch the run's steps commit on: its own (`open_place`), or the checkout's for a light flow."""
    return _git(["rev-parse", "--abbrev-ref", "HEAD"], Path(run.root))


def has_agents(project: sdlc.Project, pid: str) -> bool:
    """Whether a run of the flow can spend: only agent steps run a model (the spend switch holds only these, D-22)."""
    return any(entry["kind"] == "agent" for entry in plan(project, pid))


def inputs_folder(run_id: str, step: str, attempt: int) -> Path:
    """Where a step's templates and sources are written when it starts: beside its output folder, never in it."""
    out = outputs.folder(run_id, step, attempt)
    return out.parent / f"{out.name}.in"


def produced(project: sdlc.Project, run: runlog.Run) -> list[dict[str, Any]]:
    """The run's step outputs, each with `work`: the step whose work it is (a revision's is the step it resumes)."""
    works = {e["id"]: e.get("resume") or e["id"] for e in plan(project, run.process)}
    return [{**o, "work": works.get(o["step"], o["step"])} for o in runlog.outputs(run.id)]


def _latest_kept(project: sdlc.Project, run: runlog.Run, step: str, file: str) -> Path | None:
    """The file as the latest attempt of `step`'s work (itself or a revision of it) kept it."""
    for o in reversed(produced(project, run)):
        if o["work"] == step and file in {k["name"] for k in o["kept"]}:
            return outputs.folder(run.id, o["step"], o["attempt"]) / file
    return None


def input_values(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], attempt: int) -> dict[str, str]:
    """Each input as the step sees it: a file's absolute path (a kept file, a template or a source, the last two in
    the step's inputs folder; a repo path in the run's checkout), or the text as given. Pure: `prepare_inputs`
    writes the files."""
    folder = inputs_folder(run.id, entry["id"], attempt)
    return {name: _VALUE[sdlc.input_kind(item)](project, run, folder, item)
            for name, item in entry.get("inputs", {}).items()}


def _from_file(project: sdlc.Project, run: runlog.Run, folder: Path, item: Any) -> str:
    found = _latest_kept(project, run, item["from"], item["file"])
    return str(found or outputs.folder(run.id, item["from"], 1) / item["file"])


def _given_decision(project: sdlc.Project, run: runlog.Run, folder: Path, item: Any) -> str:
    got = decision(run, item["decision"], project.catalog.human_outcomes)
    return got.result if got and got.result else ""


# How each input form becomes the value a step sees; keyed by `sdlc.INPUT_FORMS`, which `closed.covering` holds it to.
_VALUE = closed.covering("flow._VALUE", sdlc.INPUT_FORMS, {
    "text": lambda project, run, folder, item: item,
    "from": _from_file,
    "template": lambda project, run, folder, item: str(folder / f"{item['template']}.md"),
    "source": lambda project, run, folder, item: str(folder / f"{item['source']}.md"),
    "decision": _given_decision,
    "data": lambda project, run, folder, item: str(run.data.get(item["data"]) or item.get("default", "")),
    "path": lambda project, run, folder, item: str(Path(run.root) / item["path"]),
})


def version(run: runlog.Run) -> str:
    """The version of the run's work now: the head commit its latest step left (the run log's outputs). What a decision
    that `binds` to the work records, and what a step that requires it is checked against; "" before any step left one."""
    return next((o["head"] for o in reversed(runlog.outputs(run.id)) if o["head"]), "")


def decision(run: runlog.Run, step: str, outcomes: Iterable[str]) -> runlog.StepRow | None:
    """A person's latest decision at a human step of the run: its row, which says the outcome, who gave it and when.
    The run's record, written by the engine when the answer arrives: nothing in the worktree stands for it."""
    wanted = set(outcomes)
    rows = [r for r in run.steps if r.step == step and r.result in wanted]
    return rows[-1] if rows else None


def unmet(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> str:
    """Why a step may not start yet: what it `requires` is missing or is another, in every way it could be met: a
    person's decision at a human step, or the word a script step reported (`sdlc.requirement_ways`). "" when it may."""
    ways = sdlc.requirement_ways(entry.get("requires", {}))
    why = [_unmet_way(project, run, way) for way in ways]
    return "" if not ways or "" in why else "; or ".join(why)


def _unmet_way(project: sdlc.Project, run: runlog.Run, way: dict[str, list[str]]) -> str:
    for step_id, wanted in way.items():
        rows = [r for r in run.steps if r.step == step_id and r.ended]
        if rows and rows[-1].result == "ok" and rows[-1].cause:  # a script step's word
            if rows[-1].cause in wanted:
                continue
            return f"needs `{step_id}` to report {' or '.join(wanted)}; it reported {rows[-1].cause}"
        got = decision(run, step_id, project.catalog.human_outcomes)
        if got is None:
            return f"needs the decision at `{step_id}` to be {' or '.join(wanted)}; none was given in this run"
        if got.result not in wanted:
            return f"needs the decision at `{step_id}` to be {' or '.join(wanted)}; it was {got.result}"
        if got.basis and got.basis != (now := version(run)):
            return (f"the decision at `{step_id}` was given for the work at {got.basis[:10]}, and the work is now at "
                    f"{now[:10]}: it must be asked again")
    return ""


def _kept_file(project: sdlc.Project, run: runlog.Run, item: Any, name: str, target: Path) -> str:
    if target.is_file():
        return ""
    return f"input `{name}`: step `{item['from']}` hasn't kept `{item['file']}` in this run"


def _write_template(project: sdlc.Project, run: runlog.Run, item: Any, name: str, target: Path) -> str:
    found = templates.resolve(project.dir, item["template"])
    if found is None:
        return f"input `{name}`: no template `{item['template']}`"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(found.text)
    return ""


def _make_source(project: sdlc.Project, run: runlog.Run, item: Any, name: str, target: Path) -> str:
    try:
        sources.make(item["source"], Path(run.root), run, target)
    except sources.SourceError as e:
        return f"input `{name}`: {e}"
    return ""


def _nothing(project: sdlc.Project, run: runlog.Run, item: Any, name: str, target: Path) -> str:
    return ""


# What starting a step does to make each input form real (a problem, or ""); keyed by `sdlc.INPUT_FORMS` (`closed.covering`).
_PREPARE = closed.covering("flow._PREPARE", sdlc.INPUT_FORMS, {
    "text": _nothing, "data": _nothing, "decision": _nothing, "path": _nothing,
    "from": _kept_file, "template": _write_template, "source": _make_source,
})


def prepare_inputs(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], attempt: int) -> tuple[dict[str, str], str]:
    """Make the step's inputs real when it starts: templates and sources written into its inputs folder, a file from
    an earlier step found. (the values, a problem that stops the step or "")"""
    values = input_values(project, run, entry, attempt)
    if problem := unmet(project, run, entry):
        return values, problem
    for name, item in entry.get("inputs", {}).items():
        if problem := _PREPARE[sdlc.input_kind(item)](project, run, item, name, Path(values[name])):
            return values, problem
    return values, ""


# What an agent is told about each input form, after its value; keyed by `sdlc.INPUT_FORMS` (`closed.covering`).
_ABOUT = closed.covering("flow._ABOUT", sdlc.INPUT_FORMS, {
    "text": lambda item: "",
    "template": lambda item: f" (the template {item['template']})",
    "source": lambda item: f" ({sources.SOURCES[item['source']].does})" if item["source"] in sources.SOURCES else "",
    "from": lambda item: f" ({item['file']} from step {item['from']})",
    "data": lambda item: f" (the run's {item['data']})",
    "decision": lambda item: " (the person's decision there)",
    "path": lambda item: " (a path in the repo)",
})


def approval_notes(project: sdlc.Project, run: runlog.Run) -> list[str]:
    """The notes a person gave with an approval, one line per human step, from its latest decision."""
    notes = {o["seq"]: str(o.get("note") or "").strip() for o in runlog.outputs(run.id)}
    lines = []
    for entry in plan(project, run.process):
        if entry["kind"] != "human":
            continue
        row = decision(run, entry["id"], project.catalog.human_outcomes)
        if row and row.result == "approved" and not row.auto and notes.get(row.seq):
            lines.append(f"- {entry['name']}: {notes[row.seq]}")
    return lines


def context(project: sdlc.Project, entry: dict[str, Any], run: runlog.Run, attempt: int, again: bool = True) -> str:
    """What an agent is told besides its skill and task, the same in a session and the engine: its inputs, what the
    person said with an approval, why it runs again and the files that say what it left and what changed since
    (`again=False` leaves these out: a discussion, which nothing has sent back yet), where to keep files, and the ones
    it must make."""
    out = outputs.folder(run.id, entry["id"], attempt)
    lines = []
    if task := task_file(run, entry, attempt):
        lines.append(f"The task this run works on: {task} (its fields, its design file, the ask and its comments; "
                     "read it there, not from the tracker).")
    if entry.get("inputs"):
        values = input_values(project, run, entry, attempt)
        lines.append("Your inputs:")
        for name, item in entry["inputs"].items():
            what = _ABOUT[sdlc.input_kind(item)](item)
            lines.append(f"- {name}: {values[name]}{what}")
    if said := approval_notes(project, run):
        lines.append("The person approved and added these notes (for your work; nothing to re-check):\n" + "\n".join(said))
    if sent := feedback(project, run, entry) if again else "":
        lines.append(sent)
    if sent and (files := reentry_files(run, entry, attempt)):  # a step first entered by an outcome route has none
        lines.append(f"Read also, in {files[0].parent}: previous.md (your last attempt "
                     "and what it left) and changes.md (what changed in the work since, with the command that shows the "
                     "patch); feedback.md holds this paragraph. A file missing there could not be written.")
    lines.append(f"Save any file worth keeping (for a later step, or for the person who decides) in {out}; repo "
                 "changes stay in the repo, where the factory commits them after this step: never save a copy of a "
                 "repo file there, the commit is its record.")
    from_repo = sdlc.made_from_repo(entry.get("makes", []), entry.get("inputs", {}))
    if own := [m for m in entry.get("makes", []) if m not in from_repo]:
        lines.append("This step must save there: " + ", ".join(own) + ".")
    if from_repo:
        lines.append("This step must write in the repo: " + ", ".join(from_repo.values()) + "; the factory keeps "
                     "it as committed after this step.")
    return "\n".join(lines)


def task_file(run: runlog.Run, entry: dict[str, Any], attempt: int) -> Path | None:
    """Where an agent step of a run on a task finds the task (the source `task`, in its inputs folder: the same file a
    step that names the source as an input gets); None for a run on no task. Pure: `_begin` writes it."""
    if entry.get("kind") != "agent" or not run.on("task"):
        return None
    return inputs_folder(run.id, entry["id"], attempt) / "task.md"


REENTRY_FILES = ("feedback.md", "previous.md", "changes.md")  # what an agent step that runs again is given


def _mine(entry: dict[str, Any]) -> frozenset[str]:
    """The step ids whose attempts are this step's earlier attempts: itself, and the step it resumes."""
    return frozenset({entry["id"], entry.get("resume") or entry["id"]})


def reentry_files(run: runlog.Run, entry: dict[str, Any], attempt: int) -> list[Path]:
    """The files a step that ended before in this run (a revision: or the step it resumes) is given (`REENTRY_FILES`, in the `reentry/` folder of the
    inputs folder of `attempt`: a folder of their own, so no template or source input of the same name overwrites one);
    [] the first time. Pure, so flow_next names them before the step begins; `_write_reentry` writes them."""
    if not any(r.ended and r.step in _mine(entry) for r in run.steps):
        return []
    folder = inputs_folder(run.id, entry["id"], attempt) / "reentry"
    return [folder / name for name in REENTRY_FILES]


def _reasons(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> list[str]:
    """What sent the step back since its last attempt, one line each: a person who asked for changes or a revision (with
    their words),
    a step that failed or was rejected (with its note). The first time: the failure right before it, when that step's
    `exits` routed the word it reported here (a merge conflict sent to the step that resolves it); else []. A route
    target whose `when` is unset is skipped (its row comes between), so the step after it is not told it was sent back:
    it runs as a first entry."""
    rows = [r for r in run.steps if r.ended]
    mine = [i for i, r in enumerate(rows) if r.step in _mine(entry)]
    if not mine:
        prev = rows[-1] if rows else None
        by = {e["id"]: e for e in plan(project, run.process)}
        if prev is None or prev.result != "failed" or not prev.cause \
                or prev.cause not in ((by.get(prev.step) or {}).get("exits") or {}):
            return []
        said = next((str(o.get("note") or "").strip() for o in runlog.outputs(run.id) if o["seq"] == prev.seq), "")
        return [f"- {by[prev.step]['name']} failed" + (f": {said}" if said else "") + "."]
    by = {e["id"]: e for e in plan(project, run.process)}
    written = runlog.outputs(run.id)
    notes = {o["seq"]: str(o.get("note") or "").strip() for o in written}
    summaries = {o["seq"]: str(o.get("summary") or "").strip() for o in written}
    why = []
    for r in rows[mine[-1]:]:
        if not _sends_back(r, by) and not _routed(r, by):
            continue
        name, said = (by.get(r.step) or {}).get("name", r.step), notes.get(r.seq, "")
        if r.result in ("changes", "revise") and said:
            why.append(f"- {name}: the person asked for changes, in these words: {said}")
        elif r.result in ("changes", "revise"):
            why.append(f"- {name}: the person asked for changes. Read what they asked for in the task's and the pull "
                       "request's comments (`factory task show`, `gh pr view --comments`) and in the design's Open "
                       "Questions, then do that.")
        elif r.result in ("failed", "rejected"):
            why.append(f"- {name} {r.result}" + (f": {said}" if said else "") + ".")
        elif _routed(r, by):  # a passing word: what its command said is its summary
            said = summaries.get(r.seq) or said
            why.append(f"- {name} reported {r.cause}" + (f": {said}" if said else "") + ".")
    return why


def _routed(row: runlog.StepRow, by: dict[str, dict[str, Any]]) -> bool:
    """A step that passed reporting a word its `exits` routed (the build's wider scope, sent to the approval)."""
    return row.result == "ok" and bool(row.cause) and row.cause in ((by.get(row.step) or {}).get("exits") or {})


def goes_on(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> str:
    """What the step's own session is told when the run comes back to it with nothing sent back: its last attempt
    ended done, a later step routed a word (and a person said yes to what it asked), and no failure, rejection or
    request for changes came between. The session goes on from where it was, so only what is left is done; ""
    when the step starts afresh."""
    rows = [r for r in run.steps if r.ended]
    mine = [i for i, r in enumerate(rows) if r.step in _mine(entry)]
    if not mine or rows[mine[-1]].result != "ok":
        return ""
    by = {e["id"]: e for e in plan(project, run.process)}
    since = rows[mine[-1] + 1:]
    if any(_sends_back(r, by) for r in since) or not any(_routed(r, by) for r in since):
        return ""
    return feedback(project, run, entry)


def _sends_back(row: runlog.StepRow, by: dict[str, dict[str, Any]]) -> bool:
    """A row that sends the run back (the one rule `_reasons` and `catches_up` read): a person's changes or revision, a rejection,
    a failure, but not one that sent nothing back: the world's (`world`), the engine's (`engine`), a step a person
    resumed (`resumed`), each of which runs the same step again, or one `on_fail: continue` goes on past."""
    if row.result in ("revise", "changes", "rejected"):
        return True
    return row.result == "failed" and row.cause not in (runlog.WORLD, runlog.ENGINE) and not runlog.resumed(row.cause) \
        and (by.get(row.step) or {}).get("on_fail") != "continue"


def sent_back(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> bool:
    """The step runs again because something sent it back: what the catch-up merge before it (#362) is for."""
    return bool(_reasons(project, run, entry))


def catches_up(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> bool:
    """The factory merges the default branch into the run's branch before this step: an engine run, the step was sent
    back, and it is the round's first agent step (no agent step has begun since the last row that sent the run back,
    `_sends_back`; a step skipped for its `when` began nothing). Later steps of the round work on the branch that step
    brought current; one of them may come after the round's push, where a merge would leave the branch ahead of its
    pull request and a decision bound to a head the pull request does not have. Pure: reads the run log only."""
    if run.executor != "engine" or not sent_back(project, run, entry):
        return False
    rows = [r for r in run.steps if r.ended]
    by = {e["id"]: e for e in plan(project, run.process)}
    last = max((i for i, r in enumerate(rows) if _sends_back(r, by)), default=-1)
    return not any((by.get(r.step) or {}).get("kind") == "agent" and r.result != "skipped" for r in rows[last + 1:])


def feedback(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> str:
    """The paragraph a step that runs again is told first, in its prompt and in feedback.md: why it runs again, what
    the factory did before it, and the check it owes. A stage whose work is done on paper (every item ticked) would
    otherwise report done and send the run round again. Only a step whose block `changes_code` is told to run the
    tests it names: they have nothing to judge in any other's work. "" the first time, unless an outcome route sent the run
    to it (`_reasons`). Pure: reads the run log only."""
    mine = [r for r in run.steps if r.ended and r.step in _mine(entry)]
    why = _reasons(project, run, entry)
    if not mine and not why:
        return ""
    cut = (["- Your last attempt was interrupted (the machine slept): carry on from what it left."]
           if mine and mine[-1].result == "interrupted" else [])
    merged = ("\nThe factory merges origin/" + project.cfg.default_branch + " into the branch before this step. "
              "Resolve any conflict it leaves (`git status`) and do not merge or commit it yourself: the factory commits."
              if why and catches_up(project, run, entry) else "")
    lines = cut + why or ["- Nothing sent it back: the run came round to it again."]
    tests = (", and run the tests you name for what you change (the full suite is CI's),"
             if entry.get("changes_code") else "")
    return "This step runs again. What sent it back:\n" + "\n".join(lines) + merged + (
        f"\nThe work may be done on paper (a ticked checklist): check it against this{tests} before you report it done.")


def _previous_text(run: runlog.Run, last: runlog.StepRow, record: dict[str, Any]) -> str:
    """previous.md: the step's last attempt as the run log has it."""
    kept = ", ".join(k["name"] for k in record.get("kept") or []) or "none"
    files = [f["path"] for f in record.get("files") or []]
    changed = ", ".join(files) if files else "nothing"
    commit = f" (commit {record['commit_sha'][:10]})" if record.get("commit_sha") else ""
    return "\n".join([
        "# Your last attempt", "",
        f"- Attempt {last.attempt} ended {last.result}.",
        f"- Its kept files, in {outputs.folder(run.id, last.step, last.attempt)}: {kept}.",
        f"- It changed in the repo{commit}: {changed}.",
        f"- It said: {record.get('summary') or 'nothing'}",
    ]) + "\n"


def _changes_text(project: sdlc.Project, root: Path, base: str, now: str, now_head: str = "") -> str:
    """changes.md: each path of the branch's own that differs between the work as the step's last attempt left it
    (`base`, its commit) and the work as this attempt began (`now`, the tree `_open_outputs` recorded, on the commit
    `now_head`), with the command that shows one path's patch: the agent reads a diff only where it needs one. A path
    only the catch-up merge of the default branch changed is the default branch's, not the branch's: it is counted in
    one line, never listed (`outputs.branch_paths`; when that cannot be told every path is listed). Each git read is
    one answer within the liveness bound (runner.outside): a hung git is "could not be told", never a step that fails."""
    title = "# What changed since your last attempt\n\n"
    files = None
    theirs: list[dict[str, Any]] = []
    if base and now:
        try:
            files = outputs.changes(root, base, now, outputs.sort_rules(project.cfg))
            branch = project.cfg.default_branch
            mine = (outputs.branch_paths(root, base, base, branch) if now_head else None)
            ours = outputs.branch_paths(root, now_head, now, branch) if mine is not None else None
            if mine is not None and ours is not None:
                theirs = [f for f in files if f["path"] not in mine | ours]
                files = [f for f in files if f["path"] in mine | ours]
        except (OSError, subprocess.SubprocessError):  # a pruned base, no repo, a hung git: unknown, never a failure
            files = None
    if files is None:
        return title + "It could not be told: read the work as it is.\n"
    merged = ([f"The merge of origin/{project.cfg.default_branch} brought in {len(theirs)} path(s) besides: not this "
               "branch's change."] if theirs else [])
    if not files:
        return title + "\n".join(["Nothing of the branch's own changed." if theirs else "Nothing in the work changed.",
                                  *merged]) + "\n"
    lines = [f"{len(files)} path(s) changed. The patch of one: `git diff {base} -- <path>` (a path added since and "
             "not committed shows no patch there: read the file itself).", *merged, ""]
    lines += [f"- {f['path']}: {f['change']}" + (f" (+{f['added']} -{f['removed']})" if f["added"] is not None else "")
              for f in files]
    return title + "\n".join(lines) + "\n"


FULL_REVIEW = "full review"  # the person's words that ask a review gate to review in full (any case)


def review_plan(project: sdlc.Project, run: runlog.Run, step: str, root: Path,
                chosen: list[dict[str, Any]], mode: str = "code") -> dict[str, Any] | None:
    """What the review `step` of the run (the gate's, or a design's: `mode`) reviews when it runs again
    (`lenses.plan_review`), from state alone: its latest attempt that ended ok and kept a report (`lenses.REPORT`), the
    person's words since (FULL_REVIEW asks for a full one), the bar the step after it holds the report to
    (`factory:review-bar`'s `fix`), and the branch's own change since the commit that attempt left (a design review
    commits the findings it applied, which are not a move; a path only the default branch's catch-up merge changed is
    not the branch's: `outputs.branch_paths`). The lenses a move calls for are those of the mode: a diff's by its paths
    and added lines, a design's by its paths and added words. With the plan, what a lens that runs again is told:
    `earlier` (the report's path), `words` and `since` (that commit). None when the step has not ended before."""
    rows = [r for r in run.steps if r.step == step and r.ended]
    if not rows:
        return None
    records = {o["seq"]: o for o in runlog.outputs(run.id)}
    earlier, since, kept, left = None, rows[-1].seq, "", ""
    for r in reversed(rows):
        if r.result == "ok" and any(k.get("name") == lenses.REPORT for k in records.get(r.seq, {}).get("kept") or []):
            kept = str(outputs.folder(run.id, step, r.attempt) / lenses.REPORT)
            earlier, _ = lenses.read_report(Path(kept))
            since, left = r.seq, str(records[r.seq].get("head") or "")
            break
    words = " ".join(str(records.get(r.seq, {}).get("note") or "") for r in run.steps
                     if r.seq > since and r.result in ("changes", "revise"))
    entries = plan(project, run.process)
    order = [e["id"] for e in entries]
    bars = [e for e in entries[order.index(step) + 1:] if e.get("role") == "bar"] if step in order else []
    bar = lenses.bar_of(input_values(project, run, bars[0], 1).get("fix", "")) if bars else lenses.bar_of("")
    moved: list[str] | None = None
    added: list[str] = []
    head = left or str((earlier or {}).get("head") or "")  # the commit the attempt left, else the one it read
    if earlier is not None and head:
        branch = project.cfg.default_branch
        try:
            names = outputs._git(root, "diff", "--name-only", "-z", "--no-renames", head, "HEAD")
            mine = outputs.branch_paths(root, head, head, branch)
            ours = outputs.branch_paths(root, "HEAD", "HEAD", branch)
            if mine is not None and ours is not None:
                moved = [n for n in names.split("\0") if n and n in mine | ours]
                if moved:
                    added = lenses.added_lines(outputs._git(root, "diff", "-U0", "--no-renames", head, "HEAD", "--",
                                                            *moved))
        except (OSError, subprocess.SubprocessError):  # a head git no longer has, a hung git: unknown, so full
            moved = None
    calls = ({c["name"] for c in lenses.calls_for(project.cfg, mode, paths=moved, added=added,
                                                  text="\n".join(added))["lenses"]} if moved else set())
    rules = config_mod.protected_paths(project.cfg)
    rules_moved = bool(moved and lenses.matching([*rules, *(f"{r}/**" for r in rules), "CLAUDE.md", "**/CLAUDE.md"],
                                                 moved))
    decided = lenses.plan_review(chosen, earlier=earlier, asked_full=FULL_REVIEW in words.lower(), moved=moved,
                                 moved_calls=calls, rules_moved=rules_moved, bar=bar)
    # what a lens that runs again is told: the earlier report, the person's words, and the head the move is from
    return {**decided, "earlier": kept if earlier is not None else "", "words": words.strip(), "since": head}


def _write_reentry(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any], row: runlog.StepRow) -> None:
    """Write the files `reentry_files` names that are missing: once per attempt, so a begin tried again changes
    nothing and one cut off before it wrote them writes the rest. Called after `_open_outputs`, which recorded the tree
    this attempt begins from (after the catch-up merge), so changes.md never holds the attempt's own work, and counts
    what the merge brought in apart from the branch's own change. Each file is written whole (a temporary file, then a rename). A file that cannot be written
    (`OSError`, a folder it may not look in among them) is left unwritten: the step begins as usual."""
    try:
        missing = [p for p in reentry_files(run, entry, row.attempt) if not p.exists()]
        if not missing:
            return
        last = [r for r in run.steps if r.ended and r.step in _mine(entry)][-1]
        records = {o["seq"]: o for o in runlog.outputs(run.id)}
        record = records.get(last.seq, {})
        texts: dict[str, Callable[[], str]] = {
            "feedback.md": lambda: feedback(project, run, entry) + "\n",
            "previous.md": lambda: _previous_text(run, last, record),
            "changes.md": lambda: _changes_text(project, Path(run.root),
                                                record.get("head") or record.get("after") or "",
                                                records.get(row.seq, {}).get("base") or "",
                                                records.get(row.seq, {}).get("head") or ""),
        }
        missing[0].parent.mkdir(parents=True, exist_ok=True)
        for path in missing:
            part = path.with_name(path.name + ".part")
            part.write_text(texts[path.name]())
            part.replace(path)
    except OSError:  # a full disk, a folder it cannot make or look in: the files are not written, the step begins
        pass


def _open_outputs(run: runlog.Run, row: runlog.StepRow, base: str = "") -> None:
    """A step attempt starts: its output folder, the working tree it starts from (`base`: the tree a person's
    session started from, when the step's work is already done) and the commit it starts on (`head_moved` reads it)."""
    outputs.folder(run.id, row.step, row.attempt).mkdir(parents=True, exist_ok=True)
    root, head = Path(run.root), ""
    if not base:
        try:
            base = outputs.snapshot(root)
        except OSError:
            base = ""
    with contextlib.suppress(OSError):
        head = outputs.head(root) if outputs.is_repo(root) else ""
    runlog.output_begin(run.id, row.seq, row.step, row.attempt, base, head)


def head_moved(run: runlog.Run, row: runlog.StepRow) -> str:
    """Why an agent step broke its contract by moving HEAD (a commit, a merge, a rebase, a reset) while it ran, ""
    when it did not: every commit is the factory's, made after the step from what it left (`_close_outputs`)."""
    record = next((o for o in runlog.outputs(run.id) if o["seq"] == row.seq), None)
    began, root = (record or {}).get("head") or "", Path(run.root)
    if not began:
        return ""
    try:
        now = outputs.head(root)
    except OSError:
        return ""
    if now == began:
        return ""
    return (f"HEAD moved during the step ({began[:10]} to {now[:10] or 'none'}): an agent step never commits, merges, "
            "rebases or resets; it leaves its changes in the worktree and the factory commits them")


UNREAD = targets.UNREAD


def commit_message(project: sdlc.Project, run: runlog.Run, row: runlog.StepRow, entry: dict[str, Any], ok: bool,
                   files: list[dict[str, Any]]) -> str:
    """The message of the commit a step's changes land as, on main too (the lane fast-forwards), and the only way a
    commit of a run is named (an agent makes none: `head_moved`). Its subject is the work's name with the step, in the
    project's style (`delivery.headline`, which names the PR too). The body: the files it changed, the step, run and attempt it came from, then the
    subject's reference as a PR names it ("Part of #12", `targets` `mention`), last, where a trailer is read. What
    cannot be read (a task not in the board's copy, a tracker that cannot be opened) is left out: the commit is never
    refused."""
    _, mention = targets.naming(project.cfg, run.target, run.subject)
    # git's convention: the subject is the message's first line, whole; what it changed is the body, every path
    subject = " ".join(delivery.headline(project.cfg, run, entry["name"]).split())
    paths = [f["path"] for f in files]
    changed = (f"Changed {outputs.tally_words(files)}: " + ", ".join(paths) + ".") if paths else ""
    origin = (f"{entry['name']}, in {run.process} run {run.id}, step {row.seq}" + (f" (attempt {row.attempt})" if row.attempt > 1 else "")
              + f": {'ok' if ok else 'failed'}.")
    return "\n\n".join(p for p in (subject, changed, origin, mention) if p)


def keep_committed(root: Path, out: Path, from_repo: dict[str, str]) -> None:
    """The files a step makes from the repo (`sdlc.made_from_repo`), kept as the repo's head holds them once the step's
    commit is made (a worktree that is no repo: as the file stands): each replaces whatever the step saved under that
    name, and one the head lacks is not kept, so not made."""
    for name, rel in from_repo.items():
        target = out / name
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            target.unlink(missing_ok=True)
            if not outputs.is_repo(root):
                if (root / rel).is_file():
                    out.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(root / rel, target)
                continue
            shown = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=root, capture_output=True,
                                   timeout=runner.liveness_bound(), stdin=subprocess.DEVNULL)
            if shown.returncode == 0:
                out.mkdir(parents=True, exist_ok=True)
                target.write_bytes(shown.stdout)


def _close_outputs(project: sdlc.Project, run: runlog.Run, row: runlog.StepRow, entry: dict[str, Any],
                   ok: bool, problem: str = "") -> tuple[bool, dict[str, Any]]:
    """A step attempt ends: what changed (sorted by kind) committed as one commit (`commit_message`), its kept
    files and result recorded. A step that ends ok without a file it `makes` fails. A revision's note says which
    session it ran in (`agentsession.how`). (ok, the outputs)"""
    root, out = Path(run.root), outputs.folder(run.id, row.step, row.attempt)
    record = next((o for o in runlog.outputs(run.id) if o["seq"] == row.seq), None)
    if record is None:  # begun before outputs were recorded: start from here
        _open_outputs(run, row)
        record = next(o for o in runlog.outputs(run.id) if o["seq"] == row.seq)
    notes: list[str] = [problem] if problem else []
    files: list[dict[str, Any]] = []
    after = made = ""
    try:
        after = outputs.snapshot(root)
        files = outputs.changes(root, record["base"], after, outputs.sort_rules(project.cfg))
        made = outputs.commit(root, outputs.touched(root, record["base"], after),
                              commit_message(project, run, row, entry, ok, files))
    except OSError as e:
        ok = ok and not outputs.merging(root)  # a step that left the merge open has not done its work
        notes.append(f"repo changes not committed: {e}")
    from_repo = sdlc.made_from_repo(entry.get("makes", []), entry.get("inputs", {}))
    keep_committed(root, out, from_repo)
    kept = outputs.kept(out)
    summary, links, problem = outputs.read_result(out)
    if problem:
        notes.append(problem)
    made_files = {k["name"] for k in kept if k["bytes"] > 0}  # an empty file is not made: a decision must not show a blank
    missing = [m for m in entry.get("makes", []) if m not in made_files]
    if ok and missing:
        ok = False
        notes.append("did not make " + ", ".join(f"{m} (no {from_repo[m]} in the repo)" if m in from_repo else m
                                                 for m in missing))
    how = agentsession.how(run.id, row.step)
    with contextlib.suppress(OSError):
        if said := how.read_text().strip():
            notes.append(f"session: {said}")
    found = {"after": after, "head": outputs.head(root) if outputs.is_repo(root) else "", "commit_sha": made,
             "files": files, "kept": kept, "summary": summary, "links": links, "note": "; ".join(notes)}
    runlog.output_end(run.id, row.seq, **found)
    how.unlink(missing_ok=True)  # said once: a later attempt says its own
    return ok, {"out": str(out), "commit": made, "files": files, "changed": outputs.tally_words(files),
                "kept": kept, "summary": summary, "links": links, "note": found["note"]}


def run_action(root: Path, action: dict[str, Any], env: dict[str, str], log: Path | None = None,
               started: Callable[[int], None] | None = None, always: bool = False, *,
               lines: int | None = None) -> dict[str, Any]:
    """One `before`/`after` action or command, in the repo's root: its name, kind, exit code, time and an excerpt of
    its output of `lines` (the project's `logs.excerpt_lines`, excerpt.py: what names a failure first, then the end,
    and where the whole is; None: the whole of it), for whoever runs the step; the run log keeps only the code and the time. `log`: where
    the full output of one that failed is kept. It runs until it ends: the factory gives it no time of its own (a step that waits ends
    at its own declared wait), only a `timeout_seconds` its project declared stops it. It runs in its own process
    group, and stopped (at that limit, or the step stopped under it: a cancel, a shutdown) the whole group goes with
    it. `started` is told the group's id once it runs, so whoever runs the step can stop it."""
    if "run" in action:
        argv, kind = ["sh", "-c", action["run"]], "command"
    else:
        argv, kind = [str(root / action["script"]), *action.get("args", [])], "script"
    name = action.get("name") or action.get("run") or action.get("script")
    timeout = action.get("timeout_seconds")
    started_at = time.monotonic()
    try:
        # one stream, in the order it was written: what a command prints last (a test run's verdict) stays last
        proc = subprocess.Popen(argv, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        proc, code, output = None, 127, f"could not run: {e.strerror or e}"
    if proc is not None:
        try:
            if started is not None:
                started(proc.pid)
            wrote, _ = proc.communicate(timeout=timeout)
            code, output = proc.returncode, gh_mod.without_hints(wrote or "")
        except subprocess.TimeoutExpired:
            runner.stop_group(proc)
            wrote = gh_mod.without_hints(proc.communicate()[0] or "")
            code, output = causes.TIMED_OUT, wrote + ("\n" if wrote and not wrote.endswith("\n") else "") + f"timed out after {timeout} s"
        except BaseException:
            runner.stop_group(proc)  # the step stopped under it: the command goes, with all it started
            raise
    result = {"name": name, "kind": kind, "code": code, "seconds": round(time.monotonic() - started_at, 3),
              "blocking": action.get("blocking", True),
              "lines": len(output.splitlines()), "said": said_digest(output)}  # the whole of it, as two tries of one failure compare
    if log is not None and (code != 0 or always):  # `always`: a passing command's whole output is kept too
        with contextlib.suppress(OSError):
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(f"$ {name}\n{output}")
            result["log"] = str(log)
    said = output.strip("\n")
    result["excerpt"] = said if lines is None else excerpt.excerpt(said, lines, result.get("log", ""))
    return result


def _actions(run: runlog.Run, seq: int, attempt: int, step: str, phase: str,
             actions: list[dict[str, Any]], given: dict[str, str] | None = None,
             started: Callable[[int], None] | None = None, waits: bool = False,
             whole: bool = False, *, lines: int) -> tuple[bool, list[dict[str, Any]]]:
    """Run the actions in order, each recorded; stop at the first blocking failure, and (`waits`: a step whose block
    may wait on an event) at a command that says the step waits (its result's `waits`: what comes after it runs once
    the event came). (all blocking ones passed, results). `started`: told each one's process group as it starts.
    `whole`: each command's whole output is kept in the step's folder (`output-<n>.txt`), passed or failed; else only
    a failed one's, in `log.txt`."""
    results = []
    out = outputs.folder(run.id, step, attempt)
    failed_log = out / ("log.txt" if phase == "run" else f"{phase}-log.txt")  # a failed command's whole output
    failed_log.unlink(missing_ok=True)  # each run of the phase says anew: one that now passes leaves no old failure's
    for n, action in enumerate(actions, 1):
        log = out / f"output-{n}.txt" if whole and phase == "run" else failed_log
        result = run_action(Path(run.root), action, _env(run, step, phase, attempt, given), log, started,
                            always=whole and phase == "run", lines=lines)
        runlog.hook(run.id, seq, phase, str(result["name"]), result["kind"], result["code"], result["seconds"])
        results.append(result)
        if result["code"] != 0 and result["blocking"]:
            return False, results
        if waits and outputs.read_waits(out) is not None:
            break
    return True, results


def _why(results: list[dict[str, Any]]) -> str:
    """Why the actions stopped: the blocking one that failed, its exit code and what it printed, as its excerpt
    (run_action), so a person reads the reason without re-running the hook."""
    failed = next((r for r in reversed(results) if r["code"] != 0 and r["blocking"]), None)
    if failed is None:
        return ""
    said = failed["excerpt"]
    return f"`{failed['name']}` failed ({causes.said(failed['code'])})" + (f":\n{said}" if said else "")


CAUSE = re.compile(r"error|cannot|can't|not found|no such|no rule|failed|\bfail\b|refused|denied|missing|not permitted", re.I)
NOT_A_CAUSE = re.compile(r"\b0 (failed|errors?)\b|\b(failed|errors?)[:=] ?0\b", re.I)  # "2 passed; 0 failed" names no problem


def cause_line(tail: list[str]) -> str:
    """The line of a command's output that says why it failed: the first of the last forty that names a problem, with
    the last line after it when that is another (what the command ended on); else the last line."""
    text = [line.strip() for line in tail[-40:] if line.strip()]
    if not text:
        return ""
    cause = next((line for line in text if CAUSE.search(line) and not NOT_A_CAUSE.search(line)), text[-1])
    return cause if cause == text[-1] else f"{cause} | ... | {text[-1]}"


def failure_lines(output: str) -> list[str]:
    """What a person needs of a failed command's whole output: the first line that names a problem, then the line it
    ended on (a test run's verdict) when that is another. A view: the whole output stays in its file."""
    text = [line.strip() for line in output.splitlines() if line.strip()]
    first = next((line for line in text if CAUSE.search(line) and not NOT_A_CAUSE.search(line)), "")
    return [line for line in dict.fromkeys([first, text[-1] if text else ""]) if line]


def begin(project: sdlc.Project, run_id: str, step: str, model: str = "", own_session: bool = False,
          attempt: int = 0, base: str = "") -> dict[str, Any]:
    """An agent step starts: recorded with its model (its own on a subagent or in a session of its own, as every
    engine step is; else the conversation's, as given), then its `before` actions run. A blocking failure ends the
    step as failed. `attempt` names the try that is meant (the engine's): run again, it changes nothing. `base`:
    the tree a person's own session started from, when it did the step's work: what the step changed is measured from
    there, and nothing is merged into work already done."""
    with _one(run_id, step, attempt):
        if row := _ended(_reload(run_id), step, attempt):
            return {**_recorded(_reload(run_id), row), "ok": False}  # already closed: no agent to start
        return _begin(project, run_id, step, model, own_session, base)


def _begin(project: sdlc.Project, run_id: str, step: str, model: str, own_session: bool,
           base: str = "") -> dict[str, Any]:
    run = _reload(run_id)
    entry = _expect(project, run, step, ("agent",))
    if unlanded := [why for sid, why in sdlc.landing_problems(project, run.process) if sid == step]:
        raise FlowError("; ".join(unlanded))  # a resumed run passes no `starts.check`
    if (open_row := run.open_step) is not None:
        if not any(o["seq"] == open_row.seq for o in runlog.outputs(run.id)):  # a begin cut off before it recorded the tree
            _open_outputs(run, open_row, base)
        _write_reentry(project, run, entry, open_row)  # a begin cut off before it wrote them
        return {"step": step, "ok": True, "already": True, "hooks": [], "attempt": open_row.attempt,
                "out": str(outputs.folder(run.id, step, open_row.attempt)),
                "context": context(project, entry, run, open_row.attempt)}
    used = entry["model"] if entry["runs"] == "subagent" or own_session else model
    behind = ""
    # it works on the branch as it is now: sent back, or its block is there to bring the branch up to date; never
    # when a person's own session already did the step's work (`base`)
    if not base and (entry.get("merges_main") or catches_up(project, run, entry)):
        try:
            outputs.catch_up(Path(run.root), project.cfg.default_branch)
        except OSError as e:
            behind = str(e)
    row = runlog.begin(run_id, step, used)
    _open_outputs(run, row, base)  # after the merge: what it brought in is not this step's change
    _write_reentry(project, run, entry, row)  # from the tree _open_outputs recorded, after the merge
    given, problem = prepare_inputs(project, run, entry, row.attempt)
    if (task := task_file(run, entry, row.attempt)) and not problem:
        try:  # written by code, once per attempt: no skill looks the task or its design file up (engineering rules §7)
            sources.make("task", Path(run.root), run, task)
        except sources.SourceError as e:
            problem = f"the task: {e}"
    if not base and not problem and (asks := _no_progress(project, run_id, entry, row)):  # nothing it reads changed
        return {"step": step, "ok": False, "model": used, "attempt": row.attempt, "hooks": [], "asks": asks,
                "out": str(outputs.folder(run.id, step, row.attempt)), "context": context(project, entry, run, row.attempt)}
    problem = behind or problem
    ok, results = (False, []) if problem else _actions(run, row.seq, row.attempt, step, "before", entry["before"],
                                                       given, lines=project.cfg.logs.excerpt_lines)
    found: dict[str, Any] = {}
    if not ok:
        problem = problem or _why(results)
        _, found = _close_outputs(project, run, row, entry, False, problem)
        runlog.end(run_id, "failed", cause=runlog.CHANGE)  # what it needs (a merge, an input, a check) is the change's
    return {"step": step, "ok": ok, "model": used, "attempt": row.attempt, "hooks": results,
            "out": str(outputs.folder(run.id, step, row.attempt)), "context": context(project, entry, run, row.attempt),
            **({"outputs": found} if found else {}), **({"problem": problem} if problem else {})}


def end(project: sdlc.Project, run_id: str, step: str, result: str, problem: str = "",
        attempt: int = 0, checked: bool = False, cause: str = "",
        lost: Callable[[str], bool] | None = None) -> dict[str, Any]:
    """A step ends on the engine's word, not its own commands': an agent step as its session ends, or a step of either
    kind whose activity the server gave up on (`lost`: whether the machine slept from a time, the step's start, until
    then, by its record). The step's own kind says how it ends. An agent step: when the agent says ok, its `after`
    actions run and a blocking failure makes it failed; HEAD that moved breaks its contract (`_end`). A lost script
    step ends as its commands' own end would (`_close_script`: the world's failure, no HEAD rule, the script's own
    round). Lost while the machine slept: `interrupted`, no verdict, it runs again. A try of the step still running
    holds its attempt (`_one`), so this waits for it and says what it recorded (a script try's own answer: ok, `asks`,
    `waiting`); what a script try that ended ok owes (what it announces, its events, its handover) is `execute`'s to
    say, asked again for the same attempt, where the engine sends it.
    `problem`: why it failed, when the caller knows (kept as the step's note, where a person reads it). `checked`: the
    `after` actions already ran (`check`), so they do not run again: the step ends on `result`. `cause`: the failure's
    class where it happened (causes.py: `world`, `budget`, `contract`); none is the change's (`change`)."""
    if result not in ("ok", "failed", "interrupted"):
        raise FlowError("a step ends ok, failed or interrupted (the machine slept through it)")
    with _one(run_id, step, attempt):
        run = _reload(run_id)
        if row := _ended(run, step, attempt):
            return _recorded(run, row)
        if plan_kind(project, run.process, step) == "script":
            return _lost_script(project, run, step, attempt, problem, lost)
        open_step = run.open_step
        if lost is not None and open_step is not None and open_step.step == step and lost(open_step.begun):
            result, cause = "interrupted", ""
        return _end(project, run_id, step, result, problem, checked, cause)


def _lost_script(project: sdlc.Project, run: runlog.Run, step: str, attempt: int, problem: str,
                 lost: Callable[[str], bool] | None) -> dict[str, Any]:
    """A script step whose try the server gave up on, and that no try of it still running ended (its worker gone):
    its open row ends as its commands' own end would (`_close_script`). A try that gave its answer and left its row
    open on purpose, asking a person whether it runs again (`asks`) or held for an event its commands said it waits
    for (`waiting`), has ended: that answer is its end, said again, and nothing is closed or kept a second time. A
    woken step's re-read lost before its commands said so ends as lost, though the run is still held for the old wait."""
    if lost is None:
        raise FlowError(f"script step `{step}` ends by its own commands (execute), or when its try was lost")
    row = run.open_step
    if row is None or row.step != step or attempt and row.attempt != attempt:
        raise FlowError(f"step `{step}` (attempt {attempt}) is not the open step of run `{run.id}`")
    entry = _expect(project, run, step, ("script",))
    # a wait is this try's own only when its commands said it (their result file, which each read removes as it
    # starts): a woken step's re-read that was lost still has the run held for the old wait, and ends as lost
    said_waits = outputs.read_waits(outputs.folder(run.id, step, row.attempt)) is not None
    said = "asks" if asks_again(run) == step else "waiting" if said_waits and runlog.waiting(run) else ""
    if said:
        return {"step": step, "ok": False, "result": said, "attempt": row.attempt, "already": True,
                "asks": agentsession.asked(run.id, step) if said == "asks" else "", "hooks": [], "outputs": {},
                "announce": "", "events": [], "starts": [], "hands_over": entry.get("hands_over", [])}
    return _close_script(project, run, row, entry, False, problem, [], lost, lost_try=True)


def _end(project: sdlc.Project, run_id: str, step: str, result: str, problem: str, checked: bool = False,
         cause: str = "") -> dict[str, Any]:
    run = _reload(run_id)
    open_step = run.open_step
    if open_step is None or open_step.step != step:
        raise FlowError(f"step `{step}` is not the open step of run `{run_id}`")
    entry = {e["id"]: e for e in plan(project, run.process)}[step]
    results: list[dict[str, Any]] = []
    if result == "ok" and not checked:
        given = input_values(project, run, entry, open_step.attempt)
        ok, results = _actions(run, open_step.seq, open_step.attempt, step, "after", entry.get("after", []), given,
                                 lines=project.cfg.logs.excerpt_lines)
        result = "ok" if ok else "failed"
        problem = problem or _why(results)
    if asked := _asks_note(run_id, open_step):
        problem = f"{problem}; {asked}" if problem else asked
    if result != "interrupted" and (moved := head_moved(run, open_step)):
        result, cause, problem = "failed", runlog.CONTRACT, f"{problem}; {moved}" if problem else moved
    ok, found = _close_outputs(project, run, open_step, entry, result == "ok", problem)
    if result == "ok" and not ok:
        result = "failed"
    cls = (cause or runlog.CHANGE) if result == "failed" else ""
    asks = _failed_again(run_id, open_step, cls, failure_cause(results, problem), problem, ends="failed") \
        if result == "failed" and _runs_again(entry, cls) else ""
    if asks:  # the same failure again: a person says whether it runs again; the step stays open until they do
        agentsession.ask(run_id, step, asks, AGAIN)
        return {"step": step, "ok": False, "result": "asks", "asks": asks, "hooks": results, "outputs": found}
    runlog.end(run_id, result, cause=cls)
    return {"step": step, "ok": result == "ok", "result": result, "hooks": results, "outputs": found}


def check(project: sdlc.Project, run_id: str, step: str, attempt: int = 0,
          discussed: bool = False) -> dict[str, Any]:
    """An agent step said it is done: run its `after` actions, recorded as hooks, and leave the step open.
    {ok, hooks, why, feedback, asks}: `why` names the failing check and its output, `feedback` is the prompt that
    sends it back to the agent. A check that failed the same way it did before in this run is not sent back: `asks` is
    the question its open step waits on instead (`_failed_again`), whose `continue` gives the session `feedback`.
    `discussed`: a person's session did the work, and may not have left a file the step `makes`: that fails too, so
    the session is asked for it instead of the step failing."""
    with _one(run_id, step, attempt):
        run = _reload(run_id)
        open_step = run.open_step
        if open_step is None or open_step.step != step:
            raise FlowError(f"step `{step}` is not the open step of run `{run_id}`")
        entry = {e["id"]: e for e in plan(project, run.process)}[step]
        given = input_values(project, run, entry, open_step.attempt)
        ok, results = _actions(run, open_step.seq, open_step.attempt, step, "after", entry.get("after", []), given,
                                 lines=project.cfg.logs.excerpt_lines)
        why, said = ("", "") if ok else (_why(results), check_feedback(results))
        if ok and discussed:
            out = outputs.folder(run.id, step, open_step.attempt)
            from_repo = sdlc.made_from_repo(entry.get("makes", []), entry.get("inputs", {}))
            there = {k["name"] for k in outputs.kept(out) if k["bytes"] > 0}
            there |= {m for m, rel in from_repo.items() if (Path(run.root) / rel).is_file()}
            if missing := [m for m in entry.get("makes", []) if m not in there]:
                ok, why = False, "did not make " + ", ".join(missing)
                own = [m for m in missing if m not in from_repo]
                repo = [from_repo[m] for m in missing if m in from_repo]
                parts = ([f"save {', '.join(own)} in {out}"] if own else []) + \
                    ([f"write {', '.join(repo)} in the repo"] if repo else []) + ["change nothing else."]
                said = "; ".join(parts)
                said = said[0].upper() + said[1:]
        asks = "" if ok else _failed_again(run.id, open_step, runlog.CHANGE, failure_cause(results, why), why,
                                           ends="")
        if asks:
            agentsession.ask(run.id, step, asks, AGAIN)
        return {"ok": ok, "hooks": results, "why": why, "feedback": said, "asks": asks}


def stuck(run_id: str, step: str, fact: str) -> str:
    """The open agent step's session made a failing call again, failing the same way, with nothing changed between
    (agentresult.Repeats; `fact` says which): a cause under the one rule, as a failing check is. The first time "",
    and the session goes on told so (`stuck_feedback`); the same again in this run, the question its open step now
    waits on, whose `continue` gives the session the answer (`answer_prompt`)."""
    with _one(run_id, step):
        run = _reload(run_id)
        row = run.open_step
        if row is None or row.step != step:
            return ""
        asks = _failed_again(run_id, row, runlog.CHANGE, fact, fact, ends="")
        if asks:
            agentsession.ask(run_id, step, asks, AGAIN)
        return asks


def stuck_feedback(fact: str) -> str:
    """What a session that repeated a failing call is told as it goes on."""
    return f"{fact}. Change something before trying it again, or ask."


def check_feedback(results: list[dict[str, Any]]) -> str:
    """The next prompt to the agent when a check failed: which check, and what it printed (its excerpt)."""
    failed = next((r for r in reversed(results) if r["code"] != 0 and r["blocking"]), None)
    if failed is None:
        return ""
    shown = failed["excerpt"]
    return (f"The check `{failed['name']}` ran after you said you were done and failed ({causes.said(failed['code'])}). "
            f"Its output:\n\n{shown}\n\nFix what it names, then say you are done; the check runs again.")


Act = Callable[[dict[str, Any], runlog.Run, dict[str, str]], tuple[bool, str]]  # (entry, run, inputs) → (ok, summary)


def execute(project: sdlc.Project, run_id: str, step: str, act: Act | None = None,
            attempt: int = 0, slept: Callable[[str], bool] | None = None,
            started: Callable[[int], None] | None = None) -> dict[str, Any]:
    """A script step: its commands, in order, in the repo's root; ok when all pass. What it announces is the
    engine's to deliver (the entry's `announce`), once the step is ok. A production step runs no commands: `act`,
    the engine's, does it through the deploy record, once the safety rule lets it (`production_refusal`); with no
    `act` (a session) it fails, saying only the engine does that. Its summary is the step's result. `attempt` names
    the try that is meant (the engine's): run again, even while the first still runs, its commands run once.
    `slept` (the engine's: whether the machine slept since the step began, by its record) makes a step that failed
    while the machine slept end interrupted: no verdict, it runs again. A failure that runs work again (`_runs_again`)
    whose cause the step already had in this run leaves the step open, asking a person (`asks`). `started` is
    told each command's process group as it starts, so the engine can stop it (activities/flows.py).
    A step whose block `waits` on events and whose command says it waits (its result's `waits`: the data the event
    must hold) stays open, result "waiting": the run is held for the event (runlog.await_event) and holds no place, and
    the step runs again, reading the state once more, when the event comes. No time ends the wait."""
    with _one(run_id, step, attempt):
        run = _reload(run_id)
        if row := _ended(run, step, attempt):
            entry = {e["id"]: e for e in plan(project, run.process)}[step]
            ok = row.result == "ok"
            out = outputs.folder(run.id, step, row.attempt)
            return {**_recorded(run, row), "announce": entry.get("announce", "") if ok else "",
                    "events": outputs.read_events(out) if ok else [],
                    "starts": outputs.read_starts(out) if ok else [], "hands_over": entry.get("hands_over", [])}
        return _execute(project, run_id, step, act, slept, started)


def _execute(project: sdlc.Project, run_id: str, step: str, act: Act | None,
             slept: Callable[[str], bool] | None, started: Callable[[int], None] | None) -> dict[str, Any]:
    run = _reload(run_id)
    entry = _expect(project, run, step, ("script",))
    row = run.open_step
    if row is None:
        row = runlog.begin(run_id, step)
        _open_outputs(run, row)
    given, problem = prepare_inputs(project, run, entry, row.attempt)
    results: list[dict[str, Any]] = []
    if entry.get("production"):
        if not problem:
            kinds = {e["id"]: e["kind"] for e in plan(project, run.process)}
            problem = ("only the engine changes production" if act is None
                       else production_refusal(_reload(run_id), kinds))
        ok, said = (False, f"Not done: {problem}") if problem else _act_once(entry, _reload(run_id), row, given, act)
        outputs.result_path(outputs.folder(run.id, step, row.attempt)).write_text(json.dumps({"summary": said}))
    else:
        actions = [{"run": c, "name": c} for c in step_commands(project, run, entry)]
        outputs.result_path(outputs.folder(run.id, step, row.attempt)).unlink(missing_ok=True)  # each read says anew
        names = named_tiers(entry)
        ok, results = (False, []) if problem else _actions(run, row.seq, row.attempt, step, "run", actions, given,
                                                                   started, bool(entry.get("waits")), whole=bool(names),
                                                                   lines=project.cfg.logs.excerpt_lines)
        waits = outputs.read_waits(outputs.folder(run.id, step, row.attempt)) if ok and entry.get("waits") else None
        if waits is not None:  # not yet: the step stays open, the run held for the event and holding no place
            said = outputs.read_result(outputs.folder(run.id, step, row.attempt))[0]
            about = outputs.read_about(outputs.folder(run.id, step, row.attempt))
            gave = runlog.await_event(run_id, entry["waits"], waits, said, about)
            return {"step": step, "ok": False, "result": "waiting", "hooks": results, "outputs": {},
                    "waits": {"events": list(entry["waits"]), "match": waits, "says": said,
                              **({"about": about} if about else {})}, "gave_place": gave,
                    "announce": "", "events": outputs.read_events(outputs.folder(run.id, step, row.attempt)),
                    "starts": [], "hands_over": entry.get("hands_over", [])}
        if names and not problem:
            from . import gate

            got = lenses.diff(Path(run.root), project.cfg.default_branch)
            out = outputs.folder(run.id, step, row.attempt)
            (out / gate.KEPT).write_text(gate.record(project.cfg, got[0] if got else None, names, results, out,
                                                     failure_lines))
            if ok and (unwritten := gate.unwritten(project.cfg, got[0] if got else None, names, out)):
                ok, problem = False, "did not write " + ", ".join(unwritten)  # as a file it `makes` that is missing
    return _close_script(project, run, row, entry, ok, problem, results, slept)


def _close_script(project: sdlc.Project, run: runlog.Run, row: runlog.StepRow, entry: dict[str, Any], ok: bool,
                  problem: str, results: list[dict[str, Any]], slept: Callable[[str], bool] | None,
                  lost_try: bool = False) -> dict[str, Any]:
    """A script step's try ends, the one way whether its commands ended (`_execute`) or the server gave the try up
    (`lost_try`, `end`: the world's failure, as a command a signal from outside stopped): what it left committed, its
    result (`interrupted` when the machine slept through it, by `slept` from the step's start: no verdict, it runs
    again), a cause it already had in this run asking a person instead (`_failed_again`, with the script's own round),
    and its row ended. A script may commit: no HEAD rule (an agent step's, `_end`)."""
    step = row.step
    # the word is the commands' own account of how they ended: read when they ran, never when a `file` it `makes` is
    # missing (that is the work's failure, which `on_fail` counts)
    word = "" if problem else outputs.read_outcome(outputs.folder(run.id, step, row.attempt))
    commands_ok = ok
    ok, found = _close_outputs(project, run, row, entry, ok, problem or ("" if ok else _why(results)))
    if ok:
        why = word if word in entry.get("outcomes", ()) and word in (entry.get("exits") or {}) else ""
    else:
        why = runlog.WORLD if lost_try else cause(entry, results, "" if commands_ok else word)
    result = "ok" if ok else "interrupted" if slept is not None and slept(row.begun) else "failed"
    out = outputs.folder(run.id, step, row.attempt)
    asks = ""
    if result in ("failed", "ok") and _runs_again(entry, why):  # ok: a word routed back, which runs work again too
        text = failure_cause(results, problem or found.get("note", ""), outputs.read_cause(out)) or why
        shown = failure_text(results, problem or found.get("note", ""), outputs.read_cause(out)) or why
        asks = _failed_again(run.id, row, why, text, found.get("note", "") or shown, ends=result,
                             unbounded=_scripts_round(plan(project, run.process), entry, why),
                             facts=outputs.read_facts(out))
    if asks:  # the same failure again: a person says whether it runs again; the step stays open until they do
        agentsession.ask(run.id, step, asks, AGAIN)
        result = "asks"
    else:
        runlog.end(run.id, result, cause="" if result == "interrupted" else why)  # ok: its routed word; no verdict: none
    return {"step": step, "ok": ok, "result": result, "asks": asks, "hooks": results, "outputs": found,
            "announce": entry.get("announce", "") if ok else "",
            "events": outputs.read_events(out) if ok else [],
            "starts": outputs.read_starts(out) if ok else [], "hands_over": entry.get("hands_over", [])}


@dataclass(frozen=True)
class TriggerAnswer:
    """What a flow that decides at its trigger found, read before a run of it is recorded."""

    idle: bool  # every command passed and its word is `idle`: no run starts
    said: str  # its summary; for a read that failed, which command and its exit


def read_at_trigger(project: sdlc.Project, pid: str, *, executor: str = "engine", target: str = targets.PROJECT.key,
                    subject: str = "", data: dict[str, str] | None = None, who: str = "factory",
                    trigger: str = "event", event: str = "") -> TriggerAnswer | None:
    """The answer of a flow that decides at its trigger (sdlc.trigger_read), read before a run of it is recorded: its
    first step's own commands, run as the step runs them (run_action, the step's environment for the run that would
    start, a folder of their own for what they leave), with nothing recorded here. None for a flow that does not
    decide at its trigger. Only `idle` from commands that all passed starts no run: work, another word or a read that
    failed records the run as any start, and the step runs in it and says what it found."""
    read = sdlc.trigger_read(project, pid)
    if read is None:
        return None
    entry = {e["id"]: e for e in plan(project, pid)}[read["id"]]
    with tempfile.TemporaryDirectory(prefix="factory-trigger-") as tmp:
        probe = runlog.Run(id="", project=project.cfg.project, root=tmp, process=pid, target=target, subject=subject,
                           who=who, session="", executor=executor, billing="plan", started="", event=event,
                           data=dict(data or {}), trigger=trigger)
        out = Path(tmp) / f"{entry['id']}-1"
        out.mkdir()
        env = {**_env(probe, entry["id"], "run", 1), "FACTORY_OUT": str(out),
               "FACTORY_RESULT": str(outputs.result_path(out))}
        for command in step_commands(project, probe, entry):
            got = run_action(Path(tmp), {"run": command, "name": command}, env, lines=project.cfg.logs.excerpt_lines)
            if got["code"] != 0:
                return TriggerAnswer(False, f"the read failed: `{command}` exited {got['code']}")
        said = outputs.read_result(out)[0] or ""
        idle = outputs.read_outcome(out) == sdlc.IDLE
        return TriggerAnswer(idle, said or ("nothing to do" if idle else "work to do"))


def changed_since_tests(project: sdlc.Project, run: runlog.Run, step: str, own: str) -> tuple[bool, str]:
    """(whether `step` changed files since a test step last passed in the run, its name). `step` is named as the flow
    of the asking step (`own`) names it. An attempt whose tree could not be read counts as a change; a step the flow
    does not have is an error, never "nothing changed"."""
    entries = {e["id"]: e for e in plan(project, run.process)}
    target = callflow.sibling(own, step)
    if target not in entries:
        raise FlowError(f"no step `{target}` in this flow: the input `step` names an earlier step")
    tests = {i for i, e in entries.items() if e.get("run_from") == "verify"}
    proved = max((s.seq for s in run.steps if s.result == "ok" and s.step in tests), default=0)
    changed = any(o["seq"] > proved and o["step"] == target and (o["files"] or not o["after"])
                  for o in runlog.outputs(run.id))
    return changed, entries[target]["name"]


def branch_changed(project: sdlc.Project, run: runlog.Run) -> bool:
    """Whether the run's checkout differs from the default branch, work not committed yet included."""
    got = lenses.diff(Path(run.root), project.cfg.default_branch, work_tree=True)
    if got is None:
        raise FlowError(f"git cannot tell what changed against {project.cfg.default_branch}")
    return bool(got[0])


def named_tiers(entry: dict[str, Any]) -> list[str]:
    """The tiers a step of the project's gate names by its input `tiers` (`tiers: evals`), [] when it names none (or
    `all`): such a step runs only those (`gate.named`) and keeps a record of them (`gate.record`)."""
    asked = str(entry.get("inputs", {}).get("tiers") or "")
    if entry.get("run_from") != "verify" or asked in ("", "all"):
        return []
    return asked.replace(",", " ").split()


def step_commands(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> list[str]:
    """What a script step runs: its commands, and for the project's own gate (`run_from = "verify"`) the tiers the run's
    change touches (`[[verify.tier]]`): the slow parts of the gate run when they matter, not for every change (the step's
    input `tiers: all` runs them all). An input that names tiers (`tiers: evals`) runs only those, when the change touches
    their own paths, and no gate: with none touched the step has nothing to run and passes."""
    commands = list(entry["commands"])
    asked = str(entry.get("inputs", {}).get("tiers") or "")
    if entry.get("run_from") == "verify" and (project.cfg.verify_tiers or asked not in ("", "all")):
        from . import gate

        # the one owner of the gate's commands; a change git cannot tell about runs every tier
        got = lenses.diff(Path(run.root), project.cfg.default_branch)
        if names := named_tiers(entry):
            return gate.named(project.cfg, got[0] if got else None, names)
        # a step may ask for every tier, change or not (a health check)
        return gate.commands(project.cfg, got[0] if got else None, asked == "all", base=commands)
    return commands


def _act_once(entry: dict[str, Any], run: runlog.Run, row: runlog.StepRow, given: dict[str, str],
              act: Act) -> tuple[bool, str]:
    """A production step's act, at most once per attempt: that it is acting is recorded before it acts (beside the
    step's inputs, never in its kept files), and what it did once it has. An attempt run again (the engine stopped
    mid-step) acts no second time: it ends as the first one did, or failed, saying production may have been asked."""
    mark = inputs_folder(run.id, row.step, row.attempt) / "production-act.json"
    if mark.is_file():
        was = json.loads(mark.read_text())
        if "ok" in was:
            return bool(was["ok"]), str(was["said"])
        return False, ("an earlier try of this step started asking production and was cut off: look at the "
                       "Production page before running it again")
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text(json.dumps({"acting": entry["production"]}))
    ok, said = act(entry, run, given)
    mark.write_text(json.dumps({"acting": entry["production"], "ok": ok, "said": said}))
    return ok, said


def outputs_text(run: runlog.Run) -> str:
    """What each step attempt of a run left, for a terminal: result, summary, links, commit, files by kind, kept."""
    by_seq = {o["seq"]: o for o in runlog.outputs(run.id)}
    lines = [f"{run.process} · {run.subject or run.id} · {run.result or 'running'}"]
    for s in run.steps:
        o = by_seq.get(s.seq)
        attempt = f" (attempt {s.attempt})" if s.attempt > 1 else ""
        lines.append(f"{s.seq:>3}. {s.step}{attempt}: {s.result or 'open'}")
        if not o:
            continue
        if o["summary"]:
            lines.append(f"     {o['summary']}")
        lines += [f"     {x['label']}: {x['url']}" for x in o["links"]]
        if o["files"]:
            commit = f" in {o['commit_sha'][:10]}" if o["commit_sha"] else ""
            lines.append(f"     changed {outputs.tally_words(o['files'])}{commit}: "
                         + ", ".join(f["path"] for f in o["files"][:8]) + (" …" if len(o["files"]) > 8 else ""))
        if o["kept"]:
            folder = outputs.folder(run.id, o["step"], o["attempt"])
            lines.append(f"     kept in {folder}: " + ", ".join(k["name"] for k in o["kept"]))
        if o["note"]:
            lines.append(f"     note: {o['note']}")
    return "\n".join(lines)




def takes_note(entry: dict[str, Any]) -> bool:
    """An approval here may carry a note: not one bound to the head, since nothing changes the work after it."""
    return entry.get("binds") != "head"


ANSWERED = "answered"  # the one answer an agent step that is blocked takes: the person's words, back to its session
# the answers to a step that failed the same way again, to an overdue session, and to a step past its time budget asked
# before builds dropped the budget (agentsession.OVER_BUDGET): go on in its session, or stop
CONTINUE, STOP = "continue", "stop"


def answer_refusal(outcomes: Sequence[str], approve_note: bool, outcome: str, person: bool, note: str) -> str:
    """Why this answer cannot be taken, in words; "" when it can. The one rule: the service asks before it starts the
    flow, `answer` asks again as it records."""
    if outcome not in outcomes:
        return f"an answer is one of {', '.join(outcomes)}"
    if outcome == ANSWERED and not note.strip():
        return "the agent asked a question: your answer is its words (--note)"
    if outcome == "revise" and not (person and note.strip()):
        return "revise is a person's, with what to change (--note)"
    if outcome == "approved" and note.strip() and not approve_note:
        return "this approval takes no note: the work is not changed after it (revise it, or approve with no note)"
    return ""


def answer(project: sdlc.Project, run_id: str, step: str, outcome: str, who: str = "",
           person: bool = False, note: str = "", workflow: str = "") -> dict[str, Any]:
    """A human step's answer: one of the step's outcomes, which picks its exit; recorded with who gave it and whether
    a person did (what a production step relies on). `note`: the person's words, kept with the step. With `approved`
    they go to later agent steps (not at a decision bound to the head: nothing is changed after it); `revise` needs
    them and a person; with the others they are for the step that runs again (`feedback`). An answer is given once: a
    second finds nothing waiting and is refused. `workflow`: the engine's workflow the run goes on in from here; an answer it takes records it as the run's, under the run's lock with the answer itself, so the one that
    drove the run before reads it gone on (Moved) whichever comes first: its wait, or the answer."""
    with taking_over(run_id, workflow):
        return _answer(project, _reload(run_id), step, outcome, who, person, note)


def _answer(project: sdlc.Project, run: runlog.Run, step: str, outcome: str, who: str, person: bool,
            note: str) -> dict[str, Any]:
    run_id = run.id
    entry = _expected(_advance(project, run), run, step, ("human", "agent", "script"))
    if entry["kind"] != "human":
        return _answer_asked(project, run, step, outcome, who, person, note)
    if said := answer_refusal(entry["outcomes"], takes_note(entry), outcome, person, note):
        raise FlowError(said)
    if run.open_step is None:
        runlog.begin(run_id, step)
    basis = version(run) if entry.get("binds") == "head" else ""
    row = runlog.end(run_id, outcome, who=who, person=person, basis=basis)
    _keep_words(run_id, row, step, note)
    return {"step": step, "ok": True, "result": outcome}


def asked_outcomes(run_id: str, step: str) -> list[str]:
    """The answers the question a step waits on takes: continue or stop past its budget or after it failed the same way
    again, or while its session is overdue (keep waiting, or stop the run), else the person's words."""
    kind = agentsession.waiting_kind(run_id, step)
    return [CONTINUE, STOP] if kind in (agentsession.OVER_BUDGET, AGAIN, agentsession.OVERDUE) else [ANSWERED]


def _answer_asked(project: sdlc.Project, run: runlog.Run, step: str, outcome: str, who: str, person: bool,
                  note: str) -> dict[str, Any]:
    """The answer to the question an agent step is blocked on: kept for its session, which goes on with it; the step
    stays open, and its brief goes: it no longer waits. Past its budget, `stop` ends the step failed, class `budget`.
    The person's wait is kept in the run log (a `runlog.WAITED` hook of the step), where the ruler counts it as
    theirs."""
    from . import brief

    kind = agentsession.waiting_kind(run.id, step)
    if said := answer_refusal(asked_outcomes(run.id, step), False, outcome, person, note):
        raise FlowError(said)
    brief.path_for(run.id, step).unlink(missing_ok=True)
    words = note.strip() or outcome
    kept = agentsession.answer(run.id, step, words, who)
    if kept is None:
        raise FlowError(f"step `{step}` asks nothing: it is not waiting for an answer")
    if (row := run.open_step) is not None:
        waited = flowstats.seconds(kept["asked"], kept["answered"]) or 0.0
        runlog.hook(run.id, row.seq, runlog.WAITED, "a person's answer to its question", "person", 0, waited)
    if kind == AGAIN:
        return _answer_again(project, run, step, outcome, who, note.strip())
    if outcome == STOP:
        _end(project, run.id, step, "failed", f"it ran past its time budget, and {who or 'a person'} said stop",
             checked=True, cause=runlog.BUDGET)
    return {"step": step, "ok": True, "result": outcome}


def _answer_again(project: sdlc.Project, run: runlog.Run, step: str, outcome: str, who: str,
                  note: str = "") -> dict[str, Any]:
    """A person's answer after the step failed the same way again. Continue: what was asked about is forgiven, and a
    row the failure ends is ended now as it would have been, so the run goes on as that routes (back, or the same step
    again); an agent's check goes on in its session (`answer_prompt`). Stop: the step and the run stop where they are,
    and `note`, when given, is why (`runlog.why`)."""
    asked = _went_on(run.id, step) if outcome == CONTINUE else None
    row = _reload(run.id).open_step
    if row is None or row.step != step:
        return {"step": step, "ok": True, "result": outcome}
    if outcome == STOP:
        _close(project, _reload(run.id), "stopped", says=note, who=who)
    elif asked is not None and asked.get("ends"):
        agentsession.settle(run.id, step, row.seq)
        runlog.end(run.id, str(asked["ends"]), cause=str(asked.get("class") or runlog.CHANGE))
    return {"step": step, "ok": True, "result": outcome}


def answer_prompt(run_id: str, step: str) -> str:
    """What an agent step's session is told when it goes on after a person answered its question; "" when its last
    question has no answer yet, or it asked none."""
    found = agentsession.asks(run_id, step)
    if not found or not found[-1]["answer"]:
        return ""
    if found[-1]["kind"] == AGAIN:
        said = found[-1]["answer"]
        return (f"{found[-1]['question'].rsplit(chr(10), 1)[0]}\n\nThe person says go on: fix what failed, then say you "
                "are done." + (f"\n\nThey added:\n\n{said}" if said != CONTINUE else ""))
    if found[-1]["kind"] == agentsession.OVER_BUDGET:
        said = found[-1]["answer"]
        return ("You were stopped where you were. The person says go on: continue the step from where you stopped."
                + (f"\n\nThey added:\n\n{said}" if said != CONTINUE else ""))
    return (f"You stopped to ask: {found[-1]['question']}\n\nThe person answered:\n\n{found[-1]['answer']}\n\n"
            "Go on with the step from where you stopped.")


def _asks_note(run_id: str, row: runlog.StepRow) -> str:
    """What the step asked a person and was told, for its record; the asks go with the step."""
    return "; ".join(f"asked “{a['question']}”" + (f", answered “{a['answer']}”" if a["answer"] else ", not answered")
                     for a in agentsession.settle(run_id, row.step, row.seq))


def _keep_words(run_id: str, row: runlog.StepRow, step: str, note: str) -> None:
    """The person's words with their answer, kept with the step."""
    if note.strip():
        runlog.output_begin(run_id, row.seq, step, row.attempt, "")
        runlog.output_end(run_id, row.seq, note=note.strip())


# ---- spend per step ------------------------------------------------------------------------------------------------

def _bucket() -> dict[str, Any]:
    return {"tokens": 0, "input": 0, "output": 0, "cache_write": 0, "cache_read": 0,
            "cost": {"plan": 0.0, "billed": 0.0}, "models": {}, "sessions": set(), "runs": set()}


def _add(bucket: dict[str, Any], r: Any, billing: str, run_id: str = "") -> None:
    bucket["tokens"] += r.tokens
    bucket["input"] += r.input_tokens
    bucket["output"] += r.output_tokens
    bucket["cache_write"] += r.cache_write_tokens
    bucket["cache_read"] += r.cache_read_tokens
    bucket["cost"][billing] += r.cost_usd
    bucket["models"][r.model] = bucket["models"].get(r.model, 0) + r.tokens
    bucket["sessions"].add(r.session_id)
    if run_id:
        bucket["runs"].add(run_id)


def _done(bucket: dict[str, Any]) -> dict[str, Any]:
    return {**bucket, "cost": {k: round(v, 4) for k, v in bucket["cost"].items()},
            "sessions": len(bucket["sessions"]), "runs": len(bucket["runs"])}


def stage_skills(project: sdlc.Project) -> set[str]:
    """Every skill the project's processes run as agent steps: each sets the stage of the turns after it."""
    found = set()
    for pid in project.processes:
        with contextlib.suppress(FlowError):
            found |= {e["skill"] for e in plan(project, pid) if e["kind"] == "agent" and e["skill"]}
    return found


def spend(project: sdlc.Project, pid: str, records: Iterable[Any], runs: Iterable[runlog.Run]) -> dict[str, Any]:
    """Tokens and cost per step of one process. A turn inside a recorded run belongs to the step open at its time,
    billed as the run says; any other turn belongs to the step whose skill is its stage, on the plan. Turns in the
    same sessions that match no step (a step the flow has since dropped included) are `outside` (never dropped).
    Cost is split into plan (the subscription's equivalent at API list rates) and billed (charged per call), and the
    result keeps them apart: a face that shows their sum as the cost at list rates names the billed part beside it."""
    entries = plan(project, pid)
    by_skill: dict[str, str] = {}
    for e in entries:
        if e["kind"] == "agent" and e["skill"]:
            by_skill.setdefault(e["skill"], e["id"])
    windows: dict[str, list[tuple[dt.datetime, dt.datetime, str, str, str]]] = {}
    for run in runs:
        if run.process != pid:
            continue
        key = run_key(run)
        if not key:
            continue
        for s in run.steps:
            begun = runlog.parse_ts(s.begun)
            ended = runlog.parse_ts(s.ended) or runlog.parse_ts(run.ended) or dt.datetime.now(dt.timezone.utc)
            if begun:
                windows.setdefault(key, []).append((begun, ended, s.step, run.billing, run.id))
    buckets = {e["id"]: _bucket() for e in entries}
    outside, total = _bucket(), _bucket()
    mine = [r for r in records if r.project == project.cfg.project and r.source == "session"]
    relevant: set[str] = {k for k in windows if not k.startswith("/")}
    relevant |= {r.session_id for r in mine if r.skill in by_skill}
    roots = [k for k in windows if k.startswith("/")]
    for r in mine:
        root = next((k for k in roots if record_in(r, k)), None)
        if r.session_id not in relevant and root is None:
            continue
        placed = False
        for begun, ended, step, billing, run_id in windows.get(root or r.session_id, ()):
            if begun <= r.ts <= ended and step in buckets:  # a step the flow has since dropped has no card
                _add(buckets[step], r, billing, run_id)
                _add(total, r, billing, run_id)
                placed = True
                break
        if not placed and r.skill in by_skill:
            _add(buckets[by_skill[r.skill]], r, "plan")
            _add(total, r, "plan")
            placed = True
        if not placed:
            _add(outside, r, "plan")
            _add(total, r, "plan")
    return {
        "project": project.cfg.project, "process": pid, "name": project.processes[pid].get("name", pid),
        "steps": [{"id": e["id"], "name": e["name"], "kind": e["kind"], "spend": _done(buckets[e["id"]])}
                  for e in entries],
        "outside": _done(outside), "total": _done(total),
    }


def run_key(run: runlog.Run) -> str:
    """How a run's turns are found: by its chat session (a run in a developer's session), else by its worktree (the
    engine runs each agent step as its own session in the run's worktree, recorded as the run's root)."""
    if run.session:
        return run.session
    return run.root if run.executor == "engine" and run.root.startswith("/") else ""


def record_in(record: Any, root: str) -> bool:
    cwd = getattr(record, "cwd", "") or ""
    return cwd == root or cwd.startswith(root.rstrip("/") + "/")


def run_timelines(runs: Iterable[runlog.Run], records: list[Any]) -> list[dict[str, Any]]:
    """Each run, newest first, with every step attempt: its times, model, result, what it left (outputs), and the
    tokens and cost of the turns its session made while the step was open."""
    by_session: dict[str, list[Any]] = {}
    for r in records:
        by_session.setdefault(r.session_id, []).append(r)
    out = []
    for run in sorted(runs, key=lambda x: x.started, reverse=True):
        key = run_key(run)
        if key.startswith("/"):
            mine = [r for r in records if record_in(r, key)]
        else:
            mine = by_session.get(key, []) if key else []
        steps, total_cost, total_tokens = [], 0.0, 0
        left = {o["seq"]: o for o in runlog.outputs(run.id)}
        for s in run.steps:
            begun = runlog.parse_ts(s.begun)
            ended = runlog.parse_ts(s.ended) or runlog.parse_ts(run.ended) or dt.datetime.now(dt.timezone.utc)
            inside = [r for r in mine if begun and begun <= r.ts <= ended]
            cost, tokens = sum(r.cost_usd for r in inside), sum(r.tokens for r in inside)
            total_cost, total_tokens = total_cost + cost, total_tokens + tokens
            steps.append({**s.__dict__, "cost": round(cost, 4), "tokens": tokens, "outputs": left.get(s.seq),
                          "seconds": (ended - begun).total_seconds() if begun and s.ended else None})
        out.append({"why": runlog.why(run), "resumable": run.executor == "engine" and runlog.resumable(run),
                    "started_because": run.data.get("started_because", ""),
                    **{k: getattr(run, k) for k in ("id", "target", "subject", "who", "held", "started", "ended", "result",
                                                     "billing", "executor")},
                    "steps": steps, "cost": round(total_cost, 4), "tokens": total_tokens})
    return out


def estimate(spend: dict[str, Any], models: Iterable[str]) -> dict[str, Any]:
    """What one session of a step would cost on each model, from the step's own token mix over the window."""
    from .usage import DEFAULT_PRICES, newest

    sessions = max(spend.get("sessions") or 0, 1)
    if not spend.get("tokens"):
        return {"tokens": 0, "per_model": {}}
    per = {k: spend[k] / sessions for k in ("input", "output", "cache_write", "cache_read")}
    return {"tokens": int(spend["tokens"] / sessions), "per_model": {
        m: round(DEFAULT_PRICES.cost(newest(m), int(per["input"]), int(per["output"]), int(per["cache_write"]), 0,
                                     int(per["cache_read"]))[0], 2) for m in models}}


@dataclass(frozen=True)
class Usage:
    """The project's turns since `since` (None: every one), priced and staged as the costs page does: the slow part of
    a process's spend (every transcript the usage store has). Its runs are read each time (the run log is quick), and
    spend is worked out from both for any shape of the flow, a draft's included."""
    since: dt.datetime | None
    records: tuple[Any, ...]
    # spend already worked out from these turns, by everything it depends on besides them (the flow's steps as
    # spend sees them, the models, the runs): a page shown again, or a draft that changes no step's skill, reuses it
    worked_out: dict[Any, dict[str, Any]] = field(default_factory=dict, compare=False, repr=False)


@dataclass(frozen=True)
class Figures:
    """One flow's use over a window, as `spend` counts it: summed over the projects that have the flow."""
    runs: int = 0
    tokens: int = 0
    plan: float = 0.0  # cost at API list rates (the subscription's equivalent)
    billed: float = 0.0  # cost charged per call
    counted: int = 0  # projects whose spend is in these figures
    missing: tuple[str, ...] = ()  # projects that have the flow but could not be counted (unread, or the flow unplannable)
    times: flowstats.FlowTimes = field(default_factory=flowstats.FlowTimes)  # how long, how often, how many sent back

    @property
    def uncounted(self) -> bool:
        """Counted nowhere: say "Not counted", never "No runs"."""
        return bool(self.missing) and not self.counted

    @property
    def cost(self) -> float:
        return self.plan + self.billed

    @property
    def avg_tokens(self) -> float | None:
        return self.tokens / self.runs if self.runs else None

    @property
    def avg_cost(self) -> float | None:
        return self.cost / self.runs if self.runs else None

    def __add__(self, other: Figures) -> Figures:
        return Figures(self.runs + other.runs, self.tokens + other.tokens, self.plan + other.plan,
                       self.billed + other.billed, self.counted + other.counted, self.missing + other.missing,
                       self.times + other.times)


def usage_of(projects: Mapping[str, sdlc.Project], since: dt.datetime | None, current: Path | None = None,
             skills: Mapping[str, set[str]] | None = None, kept: Any = None) -> dict[str, Usage]:
    """Each project's `Usage` from ONE read of the usage store: the costs page's settings (its prices and org) and one
    `session_records` call that stages every project's turns by its own skills. `current` is a repo whose config must
    load (as `cost.load`); None for the catalogue, where one project's bad config is a note, not the whole read failing.
    `skills`: each project's `stage_skills`, when the caller worked them out already (so that one project's failure is
    its own). `kept`: what this reader read last (usage.Kept), so a read again costs what changed."""
    from . import cost  # the costs page's settings: its prices and org, so the totals agree with it

    settings = cost.load(current)
    staged = {n: stage_skills(p) for n, p in projects.items()} if skills is None else dict(skills)
    records = cost.session_records(settings, since, kept=kept, stage_skills=staged, among=frozenset(projects))
    by_project: dict[str, list[Any]] = {n: [] for n in projects}
    for r in records:
        if r.project in by_project:
            by_project[r.project].append(r)
    return {n: Usage(since, tuple(rs)) for n, rs in by_project.items()}


def usage(project: sdlc.Project, since: dt.datetime | None, kept: Any = None) -> Usage:
    """One project's `Usage` since `since` (None: every turn), for every flow of it (`project_spend` takes each flow's
    part); `kept` as `usage_of` takes it."""
    return usage_of({project.cfg.project: project}, since, project.cfg.root, kept=kept)[project.cfg.project]


def project_spend(project: sdlc.Project, pid: str, since: dt.datetime | None, read: Usage | None = None,
                  runs: list[runlog.Run] | None = None,
                  reasons: Mapping[tuple[str, int], str] | None = None) -> dict[str, Any]:
    """`spend` over the usage store and the run log, with `times` (flowstats.measure) for the flow and each step
    (`read`: what `usage` read already, for this process; `runs` and `reasons`: the project's runs since `read.since`,
    any process, and the words kept with their steps, when the caller read them once for many flows)."""
    read = read or usage(project, since)
    runs = (runlog.runs(project.cfg.project, pid, read.since) if runs is None
            else [r for r in runs if r.process == pid])
    reasons = runlog.reasons(project.cfg.project, read.since) if reasons is None else reasons
    models = list(project.catalog.models)
    entries = plan(project, pid)
    ids = {r.id for r in runs}
    key = (pid, str(project.processes[pid].get("name", pid)),
           tuple((e["id"], e["name"], e["kind"], e.get("skill")) for e in entries), tuple(models),
           tuple((r.id, r.ended, r.billing, tuple((x.step, x.begun, x.ended, x.result) for x in r.steps))
                 for r in runs),
           tuple(sorted((k, v) for k, v in reasons.items() if k[0] in ids)))  # the words too: a note written later
    # for an attempt already in the window is a change
    if (kept := read.worked_out.get(key)) is not None:
        return kept
    records = list(read.records)
    out = spend(project, pid, records, runs)
    out["since"] = read.since.isoformat(timespec="seconds") if read.since else ""  # "": every run, no window
    out["runs"] = run_timelines(runs, records)
    out["lost"] = runs_lost(project, runs, {e["id"]: e["kind"] for e in entries}, read.since, reasons, out["runs"])
    times = flowstats.measure(runs, {e["id"]: e["kind"] for e in entries}, reasons)
    out["times"] = times
    for step in out["steps"]:
        step["estimate"] = estimate(step["spend"], models)
        step["times"] = times.steps[step["id"]]
    if len(read.worked_out) >= 32:
        read.worked_out.clear()
    read.worked_out[key] = out
    return out


def runs_lost(project: sdlc.Project, runs: Sequence[runlog.Run], kinds: Mapping[str, str],
              since: dt.datetime | None,
              reasons: Mapping[tuple[str, int], str], timelines: list[dict[str, Any]]) -> dict[str, Any]:
    """Where the machine time of a flow's runs was lost (flowstats.lost): each run's `account` set on its timeline
    (`timelines`, run_timelines' entries, as `lost`), and the window's, returned: its machine time, each class's seconds
    and where it went, each sender's rounds summed. A run's repeats count the steps its task's earlier runs in the
    window ran."""
    now = dt.datetime.now(dt.timezone.utc)
    found = {"outputs": {(t["id"], st["seq"]): st["outputs"] for t in timelines for st in t["steps"] if st["outputs"]},
             "keys": cause_keys(runs), "reasons": reasons, "waits": person_waits(project.cfg.project, runs, since, now)}
    by_id = {t["id"]: t for t in timelines}
    ran: dict[str, set[str]] = {}
    items: list[flowstats.Lost] = []
    machine = 0.0
    for run in sorted(runs, key=lambda r: r.started):
        if run.result == "skipped":
            continue
        unit = run.subject if run.on("task") else run.id
        before = ran.setdefault(unit, set())
        mine = flowstats.lost(run, kinds, now, before, **found)
        spent = flowstats.machine_time(run, kinds, now, found["waits"])
        items.extend(mine)
        machine += spent
        before.update(s.step for s in run.steps)
        if run.id in by_id:
            by_id[run.id]["lost"] = flowstats.account(mine, spent)
    window = flowstats.account(items, machine, by_cause=False)
    return {k: v for k, v in window.items() if k != "attempts"}  # each run lists its own


def run_account(project: sdlc.Project, run: runlog.Run) -> dict[str, Any]:
    """Where one run's machine time was lost (flowstats.account), as the ruler counts it: its repeats count the steps
    its task's earlier runs of the flow ran. What the engine's `/runs/{id}` read carries."""
    now = dt.datetime.now(dt.timezone.utc)
    kinds = {e["id"]: str(e["kind"]) for e in plan(project, run.process)}
    pid = project.cfg.project
    earlier = [r for r in runlog.runs_on(pid, run.target, run.subject) if r.process == run.process
               and r.started < run.started and r.result != "skipped"] if run.on("task") else []  # the task's own
    found = {"outputs": runlog.outputs_of([run.id]), "keys": cause_keys([run]), "reasons": runlog.reasons_of([run.id]),
             "waits": person_waits(pid, [run], runlog.parse_ts(run.started), now)}
    items = flowstats.lost(run, kinds, now, {s.step for r in earlier for s in r.steps}, **found)
    return flowstats.account(items, flowstats.machine_time(run, kinds, now, found["waits"]))


def flow_figures(project: sdlc.Project, read: Usage) -> dict[str, Figures]:
    """Every flow of the project, as `project_spend` counts it, with the runs the run log holds in the window."""
    runs = runlog.runs(project.cfg.project, None, read.since)  # one query for the project, not one per flow
    reasons = runlog.reasons(project.cfg.project, read.since)
    out: dict[str, Figures] = {}
    for pid in sorted(project.processes):
        with contextlib.suppress(FlowError):  # a flow that can't be planned has no figure: the catalogue says why
            spent = project_spend(project, pid, read.since, read, runs, reasons)
            total = spent["total"]
            out[pid] = Figures(sum(r.process == pid for r in runs), int(total["tokens"]),
                               float(total["cost"]["plan"]), float(total["cost"]["billed"]), counted=1,
                               times=spent["times"])
    return out


def settings_changes(project: sdlc.Project, repo: Path, since: dt.datetime | None,
                     until: dt.datetime) -> list[dict[str, str]]:
    """The settings changes that landed on the default branch in the window, oldest first: each commit of
    `origin/<default>`'s own line (a merge is one) that changed the project's config or its SDLC folder (its flows,
    tasks and actions), with when it landed and its title. Every way a setting changes ends there: a face's
    `settings.change` run, a flow edited on the Flows page, a change by hand. Read from `repo`'s git, so it works
    with the engine down; [] when the branch can't be read. `since` None: from the first commit."""
    branch = f"origin/{project.cfg.default_branch}"
    found = subprocess.run(["git", "log", "--first-parent", "--format=%H%x1f%cI%x1f%P%x1f%s%x1f%b%x1e",
                            *([f"--since={since.isoformat()}"] if since else []), f"--until={until.isoformat()}", branch, "--",
                            config_mod.CONFIG_NAME, project.cfg.sdlc.dir], cwd=repo, capture_output=True, text=True)
    if found.returncode:
        return []
    out = []
    for record in reversed(found.stdout.split("\x1e")):
        fields = record.strip("\n").split("\x1f")  # not strip(): Python counts the separator as white space
        if len(fields) != 5:
            continue
        sha, when, parents, subject, body = fields
        title = next((line.strip() for line in body.splitlines() if line.strip()), "") if " " in parents else ""
        out.append({"commit": sha, "title": title or subject,  # a merge: its pull request's title, the body's first line
                    "landed": dt.datetime.fromisoformat(when).astimezone(dt.timezone.utc).isoformat(timespec="seconds")})
    return out


def person_waits(project_id: str, runs: Iterable[runlog.Run], since: dt.datetime | None,
                 until: dt.datetime) -> dict[tuple[str, int], float]:
    """A person's waits inside agent steps, theirs and not the machine's: (run id, step seq) → seconds. Those kept in
    the run log (`runlog.waits`, an answered question), and the question an open step of `runs` waits on now, counted
    to `until`, the window's end, as an open step is."""
    found = runlog.waits(project_id, since)
    end = until.isoformat(timespec="microseconds")
    for run in runs:
        row = run.open_step
        if row is not None and not run.ended and (asked := agentsession.waiting_since(run.id, row.step)):
            found[(run.id, row.seq)] = found.get((run.id, row.seq), 0.0) + (flowstats.seconds(asked, end) or 0.0)
    return found


def ruler(project: sdlc.Project, repo: Path, since: dt.datetime | None, until: dt.datetime | None = None,
          process: str = "") -> dict[str, Any]:
    """The ruler: per flow of the project (or the one `process`), over the window [since, until), how long each task
    took and where that time went (`since` None: from the first run) (the machine, a person, a queue), the share of runs that failed and by which class,
    the share of machine time on repeated steps, the share of landings that needed a revert or whose rollout failed (the
    lane's record), and each step's time and
    failures (flowstats.rule; a step's figures are flowstats.measure's, as the flow figures show them). With the
    settings changes that landed inside the window (`settings_changes`), so a number that moved is read against what
    changed. Reads the run log and `repo`'s git only: the command line (`factory sdlc ruler`) and the engine's read
    (`/projects/{project}/ruler`) both call this, so they can't disagree."""
    until = until or dt.datetime.now(dt.timezone.utc)
    runs = [r for r in runlog.runs(project.cfg.project, process or None, since)
            if (runlog.parse_ts(r.started) or until) < until]
    waits = person_waits(project.cfg.project, runs, since, until)
    lane = lane_queue.entries(project.cfg.project, (lane_queue.LANDED,),  # the window's landings, and their reverts
                              landed_since=since.astimezone(dt.timezone.utc).isoformat(timespec="microseconds")
                              if since else "")
    found = {"outputs": runlog.outputs_of(r.id for r in runs), "keys": cause_keys(runs),
             "reasons": runlog.reasons_of(r.id for r in runs)}  # where time was lost (flowstats.lost): the window's
    flows: dict[str, Any] = {}
    for pid in sorted(project.processes):
        if process and pid != process:
            continue
        mine = [r for r in runs if r.process == pid and r.result != "skipped"]  # a refused start never ran
        try:
            entries = plan(project, pid)
        except FlowError as e:
            flows[pid] = {"name": str(project.processes[pid].get("name", pid)), "runs": len(mine), "error": str(e)}
            continue
        flows[pid] = {"name": str(project.processes[pid].get("name", pid)), "runs": len(mine),
                      **flowstats.rule(mine, entries, until, waits, lane, **found).as_dict()}
    return {"project": project.cfg.project, "since": since.isoformat(timespec="seconds") if since else "",
            "until": until.isoformat(timespec="seconds"), "flows": flows,
            "settings_changes": settings_changes(project, repo, since, until)}


def usd(amount: float) -> str:
    """A step's cost as a ledger reads it (sfactory/ui/fmt.py owns the format)."""
    from .ui import fmt as ui_fmt

    return ui_fmt.usd_exact(amount)


def since_window(value: str) -> dt.datetime | None:
    """`30d`, `24h`, `2w` or a date, as the efficiency scout reads it; `all` or nothing: no window (every record)."""
    from .efficiency import parse_since
    from .ui.listview import ALL

    if value.strip() in ("", ALL):
        return None
    return dt.datetime.fromtimestamp(parse_since(value), dt.timezone.utc)


# ---- changing a setting --------------------------------------------------------------------------------------------

def _find(process: dict[str, Any], step: str) -> dict[str, Any]:
    for s in sdlc._all_steps(process):
        if s.get("id") == step:
            return s
    raise FlowError(f"no step `{step}` in this process")


def parse_value(text: str) -> Any:
    """A setting's value from the command line: JSON when it parses (true, 3, ["a"]), else the text itself."""
    try:
        return json.loads(text)
    except ValueError:
        return text


@dataclass(frozen=True)
class Change:
    """One setting to change. `step` "" is the process itself, whose settings are PROCESS_SETTINGS (`schedule.<n>` is
    the cron of its n-th `schedule:` trigger, schedule_triggers). `value` None removes the setting: the block's or the
    catalog's default applies."""

    step: str
    key: str
    value: Any


PROCESS_SETTINGS = ("limits.budget_usd", "runs_in")  # and schedule.<n> (schedule_triggers)
# Every key of a flow (sdlc.PROCESS_KEYS) a Change sets, besides PROCESS_SETTINGS; FLOW_FIXED says why the rest are not
FLOW_SETTINGS = ("name", "description", "runs_in", "triggers", "starts_at", "coalesce", "simple")
FLOW_FIXED = {"department": "read, not set from a page: a library flow's is the library's, which a project's patch "
                            "or copy can't move (flowlib.department); a project's own flow names it in its file",
              "steps": "its steps change one at a time: added, removed, moved (Insert, Remove, Move)",
              "parallel": "a parallel group is added and taken apart as steps are (Insert, Remove)",
              "copied_from": "where the flow was copied from, written when it was copied"}
# Every key of a step (sdlc.COMMON_KEYS and its kind's KIND_SETTINGS) a Change sets; STEP_FIXED says why the rest are not
STEP_SETTINGS = ("description", "stage", "when", "requires", "side")
STEP_FIXED = {"id": "what routes, inputs and runs name the step by: a new id is a new step",
              "block": "what the step does: another block is another step (Insert, then Remove)"}


def _get(process: dict[str, Any], change: Change) -> Any:
    if change.step:
        return _find(process, change.step).get(change.key)
    if change.key.startswith("schedule."):
        crons = schedule_triggers(process.get("triggers"))
        n = int(change.key.split(".", 1)[1])
        return crons[n]["schedule"] if n < len(crons) else None
    if change.key.startswith("limits."):
        return process.get("limits", {}).get(change.key.split(".", 1)[1])
    return process.get(change.key)


def _set(process: dict[str, Any], change: Change, project: sdlc.Project) -> None:
    if change.step:
        target = _find(process, change.step)
        block = project.blocks.get(target.get("block", ""))
        kind = block.kind if block else "parallel"
        allowed = sdlc.KIND_SETTINGS.get(kind, frozenset()) | set(STEP_SETTINGS)
        if change.key not in allowed:
            raise FlowError(f"`{change.key}` is not a setting of a {kind} step ({', '.join(sorted(allowed))})")
        if change.value is None:
            target.pop(change.key, None)
        else:
            target[change.key] = change.value
    elif change.key.startswith("schedule."):
        n = int(change.key.split(".", 1)[1])
        crons = schedule_triggers(process.get("triggers"))
        if n >= len(crons):
            raise FlowError(f"this flow has no schedule {n} (schedules count from 0, among its `schedule:` triggers)")
        if change.value is None:
            process["triggers"] = [t for t in process["triggers"] if t is not crons[n]]
        else:
            crons[n]["schedule"] = change.value
    elif change.key.startswith("limits."):
        limits = process.setdefault("limits", {})
        if change.value is None:
            limits.pop(change.key.split(".", 1)[1], None)
        else:
            limits[change.key.split(".", 1)[1]] = change.value
    elif change.key in FLOW_SETTINGS:
        if change.value is None:  # back to the default: `runs_in` gone is the project's [sdlc] runs_in
            process.pop(change.key, None)
        else:
            process[change.key] = change.value
    else:
        raise FlowError(f"`{change.key}` is not a flow setting ({', '.join(FLOW_SETTINGS)}, limits.<key>, "
                        "schedule.<n>)")


# ---- a flow's structure: steps added, removed and moved; stages named, split and merged ------------------------
# Each works on the steps grouped by stage (sdlc.stages) and writes them back, so a stage's name sits on its first
# step and a stage starts once, whatever the edit. Positions are 0-based within a stage, after the edit's removals.

@dataclass(frozen=True)
class Insert:
    """A new top-level step (`id`, `block` and its settings) at `position` in stage `stage` (its index)."""
    step: dict[str, Any]
    stage: int
    position: int


@dataclass(frozen=True)
class Remove:
    step: str


@dataclass(frozen=True)
class Move:
    step: str
    stage: int
    position: int


@dataclass(frozen=True)
class RenameStage:
    index: int
    name: str


@dataclass(frozen=True)
class SplitStage:
    """A new stage named `name` starting at `step` (with the steps after it in its stage)."""
    step: str
    name: str


@dataclass(frozen=True)
class MergeStage:
    """Stage `index` joins the stage before it."""
    index: int


REVISE_ONLY = ("Change only what the person asked for: leave everything else as it is, and say in your summary what "
               "you changed.")


@dataclass(frozen=True)
class SetRevise:
    """A human step's Revise: `by` revises ("" turns it off), then the run goes on from `then`."""
    step: str
    by: str
    then: str


Op = Change | Insert | Remove | Move | RenameStage | SplitStage | MergeStage | SetRevise


@dataclass(frozen=True)
class Done:
    """An op that changed something, and in words: what, before, after."""
    op: Op
    old: Any
    what: str
    before: str
    after: str


def _groups(process: dict[str, Any]) -> list[list[Any]]:
    """[[stage name, [step dicts]]], in order (sdlc.stages' rule)."""
    out: list[list[Any]] = []
    for step in process.get("steps", []):
        if isinstance(step.get("stage"), str) or not out:
            out.append([str(step.get("stage", "")), []])
        out[-1][1].append(step)
    return out


def _flatten(process: dict[str, Any], groups: list[list[Any]]) -> None:
    steps = []
    for name, members in groups:
        for i, step in enumerate(members):
            step.pop("stage", None)
            if i == 0 and name:
                step["stage"] = name
            steps.append(step)
    process["steps"] = steps


def _where(groups: list[list[Any]], step: str) -> tuple[int, int]:
    for g, (_, members) in enumerate(groups):
        for i, s in enumerate(members):
            if s.get("id") == step:
                return g, i
    raise FlowError(f"no top-level step `{step}` in this flow")


def _stage_word(groups: list[list[Any]], g: int) -> str:
    return groups[g][0] or "the first stage" if g == 0 else groups[g][0] or f"stage {g + 1}"


def _referrers(process: dict[str, Any], step: str) -> list[str]:
    """Steps whose on_fail or exits lead to `step`, or that continue its session (`resume`)."""
    found = []
    for s in sdlc._all_steps(process):
        on_fail = s.get("on_fail")
        if (isinstance(on_fail, dict) and on_fail.get("back_to") == step) or step in (s.get("exits") or {}).values() \
                or s.get("resume") == step:
            found.append(str(s.get("id")))
    return found


def revise_defaults(entries: list[dict[str, Any]], step: str) -> tuple[str, str]:
    """(who revises, where the run goes on) as a human step's form first shows them, from the flow's plan; ("", "") with
    no agent step before it. Who: the agent step that kept the first reviewed file that is not the report's, else the
    one `exits.changes` leads to, else the nearest earlier one. Then: the last report before the decision, else the
    decision; for one bound to the head, the project's gate after the reviser, so the work is proved again."""
    at = next(i for i, e in enumerate(entries) if e["id"] == step)
    here, before = entries[at], entries[:at]
    agents = [e["id"] for e in before if e["kind"] == "agent" and not e.get("side") and e.get("role") != "report"]
    if not agents:
        return "", ""
    reports = [e["id"] for e in before if e.get("role") == "report"]
    reviewed = next((w["from"] for w in here["sees"]["files"] if w["from"] not in reports), "")
    by = next((s for s in (reviewed, here["exits"].get("changes", "")) if s in agents), agents[-1])
    if here.get("binds") == "head":
        order = [e["id"] for e in entries]
        gates = [e["id"] for e in entries[order.index(by) + 1:] if e.get("role") == "verify" and not e.get("side")]
        return by, gates[0] if gates else step
    return by, reports[-1] if reports else step


def _revise_words(process: dict[str, Any], human: dict[str, Any], name_of: Any) -> str:
    """A human step's Revise, in words: who, then where; "off"."""
    side = next((s for s in process["steps"] if s.get("id") == (human.get("exits") or {}).get("revise")), None)
    if side is None or not side.get("resume"):
        return "off"
    then = (side.get("exits") or {}).get("ok", "")
    named = {s.get("id"): name_of(s) for s in sdlc._all_steps(process)}
    return f"{named.get(side['resume'], side['resume'])} revises, then {named.get(then, then)}"


def _set_revise(process: dict[str, Any], groups: list[list[Any]], op: SetRevise, name_of: Any) -> tuple[str, str, str]:
    """A human step's Revise turned on, changed or off: its route and the side step it leads to, as one change."""
    g, i = _where(groups, op.step)
    human = groups[g][1][i]
    before, was = _revise_words(process, human, name_of), (human.get("exits") or {}).get("revise", "")
    if op.by:
        author = _find(process, op.by)
        _find(process, op.then)
        sid = was or f"revise-{op.step}"
        there = next((s for s in process["steps"] if s.get("id") == sid), None)
        if there is not None and not there.get("resume"):
            raise FlowError(f"a step `{sid}` is already in this flow, and it revises nothing: rename it first")
        if there is not None and there["resume"] == op.by:  # the same reviser: what else the step says stays
            there["exits"] = {"ok": op.then}
        else:
            made = {"id": sid, "block": author.get("block"), "description": f"Revise: {name_of(author)}", "side": True,
                    "resume": op.by, "instructions": REVISE_ONLY, "exits": {"ok": op.then}}
            if there is not None:
                h, n = _where(groups, sid)
                groups[h][1][n] = made
            else:
                groups[g][1].insert(i + 1, made)
        human["exits"] = {"revise": sid, **{k: v for k, v in (human.get("exits") or {}).items() if k != "revise"}}
    elif was:
        human["exits"] = {k: v for k, v in human["exits"].items() if k != "revise"}
        side = next((s for s in process["steps"] if s.get("id") == was), None)
        if side is not None and side.get("resume") and not _referrers(process, was):
            h, n = _where(groups, was)
            groups[h][1].pop(n)
    _flatten(process, groups)
    return f"{name_of(human)} Revise", before, _revise_words(process, human, name_of)


def _structure(process: dict[str, Any], op: Op, name_of: Any) -> tuple[str, str, str]:
    """Apply a structural op to `process`; (what, before, after) in words."""
    groups = _groups(process)
    if isinstance(op, Insert):
        sid = op.step.get("id")
        if not isinstance(sid, str) or any(s.get("id") == sid for s in sdlc._all_steps(process)):
            raise FlowError(f"a step `{sid}` is already in this flow")
        if not 0 <= op.stage < len(groups):
            raise FlowError("no such stage")
        position = max(0, min(op.position, len(groups[op.stage][1])))
        groups[op.stage][1].insert(position, dict(op.step))
        _flatten(process, groups)
        return name_of(op.step), "—", f"added to {_stage_word(groups, op.stage)}, at {position + 1}"
    if isinstance(op, Remove):
        if _find(process, op.step).get("side") is True:
            sdlc._drop_routes_to(process["steps"], {op.step})
        if users := _referrers(process, op.step):
            raise FlowError(f"{', '.join(name_of(_find(process, u)) for u in users)} leads back to "
                            f"{name_of(_find(process, op.step))}: change that first")
        g, i = _where(groups, op.step)
        gone = groups[g][1].pop(i)
        if not groups[g][1]:
            if g + 1 < len(groups) and not groups[g + 1][0]:
                groups[g + 1][0] = groups[g][0]
            del groups[g]
        if not groups:
            raise FlowError("a flow keeps at least one step")
        _flatten(process, groups)
        return name_of(gone), "in the flow", "removed"
    if isinstance(op, Move):
        g, i = _where(groups, op.step)
        before = f"{_stage_word(groups, g)}, at {i + 1}"
        moved = groups[g][1].pop(i)
        emptied = not groups[g][1]
        if not 0 <= op.stage < len(groups):
            raise FlowError("no such stage")
        position = max(0, min(op.position, len(groups[op.stage][1])))
        groups[op.stage][1].insert(position, moved)
        after = f"{_stage_word(groups, op.stage)}, at {position + 1}"
        if emptied:
            del groups[g]
        _flatten(process, groups)
        return name_of(moved), before, after
    if isinstance(op, RenameStage):
        if not 0 <= op.index < len(groups):
            raise FlowError("no such stage")
        if not op.name.strip():
            raise FlowError("a stage's name is text")
        old = groups[op.index][0]
        groups[op.index][0] = op.name.strip()
        _flatten(process, groups)
        return "Stage", old or "unnamed", op.name.strip()
    if isinstance(op, SplitStage):
        g, i = _where(groups, op.step)
        if not op.name.strip():
            raise FlowError("a stage's name is text")
        if i == 0:
            raise FlowError(f"{name_of(groups[g][1][0])} already starts a stage: rename it instead")
        groups.insert(g + 1, [op.name.strip(), groups[g][1][i:]])
        groups[g][1] = groups[g][1][:i]
        _flatten(process, groups)
        return "Stage", "—", f"{op.name.strip()} starts at {name_of(groups[g + 1][1][0])}"
    if isinstance(op, MergeStage):
        if not 0 < op.index < len(groups):
            raise FlowError("only a stage after the first joins the one before it")
        name = groups[op.index][0] or f"stage {op.index + 1}"
        groups[op.index - 1][1] += groups[op.index][1]
        del groups[op.index]
        _flatten(process, groups)
        return "Stage", name, f"merged into {_stage_word(groups, op.index - 1)}"
    if isinstance(op, SetRevise):
        return _set_revise(process, groups, op, name_of)
    raise FlowError(f"not a change: {op!r}")


def preview(project: sdlc.Project, pid: str, ops: Iterable[Op]) -> tuple[dict[str, Any], list[Done]]:
    """The process with `ops` applied, and each one that changes something, validated as `check` would; nothing is
    written. A setting changed to the value it already has is left out; an op that breaks the flow (a step another
    one leads back to, removed) is refused with what to change first."""
    proc = project.processes.get(pid)
    if proc is None:
        raise FlowError(f"no process `{pid}`")
    changed, done = copy.deepcopy(proc), []

    def name_of(step: dict[str, Any]) -> str:
        if step.get("description"):
            return str(step["description"])
        block = project.blocks.get(step.get("block", ""))
        return block.name if block and block.ref.startswith("repo:") else str(step.get("id", "")).replace("-", " ").capitalize()

    def left_out(process: dict[str, Any]) -> set[str]:
        return {str(s.get("id")).split(callflow.SEP)[0] for s in callflow.expand(project, pid, process).left_out}

    def routes(process: dict[str, Any]) -> list[tuple[str, str, str]]:
        return [(str(s.get("id")), word, to) for s in sdlc._all_steps(process)
                for word, to in (s.get("exits") or {}).items()]

    for op in ops:
        if isinstance(op, Change):
            old = _get(changed, op)
            if old != op.value:
                _set(changed, op, project)
                where = name_of(_find(changed, op.step)) if op.step else "The flow"
                done.append(Done(op, old, f"{where} {op.key}", _words(old), _words(op.value)))
        else:
            removing = isinstance(op, Remove)
            was_out, led = (left_out(changed), routes(changed)) if removing else (set(), [])
            what, before, after = _structure(changed, op, name_of)
            if isinstance(op, SetRevise) and before == after:
                continue
            if removing:
                gone = left_out(changed) - was_out
                for sid in sorted(gone):
                    after += f"; {name_of(_find(changed, sid))} no longer runs either"
                for sid, word, to in led:
                    if to in gone | {op.step} and sid not in gone | {op.step}:
                        after += f"; \"{word}\" from {name_of(_find(changed, sid))} no longer changes where the run goes"
            done.append(Done(op, None, what, before, after))
    if not done:
        raise FlowError("nothing changes")
    if problems := sdlc.validate_process(project, pid, changed):
        raise FlowError("; ".join(problems))
    return changed, done


def apply(project: sdlc.Project, pid: str, ops: Iterable[Op]) -> tuple[Path, list[Done]]:
    """`preview`'s result, written through sdlc's one writer. (file, what changed)"""
    changed, done = preview(project, pid, ops)
    base = project.patched.get(pid) or (f"factory:{pid}" if pid in project.factory_flows else "")
    try:
        # a flow that extends another, or one the factory ships, changes by a patch: a fork would freeze it at today's version
        path = sdlc.write_patch_flow(project, pid, base, changed) if base else sdlc.write_process(project, pid, changed)
    except sdlc.SdlcError as e:
        raise FlowError(str(e)) from None
    project.processes[pid] = changed
    return path, done


OP_KINDS = {"change": Change, "insert": Insert, "remove": Remove, "move": Move, "rename-stage": RenameStage,
            "split-stage": SplitStage, "merge-stage": MergeStage, "set-revise": SetRevise}


def op_to_dict(op: Op) -> dict[str, Any]:
    kind = next(k for k, cls in OP_KINDS.items() if isinstance(op, cls))
    return {"op": kind, **op.__dict__}


def op_from_dict(data: dict[str, Any]) -> Op:
    cls = OP_KINDS.get(str(data.get("op")))
    if cls is None:
        raise FlowError(f"not a change: {data.get('op')}")
    return cls(**{k: v for k, v in data.items() if k != "op"})  # type: ignore[call-arg]


def _git(args: list[str], cwd: Path) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if done.returncode:
        lines = (done.stderr or done.stdout).strip().splitlines()
        raise FlowError(f"git {args[0]} failed: {lines[-1] if lines else f'exit {done.returncode}'}")
    return done.stdout.strip()


def _open_pr(cfg: Config, branch: str, change: Any, gh: str, force: bool = False) -> dict[str, str]:
    """A branch off origin's default branch, `change(tree)` applied in a temporary worktree (it returns the repo paths
    it may touch, a title and a body), committed, pushed and opened as a PR. The checkout itself is never touched.
    `force`: the branch is one run's own, so a push left by an earlier try is replaced."""
    root = cfg.root
    _git(["fetch", "--quiet", "origin", cfg.default_branch], root)
    tree = Path(tempfile.mkdtemp(prefix="factory-sdlc-")).resolve() / "tree"
    _git(["worktree", "add", "--quiet", "-b", branch, str(tree), f"origin/{cfg.default_branch}"], root)
    try:
        allowed, title, body = change(tree)
        touched = set(_git(["diff", "--name-only"], tree).splitlines())
        touched |= set(_git(["ls-files", "--others", "--exclude-standard"], tree).splitlines())
        if not touched or not touched <= set(allowed):
            raise FlowError(f"the change touched {', '.join(sorted(touched - set(allowed))) or 'nothing'}")
        _git(["add", "--all", "--", *sorted(touched)], tree)
        _git(["commit", "--quiet", "-m", title, "-m", body], tree)  # the body too: a retry opens the PR from it
        _git(["push", "--quiet", *(["--force"] if force else []), "-u", "origin", branch], tree)
        return _create_pr(cfg, branch, title, body, gh, tree)
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=root, capture_output=True)
        subprocess.run(["git", "branch", "-D", branch], cwd=root, capture_output=True)


def publish_once(cfg: Config, branch: str, change: Any, *, gh: str = "gh") -> dict[str, str]:
    """`change` as a PR on `branch`, once: a branch that already has a PR (open, merged or closed) is answered with it,
    and what a killed try left behind (its worktree, its local branch) is cleared first. The PR is looked up by
    `delivery.pr_for`, the one lookup of a branch's PR."""
    try:
        pr = delivery.pr_for(cfg.root, branch, gh, "all")
    except delivery.DeliveryError as e:
        raise FlowError(f"GitHub could not be read: {e}") from None
    if pr:
        return {"url": pr["url"], "branch": branch, "title": pr["title"]}
    held = ""
    for line in _git(["worktree", "list", "--porcelain"], cfg.root).splitlines():
        if line.startswith("worktree "):
            held = line.removeprefix("worktree ")
        elif line == f"branch refs/heads/{branch}":
            subprocess.run(["git", "worktree", "remove", "--force", held], cwd=cfg.root, capture_output=True)
    subprocess.run(["git", "worktree", "prune"], cwd=cfg.root, capture_output=True)
    subprocess.run(["git", "branch", "-D", branch], cwd=cfg.root, capture_output=True)
    return _open_pr(cfg, branch, change, gh, force=True)


def _create_pr(cfg: Config, branch: str, title: str, body: str, gh: str, cwd: Path) -> dict[str, str]:
    made = gh_mod.call(cwd, "pr", "create", "--base", cfg.default_branch, "--head", branch, "--title", title,
                       "--body", body, gh=gh)
    if made.returncode:
        raise FlowError(f"the branch {branch} is pushed, but the PR could not be opened: "
                        f"{(made.stderr or made.stdout).strip()[-300:]}")
    return {"url": made.stdout.strip().splitlines()[-1], "branch": branch, "title": title}


def publish_change(cfg: Config, prefix: str, change: Any, key: str, *, gh: str = "gh") -> dict[str, str]:
    """`change(tree) -> (repo paths it may touch, title, body)` as a PR off origin's default branch, on the branch
    `<prefix>-<key>`. Safe to run again under the same key (a retried step): an open PR for the branch is returned as it
    is, and a branch pushed without one gets only its PR, from the commit it holds."""
    branch = f"{prefix}-{key}"
    try:
        found = delivery.pr_for(cfg.root, branch, gh)  # the one lookup of a branch's PR
    except delivery.DeliveryError as e:  # can't tell whether one is open: no second PR is opened beside it
        raise FlowError(f"the PR of {branch} could not be read: {e}") from None
    if found and found.get("url"):
        return {"url": str(found["url"]), "branch": branch, "title": str(found.get("title", ""))}
    if _git(["ls-remote", "--heads", "origin", branch], cfg.root):
        _git(["fetch", "--quiet", "origin", branch], cfg.root)
        title, _, body = _git(["log", "-1", "--format=%B", "FETCH_HEAD"], cfg.root).partition("\n")
        return _create_pr(cfg, branch, title.strip(), body.strip(), gh, cfg.root)
    return _open_pr(cfg, branch, change, gh)


def _stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


def change_words(done: Done) -> str:
    return f"{done.what}: {done.before} → {done.after}" if done.before != "—" else f"{done.what}: {done.after}"


def publish(cfg: Config, pid: str, changes: list[Op], *, gh: str = "gh") -> dict[str, str]:
    """The changes as one PR: a branch off origin's default branch with only the process file changed, validated by
    the same writer. Runs read the default branch (D-14), so the next run uses them once it merges."""
    def change(tree: Path) -> tuple[list[str], str, str]:
        project = sdlc.load(config_mod.load(tree))
        path, done = apply(project, pid, changes)
        rel = str(path.relative_to(tree))
        lines = "\n".join(f"- {change_words(d)}" for d in done)
        body = (f"Changes the `{pid}` flow:\n\n{lines}\n\nOnly `{rel}` changes. Runs read the default branch, so the "
                "next run uses it once this merges.")
        title = (f"sdlc({pid}): {change_words(done[0])}" if len(done) == 1
                 else f"sdlc({pid}): {len(done)} changes to the flow")
        return [rel], title, body

    first = changes[0] if changes else Change("", "flow", None)
    slug = (f"{first.step or 'flow'}-{first.key}" if isinstance(first, Change) else op_to_dict(first)["op"])
    slug = slug.replace("_", "-").replace(".", "-")
    return _open_pr(cfg, f"factory/sdlc-{pid}-{slug}-{_stamp()}", change, gh)


# ---- setting a flow up: `factory sdlc init` -----------------------------------------------------------------------

SPECIAL_STEPS = {"approve": "a person approves (asks always; changes go back to the first step)",
                 "verify": "the repo's [verify] commands (a failure goes back to the agent step before it)",
                 "open-pr": "pushes the run's branch and opens its PR (added at the end when not given)"}
SPECIAL_BLOCKS = {"approve": "factory:approve", "verify": "factory:verify", "open-pr": "factory:open-pr"}  # each word's block


def skill_descriptions(texts: dict[str, str]) -> dict[str, str]:
    """skill name -> what it does, from SKILL.md texts (sdlc.skill_summary, the one reader)."""
    return {name: sdlc.skill_summary(name, text) for name, text in sorted(texts.items())}


def skills_in(root: Path, skills_dirs: list[str]) -> dict[str, str]:
    """The repo's own skills in its working tree: name -> description."""
    texts = {}
    for d in skills_dirs:
        for md in sorted((root / d).glob("*/SKILL.md")):
            texts.setdefault(md.parent.name, md.read_text())
    return skill_descriptions(texts)


def skills_at(root: Path, ref: str, skills_dirs: list[str]) -> dict[str, str]:
    """The repo's own skills as committed at `ref`: name -> description."""
    texts = {}
    for d in skills_dirs:
        listed = subprocess.run(["git", "ls-tree", "--name-only", f"{ref}:{d}"], cwd=root, capture_output=True, text=True)
        for name in listed.stdout.split() if listed.returncode == 0 else []:
            shown = subprocess.run(["git", "show", f"{ref}:{d}/{name}/SKILL.md"], cwd=root, capture_output=True,
                                   text=True)
            if shown.returncode == 0:
                texts.setdefault(name, shown.stdout)
    return skill_descriptions(texts)


def parse_steps(spec: str) -> list[tuple[str, str]]:
    """`design-task, review-design:opus, approve, factory:skillcheck, verify` -> [(item, model or "")]. A `:model`
    gives the step its own context on that model; without one it runs in the conversation. A script block is named
    by its ref (`factory:<id>`, `repo:<id>`)."""
    out = []
    for raw in spec.replace("\n", ",").split(","):
        item, _, model = raw.strip().partition(":")
        if item in ("factory", "repo") and model:
            name, _, model = model.partition(":")
            item = f"{item}:{name}"
        if item:
            out.append((item.strip(), model.strip()))
    if not out:
        raise FlowError("give the steps in order, e.g. design-task,review-design:opus,approve,implement-feature,verify")
    return out


def script_blocks(project: sdlc.Project) -> dict[str, str]:
    """The script blocks a new flow can use (ref -> what it does): the factory's and the repo's own that run in a
    session, where a flow `init` builds runs. A step code can do is one of these, never an agent (engineering rules
    §7)."""
    return {ref: b.does for ref, b in sorted(project.blocks.items())
            if b.kind == "script" and not ref.startswith("skill:") and "session" in b.runs_in}


def build_process(pid: str, name: str, steps: list[tuple[str, str]], skills: dict[str, str],
                  models: list[str], scripts: dict[str, str] | None = None) -> dict[str, Any]:
    """The process a step list makes; each skill is a step as is (`skill:<name>`), each script block (`scripts`, from
    `script_blocks`) a script step. Pure, so a page can show it before anything is written; sdlc's writer validates
    it when it is written."""
    if not sdlc.ID.fullmatch(pid):
        raise FlowError(f"`{pid}`: a flow's id is lowercase letters, digits and dashes, e.g. feature-delivery")
    proc_steps: list[dict[str, Any]] = []
    for item, model in steps:
        if model and model not in models:
            raise FlowError(f"`{item}:{model}`: {model} is not a model the catalog knows ({', '.join(models)})")
        agents = [s["id"] for s in proc_steps if s["block"].startswith("skill:")]
        if item == "approve":
            step: dict[str, Any] = {"id": "approve", "block": SPECIAL_BLOCKS["approve"],
                                    "description": "Approve", "asks": "always", "exits": {"rejected": "end"}}
            if proc_steps:
                step["exits"] = {"changes": proc_steps[0]["id"], "rejected": "end"}
        elif item == "verify":
            step = {"id": "verify", "block": SPECIAL_BLOCKS["verify"]}
            if agents:
                step["on_fail"] = {"back_to": agents[-1]}
        elif item == "open-pr":
            step = {"id": "open-pr", "block": SPECIAL_BLOCKS["open-pr"]}
        elif item.startswith(("factory:", "repo:")):
            if item not in (scripts or {}):
                raise FlowError(f"`{item}` is not a script block a flow here can run ({', '.join(scripts or {}) or 'none'})")
            if model:
                raise FlowError(f"`{item}` takes no model: code runs it")
            step = {"id": item.partition(":")[2], "block": item}
        elif item in skills:
            step = {"id": item, "block": f"skill:{item}"}  # the skill itself: no block file
            if model:
                step["model"] = model  # its own context, on that model
        else:
            known = ", ".join(sorted(skills)) or "none found"
            raise FlowError(f"`{item}` is not a skill of this repo ({known}) nor approve, verify, open-pr or a script "
                            "block (factory:<id>, repo:<id>)")
        if step["id"] in {s["id"] for s in proc_steps}:
            raise FlowError(f"`{item}` is in the list twice")
        if model and item in SPECIAL_STEPS:
            raise FlowError(f"`{item}` takes no model")
        proc_steps.append(step)
    if "open-pr" not in {s["id"] for s in proc_steps}:
        proc_steps.append({"id": "open-pr", "block": SPECIAL_BLOCKS["open-pr"]})  # a flow delivers through a PR
    process = {"name": name, "description": f"{name}: " + " → ".join(s["id"] for s in proc_steps) + ".",
               "runs_in": ["session"], "triggers": [{"manual": True}], "steps": proc_steps}
    return process


def init_flow(root: Path, pid: str, name: str, steps: list[tuple[str, str]]) -> list[Path]:
    """Write a new flow into the repo at `root`: .factory.toml when missing (opt-in), and the process through sdlc's
    one writer. Refuses a flow that exists."""
    cfg = config_mod.load(root)
    project = sdlc.load(cfg)
    if pid in project.processes and pid not in project.factory_flows:  # one the factory ships may be written over by the project's own
        raise FlowError(f"a flow `{pid}` already exists in {project.dir / 'processes'}")
    process = build_process(pid, name, steps, skills_in(root, cfg.sdlc.skills_dirs), project.catalog.models,
                            script_blocks(project))
    written = []
    toml = root / config_mod.CONFIG_NAME
    if not toml.is_file():
        text = "# The factory's config (reference: `factory doc show factory-toml`).\n"
        if any(project.blocks[step["block"]].role == "verify" for step in process["steps"]
               if step.get("block") in project.blocks):
            # the flow verifies, so the project says how: stated here, never assumed. Change it to what proves a change here.
            text += '\n[verify]\ncommands = ["make ci"]\n'
        toml.write_text(text)
        written.append(toml)
    try:
        written.append(sdlc.write_process(sdlc.load(config_mod.load(root)), pid, process))
    except sdlc.SdlcError as e:
        for path in written:
            path.unlink()
        raise FlowError(str(e)) from None
    return written


def publish_init(cfg: Config, pid: str, name: str, steps: list[tuple[str, str]], *, gh: str = "gh") -> dict[str, str]:
    """`init_flow` as a PR off origin's default branch: only .factory.toml (when missing) and the SDLC folder."""
    def change(tree: Path) -> tuple[list[str], str, str]:
        written = init_flow(tree, pid, name, steps)
        rels = [str(p.relative_to(tree)) for p in written]
        order = " → ".join(f"{i}{':' + m if m else ''}" for i, m in steps)
        body = (f"Sets up the `{pid}` flow ({name}): {order}.\n\nFiles: " + ", ".join(f"`{r}`" for r in rels) +
                ".\n\nA step with a model runs on its own context; the others run in the conversation. Once this "
                "merges, the Desk shows the flow with its spend per step, and `/factory:run " + pid + " --task ID` runs it.")
        return rels, f"sdlc: set up the {pid} flow", body

    return _open_pr(cfg, f"factory/sdlc-init-{pid}-{_stamp()}", change, gh)


def _words(value: Any) -> str:
    return "none" if value is None else str(value).lower() if isinstance(value, bool) else str(value)


# ---- reading a project as committed --------------------------------------------------------------------------------

@dataclass
class _Tree:
    """A commit's config, flows and skills, extracted once; read-only (nothing ever writes into it)."""
    folder: tempfile.TemporaryDirectory[str]
    project: str  # the repository it was extracted from (the folder itself has no remote)
    users: int = 0


_TREES: dict[tuple[str, str], _Tree] = {}  # (repo, commit) -> its tree, the most recent last
_TREES_LOCK = threading.Lock()


def _pinned(root: Path) -> set[str]:
    """The commits the repo's open flow runs are pinned to (config.PIN): the trees still wanted besides the newest."""
    try:
        out = subprocess.run(["git", "for-each-ref", "--format=%(objectname)", config_mod.PIN], cwd=root,
                             capture_output=True, text=True)
    except OSError:  # the repo is gone: none of its runs is open
        return set()
    return set(out.stdout.split()) if out.returncode == 0 else set()


def _unwanted(trees: Mapping[tuple[str, str], _Tree], pinned: Mapping[str, set[str]]) -> list[tuple[str, str]]:
    """The trees to let go, by state: none a reader holds, the newest of each repo, nor one an open run is pinned to
    (`pinned`: each repo's pins). No count of trees."""
    newest = {repo: (repo, commit) for repo, commit in trees}  # the most recent last
    return [k for k, t in trees.items() if t.users == 0 and newest[k[0]] != k and k[1] not in pinned.get(k[0], set())]


def _extract(root: Path, commit: str) -> _Tree:
    cfg0 = config_mod.load_ref(root, commit)
    wanted = [config_mod.CONFIG_NAME, cfg0.sdlc.dir, *cfg0.sdlc.skills_dirs]  # skills: a step may name one
    listed = subprocess.run(["git", "ls-tree", "--name-only", commit, "--", *wanted], cwd=root, capture_output=True,
                            text=True)
    present = [p for p in listed.stdout.split() if p] if listed.returncode == 0 else []
    folder = tempfile.TemporaryDirectory(prefix="factory-sdlc-ref-")
    if present:
        archive = subprocess.run(["git", "archive", "--format=tar", commit, "--", *present], cwd=root,
                                 capture_output=True)
        if archive.returncode:
            folder.cleanup()
            raise FlowError(f"git archive {commit} failed")
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(folder.name, filter="data")
    return _Tree(folder, cfg0.project)


pinned = config_mod.pinned  # the one reader of a run's pin


def pin_run(root: Path, run_id: str, ref: str) -> str:
    """Pin a run to the commit `ref` is now (git is the store: no schema), so every step of it reads the flow, the config and
    the skills as they were when it started, however the branch moves and whatever build runs the step. Returns the commit."""
    found = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=root, capture_output=True, text=True)
    if found.returncode:
        raise FlowError(f"{ref} is not a commit in {root}")
    sha = found.stdout.strip()
    done = subprocess.run(["git", "update-ref", f"{config_mod.PIN}/{run_id}", sha], cwd=root, capture_output=True, text=True)
    if done.returncode:
        raise FlowError(f"could not pin run {run_id}: {done.stderr.strip()}")
    return sha


def unpin_run(root: Path, run_id: str) -> None:
    """The run has ended: its pin goes (never an error: a pin already gone is the same end)."""
    if run_id:
        subprocess.run(["git", "update-ref", "-d", f"{config_mod.PIN}/{run_id}"], cwd=root, capture_output=True, text=True)


@contextlib.contextmanager
def at_ref(root: Path, ref: str) -> Iterator[sdlc.Project]:
    """The project as committed at `ref` (e.g. origin/main): what its runs use, whatever the checkout holds. Each
    commit is extracted once and kept while it is read, newest of its repo, or pinned by an open run (`_unwanted`), so
    reading it again is quick until `ref` moves; every call
    gets its own Project, so a change made to one in memory is never seen by another."""
    found = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], cwd=root,
                           capture_output=True, text=True)
    if found.returncode:
        config_mod.load_ref(root, ref)  # its own words for a ref that isn't there
        raise FlowError(f"{ref} is not a commit in {root}")
    key = (str(root), found.stdout.strip())
    with _TREES_LOCK:
        tree = _TREES.pop(key, None)
        if tree is not None:
            _TREES[key] = tree  # the most recent last
            tree.users += 1
    if tree is None:
        made = _extract(root, key[1])
        with _TREES_LOCK:
            repos = {repo for repo, _ in _TREES}
        pinned = {repo: _pinned(Path(repo)) for repo in repos | {key[0]}}  # read off the lock: git may be slow
        with _TREES_LOCK:
            tree = _TREES.setdefault(key, made)
            tree.users += 1
            for old in _unwanted(_TREES, pinned):
                _TREES.pop(old).folder.cleanup()
        if tree is not made:
            made.folder.cleanup()
    try:
        cfg = config_mod.load(Path(tree.folder.name), tree.project)
        yield sdlc.load(cfg)
    finally:
        with _TREES_LOCK:
            tree.users -= 1


@contextlib.contextmanager
def at_library() -> Iterator[sdlc.Project]:
    """The factory's library as a project of its own: its catalog, blocks and shipped flows (each `sdlc.shipped`, the
    starters and the action flows), under a default Config rooted in an empty folder and naming no project. So no
    project's guidance, tools, review defaults, extra models, patches or run log is read; a call resolves to the
    library's flow. Every call gets its own Project."""
    with tempfile.TemporaryDirectory() as folder:
        catalog = sdlc.load_catalog()
        ids = {**sdlc.starters(), **sdlc.action_flows()}
        flows = {fid: dict(data) for fid in sorted(ids) if (data := sdlc.shipped(fid)) is not None}
        yield sdlc.Project(config_mod.Config(root=Path(folder)), catalog, sdlc.factory_blocks(catalog), flows,
                           {}, sdlc.Report())


# ---- triggers and the inbox: what starts a flow, and what waits for a person ---------------------------------------

def listeners(project: sdlc.Project, event: str, data: dict[str, str] | None = None) -> list[tuple[str, str, str]]:
    """(flow id, target, subject) of each flow that starts on `event` with this data, by id. An `event:` trigger on a
    target (`on`) acts on the subject the event's data names under its target's data name (`task`, `environment`):
    an event that names none starts nothing there, and the trigger's filter lets in only the subjects it names."""
    data = data or {}
    out = []
    for pid, proc in sorted(project.processes.items()):
        for trigger in proc.get("triggers", []):
            if not (isinstance(trigger, dict) and trigger.get("event") == event):
                continue
            target = targets.trigger_target(trigger)
            subject = data.get(target.data, "") if target.data else ""
            if target.data and not subject:
                continue
            if target.filter and trigger.get(target.filter):
                try:
                    value = target.find(project.cfg, subject).value if target.find else subject
                except targets.TargetError:
                    continue
                if not targets.opens_to(trigger, target, value):
                    continue
            out.append((pid, target.key, subject))
            break
    return out


def events_listened(processes: dict[str, dict[str, Any]]) -> set[str]:
    """Every event some flow (a project's `processes`) starts on."""
    return {t["event"] for proc in processes.values() for t in proc.get("triggers", [])
            if isinstance(t, dict) and isinstance(t.get("event"), str)}


def events_waited(project: sdlc.Project) -> set[str]:
    """Every event a step of the project's flows may wait on (its block's `waits`): read whether or not a flow starts
    on it, so the run that waits hears it."""
    out: set[str] = set()
    for pid in project.processes:
        try:
            out |= {name for entry in plan(project, pid) for name in entry.get("waits", ())}
        except FlowError:
            continue  # a flow that cannot be planned runs no step: `factory sdlc check` says why
    return out


def schedule_triggers(triggers: Any) -> list[dict[str, Any]]:
    """A flow's `schedule:` triggers, in file order. A schedule's number is its place among these alone (its engine
    schedule's id, its tick runs, the `schedule.<n>` setting), so adding, removing or moving any other trigger renames
    none."""
    return [t for t in triggers if isinstance(t, dict) and isinstance(t.get("schedule"), str)] \
        if isinstance(triggers, (list, tuple)) else []


def scheduled(processes: dict[str, dict[str, Any]]) -> list[tuple[str, int, dict[str, Any]]]:
    """(flow id, schedule number, trigger) for every `schedule:` trigger of a project's `processes`, in file order."""
    return [(pid, n, t) for pid, proc in sorted(processes.items())
            for n, t in enumerate(schedule_triggers(proc.get("triggers")))]


def run_cost(run: runlog.Run) -> float:
    """What an engine run has cost so far: every session in its worktree (cheap: that folder's transcripts only)."""
    from .usage import spend_under

    return spend_under(Path(run.root)) if run.executor == "engine" and run.root.startswith("/") else 0.0


def answer_facts(project: sdlc.Project, run: runlog.Run, entry: dict[str, Any]) -> dict[str, Any]:
    """What a face says about a decision's answers: `approve_note` (an approval may carry one), `author` (the name of the
    step a revision resumes, "" with no revise path), `goes_on` (where the run goes on after it, "" when that is this
    decision), `goes_to` (where the work goes back to when changes are asked) and `discuss` (the author can be talked to)."""
    by = {e["id"]: e for e in plan(project, run.process)}
    exits = entry.get("exits") or {}
    side = by.get(exits.get("revise", ""))
    then = (side.get("exits") or {}).get("ok", "") if side else ""
    return {"approve_note": takes_note(entry),
            "author": by[side["resume"]]["name"] if side and side.get("resume") in by else "",
            "goes_on": by[then]["name"] if then in by and then != entry["id"] else "",
            "goes_to": by[exits["changes"]]["name"] if exits.get("changes") in by else "",
            "discuss": side is not None and run.executor == "engine" and bool(project.cfg.agent_interactive_command)}


def waiting(project: sdlc.Project, run: runlog.Run) -> dict[str, Any] | None:
    """The person's decision a run is waiting for (its open step is a human step, or an agent step blocked on a
    question), with what it takes to decide. `handled` "support": support's case asks the person instead
    (`asks_again`, `SupportSettings.takes`), so the inbox does not list it twice."""
    open_step = run.open_step
    if run.ended or open_step is None:
        return None
    entry = next((e for e in plan(project, run.process) if e["id"] == open_step.step), None)
    if entry is not None and entry["kind"] != "human" and (question := agentsession.asked(run.id, entry["id"])):
        # failing the same way again is support's to handle when it takes the run: one path to a person, its case
        support = run.executor == "engine" and bool(asks_again(run)) and project.cfg.support.takes(run.process)
        return {"run": run.id, "project": run.project, "process": run.process, "asks": "always", "streak": 0,
                "trust_lost": None, "name": project.processes[run.process].get("name", run.process),
                "target": run.target, "subject": run.subject, "step": entry["id"], "step_name": entry["name"],
                "shows": "", "outcomes": asked_outcomes(run.id, entry["id"]), "exits": {}, "since": open_step.begun,
                "executor": run.executor,
                "approve_note": False, "author": "", "goes_on": "", "goes_to": "", "discuss": False,
                "question": question, "handled": "support" if support else "",
                # overdue: the session works on, so the run does not wait for the person (it holds its place)
                "working": agentsession.waiting_kind(run.id, entry["id"]) == agentsession.OVERDUE}
    if entry is None or entry["kind"] != "human":
        return None
    return {"run": run.id, "project": run.project, "process": run.process, "asks": entry.get("asks", "always"),
            "streak": 0 if entry.get("calls") else runlog.streak(run.project, run.process, entry["id"]),
            "trust_lost": entry.get("trust_lost"),
            "name": project.processes[run.process].get("name", run.process),
            "target": run.target, "subject": run.subject,
            "step": entry["id"], "step_name": entry["name"], "shows": entry.get("shows", ""),
            "outcomes": entry.get("outcomes", []), "exits": entry.get("exits", {}), "since": open_step.begun,
            "executor": run.executor, **answer_facts(project, run, entry)}


def wait_for_person(run_id: str, step: str, project: sdlc.Project | None = None, *, write_views: bool = False,
                    unwritten: str = "", question: str = "", workflow: str = "") -> str:
    """The one place a run comes to wait for a person, in either executor: its human step opens first (an open human
    step is the record of the wait), then its brief is kept, so the decision is in `factory inbox` and the Desk whether
    or not the conversation or worker that reached it is still there. Asking again changes nothing. `project` None
    (the merged project could not be read): the step still opens, with no brief. Returns a note for the run's message;
    a brief that can't be made never stops the run from waiting. `write_views`: the written views are an agent pass
    (the engine's, with the spend switch on); a session leaves them to `factory brief`. `question`: an agent step is
    blocked on it; its own open step is the wait, and the question what it asks. `workflow`: the engine's
    workflow waiting, which records nothing once an answer took the run over (Moved)."""
    from . import brief

    with driving(run_id, workflow) as fresh:  # a second `next`, and an answer (`answer`), wait here: whichever is first
        if question:
            if fresh.open_step is None or fresh.open_step.step != step:
                raise FlowError(f"step `{step}` is not the open step of run `{run_id}`: it cannot ask")
            agentsession.ask(run_id, step, question)
        elif fresh.open_step is None:
            runlog.begin(run_id, step)
            fresh = _reload(run_id)
    if project is None:
        return "no brief: the flow could not be read (factory brief RUN builds it)"
    try:
        made = brief.build(project, fresh, step, write=write_views, unwritten=unwritten)
        brief.save(made)
    except Exception as e:  # noqa: BLE001 — the decision is still asked; the brief is built on request
        return f"no brief: {str(e)[:200]}"
    return f"its brief is kept{' (' + made['written'] + ')' if made['written'] else ''}"


def session_next(project: sdlc.Project, run: runlog.Run) -> dict[str, Any]:
    """What a session run does next (`advance`), and when that is a human step that asks, the wait is recorded now,
    so any face lists it, not only this conversation. The engine records its wait in `flow_wait`, not here."""
    nxt = advance(project, run)
    if nxt["state"] == "step" and nxt["how"] == "ask" and not nxt["open"]:
        wait_for_person(run.id, nxt["step"]["id"], project)
        return {**nxt, "open": True}
    if nxt["state"] == "step" and nxt["step"]["kind"] == "agent" and nxt["open"]:  # blocked: it asks, or goes on
        if question := agentsession.asked(run.id, nxt["step"]["id"]):
            return {**nxt, "asks": question}
        if answered := answer_prompt(run.id, nxt["step"]["id"]):
            return {**nxt, "answered": answered}
    return nxt


def block(project: sdlc.Project, run_id: str, step: str, question: str) -> dict[str, Any]:
    """A session's agent step returned blocked with `question`: the step stays open and the run waits for the person,
    as the engine's does (`wait_for_person`); their answer (`answer` ... `answered`) goes back to the same session."""
    if not question.strip():
        raise FlowError("blocked needs the one question only a person can answer (--question)")
    run = _reload(run_id)
    _expect(project, run, step, ("agent",))
    wait_for_person(run_id, step, project, question=question.strip())
    return {"step": step, "ok": True, "result": "blocked", "question": question.strip()}

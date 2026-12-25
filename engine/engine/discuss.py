"""A discussion: Revise done by a person with the agent that wrote the work, in the person's own terminal
(docs/factory-sdlc.md, "Discuss"). The person runs the session; the engine then records and commits it as the revise
step, through the answer `revise` (`ops.answer_flow`, `discussed`): no workflow holds a terminal open, and the change
of state is still a flow run.

What it started from is a record in the state folder (`pending`), kept until the revise step that commits its changes
has ended (`flow_end`): a run held, failed or resumed between the answer and that step still credits and commits the
person's changes. While its session is open, `held` is taken: the run is not answered or stopped under it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

from temporalio.client import Client

from engine import process
from engine.activities.repo import _repo_config, run_env
from engine.factory import agentsession, config, locks, outputs, rulesguard, runlog, runner
from engine.factory import brief as factory_brief
from engine.factory import flow as factory_flow
from engine.models import FlowRef
from engine.settings import EngineSettings

PERSON = ("The person is here. Ask what to change, change only that, and leave the rest. Do not commit and do not "
          "answer the decision; when they are done, tell them to exit.")
NOTE = "We discussed it in a session; changes.md has what changed."
OPEN = "a discussion is open on this run: end it first"


def held(run_id: str) -> Path:
    """The lock a discussion holds while its session is open."""
    return Path(agentsession.folder(run_id)) / "discussion" / "lock"  # a folder: a step may be called anything


def pending(run_id: str) -> Path:
    """{"step", "attempt", "base", "since", "answered"}: the tree and the time the first unrecorded discussion started
    from, kept until the revise step that records its changes has ended (`flow_end`). `answered`: the person's answer was
    given, so `flow_begin` takes the step's work as done."""
    return Path(agentsession.folder(run_id)) / "discussion" / "record.json"


def record(run_id: str) -> dict[str, Any] | None:
    """The pending discussion, or None (none, or a record that cannot be read: nothing to credit)."""
    try:
        data = json.loads(pending(run_id).read_text())
        return data if isinstance(data, dict) and {"step", "attempt", "base", "since"} <= set(data) else None
    except (OSError, ValueError):
        return None


def _write(run_id: str, data: dict[str, Any]) -> None:
    path = pending(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def answered(run_id: str) -> None:
    """The person's answer for the pending discussion is given: the revise step takes its work as done."""
    if (found := record(run_id)) is not None:
        _write(run_id, {**found, "answered": True})


def done(run_id: str, step: str) -> None:
    """The revise step that commits the discussion's changes has ended: its record goes."""
    if (found := record(run_id)) is not None and found["step"] == step:
        pending(run_id).unlink(missing_ok=True)


def is_open(run_id: str) -> bool:
    """A discussion's session is open on this run (`held` is taken)."""
    if not held(run_id).exists():
        return False
    try:
        with locks.held(held(run_id), blocking=False):
            return False
    except BlockingIOError:
        return True


def changed(run_id: str, worktree: Path) -> bool:
    """The pending discussion changed something: the tree, or a file in the revise attempt's output folder (some flows'
    work is only a kept file, `incident.md`). `runner.did_work` is the rule."""
    found = record(run_id)
    if found is None:
        return False
    out = outputs.folder(run_id, str(found["step"]), int(found["attempt"]))
    try:
        return bool(runner.did_work(worktree, str(found["base"]), [out], float(found["since"])))
    except OSError:
        return False


def state(run_id: str, worktree: Path) -> str:
    """What a face shows in place of the answers: "open", "unrecorded" (changes no answer has recorded), or ""."""
    if is_open(run_id):
        return "open"
    return "unrecorded" if pending(run_id).exists() and changed(run_id, worktree) else ""


def _ref(settings: EngineSettings, run: runlog.Run) -> FlowRef:
    from engine import ops  # it imports this module

    return FlowRef(repo=str(ops.flow_root(settings, run.project)), project_id=run.project, process=run.process)


def _target(project: Any, run: runlog.Run) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | str:
    """(the waiting human step, its revise step, the step that revise step resumes), or why there is none."""
    item = factory_flow.waiting(project, run)
    if item is None:
        return "the run is not waiting for a person's decision"
    by = {e["id"]: e for e in factory_flow.plan(project, run.process)}
    side = by.get((item["exits"] or {}).get("revise", ""))
    if side is None or side.get("resume") not in by:
        return f"“{item['step_name']}” has no Revise: there is no agent to discuss it with"
    return by[item["step"]], side, by[side["resume"]]


def refusal(settings: EngineSettings, run_id: str) -> str:
    """Why this run's decision cannot be discussed, in words; "" when it can."""
    from engine.activities import flows as flow_acts

    if held_by := factory_flow.inside_step():
        return f"a flow step (run {held_by}) can't open a discussion: a person does"
    run = runlog.get(run_id)
    if run is None:
        return f"no run {run_id}"
    if run.executor != "engine":
        return "this run is in a developer's session: you are already talking to it"
    try:
        with flow_acts.merged(_ref(settings, run), run.id) as project:
            found = _target(project, run)
            if isinstance(found, str):
                return found
            if not project.cfg.agent_interactive_command:
                return f"the agent client `{project.cfg.agent_client}` cannot open a session for a person"
    except Exception as e:  # noqa: BLE001 — a repo the engine no longer serves, a flow it cannot read: said, not raised
        return f"the run's flow cannot be read: {str(e)[:200]}"
    if not (Path(run.root) / ".git").exists():
        return f"the run's worktree is not on this machine ({settings.machine})"
    if is_open(run_id):
        return "a discussion is already open on this run: go on in it"
    return ""


def _prompt(project: Any, run: runlog.Run, human: dict[str, Any], side: dict[str, Any], author: dict[str, Any],
            attempt: int, resumed: bool) -> str:
    """What the person's session opens with: the skill and subject, the revise step's instructions and context, the
    person's part; a fresh session is also told where the work under review is."""
    parts = [f"/{side['skill']} {run.subject}".strip()]
    if side.get("instructions"):
        parts.append(side["instructions"])
    parts.append(factory_flow.context(project, side, run, attempt, again=False))
    if not resumed:
        files = [f["path"] for f in (factory_brief.load(run.id, human["id"]) or {}).get("files", []) if f.get("path")]
        latest = next((o for o in reversed(factory_flow.produced(project, run)) if o["work"] == author["id"]), None)
        if files:
            parts.append("The files under review: " + ", ".join(files) + ".")
        if latest is not None:
            parts.append(f"What “{author['name']}” kept: {outputs.folder(run.id, latest['step'], latest['attempt'])}.")
    parts.append(PERSON)
    return "\n\n".join(parts)


async def _session(argv: list[str], worktree: Path, env: dict[str, str]) -> int:
    """The person's session in their terminal, to its end. This process ignores SIGINT and SIGHUP meanwhile (set once
    the child has started, so the child keeps them), so a Ctrl-C to the agent or a closed window still records."""
    proc = await asyncio.create_subprocess_exec(*argv, cwd=worktree, env=env)
    before = {s: signal.signal(s, signal.SIG_IGN) for s in (signal.SIGINT, signal.SIGHUP)}
    try:
        return await proc.wait()
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


async def discuss(client: Client, settings: EngineSettings, run_id: str, who: str = "cli") -> str:
    """Open the decision's revise step as a person's session in the run's worktree (`factory engine flow discuss`),
    then record what it changed as the answer `revise`. Returns what happened, in words; a refusal is an OpError."""
    from engine import ops  # it imports this module
    from engine.activities import flows as flow_acts

    if said := refusal(settings, run_id):
        raise ops.OpError(said)
    run = runlog.get(run_id)
    assert run is not None
    worktree, ref = Path(run.root), _ref(settings, run)
    try:
        with contextlib.ExitStack() as stack:
            stack.enter_context(locks.held(held(run_id), blocking=False))
            lock = process.WorktreeLock(worktree)
            if not lock.acquire(block=False):
                raise ops.OpError(f"an agent session holds {worktree}: try again once it has ended")
            stack.callback(lock.release)
            with flow_acts.merged(ref, run.id) as project:
                found = _target(project, run)
                if isinstance(found, str):
                    raise ops.OpError(found)
                human, side, author = found
                kept = record(run_id)
                fresh = kept is None or kept["step"] != side["id"]
                if kept is None or fresh:  # else the first unrecorded discussion's base and time stand
                    kept = {"step": side["id"], "attempt": run.attempts(side["id"]) + 1,
                            "base": outputs.snapshot(worktree), "since": time.time(), "answered": False}
                    _write(run_id, kept)
                attempt = int(kept["attempt"])
                outputs.folder(run.id, side["id"], attempt).mkdir(parents=True, exist_ok=True)
                _, problem = factory_flow.prepare_inputs(project, run, side, attempt)
                if problem:
                    if fresh:
                        pending(run_id).unlink(missing_ok=True)
                    raise ops.OpError(f"the discussion cannot start: {problem}")
                sort = outputs.sort_rules(project.cfg)
                prompts = {resumed: _prompt(project, run, human, side, author, attempt, resumed) for resumed in (True, False)}
            main = _repo_config(ref.repo, worktree.name)
            wcfg = config.trusted(worktree, main.default_branch, worktree.name)
            rules_before = rulesguard.snapshot(worktree, wcfg, bool(side.get("edits_rules")))
            paths = flow_acts.flow_paths(settings, ref, run.id)
            env = run_env(main, paths, worktree.name)  # FACTORY_FLOW_RUN: no CLI in it answers the decision

            def chosen_for(fresh: bool) -> agentsession.Choice:
                pick = agentsession.choose(run_id, side["id"], author["id"], False, wcfg.agent_client,
                                           bool(wcfg.agent_resume_args), bool(wcfg.agent_session_args), fresh)
                agentsession.keep(run_id, side["id"], wcfg.agent_client, pick.session)  # before it starts
                if pick.said:
                    how = agentsession.how(run_id, side["id"])
                    how.parent.mkdir(parents=True, exist_ok=True)
                    how.write_text(pick.said)
                return pick

            chosen = chosen_for(False)
            for _ in range(2):  # once; a resume that failed having changed nothing once more, fresh
                invocation = runner.agent_invocation(
                    wcfg, prompts[chosen.resume], worktree, env, side.get("model", ""),
                    dirs=(str(outputs.root() / run.id),), edits_rules=bool(side.get("edits_rules")),
                    session=chosen.session, resume=chosen.resume, interactive=True)
                if invocation is None:
                    raise ops.OpError("the agent command is not on PATH")
                argv, child_env = invocation
                code = await _session(argv, worktree, child_env)
                if not (chosen.resume and code != 0) or changed(run_id, worktree):
                    break
                chosen = chosen_for(True)
            if broke := rulesguard.violations(worktree, wcfg, rules_before, bool(side.get("edits_rules")),
                                              rulesguard.remote_tip(worktree, main.default_branch)):
                raise ops.OpError("the discussion changed the project's rules, which no step may: " + ", ".join(broke)
                                  + ". Nothing is recorded: put them back, then run `factory engine flow discuss "
                                  f"{run_id}` again")
            if not changed(run_id, worktree):
                pending(run_id).unlink(missing_ok=True)
                return "Nothing changed: the decision still waits."
            count = _count(run_id, worktree, kept, sort)
            await ops.answer_flow(client, settings, run_id, human["id"], "revise", who=who, person=True, note=NOTE,
                                  discussed=True)
    except BlockingIOError:
        raise ops.OpError("a discussion is already open on this run: go on in it") from None
    return f"Recorded: {count} files changed. The run goes on and asks you again."


def _count(run_id: str, worktree: Path, kept: dict[str, Any], sort: Any) -> int:
    """The files the discussion changed: in the tree, and kept in the revise attempt's output folder."""
    try:
        tree = outputs.changes(worktree, str(kept["base"]), outputs.snapshot(worktree), sort)
    except (OSError, subprocess.SubprocessError):
        tree = []
    out = outputs.folder(run_id, str(kept["step"]), int(kept["attempt"]))
    return len(tree) + len(outputs.kept(out))

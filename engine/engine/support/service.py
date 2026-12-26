"""Support for the projects this engine serves: the one place `Support` is built (`compose`), where a signal enters
(`signal`), what a sweep knows (`facts`) and the sweep itself. The rules are the module's."""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import os
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode

from factory_runtime import fanout
from factory_runtime.support.bindings.sqlite.store import SqliteCaseLog
from factory_runtime.support.core import evidence, model
from factory_runtime.support.core.operations import Operation, mode
from factory_runtime.support.core.policy import ASK, AUTO, OFF
from factory_runtime.support.core.signals import read, stamp
from factory_runtime.support.core.support import Facts, Support, Wake
from factory_runtime.support.events import CLEARED, REPORTED

from engine import ops
from engine import settings as settings_mod
from engine.activities import flows as flow_acts
from engine.factory import agentsession, ci_providers, config, excerpt, flow as factory_flow, identity, runlog, stores, tasks_store
from engine.factory import events as factory_events, lane_queue
from engine.factory import limits as factory_limits
from engine.models import EmitInput, FlowInput, FlowRef, SignalInput
from engine.settings import TASK_QUEUE, EngineSettings
from engine.support import catalog
from engine.support.adapters import PIPELINE, RUN, DesktopNotifier, EngineOperator, TrackerTickets, heads, owner

DUE = "support.due"
ON_A_BRANCH = ("ci", "pr")  # the kinds whose case is about a branch


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def case_log(settings: EngineSettings) -> SqliteCaseLog:
    return SqliteCaseLog(stores.path(settings.state, "support"), settings.heartbeat_timeout_seconds)


def compose(client: Client, settings: EngineSettings, root: Path, cfg: Any) -> Support:
    """The department for one project. Called on the event loop; its methods are then called off it (adapters.py)."""
    return Support(case_log(settings), EngineOperator(client, settings, cfg, root),
                   TrackerTickets(cfg.project, root, os.environ), DesktopNotifier(), catalog.operations(cfg.support),
                   catalog.policy(cfg.support))


# ---- what is known about a case ------------------------------------------------------------------------------------

def _run_says(settings: EngineSettings, run_id: str, lines: int) -> str:
    run = runlog.get(run_id)
    if run is None:
        return f"(run {run_id} is not on record)"
    log = Path(flow_acts.flow_paths(settings, FlowRef(repo="", project_id=run.project, process=run.process), run_id).log)
    try:
        said = excerpt.excerpt(log.read_text(errors="replace").rstrip("\n"), lines, str(log))
    except OSError:
        said = "(it left no engine log)"
    return f"run {run_id}: {runlog.why(run) or run.result or 'open'}\n{said}"


def _log_text(settings: EngineSettings, root: Path, cfg: Any, case: model.Case, attempts: list[model.Attempt]) -> str:
    """What failed, in its own words, then the newest run an operation started for it. A log that cannot be read is
    said, never raised."""
    parts, lines, about = [], cfg.logs.excerpt_lines, case.data.get("run", "")
    if case.kind == "ci" and about:
        try:
            whole = ci_providers.for_project(root, cfg.ci).failed_log(about)
            parts.append(excerpt.excerpt(whole, lines, case.data.get("url") or f"CI run {about}"))
        except Exception as e:  # noqa: BLE001 — whatever the provider's command does
            parts.append(f"(the CI log could not be read: {str(e)[:200]})")
    elif case.kind == "run" and about:
        parts.append(_run_says(settings, about, lines))
    names = [w for a in reversed(attempts) if a.level == model.L1 for w in re.findall(r"[\w-]*-[\w-]*\d[\w-]*", a.says)]
    started = next((w for w in names if w != about and runlog.get(w) is not None), "")
    if started:
        parts.append(_run_says(settings, started, lines))
    return "\n\n".join(parts)


def case_page(settings: EngineSettings, support: Support, root: Path, cfg: Any, case: model.Case) -> str:
    """The case, what was tried and the log, as the one page an agent and a person read."""
    attempts = support.log.attempts(case.id)
    fit = [o for o in support.operations if model.may(case, o, support.policy)]
    return evidence.page(case, attempts, support.log.cases(case.project), fit,
                         _log_text(settings, root, cfg, case, attempts))


# ---- what a face shows ---------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Line:
    """One case for a face, in the words every face uses."""
    case: model.Case
    tried: str
    asking: str  # the human step its question waits at, "" when none does
    busy: bool
    spend: bool
    task_title: str  # the title of the ticket filed for it, "" when not known
    running: bool = False  # the case's own support run is still open
    on: bool = True  # support is on for its project: off, nothing moves it

    def state(self, when: Callable[[str], str]) -> str:
        """`when`: the face's own time words. With support off an open case stays as it is, whatever it last said."""
        if not self.on and self.case.state != model.CLOSED:
            return OFF_WORDS
        return model.state_words(self.case, bool(self.asking), self.spend, self.busy, when, self.running)


OFF_WORDS = "stays as it is: support is off"


@dataclass(frozen=True)
class Board:
    """One project's support, for a face."""
    project: str
    enabled: bool
    problems: tuple[str, ...]  # why it is not working
    lines: tuple[Line, ...] | None = ()  # None: the cases could not be read, so how many are open is not known
    operations: tuple[tuple[Operation, str], ...] = ()  # each with its mode

    @property
    def shown(self) -> bool:
        """Whether a face lists it: support is on, it has cases, or what it has is not known."""
        return self.enabled or self.lines is None or bool(self.lines)


def when(at: str) -> str:
    """A time in the words the CLI and the API share."""
    return at[:16].replace("T", " ") + " UTC"


def as_data(board: Board) -> dict[str, Any]:
    """A project's support as data, in the words the CLI and the API share. `cases` is None when they are not known."""
    return {
        "project": board.project, "enabled": board.enabled, "problems": list(board.problems),
        "cases": None if board.lines is None else [
            {"id": x.case.id, "kind": x.case.kind, "summary": x.case.summary, "tried": x.tried,
             "state": x.state(when), "count": x.case.count, "since": x.case.opened, "seen": x.case.seen,
             "run": x.case.run, "task": x.case.task, "data": dict(x.case.data)} for x in board.lines],
        "operations": [{"id": o.id, "says": o.says, "kinds": list(o.kinds), "mode": mode,
                        "mode_says": MODE_WORDS[mode]} for o, mode in board.operations]}


def _busy(settings: EngineSettings, case: model.Case) -> bool:
    """Whether an open run owns the case's branch; not known is taken as busy, so nothing starts on owned work."""
    try:
        return owner(settings, case.data["branch"]) is not None
    except Exception:  # noqa: BLE001 — whatever the run log refuses
        return True


def board(settings: EngineSettings, root: Path, waiting: frozenset[str], closed: bool = False) -> Board:
    """The project's open cases (with `closed`, all) and what support may do there; a config or a log that cannot be
    read is a problem in words. `waiting`: the runs that wait for a person (`ops.waiting_ids`)."""
    project = str(identity.of(root))
    try:
        cfg = config.load_committed(root)
        project, enabled, wrong = cfg.project, cfg.support.enabled, catalog.problems(cfg.support)
        rules = catalog.policy(cfg.support)
        may = tuple((o, mode(o, rules)) for o in catalog.operations(cfg.support))
    except Exception as e:  # noqa: BLE001 — another project's trouble never takes the page
        return Board(project, True, (str(e)[:300],), None)
    problems = tuple(wrong) if enabled else ()
    try:
        log, lines, spend = case_log(settings), [], settings_mod.load().unattended
        for case in log.cases(project, closed):
            run = runlog.get(case.run) if case.run else None
            asking = run.open_step.step if run is not None and case.run in waiting and run.open_step else ""
            task = tasks_store.TaskStore().get(project, case.task) if case.task else None
            lines.append(Line(case, model.handled(case, log.attempts(case.id)), asking,
                              case.kind in ON_A_BRANCH and bool(case.data.get("branch")) and _busy(settings, case),
                              spend, task.title if task else "", run is not None and run.ended is None, enabled))
    except Exception as e:  # noqa: BLE001 — said on the page
        return Board(project, enabled, (*problems, f"its case log could not be read: {str(e)[:200]}"), None, may)
    return Board(project, enabled, problems, tuple(lines), may)


MODE_WORDS = {AUTO: "automatic", ASK: "asks you first", OFF: "off"}


# ---- a signal comes in ---------------------------------------------------------------------------------------------

def signal_of(support: Any, event: str, data: dict[str, str], id: str, at: dt.datetime) -> Any | None:
    """The signal the event is for a project with these `[support]` settings, or None: support is off, it comes from
    support's own flows (no loops), or no kind takes it. The one rule, where an event is sent and where it is written.
    Settings with a problem still take it: the sweep acts on nothing until they are fixed. CI on the lane's candidates
    is the lane's own: it puts a change out with the log itself."""
    if not support.takes(data.get("flow")):
        return None
    if data.get("branch", "").startswith(factory_events.LANE_HEADS):  # a candidate's CI is the lane's: it puts it out
        return None
    return read(catalog.kinds(support), event, data, id, at)


def _takes(root: Path, inp: EmitInput, at: dt.datetime) -> str | None:
    """The project whose case log takes the event, or None. A config this build cannot read takes it: the signal's
    workflow runs on the current build, and decides there."""
    if not root.is_dir():
        return None
    try:
        cfg = config.load_committed(root)
    except Exception:  # noqa: BLE001 — whatever the reader refuses
        return str(identity.of(root))
    return cfg.project if signal_of(cfg.support, inp.event, inp.data, inp.id, at) else None


async def signal(client: Client, settings: EngineSettings, inp: EmitInput) -> None:
    """Start writing the event into the case log of every project it is a signal for, once per event id."""
    from engine.workflows.support import SupportSignal

    at = dt.datetime.fromisoformat(inp.at) if inp.at else now()
    id = inp.id or uuid.uuid4().hex
    for root in settings.repo_paths():
        if inp.repo and Path(inp.repo).resolve() != root:
            continue
        project = await asyncio.to_thread(_takes, root, inp, at)
        if project is None:
            continue
        given = SignalInput(repo=str(root), project=project, event=inp.event, data=inp.data, id=id, at=stamp(at))
        key = hashlib.sha256(id.encode()).hexdigest()[:16]
        try:
            await client.start_workflow(
                SupportSignal.run, given, id=f"support-signal/{identity.slug(project)}/{key}", task_queue=TASK_QUEUE,
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY)
        except WorkflowAlreadyStartedError:
            pass  # the same signal, sent again


# ---- what a sweep knows --------------------------------------------------------------------------------------------

async def _alive(client: Client, run: Any) -> bool | None:
    """Whether a workflow still runs the run; None when Temporal can't be asked."""
    if not run.workflow:
        return False
    try:
        described = await client.get_workflow_handle(run.workflow).describe()
    except RPCError as e:
        return False if e.status == RPCStatusCode.NOT_FOUND else None
    return described.status == WorkflowExecutionStatus.RUNNING


async def _support_run_over(client: Client, run_id: str, waiting: frozenset[str]) -> bool:
    """The support run has ended, or is open in the run log with nothing running it. One that waits for a person has
    no workflow, and is not over."""
    run = runlog.get(run_id)
    if run is None or run.ended:
        return True
    return run.id not in waiting and await _alive(client, run) is False


async def _wake_goes_on(client: Client, repo: Path, cfg: Any, case: model.Case) -> bool:
    """Whether the run started for the case's latest wake (model.wake_key, under either of its kind's support flows)
    still goes on by Temporal's status; not known (Temporal can't be asked) counts as going on."""
    key = model.wake_key(case)
    for triage in (False, True):
        ref = FlowRef(repo=str(repo), project_id=cfg.project, process=cfg.support.flow(case.kind, triage=triage))
        try:
            described = await client.get_workflow_handle(f"{ref.workflow_prefix}/{key}").describe()
        except RPCError as e:
            if e.status == RPCStatusCode.NOT_FOUND:
                continue
            return True
        if described.status == WorkflowExecutionStatus.RUNNING:
            return True
    return False


def _after(value: str | None, since: str) -> bool:
    return bool(value) and dt.datetime.fromisoformat(str(value)) > dt.datetime.fromisoformat(since)


def _watched_ended(case: model.Case, project: str, provider: Any) -> bool:
    """Whether what a verify wait watches has ended."""
    if case.watch.startswith(RUN):
        run = runlog.get(case.watch.removeprefix(RUN))
        return run is None or bool(run.ended)
    if case.watch.startswith(PIPELINE):
        id = case.watch.removeprefix(PIPELINE)
        return (found := provider.pipeline(id)) is None or found.state.finished  # none: gone
    if case.watch == model.NEXT and case.kind == "run":
        return any(r.ended and _after(r.started, case.since)
                   for r in runlog.find(project, process=case.data.get("flow", ""),
                                        subject=case.data.get("subject", ""), since=case.since))
    if case.watch == model.NEXT and case.kind == "ci":
        since = dt.datetime.fromisoformat(case.since).timestamp()
        return any(p.state.finished and p.workflow == case.data.get("workflow") and (p.created or 0) > since
                   for p in provider.pipelines_where(branch=case.data.get("branch", ""), since=since))
    return False


async def facts(client: Client, settings: EngineSettings, support: Support, repo: Path, now: dt.datetime) -> Facts:
    """What the system knows of the project's open cases. What cannot be read leaves its cases out: nothing ends,
    closes or starts on a guess."""
    cfg = await asyncio.to_thread(config.load_committed, repo)
    cases = await asyncio.to_thread(support.log.cases, cfg.project)
    ended: set[tuple[int, str]] = set()  # (case, the run or watch it was read for)
    waiting = await asyncio.to_thread(ops.waiting_ids, settings) if cases else frozenset()
    starting: set[int] = set()  # the run started for its wake goes on, or can't be read: it is not woken again
    for case in cases:
        if case.run and (case.state == model.HANDLING or case.state == model.WAITING and case.waiting_on == model.PERSON):
            if await _support_run_over(client, case.run, waiting):
                ended.add((case.id, case.run))
        if case.state == model.DUE and case.woken and await _wake_goes_on(client, repo, cfg, case):
            starting.add(case.id)

    def rest() -> Facts:
        provider = ci_providers.for_project(repo, cfg.ci)  # it keeps what it read: one read a sweep
        for case in cases:
            if case.state == model.WAITING and case.watch:
                try:
                    if _watched_ended(case, cfg.project, provider):
                        ended.add((case.id, case.watch))
                except ci_providers.ProviderError:
                    pass  # not known: it goes on waiting
        on_branch = [c for c in cases if c.kind in ON_A_BRANCH and c.data.get("branch")]
        there = heads(repo) if on_branch else None
        gone = {c.id for c in on_branch if there is not None and c.data["branch"] not in there}
        busy = {c.id for c in on_branch if _busy(settings, c)}
        return Facts(frozenset(ended), frozenset(gone), frozenset(busy), frozenset(starting))

    return await asyncio.to_thread(rest)


# ---- the sweep -----------------------------------------------------------------------------------------------------

def questions(project: str) -> list[Any]:
    """The project's open support runs a person may be asked through."""
    return [r for r in runlog.open_runs() if r.project == project and r.event == DUE and r.open_step is not None]


async def _end_closed_questions(client: Client, settings: EngineSettings, project: str, now: dt.datetime) -> list[str]:
    """A question whose case is closed or gone ends: one open stays until a person answers it, however long."""
    asking = questions(project)
    if not asking:
        return []
    waiting, log, said = await asyncio.to_thread(ops.waiting_ids, settings), case_log(settings), []
    for run in asking:
        if run.id not in waiting:
            continue
        case = log.get(int(run.data.get("case", "0")))
        if case is None or case.state == model.CLOSED:
            await ops.answer_flow(client, settings, run.id, run.open_step.step, "timeout", who="support", person=False)
            said.append(f"case {run.data.get('case')}: its question ended with no answer")
    return said


def _about(run: Any, step: str, cases: list[model.Case]) -> list[model.Case]:
    """The cases that took the run's question about failing the same way again: the run.again's cause (`read`, the
    factory's own run kind), seen at or after the ask. None while the case is being opened."""
    asked = runlog.parse_ts(str(agentsession.asks(run.id, step)[-1]["asked"]))
    if asked is None:
        return []
    asked = asked.replace(microsecond=0)  # support keeps its times to the second (`stamp`)
    taken = read(catalog.KINDS, "run.again", {"flow": run.process, "subject": run.subject}, "", asked)
    return [c for c in cases if taken is not None and c.key == taken.key
            and (seen := runlog.parse_ts(c.seen)) is not None and seen >= asked]


def _left_asking(cfg: Any, log: Any) -> list[tuple[Any, str, model.Case]]:
    """The project's runs whose question about failing the same way again support took (flow.asks_again,
    `SupportSettings.takes`), while the case it took it by (`_about`) has closed with no answer to it: (run, step, the
    case). While the case is being opened there is none, and the run is left as it is."""
    asking = [(r, step) for r in runlog.open_runs() if r.project == cfg.project and r.executor == "engine"
              and cfg.support.takes(r.process) and (step := factory_flow.asks_again(r))]
    cases = log.cases(cfg.project, closed=True) if asking else []
    out = []
    for run, step in asking:
        about = _about(run, step, cases)
        if about and all(c.state == model.CLOSED for c in about):
            out.append((run, step, max(about, key=lambda c: c.closed)))
    return out


def asking_cases(settings: EngineSettings, run_ids: list[str]) -> dict[str, int]:
    """Each run's open support case that took its question (`_about`), by run; 0 while that case is being opened.
    What a run's mark names in place of "Waits for you" (ops.waits)."""
    log, out = case_log(settings), {}
    for run in filter(None, map(runlog.get, run_ids)):
        step = factory_flow.asks_again(run)
        about = _about(run, step, log.cases(run.project)) if step else []
        out[run.id] = next((c.id for c in about if c.state != model.CLOSED), 0)
    return out


async def _end_left_asking(client: Client, settings: EngineSettings, cfg: Any, log: Any) -> list[str]:
    """A case that closes ends the question it took from its run: the run stops there, with the case's why. The
    person's "leave it", a case closed by hand or into another: nothing else answers it, and the inbox does not show
    it while support takes the run."""
    said = []
    for run, step, case in await asyncio.to_thread(_left_asking, cfg, log):
        why = f"support case {case.id} closed: {case.closed_why}"
        await ops.answer_flow(client, settings, run.id, step, factory_flow.STOP, who="support", person=False, note=why)
        said.append(f"run {run.id} stops at {step}: {why}")
    return said


def _stuck(settings: EngineSettings, support: Any, project: str, minutes: int, now: dt.datetime) -> list[EmitInput]:
    """The project's open engine runs that stand still: a step no person is asked for that began `minutes` ago or
    more, or one held that long for a spend switch that is on (from its hold: its last step's end, or its start). A
    step that waits for an event is not standing still: the event moves it."""
    open_ = [r for r in runlog.open_runs() if r.project == project and r.executor == "engine"
             and support.takes(r.process)]
    waiting, on = ops.waiting_ids(settings) if open_ else frozenset(), settings_mod.load().unattended
    out = []
    for run in open_:
        step = run.open_step
        data = {"run": run.id, "flow": run.process, "subject": run.subject}
        if run.held == "spend" and on:
            since = runlog.parse_ts(run.steps[-1].ended if run.steps and run.steps[-1].ended else run.started)
            if since is not None and now - since >= dt.timedelta(minutes=minutes):
                out.append(EmitInput(event="run.stuck", repo="", data={**data, "held": "spend"},
                                     id=f"stuck:{run.id}:held:{len(run.steps)}", at=stamp(now)))
        elif step is not None and run.id not in waiting and run.held != runlog.EVENT:  # waiting on an event is no stall
            began = runlog.parse_ts(step.begun)
            if began is not None and now - began >= dt.timedelta(minutes=minutes):
                out.append(EmitInput(event="run.stuck", repo="", data={**data, "step": step.step},
                                     id=f"stuck:{run.id}:{step.step}:{step.attempt}", at=stamp(now)))
    return out


def _standing(project: str, log: Any, now: dt.datetime, wanted: dict[str, str], ours: Callable[[str], bool],
              tag: str) -> list[EmitInput]:
    """Cases the factory's own state raises: each key of `wanted` (its title) is reported while it has no open case,
    and an open case of a key `ours` claims clears once it is no longer wanted. A case a person closed while it is
    still wanted stays as the module's reopening rules say (one dismissed is not raised again within its reopen
    window)."""
    open_ = {c.key.removeprefix("reported:") for c in log.cases(project) if c.key.startswith("reported:")}
    out = [EmitInput(event=REPORTED, repo="", id=f"{tag}:{project}:{key}:{stamp(now)}", at=stamp(now),
                     data={"key": key, "title": title}) for key, title in wanted.items() if key not in open_]
    out += [EmitInput(event=CLEARED, repo="", id=f"{tag}:{project}:{key}:{stamp(now)}:gone", at=stamp(now),
                      data={"key": key}) for key in sorted(open_) if ours(key) and key not in wanted]
    return out


def _limits(settings: EngineSettings, project: str, log: Any, now: dt.datetime) -> list[EmitInput]:
    """The stop rule's case (sfactory/limits.py): the line stopped by a limit, until it is back under every limit or
    the person ends the stop (the case's `end-stop`, asked)."""
    reading = ops.limits(settings, project)
    wanted = {factory_limits.CASE_KEY: f"The line is over a limit: {reading.says()}"} if reading.stops else {}
    return _standing(project, log, now, wanted, lambda key: key == factory_limits.CASE_KEY, "limits")


def _landing(settings: EngineSettings, project: str, log: Any, now: dt.datetime) -> list[EmitInput]:
    """The lane's cases (sfactory/merge/lane.py): the lane held (the default branch red, or a rollout failed: revert
    or fix forward), until it goes on; and a change made by hand that the lane put out, until it is back in the lane
    or gone (a change a run queued goes back to its run, never to a case)."""
    read = ops.landing(settings, project)
    wanted = {lane_queue.CASE_KEY: f"The lane onto the default branch holds: {read['held']}"} if read["held"] else {}
    for e in read["recent"]:
        if e["state"] == lane_queue.OUT and not runlog.get(e["by"]):
            wanted[f"{lane_queue.CASE_KEY}:{e['pr']}"] = f"#{e['pr']} was put out of the lane: {e['reason']}"
    return _standing(project, log, now, wanted, lambda key: key == lane_queue.CASE_KEY or key.startswith(f"{lane_queue.CASE_KEY}:"), "lane")


async def _start(client: Client, settings: EngineSettings, repo: Path, cfg: Any, support: Support, wake: Wake,
                 now: dt.datetime) -> str:
    flow = cfg.support.flow(wake.case.kind, triage=wake.step == model.TRIAGE)
    ref = FlowRef(repo=str(repo), project_id=cfg.project, process=flow)

    def listens() -> bool:
        with flow_acts.merged(ref) as project:
            return flow in project.processes and DUE in factory_flow.events_listened({flow: project.processes[flow]})
    if not await asyncio.to_thread(listens):
        why = f"this project has no flow {flow} that support can start"
        await asyncio.to_thread(support.stop, wake.case.id, why, now)
        return f"case {wake.case.id}: stopped, {why}"
    data = {"case": str(wake.case.id), "step": wake.step, "title": wake.case.summary}
    try:
        workflow_id = await flow_acts.start_flow(
            client, FlowInput(ref=ref, trigger="event", event=DUE, data=data, who="factory"), wake.key, once=True)
    except WorkflowAlreadyStartedError:
        return f"case {wake.case.id}: {flow} started to {wake.step}"  # by an earlier sweep, under the same key
    if refused := await flow_acts.started(client, workflow_id):  # a cap, a slot, a start check: no run claims it
        why = f"{flow} could not start: {refused}"
        await asyncio.to_thread(support.stop, wake.case.id, why, now)
        return f"case {wake.case.id}: stopped, {why}"
    return f"case {wake.case.id}: {flow} started to {wake.step}"


async def sweep(client: Client, settings: EngineSettings, repo: Path, now: dt.datetime) -> list[str]:
    """One look at a served project: end the questions nobody answered, notice the runs that stand still, let the
    rules look at every case, and start the runs they name. What it did, in words."""
    cfg = await asyncio.to_thread(config.load_committed, repo)
    said = await _end_closed_questions(client, settings, cfg.project, now)
    if not cfg.support.enabled:
        return said
    if wrong := catalog.problems(cfg.support):
        return [*said, *wrong]
    for stuck in await asyncio.to_thread(_stuck, settings, cfg.support, cfg.project, cfg.support.stuck_minutes, now):
        await flow_acts.emit(client, settings, stuck.model_copy(update={"repo": str(repo)}))
    support = compose(client, settings, repo, cfg)
    said += await _end_left_asking(client, settings, cfg, support.log)
    for owner, read in (("the limits", _limits), ("the lane", _landing)):
        try:
            cases = await asyncio.to_thread(read, settings, cfg.project, support.log, now)
        except ops.OpError as e:  # it can't be read: said, and the rest of the sweep goes on
            said, cases = [*said, f"{owner} could not be read: {e}"], []
        for case in cases:
            await flow_acts.emit(client, settings, case.model_copy(update={"repo": str(repo)}))
    known = await facts(client, settings, support, repo, now)
    on = settings_mod.load().unattended
    wakes = await asyncio.to_thread(support.sweep, cfg.project, known, now, on)
    # each start is waited for until its run is recorded or refused: side by side, so one slow start holds none back
    return said + await fanout.gather(settings.at_once.temporal,
                                      (_start(client, settings, repo, cfg, support, wake, now) for wake in wakes))

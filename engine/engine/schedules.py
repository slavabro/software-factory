"""Temporal Schedules from each repo's flows (docs/designs/engine.md, section 4; docs/factory-sdlc.md).

One Schedule per `schedule:` trigger of a flow that runs in the engine, ID `schedule/<repo>/flow-<process>-<n>`
(FlowRef.schedule_id, n counted among the flow's `schedule:` triggers alone), starting a FlowWorkflow: cron in the
engine's time zone (engine.toml `time_zone`, default the home machine's; Temporal handles daylight saving), overlap
SKIP (one run of a flow at a time), catchup window Temporal's own (a laptop that slept through the time runs once on
waking, however long it slept: SKIP makes the missed ticks one run),
and no jitter: a tick starts on its cron's minute, the same on every reconcile. Load needs no random spread: run
places (runlog) already cap how many runs work at once, so ticks that share a minute queue for a place. Paused and its
note are the flow's on/off switch, a person's: reconcile creates, updates and deletes schedules to match the config
and never changes it. An update keeps the schedule's own; a schedule made for a flow that already has some takes the
flow's (`carried`); only a flow with none yet starts paused, until it has run once by hand. A repo that can't be read
this time (no network, a broken config) keeps its schedules untouched and is reported.

An unchanged schedule is left alone and not reported. The server keeps a cron as calendars, so the cron as described
can't be compared with the one built here. Instead each schedule carries a digest of what reconcile built
(`spec_digest`, in its action's memo, which an update can change and a describe returns as given; being the action's
memo, it is also on each tick run's memo), and a schedule is updated when its digest differs, or when a field whose
server shape is stable has drifted (`drifted`: time zone, jitter (none), overlap, catchup window, the action's workflow, ID,
task queue and input), e.g. after an edit in Temporal's UI. A cron edited there is put back only when the config or
`build` next changes, since the cron itself can't be compared. A change to `build` changes every digest, so each
schedule is updated once."""

from __future__ import annotations

import asyncio
import hashlib
import subprocess
import threading
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path
from typing import Any

from temporalio.client import (
    Client,
    Schedule,
    ScheduleActionStartWorkflow,
    ScheduleIntervalSpec,
    ScheduleOverlapPolicy,
    SchedulePolicy,
    ScheduleSpec,
    ScheduleState,
    ScheduleUpdate,
    ScheduleUpdateInput,
)
from temporalio.api.common.v1 import Payload
from temporalio.service import RPCError, RPCStatusCode

from engine import attributes
from engine.factory import config, deploy_records, events, flow, identity, install, runner, starts, targets, ui_fmt
from engine.models import FlowInput, FlowRef, schedule_of
from engine.settings import TASK_QUEUE, EngineSettings
from engine.support import catalog

PREFIX = "schedule/"
NEW_FLOW_NOTE = "new: run the flow once by hand (factory engine flow run), then resume"
DIGEST = "factory_schedule"  # the action memo key holding `spec_digest`


@dataclass(frozen=True)
class Desired:
    flow: FlowRef
    index: int  # which of the flow's `schedule:` triggers (sfactory/flow.py schedule_triggers)
    cron: str
    target: str = "project"  # what its runs act on: a schedule on an environment names it (sfactory/targets.py)
    subject: str = ""
    coalesce: bool = False  # its ticks go to the flow's one run


@dataclass
class Wanted:
    schedules: dict[str, Desired] = field(default_factory=dict)
    unreadable: dict[str, tuple[str, Problem]] = field(default_factory=dict)  # checkout → (how it is named, why its
    # schedules were left alone): a checkout that is gone has no id to read, and its schedules name it
    github: bool = False  # some flow listens for a GitHub event: the event reader runs
    ci: bool = False  # some project declares [ci]: CI control runs
    delivery: bool = False  # some project's [deploy] takes requests, or a flow listens to production: delivery runs


def fetch_default(root: Path) -> None:
    """Bring origin/<default> up to date (best effort: offline, the last fetched ref stands). Only actions fetch."""
    branch = config.default_branch(root)
    runner.outside(["git", "fetch", "--quiet", "origin", branch], cwd=root)


@dataclass(frozen=True)
class Problem:
    """Why a repo's setup as merged can't be read, in the reader's words, and what puts it right. `kind`: "checkout"
    (its folder or default branch is not there), "not opted in" (no .factory.toml), "settings" (.factory.toml is
    refused), "flows" (its SDLC folder is refused) or "engine behind" (the factory this engine was built from reads
    them, this build does not: deploy)."""
    kind: str
    what: str  # a few words: "its settings are refused"
    detail: str  # what the reader said, naming the file and the key
    fix: str  # what to do, and what holds until then

    def __str__(self) -> str:
        return f"{self.what}: {self.detail}. {self.fix}"


@dataclass(frozen=True)
class Committed:
    """A repo as its already-fetched default branch sets it up: the one read behind reconcile, status and the Desk."""
    root: Path
    project: str  # its repository id (sfactory/identity.py)
    ref: str  # origin/<default>
    cfg: Any = None  # sfactory Config; None when there is a problem
    processes: dict[str, dict[str, Any]] = field(default_factory=dict)  # flow id → the flow as merged
    problem: Problem | None = None
    waited: frozenset[str] = frozenset()  # the events a step of its flows may wait on (flow.events_waited)
    source_ci: install.SourceRead | None = None  # a repo this build refuses and the deploy source reads: its [ci] as that code read it


# checkout → (its commit and the deploy source's, the read): a commit never changes, and only a checkout's latest is
# read again, so one read per checkout is kept
_COMMITTED: dict[Path, tuple[str, Committed]] = {}
_COMMITTED_LOCK = threading.Lock()


def read_committed(root: Path) -> Committed:
    """The repo as merged: its config and flows, or the problem that stops them being read. Never fetches (a read,
    status or the Desk, stays local and quick) and never raises: one repo's problem never hides another repo. Kept
    per commit, so the reads of one turn (delivery, its production events, the Desk) read a merged commit once."""
    root = root.expanduser().resolve()
    if not root.is_dir():
        return Committed(root, "", "", problem=Problem(
            "checkout", "its checkout is gone", f"{root} is not a folder",
            "Clone it there again, or remove the repo from the engine. Until then its schedules stay as they are."))
    name, ref = identity.of(root), f"origin/{config.default_branch(root)}"
    found = subprocess.run(["git", "rev-parse", "--verify", "--quiet", ref], cwd=root, capture_output=True, text=True)
    # A refusal is "the repo's own" or "the engine is older" by what the deploy source's code reads: so a read is kept per
    # commit of the repo AND of the deploy source (a source fetched since may read what it could not).
    key = found.stdout.strip() + "@" + install.deploy_source_commit()
    with _COMMITTED_LOCK:
        kept = _COMMITTED.get(root) if not found.returncode else None
    if kept is not None and kept[0] == key:
        return kept[1]
    read = _read_committed(root, name, ref, found.returncode)
    if not found.returncode:
        with _COMMITTED_LOCK:
            _COMMITTED[root] = (key, read)
    return read


BEHIND = "engine behind"


def behind(detail: str) -> Problem:
    """The repo is merged with something this build predates: the factory it was built from reads it."""
    return Problem(
        BEHIND, "the engine is older than the factory it was built from", detail[:400],
        "Deploy the engine (the Engine page's Deploy button, or `factory engine upgrade` in its source checkout): the "
        "repo's merged settings are fine for it. Until then its flows are not read and its schedules stay as they are.")


def _read_committed(root: Path, name: str, ref: str, missing: int) -> Committed:
    if missing:
        return Committed(root, name, ref, problem=Problem(
            "checkout", "its default branch can't be found", f"{ref} is not in {root}",
            "Fetch it there (git fetch origin), or fix the repo's path in engine.toml. Until then its schedules stay "
            "as they are."))
    if not config.committed(root, ref):
        return Committed(root, name, ref, problem=Problem(
            "not opted in", "it is not opted in", f"{ref} has no {config.CONFIG_NAME}",
            f"Add one in a PR to {name} (factory sdlc init writes it), or remove the repo from the engine."))
    try:
        cfg = config.load_ref(root, ref)
    except Exception as e:  # noqa: BLE001 — a refused key, a TOML syntax error: the reader's own words
        if (ahead := install.source_reads(root, ref)) is not None:
            return Committed(root, name, ref, problem=behind(str(e)), source_ci=ahead)
        return Committed(root, name, ref, problem=Problem(
            "settings", "its settings are refused", str(e)[:400],
            f"Fix {config.CONFIG_NAME} on its default branch in a PR to {name}: `factory config` in its checkout "
            "shows the same, and docs/factory-toml.md in solo is the reference. Until it merges, its "
            "flows are not read and its schedules stay as they are."))
    try:
        with flow.at_ref(root, ref) as project:
            processes = dict(project.processes)
            waited = frozenset(flow.events_waited(project))
    except Exception as e:  # noqa: BLE001 — a broken SDLC folder
        if (ahead := install.source_reads(root, ref)) is not None:
            return Committed(root, cfg.project, ref, problem=behind(str(e)), source_ci=ahead)
        return Committed(root, cfg.project, ref, problem=Problem(
            "flows", "its flows can't be read", str(e)[:400],
            f"Fix {cfg.sdlc.dir}/ on its default branch in a PR to {cfg.project}: `factory sdlc check` in its checkout "
            "says what and where. Until it merges, its schedules stay as they are."))
    return Committed(root, cfg.project, ref, cfg, processes, waited=waited)


def desired(settings: EngineSettings) -> Wanted:
    """Every flow schedule in the configured repos, as each repo's default branch has it (fetched first: reconciling
    is an action)."""
    out = Wanted()
    for root in settings.repo_paths():
        if root.is_dir():
            fetch_default(root)
        repo = read_committed(root)
        if repo.problem is not None:
            if repo.problem.kind != "not opted in":  # a repo that opted out has no schedules
                out.unreadable[str(root)] = (repo.project or root.name, repo.problem)  # never touches the others'
            continue
        wanted = catalog.wanted(repo.processes, repo.cfg.support, repo.waited)
        out.github |= bool(wanted & set(events.GITHUB_EVENTS))
        out.ci |= bool(repo.cfg.ci.declared)
        record = deploy_records.RECORDS.get(repo.cfg.deploy.record)
        out.delivery |= repo.cfg.deploy.declared and record is not None and "request" in record.can
        out.delivery |= repo.cfg.deploy.declared and bool(wanted & set(events.PRODUCTION_EVENTS))  # production's events
        for pid, n, trigger in flow.scheduled(repo.processes):  # each flow's `schedule:` triggers, as merged
            if "engine" in starts.allowed(repo.cfg, repo.processes[pid]):  # its runs_in, else the project's
                fref = FlowRef(repo=str(root), project_id=repo.project, process=pid)
                on, subject = targets.scheduled_on(trigger)
                out.schedules[fref.schedule_id(n)] = Desired(
                    fref, n, trigger["schedule"], on, subject, bool(repo.processes[pid].get("coalesce")))
    return out


def spec_digest(schedule: Schedule) -> str:
    """What reconcile set, as a digest: everything in the schedule but its state (paused and the note are the
    person's) and the digest itself."""
    action = schedule.action
    assert isinstance(action, ScheduleActionStartWorkflow)
    bare = replace(schedule, state=ScheduleState(), action=replace(action, memo=None))
    return hashlib.sha256(repr(bare).encode()).hexdigest()[:16]


def build(want: Desired, paused: bool, note: str, time_zone: str = "UTC") -> Schedule:
    inp = FlowInput(ref=want.flow, trigger="schedule", target=want.target, subject=want.subject, who="factory",
                    coalesce=want.coalesce)
    action = ScheduleActionStartWorkflow("FlowWorkflow", inp, id=f"{want.flow.workflow_prefix}/schedule-{want.index}",
                                         task_queue=TASK_QUEUE, typed_search_attributes=attributes.at_start(inp))
    schedule = Schedule(
        action=action,
        spec=ScheduleSpec(cron_expressions=[want.cron], time_zone_name=time_zone),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP),  # catchup: Temporal's own (the module's note)
        state=ScheduleState(paused=paused, note=note),
    )
    assert isinstance(schedule.action, ScheduleActionStartWorkflow)
    schedule.action.memo = {DIGEST: spec_digest(schedule)}
    return schedule


def drifted(client: Client, have: Schedule, want: Schedule) -> bool:
    """Whether the schedule on the server differs from the built one in a field the server returns as given."""
    a, b = have.action, want.action
    if not (isinstance(a, ScheduleActionStartWorkflow) and isinstance(b, ScheduleActionStartWorkflow)):
        return True
    try:
        wanted = client.data_converter.payload_converter.to_payloads(list(b.args))
    except Exception:  # noqa: BLE001 — can't tell: set it again
        return True
    got = list(a.args)
    same_args = len(got) == len(wanted) and all(
        isinstance(g, Payload) and g.data == w.data and dict(g.metadata) == dict(w.metadata) for g, w in zip(got, wanted)
    )

    def fields(s: Schedule, x: ScheduleActionStartWorkflow) -> tuple[object, ...]:
        # a catchup window built as None is the server's own, which it describes as its value: compared only when set
        catchup = s.policy.catchup_window if want.policy.catchup_window is not None else None
        return (s.spec.time_zone_name, s.spec.jitter, s.policy.overlap, catchup, x.workflow, x.id, x.task_queue)

    return not same_args or fields(have, a) != fields(want, b)


def described_digest(client: Client, schedule: Schedule) -> str | None:
    """The digest a schedule on the server carries; None when it carries none of ours (reconcile sets it again)."""
    action = schedule.action
    raw = action.memo.get(DIGEST) if isinstance(action, ScheduleActionStartWorkflow) and action.memo else None
    if raw is None:
        return None
    try:
        value = client.data_converter.payload_converter.from_payload(raw, str)
    except Exception:  # noqa: BLE001 — a memo someone else wrote: not ours, so update it
        return None
    return value if isinstance(value, str) else None


async def ensure_every(client: Client, sid: str, workflow_name: str, every: timedelta, wanted: bool | None,
                       made: str, gone: str) -> str:
    """A schedule that starts `workflow_name` every `every` while `wanted`; removed when not (None: a repo could not
    be read, so it is left as it is); one there with another interval is set to this one (its setting changed). What
    it did, in words ("" when nothing)."""
    handle = client.get_schedule_handle(sid)
    try:
        have: Schedule | None = (await handle.describe()).schedule
    except RPCError:
        have = None
    if wanted is None:
        return ""
    if have is not None and not wanted:
        await handle.delete()
        return f"deleted {sid} ({gone})"
    if not wanted:
        return ""
    want = Schedule(
        action=ScheduleActionStartWorkflow(workflow_name, id=f"{sid}-run", task_queue=TASK_QUEUE),
        spec=ScheduleSpec(intervals=[ScheduleIntervalSpec(every=every)]),
        policy=SchedulePolicy(overlap=ScheduleOverlapPolicy.SKIP, catchup_window=every))
    if have is None:
        await client.create_schedule(sid, want)
        return f"created {sid} ({made})"
    if [i.every for i in have.spec.intervals] == [every] and have.policy.catchup_window == every:
        return ""
    await handle.update(lambda given: ScheduleUpdate(schedule=replace(want, state=given.description.schedule.state)))
    return f"updated {sid} ({made})"


EVENTS_SCHEDULE = "events/poll"
# The net, not the way a waiting step hears its pull request (that is the PR's own stream, engine/prlisten.py): it
# covers only what no stream does: CI on the lane's lane/ candidates and on the default branch, issues, and a pull
# request whose stream could not attach (the forge's refusal, another forge) or dropped events while disconnected.


def _poll(settings: EngineSettings) -> timedelta:
    """The one tick where the world sends this machine no event (engine.toml `poll_seconds`)."""
    return timedelta(seconds=settings.poll_seconds)


async def ensure_event_poll(client: Client, wanted: bool | None, settings: EngineSettings) -> str:
    """GitHub's events read every `poll_seconds`, while some flow listens for one or some step waits on one (the
    flows it starts check the spend switch themselves); None: a repo could not be read, so it stays as it is (a
    waiting step may need it)."""
    every = _poll(settings)
    return await ensure_every(client, EVENTS_SCHEDULE, "EventPoll", every, wanted,
                              f"GitHub events every {ui_fmt.duration(every.total_seconds())}",
                              "no flow listens for a GitHub event")


CI_SCHEDULE = "ci/control"


async def ensure_ci_control(client: Client, wanted: bool | None, settings: EngineSettings) -> str:
    """CI control every `poll_seconds` (engine/workflows/ci.py), while some project declares [ci]. It starts no agent
    session, so the spend switch doesn't hold it."""
    every = _poll(settings)
    return await ensure_every(client, CI_SCHEDULE, "CiControl", every, wanted,
                              f"CI control every {ui_fmt.duration(every.total_seconds())}", "no project declares [ci]")


SWEEP_SCHEDULE = "upkeep/test-servers"


async def ensure_test_server_sweep(client: Client, settings: EngineSettings) -> str:
    """The upkeep pass once per liveness bound (engine.toml `heartbeat_timeout_seconds`; engine/workflows/upkeep.py),
    always there: leftover Temporal test servers on this machine stopped, and the one net for news and signals that
    could not be sent when they happened, each looked at again once it has gone unheard that long. It starts no agent
    session, so the spend switch doesn't hold it."""
    every = timedelta(seconds=settings.heartbeat_timeout_seconds)
    return await ensure_every(client, SWEEP_SCHEDULE, "TestServerSweep", every, True,
                              f"every {ui_fmt.duration(every.total_seconds())}: leftover test servers stopped, "
                              "owed news sent, waiting runs told what they missed", "")


# Machine schedules that no longer exist: removed wherever an older engine left them (the engine's release is now a
# rollout of delivery control, like any product's: docs/designs/engine.md §6), so none keeps starting a workflow this
# build no longer has.
REMOVED_SCHEDULES = ("upkeep/auto-deploy", "delivery/control")
MACHINE_SCHEDULES = (SWEEP_SCHEDULE,)  # the machine's own upkeep: no project's flows


async def remove_old_schedules(client: Client) -> list[str]:
    said = []
    for sid in REMOVED_SCHEDULES:
        try:
            await client.get_schedule_handle(sid).delete()
            said.append(f"deleted {sid} (replaced: see engine/feeds.py)")
        except RPCError as e:
            if e.status != RPCStatusCode.NOT_FOUND:
                raise
    return said


UNKNOWN = "?"  # a schedule whose checkout couldn't be read: never deleted for it


def _input_of(client: Client, schedule: Schedule) -> FlowInput | None:
    """What a flow schedule starts its runs with, as the schedule itself holds it; None when it can't be told."""
    action = schedule.action
    if not isinstance(action, ScheduleActionStartWorkflow) or not action.args:
        return None
    raw = action.args[0]
    try:
        got = (client.data_converter.payload_converter.from_payloads([raw], [FlowInput])[0]
               if isinstance(raw, Payload) else raw)
    except Exception:  # noqa: BLE001 — another build's input: can't be told
        return None
    return got if isinstance(got, FlowInput) else None


def checkout_in(client: Client, schedule: Schedule) -> str:
    """The checkout a flow schedule starts its runs in (its FlowInput's repo): the one owner of which repo a schedule
    is, whatever its id says. UNKNOWN when it can't be told."""
    got = _input_of(client, schedule)
    return got.ref.repo if got else UNKNOWN


def coalesced_in(client: Client, schedule: Schedule) -> bool:
    """Whether a flow schedule's flow runs one at a time (`coalesce`); False when it can't be told."""
    got = _input_of(client, schedule)
    return bool(got and got.coalesce)


async def checkout_of(client: Client, sid: str) -> str:
    try:
        return checkout_in(client, (await client.get_schedule_handle(sid).describe()).schedule)
    except RPCError:
        return UNKNOWN


async def carried(client: Client, sid: str, have: set[str]) -> tuple[bool, str]:
    """(paused, note) a schedule reconcile makes starts with: its flow's switch as the schedules it already has set it,
    so a deploy never turns a flow on or off (a cron edited, a schedule added, an id renamed). The flow is off when
    every schedule it has is paused (activities/flows.py switched_off reads the same); one with none yet is new."""
    flow_ = schedule_of(sid)
    states = []
    for other in sorted(have):
        if flow_ is not None and (got := schedule_of(other)) is not None and got[:2] == flow_[:2]:
            try:
                states.append((await client.get_schedule_handle(other).describe()).schedule.state)
            except RPCError as e:
                if e.status != RPCStatusCode.NOT_FOUND:
                    raise
    if not states:
        return True, NEW_FLOW_NOTE
    paused = all(s.paused for s in states)
    return paused, next((s.note or "" for s in states if s.paused == paused), "")


async def reconcile(client: Client, settings: EngineSettings) -> list[str]:
    want = await asyncio.to_thread(desired, settings)  # git fetches: off the event loop (the desk shares it)
    have = {s.id async for s in await client.list_schedules() if s.id.startswith(PREFIX)}
    report = [f"needs you: {name} — {why}" for name, why in sorted(want.unreadable.values(), key=lambda x: x[0])]
    for sid, w in sorted(want.schedules.items()):
        try:
            if sid not in have:
                paused, note = await carried(client, sid, have)
                await client.create_schedule(sid, build(w, paused=paused, note=note, time_zone=settings.time_zone))
                report.append(f"created {sid} ({w.cron}, "
                              + ("paused until a first run by hand)" if note == NEW_FLOW_NOTE and paused
                                 else f"{'paused' if paused else 'on'}, as its flow was)"))
                continue

            changed: list[bool] = []

            def update(inp: ScheduleUpdateInput, w: Desired = w, changed: list[bool] = changed) -> ScheduleUpdate | None:
                state = inp.description.schedule.state  # keep paused and its note: a person's, not the config's
                new = build(w, paused=state.paused, note=state.note or "", time_zone=settings.time_zone)
                have = inp.description.schedule
                if described_digest(client, have) == spec_digest(new) and not drifted(client, have, new):
                    return None  # unchanged: left alone
                changed.append(True)
                return ScheduleUpdate(schedule=new)

            await client.get_schedule_handle(sid).update(update)
            if changed:
                report.append(f"updated {sid} ({w.cron})")
        except RPCError as e:  # e.g. a cron the server refuses: report it, carry on with the rest
            report.append(f"could not set {sid} ({w.cron}): {e.message}")
    for sid in sorted(have - set(want.schedules)):
        checkout = await checkout_of(client, sid)
        if checkout in want.unreadable or (checkout == UNKNOWN and want.unreadable):
            continue  # its repo can't be read now (or which repo it is can't be told): it stays until it can
        await client.get_schedule_handle(sid).delete()
        report.append(f"deleted {sid} (no longer in config)")
    if made := await ensure_event_poll(client, True if want.github else None if want.unreadable else False, settings):
        report.append(made)
    if made := await ensure_ci_control(client, True if want.ci else None if want.unreadable else False, settings):
        report.append(made)
    if made := await ensure_test_server_sweep(client, settings):
        report.append(made)
    report += await remove_old_schedules(client)
    return report

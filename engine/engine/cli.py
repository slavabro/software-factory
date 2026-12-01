"""`factory engine …` commands that talk to the engine's Temporal (the standard-library `factory` CLI runs this
module with the engine's own Python). Argument parsing and plain output, one line per fact; the operations
themselves are engine/ops.py, which the desk shares."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from datetime import datetime
from typing import Awaitable, Callable

from temporalio.client import Client

from factory_runtime.temporal import get_client
from engine import ops, settings as settings_mod
from engine.desk import server as desk
from engine.factory import config, install, status
from engine.settings import DEPLOYMENT, EngineSettings
from engine.worker import build_id

Command = Callable[[Client, EngineSettings, argparse.Namespace], Awaitable[int]]


def _minutes(when: datetime | None) -> str:
    return when.isoformat(timespec="minutes") if when is not None else ""


async def cmd_signal(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    try:
        details = json.loads(a.details) if a.details else {}
        if not isinstance(details, dict) or not all(isinstance(v, str) for v in details.values()):
            raise ValueError
    except ValueError:
        raise SystemExit('--details must be a JSON object of strings, e.g. \'{"run": "123"}\'') from None
    woken = await ops.signal(client, settings, a.repo, a.reason, a.event_id, details, a.team)
    if not woken:
        print(f"no team in {a.repo} wakes on {a.reason}")
    for s in woken:
        print(f"{s.ref.workflow_id}: {'woken' if s.result.woken else 'not woken — ' + s.result.reason}")
    return 0


async def cmd_run_now(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    res = await ops.run_now(client, settings, ops.team_ref(a.repo, a.team))
    print(f"{res.ref.workflow_id}: woken by hand (runs even while its schedule is paused)")
    if not res.unattended:
        print("the spend switch is off (factory engine spend on): the run stops before it starts an agent session")
    return 0


async def cmd_pause(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    if bool(a.team) == bool(a.flow):
        raise SystemExit("give --team or --flow")
    act = ops.pause if a.command == "pause" else ops.resume
    if a.flow:  # every schedule of the flow (one per `schedule:` trigger)
        ids = await ops.flow_schedule_ids(client, a.repo, a.flow)
        if not ids:
            raise SystemExit(f"{a.flow} has no schedule in the engine (no `schedule:` trigger, or reconcile hasn't run)")
    else:
        ids = [ops.team_ref(a.repo, a.team).schedule_id]
    for sid in ids:
        change = await act(client, settings, sid, a.note)
        print(f"{change.target}: {a.command}d")
    return 0


async def cmd_reconcile(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    for line in await ops.reconcile(client, settings):
        print(line)
    return 0


def run_line(run: ops.RunView) -> str:
    """One run in the shared status words: `✕ Failed`, `▶ Running since …`, never a colour or a raw enum name."""
    key, word = run.state
    if run.status == "running":
        return f"{run.workflow_id}: {status.text(key, word + ' since ' + _minutes(run.started))}"
    closed = _minutes(run.closed)
    if run.status == "continued_as_new":
        return f"{run.workflow_id}: {status.text(key, word)} {closed} — with the wakes that arrived during the run"
    if run.outcome is not None:
        return f"{run.workflow_id}: {status.text(key, word)} {closed} — {run.summary[:120]}"
    return f"{run.workflow_id}: {status.text(key, word)} {closed} — {(run.failure or 'no reason recorded')[:160]}"


def schedule_line(s: ops.ScheduleView) -> str:
    state = status.text("paused", f"Paused ({s.note or 'no note'})") if s.paused else status.text("active")
    return f"{s.schedule_id}: {state}, next {_minutes(s.next_run) or '—'}"


async def cmd_status(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    snap = await ops.snapshot(client, settings, recent=a.recent)
    for s in snap.schedules:
        print(schedule_line(s))
    for run in (*snap.open_runs, *snap.recent_runs):
        print(run_line(run))
    if not snap.settings.unattended:
        print(f"spend switch: {status.text('paused', 'Off')} — no team starts an agent session (factory engine spend on)")
    print(desk_line(settings))
    return 0


def desk_line(settings: EngineSettings) -> str:
    """The desk's address and whether it answers there; never the token (`factory engine desk` prints the link)."""
    state = desk.probe(settings.desk_port)
    hint = {"up": "up; `factory engine desk` prints the sign-in link",
            "not running": "not running (`factory engine start` starts its service)",
            "port held by something else": "port held by something else (set desk_port in engine.toml)"}[state]
    return f"desk: {desk.base_url(settings.desk_port)} — {hint}"


def cmd_desk(settings: EngineSettings, a: argparse.Namespace) -> int:
    """The link that signs a browser in to the desk (makes the token the first time); --open opens it."""
    link = desk.signed_url(settings.desk_port, install.desk_token())
    if a.open:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        try:
            subprocess.run([opener, link], check=True, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as e:
            raise SystemExit(f"factory engine: could not open the desk with {opener} ({e}); open the link by hand")
        print(f"opened the desk ({desk.base_url(settings.desk_port)})")
    else:
        print(link)
    state = desk.probe(settings.desk_port)
    if state != "up":
        print(f"the desk is {state} on port {settings.desk_port}", file=sys.stderr)
    return 0


async def cmd_set_current(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    build = a.build_id or build_id()
    await ops.set_current(client, settings, build)
    print(f"{DEPLOYMENT}: current build {build}")
    return 0


async def cmd_drained(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    """Exit 0 when the build's worker may stop: drained, unknown to the server, or never current and nothing pinned
    to it. Exit 1 while it is current or runs remain pinned to it."""
    s = await ops.build_status(client, a.build_id)
    if not s.known:
        print(f"{DEPLOYMENT} build {a.build_id}: unknown to the server (never ran)")
    else:
        print(f"{DEPLOYMENT} build {a.build_id}: {'current' if s.current else s.drainage}"
              f"{' (never current)' if s.never_current else ''}")
    return 0 if s.may_stop else 1


async def cmd_repo(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    if a.action == "add":
        res = await ops.add_repo(client, settings, a.path)
        done = "already one of the engine's repos" if res.unchanged else "added"
        print(f"{res.entry}: {done} ({res.name})")
    else:
        res = await ops.remove_repo(client, settings, a.path)
        print(f"{res.entry}: removed ({res.name})")
    for line in res.report:
        print(line)
    for run in res.open_runs:
        print(f"{run.workflow_id}: still running; it finishes, nothing new starts")
    return 0


def cmd_spend(settings: EngineSettings, a: argparse.Namespace) -> int:
    on = a.state == "on"
    change = ops.set_unattended(settings, on)
    was = "" if change.before != change.after else " (it already was)"
    if on:
        print(f"spend switch on{was}: teams may start agent sessions")
    else:
        print(f"spend switch off{was}: no team starts a new agent session; a session already running finishes")
    return 0


async def cmd_flow(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    if a.flow_action == "run":
        wid = await ops.run_flow(client, settings, a.repo, a.process, a.task)
        print(f"{wid}: started (it checks the spend switch and budgets first; `factory engine inbox` shows what waits)")
        if not settings_mod.load().unattended:
            print("the spend switch is off (factory engine spend on): the run stops before it starts")
        return 0
    if a.flow_action == "untrust":
        ops.stop_trusting(settings, a.repo, a.process, a.step)
        print(f"{a.step} asks you again from its next run")
        return 0
    wid = await ops.answer_flow(client, settings, a.run, a.step, a.outcome)
    print(f"{wid}: answered {a.step} with {a.outcome}; the run goes on")
    return 0


async def cmd_inbox(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    items = ops.inbox(settings)
    if not items:
        print("nothing waits for you")
    for i in items:
        where = "" if i["executor"] == "engine" else " (in a developer's session: answer it there)"
        print(f"{i['project']} · {i['name']} · {i['task'] or i['run']}: {i['step_name']} — "
              f"{' / '.join(i['outcomes'])}{where}\n  factory engine flow answer {i['run']} {i['step']} OUTCOME")
    return 0


async def cmd_emit(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    try:
        data = json.loads(a.data) if a.data else {}
        if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
            raise ValueError
    except ValueError:
        raise SystemExit('--data must be a JSON object of strings, e.g. \'{"task": "2.61"}\'') from None
    result = await ops.emit_event(client, settings, a.event, a.repo or "", data)
    print(result.stopped or (f"{a.event}: started {len(result.started)}: " + ", ".join(result.started)
                             if result.started else f"{a.event}: no flow listens for it"))
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="factory engine", description="The factory engine's commands")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("signal", help="wake the teams that listen for an event")
    s.add_argument("reason", choices=[*config.WAKE_REASONS, "decision"])
    s.add_argument("--repo", required=True)
    s.add_argument("--team")
    s.add_argument("--event-id", required=True)
    s.add_argument("--details", help="JSON object of strings")
    r = sub.add_parser("run-now", help="run a team now, even while its schedule is paused")
    r.add_argument("--repo", required=True)
    r.add_argument("--team", required=True)
    for name in ("pause", "resume"):
        q = sub.add_parser(name, help=f"{name} a flow's schedule (or a standing team's)")
        q.add_argument("--repo", required=True)
        q.add_argument("--flow", help="the process id: all its schedules")
        q.add_argument("--team")
        q.add_argument("--note")
    sub.add_parser("reconcile", help="make the schedules match every repo's .factory.toml")
    st = sub.add_parser("status", help="schedules, running teams, recent runs")
    st.add_argument("--recent", type=int, default=10)
    sp = sub.add_parser("spend", help="the spend switch: off stops new agent sessions, a running one finishes")
    sp.add_argument("state", choices=["on", "off"])
    dk = sub.add_parser("desk", help="print the link that signs a browser in to the Factory Desk")
    dk.add_argument("--open", action="store_true", help="open it in the browser instead of printing it")
    rp = sub.add_parser("repo", help="add or remove a repo the engine runs teams for")
    rp.add_argument("action", choices=["add", "remove"])
    rp.add_argument("path")
    fl = sub.add_parser("flow", help="run a project's flow in the engine, or answer one waiting for you")
    fs = fl.add_subparsers(dest="flow_action", required=True)
    fr = fs.add_parser("run", help="start a run now")
    fr.add_argument("--repo", required=True)
    fr.add_argument("--process", required=True)
    fr.add_argument("--task", default="")
    fa = fs.add_parser("answer", help="answer a run's waiting human step")
    fa.add_argument("run")
    fa.add_argument("step")
    fa.add_argument("outcome")
    fu = fs.add_parser("untrust", help="a trusted human step asks again, at once (D-8)")
    fu.add_argument("--repo", required=True)
    fu.add_argument("--process", required=True)
    fu.add_argument("step")
    sub.add_parser("inbox", help="every decision a flow run waits for")
    em = sub.add_parser("emit", help="an event: every flow listening for it starts")
    em.add_argument("event")
    em.add_argument("--repo", help="only this repo's flows (default: every repo)")
    em.add_argument("--data", help="JSON object of strings")
    sub.add_parser("build-id", help="this checkout's Build ID")
    c = sub.add_parser("set-current", help="route new runs to a Build ID")
    c.add_argument("--build-id")
    d = sub.add_parser("drained", help="exit 0 once nothing open is pinned to a Build ID")
    d.add_argument("--build-id", required=True)
    return p


COMMANDS: dict[str, Command] = {
    "signal": cmd_signal, "run-now": cmd_run_now, "pause": cmd_pause, "resume": cmd_pause, "reconcile": cmd_reconcile,
    "status": cmd_status, "set-current": cmd_set_current, "drained": cmd_drained, "repo": cmd_repo,
    "flow": cmd_flow, "inbox": cmd_inbox, "emit": cmd_emit,
}


async def run(argv: list[str]) -> int:
    a = parser().parse_args(argv)
    if a.command == "build-id":
        print(build_id())
        return 0
    settings = settings_mod.load()
    try:
        if a.command == "spend":  # a file change: works while the server is down
            return cmd_spend(settings, a)
        if a.command == "desk":  # the token file and a local probe: no server needed
            return cmd_desk(settings, a)
        client = await get_client(settings.temporal)
        return await COMMANDS[a.command](client, settings, a)
    except ops.OpError as e:
        raise SystemExit(f"factory engine: {e}") from None


def main() -> None:
    sys.exit(asyncio.run(run(sys.argv[1:])))


if __name__ == "__main__":
    main()

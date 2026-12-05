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
from engine import backlog, ops, registry, settings as settings_mod
from engine.desk import server as desk
from engine.factory import install, runlog, status
from engine.settings import DEPLOYMENT, EngineSettings
from engine.worker import build_id

Command = Callable[[Client, EngineSettings, argparse.Namespace], Awaitable[int]]


def _minutes(when: datetime | None) -> str:
    return when.isoformat(timespec="minutes") if when is not None else ""


async def cmd_pause(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    act = ops.pause if a.command == "pause" else ops.resume
    ids = await ops.flow_schedule_ids(client, a.repo, a.flow)  # every schedule of the flow, one per `schedule:` trigger
    if not ids:
        raise SystemExit(f"{a.flow} has no schedule in the engine (no `schedule:` trigger, or reconcile hasn't run)")
    for sid in ids:
        change = await act(client, settings, sid, a.note)
        print(f"{change.target}: {a.command}d")
    return 0


async def cmd_reconcile(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    for line in await ops.reconcile(client, settings):
        print(line)
    return 0


def run_line(run: runlog.Run) -> str:
    """One flow run in the shared status words: `✕ Failed`, `▶ Running`, never a colour or a raw enum name."""
    if run.ended is None:
        state = status.text("running", "Running") if run.open_step else status.text("paused", "Waiting for you")
    else:
        key = {"ok": "done"}.get(run.result or "", run.result or "")
        state = status.text(key if key in status.STATUSES else "unknown", (run.result or "?").replace("ok", "done").capitalize())
    where = run.executor + (f" · {run.event}" if run.event else "")
    return f"{run.project} · {run.process} · {run.task or run.id}: {state} ({where}, started {run.started[:16]})"


def schedule_line(s: ops.ScheduleView) -> str:
    state = status.text("paused", f"Paused ({s.note or 'no note'})") if s.paused else status.text("active")
    return f"{s.schedule_id}: {state}, next {_minutes(s.next_run) or '—'}"


async def cmd_status(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    snap = await ops.snapshot(client, settings)
    for repo in snap.repos:  # what needs the principal first: a repo the engine can't read, and the fix
        if repo.problem is not None:
            print(f"{repo.project}: {status.text('failed', 'Can’t be read')} — {repo.problem}")
    for line in sweep_lines(ops.test_server_sweeps(settings)):
        print(line)
    for s in snap.schedules:
        print(schedule_line(s))
    for run in runlog.recent(a.recent):
        print(run_line(run))
    if not snap.settings.unattended:
        print(f"spend switch: {status.text('paused', 'Off')} — no flow starts an agent session (factory engine spend on)")
    print(desk_line(settings))
    return 0


def sweep_lines(sweeps: ops.TestServerSweeps) -> list[str]:
    """The engine's sweeps of leftover test servers in the last day; nothing when there was nothing to stop."""
    out = []
    if sweeps.stopped:
        last = datetime.fromisoformat(sweeps.last) if sweeps.last else None
        out.append(f"test servers: stopped {sweeps.stopped} left behind by test runs that ended, in the last day"
                   f" (latest {_minutes(last)})")
    for why in sweeps.failed:
        out.append(f"test servers: {status.text('failed', 'Could not stop')} {why}")
    return out


def desk_line(settings: EngineSettings) -> str:
    """The desk's address and whether it answers there; never the token (`factory engine desk` prints the link)."""
    state = desk.probe(settings.listen_port, host=settings.listen_host)
    hint = {"up": "up; `factory engine desk` prints the sign-in link",
            "not running": "not running (`factory engine start` starts its service)",
            "not answering": "not answering within 2 s (busy, or the machine is loaded); try again",
            "port held by something else": "port held by something else (set listen in engine.toml)"}[state]
    return f"desk: {desk.base_url(settings)} — {hint}"


def cmd_desk(settings: EngineSettings, a: argparse.Namespace) -> int:
    """The link that signs a browser in to the desk (makes the token the first time); --open opens it."""
    link = desk.signed_url(settings, install.desk_token())
    if a.open:
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        try:
            subprocess.run([opener, link], check=True, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as e:
            raise SystemExit(f"factory engine: could not open the desk with {opener} ({e}); open the link by hand")
        print(f"opened the desk ({desk.base_url(settings)})")
    else:
        print(link)
    state = desk.probe(settings.listen_port, host=settings.listen_host)
    if state != "up":
        print(f"the desk is {state} on {settings.listen}", file=sys.stderr)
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
        print(f"{res.entry}: {done} ({res.project})")
    else:
        res = await ops.remove_repo(client, settings, a.path)
        print(f"{res.entry}: removed ({res.project})")
    for line in res.report:
        print(line)
    for run in res.open_runs:
        print(f"{run.id} ({run.process}): still open; it finishes, nothing new starts")
    return 0


def cmd_spend(settings: EngineSettings, a: argparse.Namespace) -> int:
    on = a.state == "on"
    change = ops.set_unattended(settings, on)
    was = "" if change.before != change.after else " (it already was)"
    if on:
        print(f"spend switch on{was}: flows may start agent sessions")
    else:
        print(f"spend switch off{was}: no flow starts a new agent session; a session already running finishes")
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
    wid = await ops.answer_flow(client, settings, a.run, a.step, a.outcome, ticked=bool(a.ticked))
    print(f"{wid}: answered {a.step} with {a.outcome}; the run goes on")
    return 0


async def cmd_inbox(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    items = ops.inbox(settings)
    if not items:
        print("nothing waits for you")
    for i in items:
        where = "" if i["executor"] == "engine" else " (in a developer's session: answer it there)"
        print(f"{i['project']} · {i['name']} · {i['task'] or i['run']}: {i['step_name']} — "
              f"{' / '.join(i['outcomes'])}{where}\n  factory brief {i['run']}\n"
              f"  factory engine flow answer {i['run']} {i['step']} OUTCOME"
              + (" (approving: --ticked, once every box of its form is)" if i.get("boxes") else ""))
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


def _given(pairs: list[str]) -> dict[str, str]:
    out = {}
    for pair in pairs:
        name, sep, value = pair.partition("=")
        if not sep or not name:
            raise SystemExit(f"--input takes name=value, not {pair!r}")
        out[name] = value
    return out


def plan_lines(p: backlog.Plan) -> list[str]:
    """An action's preview, in words: what it acts on, the flow it runs and its steps, or why it can't."""
    on = f"task {p.task.key} {p.task.title}" if p.task else p.project
    who = f"{p.flow_name}" + (" (the factory's default)" if p.flow_factory else "") + (
        f", {p.flow_department}" if p.flow_department else "")
    lines = [f"{p.action_name} on {on}: runs {who}", "  steps: " + " → ".join(p.steps)]
    lines += [f"  {k}: {v}" for k, v in p.given.items() if v]
    lines.append("  " + ("starts at once (no step needs the code)" if p.light else "in a fresh worktree")
                 + (", runs agents" if p.spends else ", spends nothing"))
    if p.refused:
        lines.append(f"  can't run: {p.refused}")
    return lines


async def cmd_task(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    """`factory engine task plan|act|sync`: what `factory task new|run|change|drop|sync` call (sfactory/tasks/cli.py)."""
    if a.task_action == "sync":
        print(await backlog.poke(client, settings, a.project, full=a.full))
        return 0
    given = _given(a.input)
    if a.task_action == "plan" or a.preview:
        p = await asyncio.to_thread(backlog.plan, settings, a.project, a.action, a.task, a.flow, given)
        if a.json:
            print(json.dumps({"ok": p.ok, "refused": p.refused, "action": p.action, "flow": p.flow,
                              "flow_name": p.flow_name, "steps": list(p.steps), "light": p.light, "spends": p.spends,
                              "task": p.task.key if p.task else "", "given": p.given}))
        else:
            print("\n".join(plan_lines(p)))
        return 0 if p.ok else 1
    done = await backlog.act(client, settings, a.project, a.action, a.task, a.flow, given, who="cli")
    if a.json:
        print(json.dumps({"ok": True, "workflow": done.workflow_id, "flow": done.plan.flow}))
    else:
        print("\n".join(plan_lines(done.plan)))
        print(f"started: {done.workflow_id}")
    return 0


def cmd_fleet(settings: EngineSettings, a: argparse.Namespace) -> int:
    """Every machine, the control plane first: label, id, roles and what each role means; `set` changes one."""
    if a.fleet_action == "set":
        roles = [r.strip() for r in a.roles.split(",") if r.strip()] if a.roles is not None else None
        change = ops.fleet_set(settings, a.machine, a.label, roles)
        said = [f"{key} {before!r} → {after!r}" if key == "label" else
                f"{key} {', '.join(before) or 'none'} → {', '.join(after) or 'none'}"
                for key in ("label", "roles") if (before := change.before[key]) != (after := change.after[key])]
        print(f"{a.machine}: " + ("; ".join(said) or "unchanged"))
        return 0
    for m in ops.fleet(settings):
        here = "  (here)" if m.id == settings.machine else ""
        print(f"{m.label}  [{m.id}]{here}")
        for role in m.roles:
            print(f"    {role}: {registry.ROLES[role]}")
        if not m.roles:
            print("    no role")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="factory engine", description="The factory engine's commands")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("pause", "resume"):
        q = sub.add_parser(name, help=f"{name} a flow's schedules")
        q.add_argument("--repo", required=True)
        q.add_argument("--flow", required=True, help="the process id: all its schedules")
        q.add_argument("--note")
    sub.add_parser("reconcile", help="make the schedules match every repo's .factory.toml")
    st = sub.add_parser("status", help="schedules and recent flow runs")
    st.add_argument("--recent", type=int, default=10)
    sp = sub.add_parser("spend", help="the spend switch: off stops new agent sessions, a running one finishes")
    sp.add_argument("state", choices=["on", "off"])
    dk = sub.add_parser("desk", help="print the link that signs a browser in to the Factory Desk")
    dk.add_argument("--open", action="store_true", help="open it in the browser instead of printing it")
    rp = sub.add_parser("repo", help="add or remove a repo the engine runs flows for")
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
    fa.add_argument("--ticked", action="store_true", help="you ticked every box of the decision's form")
    fu = fs.add_parser("untrust", help="a trusted human step asks again, at once (D-8)")
    fu.add_argument("--repo", required=True)
    fu.add_argument("--process", required=True)
    fu.add_argument("step")
    sub.add_parser("inbox", help="every decision a flow run waits for")
    em = sub.add_parser("emit", help="an event: every flow listening for it starts")
    em.add_argument("event")
    em.add_argument("--repo", help="only this repo's flows (default: every repo)")
    em.add_argument("--data", help="JSON object of strings")
    tk = sub.add_parser("task", help="act on a project's tasks: each action runs its flow (docs/designs/backlog.md)")
    ts = tk.add_subparsers(dest="task_action", required=True)
    for name, text in (("plan", "what an action would run, nothing started"), ("act", "run an action's flow")):
        t = ts.add_parser(name, help=text)
        t.add_argument("--project", required=True, help="owner/repo")
        t.add_argument("--action", required=True, help="a catalog action: task.create, task.start, …")
        t.add_argument("--task", default="", help="the task's key, for an action on a task")
        t.add_argument("--flow", default="", help="run this flow instead of the one bound to the action")
        t.add_argument("--input", action="append", default=[], metavar="NAME=VALUE")
        t.add_argument("--preview", action="store_true", help=argparse.SUPPRESS)
        t.add_argument("--json", action="store_true")
    sy = ts.add_parser("sync", help="the project's feed reads its tracker now")
    sy.add_argument("--project", required=True)
    sy.add_argument("--full", action="store_true", help="read everything, not only what changed")
    ft = sub.add_parser("fleet", help="the machines the factory runs on, and their roles")
    fs2 = ft.add_subparsers(dest="fleet_action")
    fset = fs2.add_parser("set", help="a machine's label or roles (the only facts about it that are chosen)")
    fset.add_argument("machine")
    fset.add_argument("--label")
    fset.add_argument("--roles", help="comma-separated: " + ", ".join(registry.ROLES))
    sub.add_parser("build-id", help="this checkout's Build ID")
    c = sub.add_parser("set-current", help="route new runs to a Build ID")
    c.add_argument("--build-id")
    d = sub.add_parser("drained", help="exit 0 once nothing open is pinned to a Build ID")
    d.add_argument("--build-id", required=True)
    return p


COMMANDS: dict[str, Command] = {
    "pause": cmd_pause, "resume": cmd_pause, "reconcile": cmd_reconcile,
    "status": cmd_status, "set-current": cmd_set_current, "drained": cmd_drained, "repo": cmd_repo,
    "flow": cmd_flow, "inbox": cmd_inbox, "emit": cmd_emit, "task": cmd_task,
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
        if a.command == "fleet":  # the registry: no server needed
            return cmd_fleet(settings, a)
        client = await get_client(settings.temporal)
        return await COMMANDS[a.command](client, settings, a)
    except ops.OpError as e:
        raise SystemExit(f"factory engine: {e}") from None


def main() -> None:
    sys.exit(asyncio.run(run(sys.argv[1:])))


if __name__ == "__main__":
    main()

"""`factory engine …` commands that talk to the engine's Temporal (the standard-library `factory` CLI runs this
module with the engine's own Python). Argument parsing and plain output, one line per fact; the operations
themselves are engine/ops.py, which the desk shares."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from typing import Any, Awaitable, Callable

from temporalio.client import Client

from factory_runtime import fanout
from factory_runtime.temporal import get_client
from engine import actions, api, attachments, discuss, ops, registry, settings as settings_mod, tokens
from engine.desk import server as desk
from engine.factory import flow as factory_flow, hostos as install_hostos, install, runlog, status, targets, ui_fmt
from engine.readings import Readings
from engine.settings import DEPLOYMENT, EngineSettings
from engine.support import cli as support_cli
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


def run_line(run: runlog.Run, waits: ops.Waits | None = None, heard: ops.Heard | None = None) -> str:
    """One flow run in the shared status words: `✕ Failed`, `▶ Running`, `◆ Waits for you` (or the support case its
    wait is), never a colour or a raw enum name. `waits`: the runs that wait (ops.waits, the inbox's reader), read once
    by the caller."""
    if run.ended is None:
        said = (waits or ops.Waits()).mark(run.id)
        state = status.text("waiting", said) if said else status.text("running", "Running")
    else:
        key = {"ok": "done"}.get(run.result or "", run.result or "")
        state = status.text(key if key in status.STATUSES else "unknown", (run.result or "?").replace("ok", "done").capitalize())
    where = run.executor + (f" · {run.event}" if run.event else "")
    if run.ended is None and run.held:
        said = runlog.holds_words(run.held, run.data)
        state = status.text("paused", said[:1].upper() + said[1:])
    line = f"{run.project} · {run.process} · {run.subject or run.id}: {state} ({where}, started {run.started[:16]})"
    if heard is not None:  # at work: what its running activity was last heard doing, and when (ops.run_heard)
        line += f" · last heard {heard_words(heard)}"
    return line


def heard_words(heard: ops.Heard) -> str:
    """"42 min ago: a Bash call in flight", and that it is overdue by the bound its own call declared."""
    overdue = " (overdue: asked whether to stop it)" if heard.overdue else ""
    return f"{ui_fmt.duration(heard.seconds)} ago: {heard.what}{overdue}"


def schedule_line(s: ops.ScheduleView) -> str:
    state = status.text("paused", f"Paused ({s.note or 'no note'})") if s.paused else status.text("active")
    last = f", last {_minutes(s.last_run)}" if s.last_run else ", never run"
    return f"{s.schedule_id}: {state}, next {_minutes(s.next_run) or '—'}{last}"


async def cmd_status(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    if lost := install.settings_problem(settings_mod.config_path()):
        print(status.text("failed", "Settings missing") + f" — {lost}")
    snap = await ops.snapshot(client, settings)
    for repo in snap.repos:  # what needs the principal first: a repo the engine can't read, and the fix
        if repo.problem is not None:
            print(f"{repo.project}: {status.text('failed', 'Can’t be read')} — {repo.problem}")
    for line in sweep_lines(ops.test_server_sweeps(settings)):
        print(line)
    for s in snap.schedules:
        print(schedule_line(s))
    recent = runlog.recent(a.recent)
    waits = ops.waits(settings) if any(r.ended is None for r in recent) else ops.Waits()
    for run in recent:
        print(run_line(run, waits, await ops.run_heard(client, run)))
    if kept := ops.kept_words(snap.builds):
        print(kept)
    if not snap.settings.unattended:
        print(f"spend switch: {status.text('paused', 'Off')} — no flow starts an agent session (factory engine spend on)")
    print("what ships, and when: the factory's release gate on the Production page (auto or ask), like every product")
    print(desk_line(settings))
    return 0


def sweep_lines(sweeps: ops.TestServerSweeps) -> list[str]:
    """The engine's sweeps of leftover test servers: every one stopped, and what the latest could not stop; nothing
    when there was nothing to stop."""
    out = []
    if sweeps.stopped:
        last = datetime.fromisoformat(sweeps.last) if sweeps.last else None
        out.append(f"test servers: stopped {sweeps.stopped} left behind by test runs that ended"
                   f" (latest {_minutes(last)})")
    for why in sweeps.failed:
        out.append(f"test servers: {status.text('failed', 'Could not stop')} {why}")
    return out


def desk_line(settings: EngineSettings) -> str:
    """The desk's address and whether it answers there; never the token (`factory engine desk` prints the link)."""
    state = desk.probe(settings.listen_port, settings.heartbeat_timeout_seconds, settings.listen_host)
    hint = {"up": "up; `factory engine desk` prints the sign-in link",
            "not running": "not running (`factory engine start` starts its service)",
            "not answering": f"listening but unheard for {settings.heartbeat_timeout_seconds} s (heartbeat_timeout_seconds:"
                             " the engine's liveness bound); it may be stuck: `factory engine stop`, then `start`",
            "port held by something else": "port held by something else (set listen in engine.toml)"}[state]
    return f"desk: {desk.base_url(settings)} — {hint}"


def cmd_desk(settings: EngineSettings, a: argparse.Namespace) -> int:
    """The link that signs a browser in to the desk (makes the token the first time); --open opens it."""
    link = desk.signed_url(settings, install.desk_token())
    if a.open:
        if not install_hostos.open_target(link):
            raise SystemExit("factory engine: could not open a browser here; open the link by hand")
        print(f"opened the desk ({desk.base_url(settings)})")
    else:
        print(link)
    state = desk.probe(settings.listen_port, settings.heartbeat_timeout_seconds, settings.listen_host)
    if state != "up":
        print(f"the desk is {state} on {settings.listen}", file=sys.stderr)
    return 0


async def cmd_set_current(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    build = a.build_id or build_id()
    await ops.set_current(client, settings, build)
    print(f"{DEPLOYMENT}: current build {build}")
    return 0


def _drained_words(s: ops.BuildStatus) -> str:
    if not s.known:
        return "unknown to the server (never ran)"
    if s.current:
        return "current"
    if s.pinned:
        return f"{s.pinned} open run(s) pinned to it, {s.upkeep} of them the engine's upkeep"
    if not s.settled:
        return "replaced, and the server does not call it drained yet; an upgrade after it does retires it"
    return "drained (nothing open pinned to it)"


async def cmd_drained(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    """Exit 0 when every build's worker may stop: unknown to the server, or not current, drained by the server's word,
    with no open run pinned to it. Each is read once: one not drained yet is kept, idle, until an upgrade that finds
    it drained. `--json`: {build: {"may_stop", "said"}}, for the upgrade."""
    builds = list(dict.fromkeys(a.build_id))
    got = dict(zip(builds, await fanout.gather(settings.at_once.temporal, (ops.build_status(client, b) for b in builds))))
    if a.json:
        print(json.dumps({b: {"may_stop": s.may_stop, "said": _drained_words(s)} for b, s in got.items()}))
    else:
        for b, s in got.items():
            print(f"{DEPLOYMENT} build {b}: {_drained_words(s)}")
    return 0 if all(s.may_stop for s in got.values()) else 1


async def cmd_forget_versions(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    """The server's records of old builds deleted (ops.forget_versions); says which, and nothing when none."""
    got = await ops.forget_versions(client, set(install.installed_builds()))
    if got.deleted:
        print(f"deleted {len(got.deleted)} old build version(s) from the server: {', '.join(got.deleted)}")
    return 0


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



def cmd_deploy_source(settings: EngineSettings, a: argparse.Namespace) -> int:
    """Show where the engine's code comes from and when it ships by itself, or set keys of deploy-source.toml."""
    if a.set:
        changes = {}
        for pair in a.set:
            key, sep, value = pair.partition("=")
            if not sep:
                raise ops.OpError(f"{pair}: say KEY=VALUE (for example `ci=none`)")
            changes[key.strip()] = value.strip()
        change = ops.set_deploy_source(settings, changes)
        print("deploy source " + ("unchanged" if change.before == change.after else "set") + f": {change.after}")
        return 0
    try:
        cfg = install.deploy_source_config()
    except install.enginesource.SourceError as e:
        raise ops.OpError(str(e)) from None
    print(f"deploy source: {cfg.words()}")
    print(f"file: {install.home_form(install.DEPLOY_SOURCE)}" + ("" if install.DEPLOY_SOURCE.is_file() else " (absent: the defaults)"))
    print("what ships, and when: the factory's release gate on the Production page (auto or ask), like every product")
    print("keys: " + " · ".join(st.key + (" = " + "|".join(o.value for o in st.options) if st.options else "")
                                for st in install.enginesource.SETTINGS) + "  (factory engine deploy-source set KEY=VALUE …; "
          "an empty value is the default)")
    return 0


def cmd_at_once(settings: EngineSettings, a: argparse.Namespace) -> int:
    """Show how many of each kind of work run at once on this machine, or set some (`set KEY=VALUE …`)."""
    if a.set and a.set[0] != "set":
        raise ops.OpError("say `at-once` to show them, or `at-once set KEY=VALUE …`")
    if pairs := a.set[1:]:
        changes = {}
        for pair in pairs:
            key, sep, value = pair.partition("=")
            if not sep:
                raise ops.OpError(f"{pair}: say KEY=VALUE (for example `local=4`; `local=` for its default)")
            changes[key.strip()] = value.strip()
        change = ops.set_at_once(settings, changes)
        print("at once " + ("unchanged" if change.before == change.after else "set") + f": {change.after}")
        print("the engine takes it when it next starts its worker and Desk (factory engine deploy, or a restart)")
        return 0
    for s in ops.at_once(settings):
        value = "every one planned" if s.value is None else str(s.value)
        how = "set" if s.chosen else f"default: {s.count.derived}"
        print(f"{s.count.key:<17} {value:<18} {how}  — {s.count.means}")
    print("change: factory engine at-once set KEY=VALUE …  (an empty value goes back to its default)")
    return 0


def _ago(read_at: float | None) -> str:
    if read_at is None:
        return "not read yet"
    return f"read {ui_fmt.age(time.time() - read_at)} ago"


async def cmd_feeds(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    """Every running feed: what it keeps current, how it learns of change, its intervals and what it last read."""
    for v in await ops.feed_views(client, settings):
        how = "push + pull" if v.push else f"pull only ({v.why_not_push})"
        last = "—" if v.ok is None else ("ok" if v.ok else "FAILED")
        print(f"{v.subject}/{v.kind}: {v.says}\n  {how}; pull {v.pull_seconds}s, full read {v.reconcile_seconds}s; "
              f"{last}, {_ago(v.read_at)}" + (f": {v.message}" if v.message else ""))
    return 0


def cmd_feeds_set(settings: EngineSettings, a: argparse.Namespace) -> int:
    values: dict[str, int] = {}
    for pair in a.values:
        key, sep, value = pair.partition("=")
        if not sep or not value.strip().isdigit():
            raise ops.OpError(f"{pair}: say pull_seconds=N and/or reconcile_seconds=N (whole seconds)")
        values[key.strip()] = int(value)
    change = ops.set_feed(settings, a.feed, values)
    print(f"feed {a.feed}: {change.after}  (a running feed takes it at the next `factory engine reconcile`)")
    return 0


def cmd_hooks(settings: EngineSettings, a: argparse.Namespace) -> int:
    """The push half of feeds: whether a provider can tell the engine of changes, and how to set that up."""
    from engine import hooks

    if a.action == "new-secret":
        value = hooks.new_secret()
        print(f"a new webhook secret is kept at {install.home_form(hooks.SECRET)} (0600). Give it to the provider; it is "
              f"shown only now:\n  {value}")
    on, why = hooks.mode(settings)
    print("push: " + ("on: a provider's webhook tells the feeds to read now; pull and reconcile still catch what it misses"
                      if on else f"off: every feed is pull only. {why}"))
    for provider in hooks.PROVIDERS.values():
        print(f"{provider.name}: POST {settings.desk_url}{hooks.ROUTE}{provider.name}  ({provider.content_type}, "
              f"events: {', '.join(provider.events)}), signed with the secret")
    return 0


def cmd_spend(settings: EngineSettings, a: argparse.Namespace) -> int:
    on = a.state == "on"
    change = ops.set_unattended(settings, on)
    was = "" if change.before != change.after else " (it already was)"
    if on:
        print(f"spend switch on{was}: flows may start agent sessions; a run held for it goes on")
    else:
        print(f"spend switch off{was}: runs wait at their next agent step until it is on; a session already "
              "running finishes")
    return 0


async def cmd_flow(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    if a.flow_action == "run":
        target, subject = _subject(a)
        wid = await ops.run_flow(client, settings, a.repo, a.process, target, subject, _pairs(a.data),
                                 person=not factory_flow.inside_step())  # a flow step's run is no person's
        print(f"{wid}: started (it checks its budgets first; `factory engine inbox` shows what waits)")
        if not settings_mod.load().unattended:
            print("the spend switch is off (factory engine spend on): the run waits at its first agent step")
        return 0
    if a.flow_action == "stop":
        said = await ops.stop_run(client, settings, a.run)
        print(f"{said['run']} ({said['flow']} on {said['on']}): stopped at {said['at']}")
        return 0
    if a.flow_action == "resume":
        said = await ops.resume_run(client, settings, a.run)
        print(f"{said['run']} ({said['flow']} on {said['on']}): resumed after {said['after']}")
        return 0
    if a.flow_action == "untrust":
        ops.stop_trusting(settings, a.repo, a.process, a.step)
        print(f"{a.step} asks you again from its next run")
        return 0
    if held := factory_flow.inside_step():
        what = "open a discussion" if a.flow_action == "discuss" else "answer a decision"
        raise SystemExit(f"factory engine: a flow step (run {held}) can't {what}: a person does")
    if a.flow_action == "discuss":  # the person's session, here, to its end; then what it changed is recorded
        print(await discuss.discuss(client, settings, a.run))
        return 0
    wid = await ops.answer_flow(client, settings, a.run, a.step, a.outcome, ticked=bool(a.ticked), note=a.note)
    print(f"{wid}: answered {a.step} with {a.outcome}; the run goes on")
    return 0


async def cmd_inbox(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    items = ops.inbox(settings)
    if not items:
        print("nothing waits for you")
    for i in items:
        if i.get("unread"):
            print(f"{i['project']} · {i['name']} · {i['subject'] or i['run']}: {i['step_name']} — whether it waits for "
                  f"you is unknown: {i['unread']}")
            continue
        where = "" if i["executor"] == "engine" else " (in a developer's session: answer it there)"
        print(f"{i['project']} · {i['name']} · {i['subject'] or i['run']}: {i['step_name']} — "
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
    result = await ops.emit_event(client, settings, a.event, a.repo or "", data, person=not factory_flow.inside_step())
    print(result.stopped or (f"{a.event}: started {len(result.started)}: " + ", ".join(result.started)
                             if result.started else f"{a.event}: no flow listens for it"))
    return 0


def _subject(a: argparse.Namespace) -> tuple[str, str]:
    """(target, subject) from the subject options (`--task`, `--environment`, one per target that has subjects)."""
    given = [(t.key, getattr(a, t.data)) for t in targets.TARGETS if t.data and getattr(a, t.data, "")]
    if len(given) > 1:
        raise SystemExit("factory engine: a run is on one subject: give one of " + ", ".join(
            f"--{t.data}" for t in targets.TARGETS if t.data))
    return given[0] if given else (targets.PROJECT.key, "")


def _subject_options(p: argparse.ArgumentParser) -> None:
    for t in targets.TARGETS:
        if t.data:
            p.add_argument(f"--{t.data}", default="", help=f"on {t.label}: {t.names}")


def plan_lines(p: actions.Plan) -> list[str]:
    """An action's preview, in words: what it acts on, the flow it runs and its steps, or why it can't."""
    on = f"{p.target} {p.subject} {p.subject_title}".rstrip() if p.subject else p.project
    who = f"{p.flow_name}" + (" (the factory's default)" if p.flow_factory else "") + (
        f", {p.flow_department}" if p.flow_department else "")
    lines = [f"{p.action_name} on {on}: runs {who}", "  steps: " + " → ".join(p.steps)]
    lines += [f"  {k}: {v}" for k, v in p.given.items() if v]
    lines.append("  " + ("starts at once (no step needs the code)" if p.light else "in a fresh worktree")
                 + (", runs agents" if p.spends else ", spends nothing"))
    if p.held_for_spend:
        lines.append("  the spend switch is off: its agent steps will wait until it is on")
    if p.refused:
        lines.append(f"  can't run: {p.refused}")
    return lines


async def cmd_task(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    """`factory engine task plan|act|sync` (what `factory task new|run|change|drop|sync` call, sfactory/tasks/cli.py)
    and `factory engine act` (an action on any target): through the one table (engine/api.py) as `factory engine do
    act|task-sync` is, said in words."""
    loop = asyncio.get_running_loop()

    def on_engine(op: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(op(client), loop).result()

    ctx = api.Ctx(settings, "cli", on_engine, person=not factory_flow.inside_step())
    fields = {"project": a.project}
    try:
        if getattr(a, "task_action", "") == "sync":
            print(await asyncio.to_thread(api.perform, api.ACTIONS["task-sync"], ctx,
                                          fields | ({"full": "on"} if a.full else {})))
            return 0
        target, subject = _subject(a)
        fields |= {"act": a.action, "flow": a.flow} | (
            {targets.BY_KEY[target].data: subject} if subject else {})
        fields |= {f"in.{k}": v for k, v in _pairs(a.input).items()}
        if a.image:
            fields["in.images"] = attachments.from_files(a.image)
        entry = api.ACTIONS["act"]
        if (a.command == "task" and a.task_action == "plan") or a.preview:
            p = await asyncio.to_thread(api.perform, entry, ctx, fields, True)
            print(json.dumps(api.encode(p)) if a.json else "\n".join(plan_lines(p)))
            return 0 if p.ok else 1
        done = await asyncio.to_thread(api.perform, entry, ctx, fields)
    except api.Refused as e:
        print(api.error_json(e) if a.json else f"factory engine {a.command}: {e}",
              file=sys.stdout if a.json else sys.stderr)
        return 1
    if a.json:
        print(json.dumps({"ok": True, "workflow": done.workflow_id, "flow": done.plan.flow, "run": done.run,
                          "destination": done.destination}))
    else:
        print("\n".join(plan_lines(done.plan)))
        print(f"started: {done.workflow_id}")
        if done.destination:
            print(f"run: {done.run} (flow {done.plan.flow}, project {done.plan.project})")
    return 0


def _pairs(items: list[str]) -> dict[str, str]:
    out = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise SystemExit(f"factory engine: {item!r}: give key=value")
        out[key] = value
    return out


async def cmd_table(client: Client, settings: EngineSettings, a: argparse.Namespace) -> int:
    """`get PATH` and `do ACTION`: every read and action of the one table (engine/api.py), as the API answers them,
    JSON on stdout. On the control plane they run here, as you; logged as the CLI's."""
    loop = asyncio.get_running_loop()

    def on_engine(op: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(op(client), loop).result()

    ctx = api.Ctx(settings, "cli", on_engine, person=not factory_flow.inside_step(),
                  readings=Readings(background=False), local=True)  # this process ends with its answer: it waits for each read
    if a.command == "get":
        found = api.match("GET", a.path if a.path.startswith("/") else "/" + a.path)
        if found is None:
            raise SystemExit(f"factory engine: no read at {a.path} (`factory engine get /` lists them)")
        entry, values, preview = found
    else:
        if a.action not in api.ACTIONS:
            raise SystemExit(f"factory engine: no action {a.action} (`factory engine get /` lists them)")
        entry, values, preview = api.ACTIONS[a.action], {}, a.preview
        if preview and entry.preview is None:
            raise SystemExit(f"factory engine: {a.action} has no preview: it says what it does")
    try:
        data = await asyncio.to_thread(api.run, entry, ctx, _pairs(a.values) | values, preview)
    except api.Refused as e:
        print(api.error_json(e))
        return 1
    print(json.dumps({"api": api.VERSION, "data": data}, indent=1, ensure_ascii=False))
    return 0


def cmd_token(settings: EngineSettings, a: argparse.Namespace) -> int:
    """API tokens: `new NAME --scope read|act|machine` prints it once; `list`; `revoke NAME`."""
    try:
        if a.token_action == "new":
            if not a.kind and a.scope != "machine":
                raise SystemExit("factory engine: say whose token it is: --kind person or --kind script")
            print(tokens.make(settings, a.name, a.scope, "machine" if a.scope == "machine" else a.kind))
            print(f"(shown once; it can {tokens.SCOPES[a.scope]})", file=sys.stderr)
        elif a.token_action == "revoke":
            print("revoked" if tokens.revoke(settings, a.name) else f"no token named {a.name}")
        else:
            for t in tokens.listed(settings):
                print(f"{t.name}  {t.scope}  {t.kind}  made {t.made_at}  last used {t.used_at or 'never'}")
    except tokens.TokenError as e:
        raise SystemExit(f"factory engine: {e}") from None
    return 0


def cmd_fleet(settings: EngineSettings, a: argparse.Namespace) -> int:
    """Every machine, the control plane first: label, id, roles and what each role means, and when it last reported;
    `code` makes a join code, `remove` takes a machine out, `set` changes one."""
    ctx = api.Ctx(settings, "cli", lambda op: None)
    if a.fleet_action in ("code", "remove"):
        try:
            got = api.run(api.ACTIONS[f"fleet-{a.fleet_action}"], ctx, {"machine": getattr(a, "machine", "")})
        except api.Refused as e:
            raise SystemExit(f"factory engine: {e}") from None
        if a.fleet_action == "code":
            print(f"on the new machine, within {got['valid_minutes']} minutes:\n  {got['command']}")
        else:
            print(f"{a.machine} left the fleet; its token no longer works")
        return 0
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
        print(f"    reported {m.reported_at or 'never'}")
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
    fd = sub.add_parser("feeds", help="every feed: how it learns of change, its intervals, what it last read")
    fd.add_argument("action", nargs="?", choices=["set"], help="`set FEED pull_seconds=N reconcile_seconds=N`")
    fd.add_argument("feed", nargs="?", help="a feed's name: <subject>/<kind>, e.g. machine/delivery")
    fd.add_argument("values", nargs="*")
    hk = sub.add_parser("hooks", help="push: whether a provider's webhook tells the engine of changes; `new-secret` makes the secret")
    hk.add_argument("action", nargs="?", choices=["new-secret"])
    ds = sub.add_parser("deploy-source", help="where the engine's code comes from, and when it ships by itself")
    ds.add_argument("set", nargs="*", metavar="set KEY=VALUE", help="`set` then the keys to change; none: show it")
    ao = sub.add_parser("at-once", help="how many of each kind of work run at once on this machine, and their defaults")
    ao.add_argument("set", nargs="*", metavar="set KEY=VALUE", help="`set` then the counts to change; none: show them")
    dk = sub.add_parser("desk", help="print the link that signs a browser in to the Solo Desk")
    dk.add_argument("--open", action="store_true", help="open it in the browser instead of printing it")
    rp = sub.add_parser("repo", help="add or remove a repo the engine runs flows for")
    rp.add_argument("action", choices=["add", "remove"])
    rp.add_argument("path")
    fl = sub.add_parser("flow", help="run a project's flow in the engine, or answer one waiting for you")
    fs = fl.add_subparsers(dest="flow_action", required=True)
    fr = fs.add_parser("run", help="start a run now")
    fr.add_argument("--repo", required=True)
    fr.add_argument("--process", required=True)
    _subject_options(fr)
    fr.add_argument("--data", action="append", default=[], metavar="NAME=VALUE",
                    help="what the run is given ($FACTORY_DATA_<NAME>), e.g. tag=v1.4.0 for release notes")
    fa = fs.add_parser("answer", help="answer a run's waiting human step, or the question an agent step is blocked on "
                       "(answered; continue or stop for a step past its time budget)")
    fa.add_argument("run")
    fa.add_argument("step")
    fa.add_argument("outcome")
    fa.add_argument("--note", default="", help="what to change, for the step that runs again; the answer to an agent's question")
    fa.add_argument("--ticked", action="store_true", help="you ticked every box of the decision's form")
    fs.add_parser("discuss", help="talk a waiting decision's revision through with the agent that wrote the work, "
                  "here; what you change together is recorded as Revise").add_argument("run")
    fs.add_parser("stop", help="end an open run where it is: its session stops, it ends stopped").add_argument("run")
    fs.add_parser("resume", help="go on with a failed or interrupted run: the step that failed runs again").add_argument("run")
    fu = fs.add_parser("untrust", help="a trusted human step asks again, at once (D-8)")
    fu.add_argument("--repo", required=True)
    fu.add_argument("--process", required=True)
    fu.add_argument("step")
    sub.add_parser("inbox", help="every decision a flow run waits for")
    em = sub.add_parser("emit", help="an event: every flow listening for it starts")
    em.add_argument("event")
    em.add_argument("--repo", help="only this repo's flows (default: every repo)")
    em.add_argument("--data", help="JSON object of strings")
    support_cli.add_parser(sub)
    tk = sub.add_parser("task", help="act on a project's tasks: each action runs its flow (docs/designs/backlog.md)")
    ts = tk.add_subparsers(dest="task_action", required=True)
    act = sub.add_parser("act", help="run a catalog action's flow on the project, a task or an environment "
                                      "(--preview: what it would run, nothing started)")
    for t, task_only in ((ts.add_parser("plan", help="what an action would run, nothing started"), True),
                         (ts.add_parser("act", help="run an action's flow"), True), (act, False)):
        t.add_argument("--project", required=True, help="owner/repo")
        t.add_argument("--action", required=True, help="a catalog action: task.create, task.start, …")
        if task_only:
            t.add_argument("--task", default="", help="the task's key, for an action on a task")
        else:
            _subject_options(t)
        t.add_argument("--flow", default="", help="run this flow instead of the one bound to the action")
        t.add_argument("--input", action="append", default=[], metavar="NAME=VALUE")
        t.add_argument("--image", action="append", default=[], metavar="FILE",
                       help="an image sent with the action, for the input it takes images in (kept only while its run lasts)")
        t.add_argument("--preview", action="store_true", help=argparse.SUPPRESS if task_only else None)
        t.add_argument("--json", action="store_true")
    sy = ts.add_parser("sync", help="the project's feed reads its tracker now")
    sy.add_argument("--project", required=True)
    sy.add_argument("--full", action="store_true", help="read everything, not only what changed")
    ft = sub.add_parser("fleet", help="the machines the factory runs on, and their roles")
    fs2 = ft.add_subparsers(dest="fleet_action")
    fs2.add_parser("code", help="a one-time code a new machine joins with (factory fleet join on it)")
    frm = fs2.add_parser("remove", help="a machine leaves the fleet; its token stops working")
    frm.add_argument("machine")
    fset = fs2.add_parser("set", help="a machine's label or roles (the only facts about it that are chosen)")
    fset.add_argument("machine")
    fset.add_argument("--label")
    fset.add_argument("--roles", help="comma-separated: " + ", ".join(registry.ROLES))
    gt = sub.add_parser("get", help="any read of the one table, as JSON (`get /` lists every read and action)")
    gt.add_argument("path")
    gt.add_argument("values", nargs="*", help="key=value")
    do = sub.add_parser("do", help="any action of the one table, as JSON (--preview: what it would change)")
    do.add_argument("action")
    do.add_argument("values", nargs="*", help="key=value")
    do.add_argument("--preview", action="store_true")
    tk = sub.add_parser("token", help="API tokens: new NAME --scope read|act|machine, list, revoke NAME")
    tks = tk.add_subparsers(dest="token_action")
    tn = tks.add_parser("new")
    tn.add_argument("name")
    tn.add_argument("--scope", choices=sorted(tokens.SCOPES), default="read")
    tn.add_argument("--kind", choices=["person", "script"], help="whose it is: a person's (what it starts, a person "
                                                                   "started) or a script's; required but for a machine")
    tr = tks.add_parser("revoke")
    tr.add_argument("name")
    tks.add_parser("list")
    sub.add_parser("build-id", help="this checkout's Build ID")
    c = sub.add_parser("set-current", help="route new runs to a Build ID")
    c.add_argument("--build-id")
    sub.add_parser("forget-versions", help="delete the server's records of drained builds no longer installed")
    d = sub.add_parser("drained", help="exit 0 when the server calls the Build IDs drained and nothing open is pinned to them")
    d.add_argument("--build-id", required=True, action="append", help="a build to ask about (repeatable)")
    d.add_argument("--json", action="store_true", help="each build's verdict as JSON")
    return p


COMMANDS: dict[str, Command] = {
    "pause": cmd_pause, "resume": cmd_pause, "reconcile": cmd_reconcile,
    "feeds": cmd_feeds, "status": cmd_status, "set-current": cmd_set_current, "drained": cmd_drained,
    "forget-versions": cmd_forget_versions, "repo": cmd_repo,
    "flow": cmd_flow, "inbox": cmd_inbox, "emit": cmd_emit, "task": cmd_task, "act": cmd_task, "get": cmd_table, "do": cmd_table,
    "support": support_cli.cmd_support,
}


async def run(argv: list[str]) -> int:
    a = parser().parse_args(argv)
    if a.command == "build-id":
        print(build_id())
        return 0
    settings = settings_mod.load()
    try:
        if a.command == "feeds" and a.action == "set":  # a file change: works while the server is down
            if not a.feed:
                raise ops.OpError("say which feed: feeds set <subject>/<kind> pull_seconds=N")
            return cmd_feeds_set(settings, a)
        if a.command == "hooks":  # the secret file and the settings: no server needed
            return cmd_hooks(settings, a)
        if a.command == "deploy-source":  # a file change too
            if a.set and a.set[0] == "set":
                a.set = a.set[1:]
            elif a.set:
                raise ops.OpError("say `deploy-source` to show it, or `deploy-source set KEY=VALUE …`")
            else:
                a.set = []
            return cmd_deploy_source(settings, a)
        if a.command == "at-once":  # a file change too
            return cmd_at_once(settings, a)
        if a.command == "spend":  # a file change: works while the server is down
            code = cmd_spend(settings, a)
            if a.state == "on":  # held runs read it again on their own; told at once when the server answers
                try:
                    told = await ops.release_held(await get_client(settings.temporal), settings)
                    if told:
                        print(f"told {len(told)} held run(s) to go on: " + ", ".join(told))
                except Exception:  # noqa: BLE001 — the server down: the upkeep pass tells each held run
                    print("the engine is not answering: held runs are told at its next upkeep pass, once it answers")
            return code
        if a.command == "desk":  # the token file and a local probe: no server needed
            return cmd_desk(settings, a)
        if a.command == "fleet":  # the registry: no server needed
            return cmd_fleet(settings, a)
        if a.command == "token":
            return cmd_token(settings, a)
        try:
            client = await get_client(settings.temporal)
        except Exception:  # noqa: BLE001 — refused, unreachable or not up yet: one sentence, never a traceback
            raise SystemExit(f"factory engine: the engine is off (nothing answers at {settings.temporal.server_url}); "
                             "start it with `factory engine start`") from None
        return await COMMANDS[a.command](client, settings, a)
    except ops.OpError as e:
        raise SystemExit(f"factory engine: {e}") from None


def main() -> None:
    sys.exit(asyncio.run(run(sys.argv[1:])))


if __name__ == "__main__":
    main()

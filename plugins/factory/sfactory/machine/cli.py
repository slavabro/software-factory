"""`factory machine` (see the package's docstring): parse, plan, then run each step or print it."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .. import engine
from . import __doc__ as USAGE
from . import record
from .core import FACTORY, ROLES, SETUP, TEARDOWN, Host, MachineError, Part, Step, StepFailed, parse_part
from .plan import Options, backups_root, build, save_secrets

ORDER = {FACTORY: 0, **{role: i + 1 for i, role in enumerate(ROLES)}}  # setup: the factory, production, then dev


def ordered_parts(ids: list[str], direction: str) -> list[str]:
    by = sorted(dict.fromkeys(ids), key=lambda p: ORDER[p.rsplit(":", 1)[-1] if p != FACTORY else FACTORY])
    return by if direction == SETUP else list(reversed(by))


def plans(direction: str, ids: list[str], host: Host, opts: Options) -> list[tuple[Part, list[Step]]]:
    root = backups_root(engine.machine_id())
    return [build(direction, pid, host, opts, root) for pid in ordered_parts(ids, direction)]


def say(plans_: list[tuple[Part, list[Step]]], direction: str) -> None:
    for part, steps in plans_:
        print(f"{part.id} — {direction}")
        for s in steps:
            print(f"  [{s.stage}] {s.says}")
        if not steps:
            print("  nothing to do")


def execute(plans_: list[tuple[Part, list[Step]]], direction: str, host: Host) -> int:
    for part, steps in plans_:
        print(f"factory machine: {direction} {part.id}")
        for s in steps:
            print(f"  [{s.stage}] {s.says}", flush=True)
            try:
                s.run(host)
            except StepFailed as e:
                print(f"factory machine: {part.id} stopped at [{s.stage}]: {e}\n"
                      f"Nothing after it ran. Fix it and run {direction} again: finished steps do no harm twice.",
                      file=sys.stderr)
                return 1
    kept = sorted({str(p.backups) for p, _ in plans_ if p.backups and p.backups.exists()})
    if direction == TEARDOWN and kept:
        print("factory machine: backups kept in " + ", ".join(engine.home_form(Path(k)) for k in kept))
    print(f"factory machine: {direction} done")
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(USAGE)
        return 0
    p = argparse.ArgumentParser(prog="factory machine", description=USAGE.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    su = sub.add_parser("setup")
    su.add_argument("parts", nargs="+")
    su.add_argument("--role", choices=("control-plane", "member"), default="")
    su.add_argument("--join", default="", help="member: the control plane's address")
    su.add_argument("--as", dest="machine_as", default="", help="member: this machine's fleet id")
    su.add_argument("--code", default="", help="member: the one-time join code")
    su.add_argument("--checkout", default="", help="one project part's checkout, instead of its config's")
    su.add_argument("--no-resume", action="store_true", help="leave production paused (to restore data first)")
    su.add_argument("--instance", default="", help="production: the instance to join (default: this machine's id)")
    su.add_argument("--label", action="append", default=[], help="production: a label of the instance (repeatable)")
    su.add_argument("--url", default="", help="production: its address, when the environment's template doesn't fit")
    su.add_argument("--take", action="store_true", help="production: take the instance from a holder that is gone")
    su.add_argument("--dry-run", action="store_true")
    td = sub.add_parser("teardown")
    td.add_argument("parts", nargs="*")
    td.add_argument("--checkout", default="", help="one project part's checkout, when not where its config puts it")
    td.add_argument("--instance", default="", help="production: the instance to leave (default: this checkout's)")
    td.add_argument("--retire-only", action="store_true",
                    help="production: only retire --instance on the record, from anywhere (its machine is gone)")
    td.add_argument("--dry-run", action="store_true")
    rs = sub.add_parser("resume")
    rs.add_argument("part")
    se = sub.add_parser("secrets", help="keep this machine's secret files in the project's store")
    se.add_argument("action", choices=("save",))
    se.add_argument("part")
    se.add_argument("--checkout", default="")
    sub.add_parser("step", help="a flow's step: the direction and parts from its inputs ($FACTORY_IN_…)")
    a = p.parse_args(argv)
    host = Host()
    try:
        if a.cmd == "step":
            return step(host)
        if a.cmd == "show":
            return show(host)
        if a.cmd == "resume":
            return resume(parse_part(a.part), host)
        if a.cmd == "secrets":
            part_id = parse_part(a.part)
            if part_id == FACTORY:
                raise MachineError("the factory part keeps no project secrets")
            kept = save_secrets(part_id, a.checkout, host)
            print("factory machine: kept " + (", ".join(kept) if kept else "nothing (no secret file here)"))
            return 0
        ids = [parse_part(x) for x in a.parts] if a.parts else [h.id for h in record.read()]
        if not ids:
            print("factory machine: this machine has no record of what it hosts: name the parts (factory, "
                  "<owner>/<repo>:production, …)")
            return 0
        projects = [i for i in ids if i != FACTORY]
        if getattr(a, "checkout", "") and len(projects) != 1:
            raise MachineError("--checkout goes with exactly one project part")
        opts = Options(role=getattr(a, "role", ""), join=getattr(a, "join", ""),
                       machine_as=getattr(a, "machine_as", ""), code=getattr(a, "code", ""),
                       checkout=getattr(a, "checkout", ""), resume=not getattr(a, "no_resume", False),
                       instance=a.instance, labels=tuple(getattr(a, "label", [])), url=getattr(a, "url", ""),
                       take=getattr(a, "take", False), retire_only=getattr(a, "retire_only", False))
        production_only = a.instance or opts.labels or opts.url or opts.take or opts.retire_only
        if production_only and (len(projects) != 1 or not projects[0].endswith(":production")):
            raise MachineError("--instance, --label, --url, --take and --retire-only go with one production part")
        if opts.retire_only and not opts.instance:
            raise MachineError("--retire-only names the instance it retires: --instance NAME")
        direction = SETUP if a.cmd == "setup" else TEARDOWN
        planned = plans(direction, ids, host, opts)
        if a.dry_run:
            say(planned, direction)
            return 0
        return execute(planned, direction, host)
    except MachineError as e:
        print(f"factory machine: {e}", file=sys.stderr)
        return 1
    except StepFailed as e:
        print(f"factory machine: {e}", file=sys.stderr)
        return 1


def show(host: Host) -> int:
    hosted = record.read()
    print(f"machine {engine.machine_id()}")
    if not hosted:
        print("  hosts nothing recorded (a part set up by hand: name it to teardown)")
        return 0
    for h in hosted:
        where = f" at {h.checkout}" if h.checkout else f" ({h.role})" if h.role else ""
        print(f"  {h.id}{where}")
    print()
    try:
        say(plans(TEARDOWN, [h.id for h in hosted], host, Options()), TEARDOWN)
    except MachineError as e:
        print(f"  can't plan a teardown: {e}")
    return 0


def resume(part_id: str, host: Host) -> int:
    if part_id == FACTORY or not part_id.endswith(":production"):
        raise MachineError("resume is for a production part")
    part, steps = build(SETUP, part_id, host, Options(), backups_root(engine.machine_id()))
    todo = [s for s in steps if s.stage == "resume"]
    if not todo:
        raise MachineError(f"{part_id} has no deploy record to resume here")
    return execute([(part, todo)], SETUP, host)


def step(host: Host) -> int:
    """The `factory:machine` block's command: `direction` (setup | teardown) and `parts` from the step's inputs."""
    direction = os.environ.get("FACTORY_IN_DIRECTION", "").strip()
    if direction not in (SETUP, TEARDOWN):
        raise MachineError(f"the step's `direction` input is {SETUP} or {TEARDOWN}, got {direction!r}")
    ids = [parse_part(x) for x in os.environ.get("FACTORY_IN_PARTS", "").split()]
    if not ids and direction == TEARDOWN:
        ids = [h.id for h in record.read()]
        if not ids:
            print("factory machine: this machine hosts nothing: nothing to tear down")
            return 0
    if not ids:
        raise MachineError("the step's `parts` input names the parts to set up")
    return execute(plans(direction, ids, host, Options()), direction, host)

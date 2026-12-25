"""The project's own gate: one owner of which commands prove a change here. Standard library only.

`[verify] commands` are the gate; `[[verify.tier]]` are the tests that go with each path, which run when the change touches
a path they declare (a path no tier declares runs every tier). The flow's verify step and the
agent that builds a change ask the same function, so what an agent proved while building is what the flow then proves:

    factory verify [--base BRANCH] [--list]   run the gate for this branch's change (--list: say what it would run)

When the change cannot be known (git cannot tell), every tier runs: a tier is never skipped for want of information.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config as config_mod
from . import causes, lenses, runenv


def commands(cfg: config_mod.Config, changed: list[str] | None, every: bool = False,
             base: list[str] | None = None) -> list[str]:
    """The gate's commands (`base`, else `[verify] commands`), then those of each tier the change touches, each once. `changed`
    None means unknown: every tier. `every`: every tier whatever changed (a health check)."""
    found = list(cfg.verify if base is None else base)
    tiers = cfg.verify_tiers if (every or changed is None) else config_mod.tiers_for(cfg, changed)
    for tier in tiers:
        found += [c for c in tier.commands if c not in found]
    return found


def named(cfg: config_mod.Config, changed: list[str] | None, names: list[str]) -> list[str]:
    """The commands of the tiers `names` the change touches by their own paths, and nothing else: no gate, no other tier
    (a step that runs a tier no other step runs, such as one the CI never runs). `changed` None means unknown: each of
    them runs. A name the project has no tier for names nothing."""
    found: list[str] = []
    for tier in _touched(cfg, changed, names):
        found += [c for c in tier.commands if c not in found]
    return found


def _touched(cfg: config_mod.Config, changed: list[str] | None, names: list[str]) -> list[config_mod.Tier]:
    return [t for t in cfg.verify_tiers if t.name in names
            and (changed is None or any(config_mod.glob_match(c, g) for c in changed for g in t.when))]


KEPT = "tiers.md"  # what a step that names its tiers keeps: which ran and how they ended, or why none did


def record(cfg: config_mod.Config, changed: list[str] | None, names: list[str], results: list[dict], out: Path,
           fold: Callable[[str], list[str]]) -> str:
    """The record of a step that ran the tiers `names` (`named`), for a later step and the person: a view, with what it
    shows kept whole in the step's folder `out`. Per tier whether it ran, each command's end (`results`:
    `flow.run_action`'s, by command, each with its whole output's file) and, for one that failed, what `fold` takes
    of its output (the first failure first); a tier's typed result (`result`), every case of it; a tier that did not
    run, why. Results stop at the first failure: a command after it is "not reached"."""
    from . import evalresult

    ran = {t.name for t in _touched(cfg, changed, names)}
    by = {r["name"]: r for r in results}
    lines = [f"Tiers asked for: {', '.join(names)}."]
    if not results:
        lines.append("Nothing ran: this change selects no command of the tiers asked for.")
    for name in names:
        tier = next((t for t in cfg.verify_tiers if t.name == name), None)
        if tier is None:
            lines.append(f"- {name}: not run, the project has no tier of that name")
        elif name not in ran:
            lines.append(f"- {name}: not run, the change touches none of its paths ({', '.join(tier.when)})")
        else:
            lines.append(f"- {name}: ran" + ("" if changed is not None else " (git could not tell what changed)"))
            for command in tier.commands:
                got = by.get(command)
                if got is None:
                    lines.append(f"  - `{command}`: not reached, an earlier command failed")
                    continue
                end = "passed" if got["code"] == 0 else f"failed ({causes.said(got['code'])})"
                whole = Path(got["log"]) if got.get("log") else None
                lines.append(f"  - `{command}`: {end} in {got['seconds']:.0f} s"
                             + (f"; its whole output: {whole.name}" if whole else ""))
                if got["code"] != 0 and whole is not None and not tier.result:
                    with contextlib.suppress(OSError):
                        lines += [f"    {line}" for line in fold(whole.read_text())]
            if tier.result:
                lines += _result(tier.result, out, evalresult)
    return "\n".join(lines) + "\n"


def _result(name: str, out: Path, reader: Any) -> list[str]:
    """A tier's typed result, as the record shows it: kept whole beside it, and every case of it read."""
    path = out / name
    if not path.exists():
        return [f"  - its result: {name} was not written"]
    got = reader.read(path)
    if got is None:
        return [f"  - its result: kept whole as {name}; its shape is not one the factory reads"]
    return [f"  - its result, kept whole as {name}:", *(f"    {line}" if line else "" for line in reader.lines(got))]


def unwritten(cfg: config_mod.Config, changed: list[str] | None, names: list[str], out: Path) -> list[str]:
    """The typed results (`result`) of the tiers that ran which their commands did not write in the step's folder."""
    return [t.result for t in _touched(cfg, changed, names) if t.result and not (out / t.result).exists()]


def changed(cfg: config_mod.Config, branch: str) -> list[str] | None:
    """What the checkout's branch changed against `branch`, or None when git cannot tell."""
    got = lenses.diff(cfg.root, branch)
    return got[0] if got else None


def main(argv: list[str], cfg: config_mod.Config, out: Callable[[str], None] = print) -> int:
    ap = argparse.ArgumentParser(prog="factory verify", description=__doc__.split("\n\n")[0])
    ap.add_argument("--base", default=cfg.default_branch, help="the branch the change is measured against (default: the default branch)")
    ap.add_argument("--list", action="store_true", help="say what would run and run nothing")
    args = ap.parse_args(argv)
    paths = changed(cfg, args.base)
    todo = commands(cfg, paths)
    if not cfg.explicit >= {"verify.commands"}:
        out("factory verify: .factory.toml states no [verify] commands: say how a change is proven here")
        return 1
    if paths is None:
        out(f"cannot tell what changed against {args.base}: every tier runs")
    if args.list:
        for line in todo:
            out(line)
        return 0
    env = runenv.with_tools(cfg, cfg.root, dict(os.environ))
    for line in todo:
        out(f"$ {line}")
        done = subprocess.run(line, shell=True, cwd=cfg.root, env=env)
        if done.returncode:
            out(f"FAILS ({done.returncode}): {line}")
            return done.returncode
    out(f"passes: {len(todo)} command{'s' if len(todo) != 1 else ''}")
    return 0

"""The project's own gate: one owner of which commands prove a change here. Standard library only.

`[verify] commands` are the gate; `[[verify.tier]]` are the tests that go with each path, which run when the change touches
a path they declare (a path no tier declares runs every tier). The flow's verify step and the
agent that builds a change ask the same function, so what an agent proved while building is what the flow then proves:

    factory verify [--base BRANCH] [--list]   run the gate for this branch's change (--list: say what it would run)

When the change cannot be known (git cannot tell), every tier runs: a tier is never skipped for want of information.
"""

from __future__ import annotations

import argparse
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from . import config as config_mod
from . import lenses, runenv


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
    for tier in (t for t in cfg.verify_tiers if t.name in names):
        if changed is None or any(config_mod.glob_match(c, g) for c in changed for g in tier.when):
            found += [c for c in tier.commands if c not in found]
    return found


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

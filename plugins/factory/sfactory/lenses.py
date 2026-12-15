"""Lenses: which of the project's reviewers a change or a design calls for. Standard library only.

The delivery flow reviews a design and a diff with fresh-context reviewers: the factory's general ones (its review skills
carry them) and the project's own, each one of the project's skills (`[[delivery.lens]] skill, when`). Which of them a
change calls for is path matching, so it is code that answers it, once and the same for every run, and a skill reads the
answer instead of re-judging a table in prose:

    factory lenses --changed [--base BRANCH]   the lenses the branch's diff against BRANCH (default branch) calls for
    factory lenses --design FILE               the lenses a design file calls for, by the paths it names

A lens with no `when` is always called for. Each answer says why, in words: a lens that is skipped says so too.
"""

from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from . import config as config_mod
from . import flow

# A path a design names: in backticks, with a folder or an extension (`common/data/x.py`, `*.sql`, `Makefile` is not one)
NAMED = re.compile(r"`([\w.*\-]+(?:/[\w.*\-]+)+|[\w.\-]+\.[A-Za-z0-9]{1,8})`")


def matching(globs: list[str], paths: list[str]) -> list[str]:
    """The paths some glob matches (`**` crosses folders)."""
    return [p for p in paths if any(PurePosixPath(p).full_match(g) for g in globs)]


def named_paths(text: str) -> list[str]:
    """The paths a design names, each once, in order."""
    return list(dict.fromkeys(m.group(1) for m in NAMED.finditer(text)))


def calls_for(cfg: config_mod.Config, paths: list[str]) -> dict[str, Any]:
    """The project's lenses split into those `paths` call for and those it does not, each with its reason."""
    called, skipped = [], []
    for lens in cfg.lenses:
        if not lens.when:
            called.append({"skill": lens.skill, "why": "reviews every change"})
        elif hit := matching(lens.when, paths):
            called.append({"skill": lens.skill, "why": "covers " + ", ".join(hit[:3]) + (f" and {len(hit) - 3} more" if len(hit) > 3 else "")})
        else:
            skipped.append({"skill": lens.skill, "why": "no path it covers is in this change"})
    return {"paths": paths, "lenses": called, "skipped": skipped}


def main(argv: list[str], cfg: config_mod.Config, out: Callable[[str], None] = print) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="factory lenses", description=__doc__.split("\n\n")[0])
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--changed", action="store_true", help="the branch's diff against --base")
    what.add_argument("--design", type=Path, help="a design file: the paths it names")
    ap.add_argument("--base", default=cfg.default_branch, help="the branch the diff is against (default: the default branch)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.design:
        if not args.design.is_file():
            out(f"factory lenses: no design file {args.design}")
            return 1
        paths = named_paths(args.design.read_text())
    else:
        paths = flow.changed_paths(str(cfg.root), args.base)
    found = calls_for(cfg, paths)
    if args.json:
        out(json.dumps(found, indent=2))
        return 0
    for lens in found["lenses"]:
        out(f"runs     {lens['skill']}: {lens['why']}")
    for lens in found["skipped"]:
        out(f"skipped  {lens['skill']}: {lens['why']}")
    if not cfg.lenses:
        out("the project declares no lenses ([[delivery.lens]]): the factory's general reviewers only")
    return 0

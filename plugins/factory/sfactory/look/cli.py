"""`factory look DESIGN`: take the looks the design declares (the flow step `factory:look`); `--check` only says the
declaration is well formed; `--plan` serves the app, requests each page and fails (1) when one does not answer with a success
status or ends on another path, else writes what will be looked at, or cannot be (`factory:look-plan`); `--browser`
prints the browser this machine would use (the machine's `chrome` tool checks with it). Exit 0: every look ok, none
declared, or none can be taken because `[look] serve` is empty (looks.md lists what is unverified); 1: a page did not
draw (how it looks is evidence for the person, never a failure) or the design's block is wrong; 75: not looked (no browser, the app never ready, the browser failed)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import causes
from .. import config as config_mod
from .. import hostos
from . import ready, run, spec
from .port import Driver, DriverError

NOT_LOOKED = causes.TEMPFAIL  # the catalog's default `transient_exits`: the world failed, not the change


def main(argv: list[str], cfg: config_mod.Config,
         open_driver: Callable[[config_mod.Config], Driver] | None = None) -> int:
    """`open_driver` is the seam a test gives a `MemoryDriver` through; the route passes none (Chrome)."""
    ap = argparse.ArgumentParser(prog="factory look", description=__doc__.split("\n\n")[0])
    ap.add_argument("design", nargs="?", help="the design file (`factory task design-path KEY`)")
    ap.add_argument("--check", action="store_true", help="say whether the `## Looks` block and the `look:ID` citations are "
                                                         "well formed; nothing about this project or machine")
    ap.add_argument("--plan", action="store_true", help="write looks.md saying what will be looked at, or cannot be; "
                                                        "serves the app and requests each page, takes no image")
    ap.add_argument("--ready", action="store_true", help="check a project with a UI says how to serve it ([look] serve); "
                                                         "needs no design; exit 1 when it does not")
    ap.add_argument("--browser", action="store_true", help="print the browser this machine would drive; exit 1 when none")
    ap.add_argument("--out", default=os.environ.get("FACTORY_OUT", ""), help="where the evidence goes (default $FACTORY_OUT)")
    a = ap.parse_args(argv)
    if a.ready:
        found = ready.problems(cfg)
        for problem in found:
            print(f"factory look: {problem}", file=sys.stderr)
        return 1 if found else 0
    if a.browser:
        found = hostos.find_browser(cfg.look.browser)
        print(found or "no browser")
        return 0 if found else 1
    path = Path(a.design) if a.design else None
    if path is None or not path.is_file():
        print("factory look: give the design file (it has none yet?)", file=sys.stderr)
        return 1
    text = path.read_text()
    looks, problems = spec.read(text, cfg.look)
    for problem in problems:
        print(f"factory look: {problem}", file=sys.stderr)
    if problems:
        return 1
    if a.check:
        print(f"factory look: {len(looks)} look{'s' if len(looks) != 1 else ''} declared")
        return 0
    if not a.out:
        print("factory look: no --out and no $FACTORY_OUT", file=sys.stderr)
        return 1
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    if looks and not cfg.look.serve:
        said = run.write_not_taken(spec.cited_by(text, looks), out, run.commit(cfg))
    elif looks and a.plan:
        try:
            unserved = run.unservable(cfg, looks, out / "serve.log")
        except (run.NotLooked, OSError) as e:
            print(f"factory look: {e}", file=sys.stderr)
            _result(f"Not looked: {e}")
            return NOT_LOOKED
        for problem in unserved:
            print(f"factory look: {problem}", file=sys.stderr)
        if unserved:
            _result(f"{len(unserved)} of {len(looks)} looks name a page the look server does not serve")
            return 1
        said = run.write_planned(looks, out)
    else:
        try:
            records = run.take(cfg, looks, out, open_driver) if looks else []
        except (run.NotLooked, DriverError, OSError) as e:  # a setup problem, not the change's: no verdict on any look
            print(f"factory look: {e}", file=sys.stderr)
            _result(f"Not looked: {e}")
            return NOT_LOOKED
        said = run.write(records, out, run.commit(cfg))
    print(f"factory look: {said}")
    _result(said)
    return 1 if any(not r["ok"] for r in records) else 0


def _result(said: str) -> None:
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": said}))

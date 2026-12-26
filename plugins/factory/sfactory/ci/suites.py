"""A test suite as CI sees it: found, split, run in shards, and proved whole (docs/designs/test-sharding.md).

A suite is declared in `[ci.suites.<name>]` (settings.py). What differs between test runners is one **adapter**: how to
find the suite's units (a test class, a file) and how to run some of them and say how long each took. Everything else is the
same for every suite and every project: the planner (shards.py), the shard's own share, the per-shard file, and the proof
that the shards together ran every unit once (`verify`). A new runner is one more class in `ADAPTERS` keeping the contract in
`tests/test_ci_suites.py` (`AdapterContract`).

Each shard computes its own share from the same inputs, so no job has to tell another what to run, and the job that decides
how many shards there are needs neither the project's dependencies nor discovery (it reads last run's timings only).
Standard library only.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from . import shards


@dataclass(frozen=True)
class Suite:
    """One `[ci.suites.<name>]`."""

    name: str
    check: str  # the job (check) it is: its shards are variants of it
    kind: str = "unittest"  # an ADAPTERS key
    workdir: str = "."  # where it runs, from the project's root
    start: str = "tests"  # unittest: the folder discovery starts in ...
    top: str = "."  # ... and the folder imports are relative to
    list: str = ""  # command: prints one unit per line
    run: str = ""  # command: runs the units it is given where `{units}` stands
    setup: tuple[str, ...] = ()  # what the job installs first (the workflow runs it; the planner never needs it)
    # what one shard may take: the count follows from it (shards.count_for)
    # chosen: a shard's time trades this suite's wall-clock against the runners every other run shares, and the CI
    # system reports no shard's setup time it could be derived from
    budget_seconds: int = 90
    # the most of its shards at once
    # chosen: how many of a suite's shards run side by side is a concurrency a person sets: the runners are shared
    # with every other run, and each shard pays its own setup
    max_shards: int = 6


@dataclass(frozen=True)
class Outcome:
    """What running some units came to."""

    code: int  # 0: every test passed
    seconds: dict[str, float] = field(default_factory=dict)  # each unit run, in seconds


class Adapter(Protocol):
    kind: str

    def units(self, suite: Suite, root: Path) -> list[str]:
        """Every unit the suite has, sorted and without repeats: the same in every call on the same tree."""

    def run(self, suite: Suite, root: Path, units: list[str]) -> Outcome:
        """Run exactly `units` (none: nothing, code 0) and say how long each took."""


# ---- unittest: a unit is a test class, discovered and run in a process of its own -------------------------------------

RUNNER = Path(__file__).with_name("unitrunner.py")


class Unittest:
    """The suite never runs in the factory's process: a project's tests may set up their world when imported (the engine's
    point their state folders at a temp dir), which only works in a clean interpreter. So each step is a child process,
    `python -P unitrunner.py`, started in the suite's folder, which imports nothing of the factory."""

    kind = "unittest"

    def _child(self, what: str, suite: Suite, root: Path, units: list[str]) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as tmp:
            spec, out = Path(tmp) / "spec.json", Path(tmp) / "out.json"
            spec.write_text(json.dumps({"workdir": str((root / suite.workdir).resolve()), "start": suite.start,
                                        "top": suite.top, "out": str(out), "units": units}))
            code = subprocess.run([sys.executable, "-P", str(RUNNER), what, str(spec)]).returncode
            try:
                answer: dict[str, Any] = json.loads(out.read_text())
            except (OSError, ValueError):
                raise SuiteError(f"{suite.name}: the suite could not be {'listed' if what == 'list' else 'run'} "
                                 f"(its process ended {code} without an answer: a test module that does not import?)") from None
            answer.setdefault("code", code)
            return answer

    def units(self, suite: Suite, root: Path) -> list[str]:
        return list(self._child("list", suite, root, [])["units"])

    def run(self, suite: Suite, root: Path, units: list[str]) -> Outcome:
        if not units:
            return Outcome(0)
        got = self._child("run", suite, root, units)
        return Outcome(int(got["code"]), {str(k): float(v) for k, v in got.get("seconds", {}).items()})


# ---- command: any runner that can list its units and run some of them --------------------------------------------------

class Command:
    kind = "command"

    def units(self, suite: Suite, root: Path) -> list[str]:
        done = subprocess.run(shlex.split(suite.list), cwd=(root / suite.workdir), capture_output=True, text=True)
        if done.returncode:
            raise SuiteError(f"`{suite.list}` failed ({done.returncode}): {done.stderr.strip()[-300:]}")
        return sorted({line.strip() for line in done.stdout.splitlines() if line.strip()})

    def run(self, suite: Suite, root: Path, units: list[str]) -> Outcome:
        if not units:
            return Outcome(0)
        argv = [a for token in shlex.split(suite.run) for a in (units if token == "{units}" else [token])]
        began = time.monotonic()
        code = subprocess.run(argv, cwd=(root / suite.workdir)).returncode
        each = (time.monotonic() - began) / len(units)  # a command says only how long all of them took: shared evenly
        return Outcome(code, {u: each for u in units})


ADAPTERS: dict[str, Adapter] = {a.kind: a for a in (Unittest(), Command())}  # one per `kind`


class SuiteError(Exception):
    """A suite that can't be listed or run; the message says why."""


# ---- a shard's file, and the proof that the shards together are the suite ----------------------------------------------

def shard_file(suite: str, shard: int) -> str:
    return f"timings-{suite}-{shard}.json"


def write_shard(path: Path, suite: str, shard: int, of: int, every: Iterable[str], assigned: Iterable[str],
                seconds: Mapping[str, float]) -> None:
    """What a shard leaves for the next run (its timings) and for `verify` (what it found, and what it took)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"suite": suite, "shard": shard, "of": of, "all": sorted(set(every)),
                                "assigned": sorted(set(assigned)), "seconds": dict(seconds)}, indent=1) + "\n")


def read_timings(path: Path | None) -> dict[str, float]:
    """The seconds each unit took, from a merged timings file or any shard's; none when it is missing or not one (a
    first run, an expired artifact): the planner then starts cold, never fails."""
    if path is None:
        return {}
    try:
        raw = json.loads(path.read_text()).get("seconds", {})
    except (OSError, ValueError, AttributeError):
        return {}
    return {str(k): float(v) for k, v in raw.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0}


def verify(files: list[Path], suite: str) -> tuple[list[str], dict[str, float]]:
    """(problems, merged timings): the shards in `files` together ran each unit of the suite exactly once, or each problem
    names what is wrong. A suite that is silently missing a test is the failure this exists to make impossible."""
    problems: list[str] = []
    found: list[dict[str, Any]] = []
    for f in sorted(files):
        try:
            found.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            problems.append(f"{f.name} is not a shard's file")
    found = [s for s in found if s.get("suite") == suite]
    if not found:
        return problems + [f"no shard of {suite} left a file"], {}
    of = {s.get("of") for s in found}
    if len(of) != 1:
        return problems + [f"the shards of {suite} disagree on how many there are: {sorted(map(str, of))}"], {}
    count = next(iter(of))
    ran = sorted(s.get("shard") for s in found)
    missing = sorted(set(range(1, count + 1)) - set(ran))
    if missing:
        problems.append(f"shard {', '.join(map(str, missing))} of {count} left no file: it did not run, so its tests did not")
    if len(ran) != len(set(ran)):
        problems.append(f"a shard of {suite} ran twice: {ran}")
    every = [frozenset(s["all"]) for s in found]
    if len(set(every)) != 1:
        union = frozenset().union(*every)
        for s, units in zip(found, every):
            if units != union:
                problems.append(f"shard {s['shard']} discovered a different suite: it lacks {', '.join(sorted(union - units)[:3])}")
    whole = frozenset().union(*every)
    seen: dict[str, int] = {}
    for s in found:
        for unit in s["assigned"]:
            if unit in seen:
                problems.append(f"{unit} was run by shards {seen[unit]} and {s['shard']}")
            seen[unit] = s["shard"]
    dropped = sorted(whole - set(seen))
    if dropped and not missing:
        problems.append(f"{len(dropped)} unit(s) ran in no shard: {', '.join(dropped[:3])}")
    merged: dict[str, float] = {}
    for s in found:
        merged.update({k: float(v) for k, v in s.get("seconds", {}).items()})
    return problems, merged


def merged_file(path: Path, suite: str, seconds: Mapping[str, float]) -> None:
    """The merged timings the next run's plan reads: `{suite, seconds}`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"suite": suite, "seconds": dict(seconds)}, indent=1) + "\n")


def plan_for(suite: Suite, adapter: Adapter, root: Path, timings: Mapping[str, float], shard: int, of: int) -> tuple[list[str], list[str]]:
    """(every unit of the suite, this shard's share of them)."""
    every = adapter.units(suite, root)
    return every, list(shards.share(every, timings, shard, of))

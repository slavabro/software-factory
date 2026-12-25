"""What a tier's typed result says (`[[verify.tier]] result`), read for the record a step that names its tiers keeps
(gate.record). The file is kept whole in the step's folder; this reads it for the view. One shape so far: the result
`claude plugin eval` writes (`aggregate-result.json`, `schemaVersion` 1). A file of any other shape reads as None, and
the record says it is kept but not read. Standard library only."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Case:
    name: str
    score: float
    pass_rate: float
    runs: int
    cost: float  # dollars: the agent's runs and their paid graders
    failed: tuple[tuple[str, str], ...]  # (grader, why) of each scored grader that failed in a run, each once


@dataclass(frozen=True)
class Result:
    cases: tuple[Case, ...]
    passed: int
    cost: float
    seconds: float
    partial: bool  # stopped early (its cost ceiling): the cases it did not reach are not here


def _case(raw: dict[str, Any]) -> Case:
    runs = [run for arm in (raw.get("arms") or {}).values() for run in arm]
    failed = dict.fromkeys((str(g["name"]), str(g.get("explanation") or "").strip())
                           for run in runs for g in run.get("graders") or []
                           if g.get("scored", True) and not g.get("passed"))
    return Case(str(raw["name"]), float(raw["aggregates"]["score"]), float(raw["aggregates"]["passRate"]), len(runs),
                sum(float(run.get("costUsd") or 0) + float(run.get("judgeCostUsd") or 0) for run in runs),
                tuple(failed))


def read(path: Path) -> Result | None:
    """The result in `path`, or None when it cannot be read or is not a shape this module knows."""
    try:
        raw = json.loads(path.read_text())
        if raw.get("schemaVersion") != 1:
            return None
        cases = tuple(_case(c) for c in raw["cases"])
        return Result(cases, int(raw["aggregates"]["casesPassed"]), float(raw.get("costUsd") or 0),
                      float(raw.get("durationSeconds") or 0), bool(raw.get("partial")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def lines(result: Result) -> list[str]:
    """The record's view of it: the totals, every case as a row (those that missed first, so a long run leads with what
    needs a look, and none is left out), then why each case that missed a grader missed it."""
    out = [f"{len(result.cases)} cases, {result.passed} passed, ${result.cost:.2f}, {result.seconds:.0f} s"
           + (" (stopped early: the cases it did not reach are not listed)" if result.partial else ""),
           "", "| case | score | passed | runs | cost |", "|---|---|---|---|---|"]
    out += [f"| {c.name} | {c.score:.2f} | {c.pass_rate:.0%} | {c.runs} | ${c.cost:.2f} |" for c in sorted(result.cases, key=lambda c: c.pass_rate >= 1)]
    out += [f"- {c.name}: {grader}: {why}" for c in result.cases for grader, why in c.failed]
    return out

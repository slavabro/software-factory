"""Splitting a test suite across parallel jobs by measured time (docs/designs/test-sharding.md). Pure and standard library:
no project, no CI system, no file; the adapters (suites.py) and the CLI use it.

A *unit* is what a suite's adapter says can be run apart (a test class, a file); its *seconds* are what the last runs took.

- `count_for`: how many shards a suite needs for a time budget, never more than the ceiling (a shard also pays its setup).
- `estimate`: a unit with no timing yet (a new test) is a median unit, so a new test is neither free nor dropped.
- `assign`: longest unit first onto the least-loaded shard, ties by name. Deterministic, so every shard computes the same plan
  from the same inputs and nobody has to tell it which units are its own. Each unit is in exactly one shard, and the slowest
  shard takes at most `total / count + the largest unit` (the bound of any list schedule; longest-first is within 4/3 of the
  best possible).
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

@dataclass(frozen=True)
class Plan:
    shards: tuple[tuple[str, ...], ...]  # each shard's units, longest first
    seconds: tuple[float, ...]  # what each is expected to take

    @property
    def count(self) -> int:
        return len(self.shards)

    @property
    def makespan(self) -> float:
        """What the slowest shard is expected to take: the suite's wall-clock, setup aside."""
        return max(self.seconds, default=0.0)


def count_for(total_seconds: float, budget_seconds: float, max_shards: int) -> int:
    """The shards that bring each under `budget_seconds`: ceil(total / budget), at least 1, at most `max_shards`."""
    if budget_seconds <= 0 or max_shards < 1:
        raise ValueError("a budget in seconds above 0 and at least one shard")
    return max(1, min(max_shards, math.ceil(total_seconds / budget_seconds)))


def estimate(units: Iterable[str], timings: Mapping[str, float]) -> dict[str, float]:
    """Each unit's seconds: its timing, or the median of the units that have one. When none has one, every unit weighs
    the same, so `assign` deals them evenly: each counts as one, and the plan's seconds say nothing. Units that are no
    longer there are not in the answer."""
    names = sorted(set(units))
    known = [float(timings[u]) for u in names if u in timings and timings[u] >= 0]
    guess = statistics.median(known) if known else 1.0  # nothing known: one each, any equal weight deals the same
    return {u: float(timings[u]) if u in timings and timings[u] >= 0 else guess for u in names}


def assign(seconds: Mapping[str, float], count: int) -> Plan:
    """`seconds`' units in `count` shards: each longest-first onto the least-loaded one (the lowest number on a tie)."""
    if count < 1:
        raise ValueError("at least one shard")
    loads = [0.0] * count
    bins: list[list[str]] = [[] for _ in range(count)]
    for unit in sorted(seconds, key=lambda u: (-seconds[u], u)):
        i = min(range(count), key=lambda j: (loads[j], j))
        bins[i].append(unit)
        loads[i] += seconds[unit]
    return Plan(tuple(tuple(b) for b in bins), tuple(loads))


def known_total(units: Iterable[str], timings: Mapping[str, float]) -> float | None:
    """The suite's measured seconds, or None when none of its units has a timing (the first run, or a new suite)."""
    names = set(units)
    mine = [timings[u] for u in names if u in timings and timings[u] >= 0]
    return sum(mine) if mine else None


def shard_count(timings: Mapping[str, float], budget_seconds: float, max_shards: int) -> int:
    """How many shards the next run uses, from the last run's timings alone (no discovery needed): their total over the
    budget, and with no timings the ceiling, the one safe guess."""
    total = sum(v for v in timings.values() if v >= 0)
    return count_for(total, budget_seconds, max_shards) if total > 0 else max_shards


def share(units: Iterable[str], timings: Mapping[str, float], shard: int, count: int) -> tuple[str, ...]:
    """Shard `shard` (1-based) of `count`: the units it runs. The same in every shard that is asked."""
    if not 1 <= shard <= count:
        raise ValueError(f"shard {shard} of {count}: a shard is 1..{count}")
    return assign(estimate(units, timings), count).shards[shard - 1]

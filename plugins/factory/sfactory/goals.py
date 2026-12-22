"""The figure an optimisation task sets out to move: a fenced `toml` block in the task body, read here and nowhere
else (docs/tasks.md, "A task that moves a figure"). No I/O.

    ```toml
    [figure]
    flow = "feature-delivery"
    step = "review-design"        # leave out for a figure of the whole flow
    metric = "took"               # a key of flowstats.METRICS
    baseline = 5400               # the figure when the task was written: seconds, or a share from 0 to 1
    target = 2700
    ```
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass

from . import flowstats

FENCE = re.compile(r"```toml[ \t]*\n(.*?)```", re.S)
FIGURE = re.compile(r"^\s*\[figure\]\s*$", re.M)


class GoalError(ValueError):
    """A `[figure]` block that cannot be used, with why."""


@dataclass(frozen=True)
class Goal:
    flow: str
    step: str  # "" for a figure of the whole flow
    metric: str
    baseline: float
    target: float


@dataclass(frozen=True)
class Progress:
    state: str  # unknown | reached | moved | unchanged | worse
    fraction: float | None = None  # of the way from baseline to target, for `moved`


def parse(body: str) -> Goal | None:
    """The task's goal, None when the body has no `[figure]` block; GoalError when it has one that does not fit."""
    for block in FENCE.findall(body or ""):
        try:
            data = tomllib.loads(block)
        except tomllib.TOMLDecodeError as err:
            if FIGURE.search(block):  # the goal's own block, broken: say so, never drop the goal unseen
                raise GoalError(f"the [figure] block is not valid toml: {err}") from err
            continue  # some other toml in the body
        if "figure" in data:
            return _goal(data["figure"])
    return None


def _number(data: dict[str, object], key: str) -> float:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GoalError(f"figure.{key} is a number")
    return float(value)


def _goal(data: object) -> Goal:
    if not isinstance(data, dict):
        raise GoalError("figure is a table")
    flow, step, key = (str(data.get(k, "")).strip() for k in ("flow", "step", "metric"))
    if not flow:
        raise GoalError("figure.flow names the flow")
    metric = flowstats.BY_KEY.get(key)
    if metric is None:
        raise GoalError(f"figure.metric is one of {', '.join(flowstats.BY_KEY)}")
    if metric.step != bool(step):
        raise GoalError(f"figure.metric {key} is a figure {'of a step: name figure.step' if metric.step else 'of the whole flow: leave figure.step out'}")
    baseline, target = _number(data, "baseline"), _number(data, "target")
    if baseline == target:
        raise GoalError("figure.target differs from figure.baseline")
    if metric.unit == "share" and not all(0 <= x <= 1 for x in (baseline, target)):
        raise GoalError("a share is a number from 0 to 1")
    if metric.unit == "seconds" and min(baseline, target) < 0:
        raise GoalError("seconds are not negative")
    return Goal(flow, step, key, baseline, target)


def progress(goal: Goal, now: float | None) -> Progress:
    """Where the figure is now between the baseline and the target, in either direction."""
    if now is None:
        return Progress("unknown")
    done = (goal.baseline - now) / (goal.baseline - goal.target)
    if done >= 1:
        return Progress("reached", 1.0)
    if done > 0:
        return Progress("moved", done)
    return Progress("unchanged" if done == 0 else "worse", 0.0)

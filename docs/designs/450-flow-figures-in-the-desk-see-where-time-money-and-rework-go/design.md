# #450: Flow figures in the Desk: see where time, money and rework go, and act on them

**Design:** reviewed

## Description

The principal wants to decide which steps of a flow to cut or change from data in the Desk, not from one-off queries.
Today the Flows list and a step's panel show runs and spend only: how long a step takes, how often it fails, is
retried or is sent back, and why, are in the run log but nowhere on a page. This change adds those figures to the
Flows list, the flow page and each step's panel, every figure linked to the runs behind it, shows the recorded reason
beside a failure or a send-back, puts the step's settings next to the figures they move, and lets an optimisation
task carry a baseline and a target that the page compares with the figure now.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/flowstats.py` | Create | The generic model: `Span`, `Why`, `StepTimes`, `FlowTimes`, `measure`, `finding`, and `METRICS` (the one registry of every figure: label, unit, step kinds, value, backing and its noun, the runs behind it and their words, the settings that move it), `summary`. No I/O |
| 2 | `plugins/factory/sfactory/goals.py` | Create | The `[figure]` block of a task body: `Goal`, `parse`, `progress`. No I/O |
| 3 | `plugins/factory/sfactory/runlog.py` | Modify | `reasons(project, since)`: the recorded words of every step attempt, one query |
| 4 | `plugins/factory/sfactory/flow.py` | Modify | `Figures.times`; `flow_figures` and `project_spend` measure the runs they already read; `spend` output gains `times` per step and for the flow |
| 5 | `plugins/factory/sfactory/ui/html.py` | Modify | `goal` component (baseline, now, target as words and one bar) and its CSS |
| 6 | `engine/engine/desk/figures.py` | Create | The Desk's words for figures: the finding sentence, a figure cell, a step's "Time and rework" section, the goals list, the "runs behind" page body. Imports no Desk page module (`pages.py` imports it, never the reverse) |
| 7 | `engine/engine/desk/flows_pages.py` | Modify | Three sorts, three columns and the card line for time, finish share and send-back share |
| 8 | `engine/engine/desk/pages.py` | Modify | Flow page: the "Time and rework" part (finding, figures, goals) above the steps; step panel (`_panel`): the section; run page: a step anchor and the reason; `runs_page` takes the filter |
| 9 | `engine/engine/desk/server.py` | Modify | `/runs` reads `process`, `step`, `figure` and one of `project` or `home`, and lists the runs behind that figure |
| 10 | `engine/engine/desk/design_page.py` | Modify | Samples on `/design` (the one page the look server serves), linking to `/design`, of the `goal` component, the figure columns in the list sample and card lines, the flow page's "Time and rework" part, step sections and the runs-behind head, in the states the Looks section lists |
| 11 | `engine/engine/ops.py` | Modify | `flow_goals` (open and done tasks of the project that track this flow) and `runs_behind` (the service read behind `/runs`) |
| 12 | `engine/engine/api.py` | Modify | `encode` encodes a value with `as_dict` by it (the figures, never the samples); `READS["flows"]` and the flow read describe the new fields |
| 13 | `tests/test_flowstats.py` | Create | The model's contract: every figure worked out by hand |
| 14 | `tests/test_goals.py` | Create | The block's parse, its refusals and `progress`; the block is described once in the docs |
| 15 | `tests/test_runlog.py` | Modify | `reasons`; the `write_run(rows, now)` helper that writes runs, steps and notes at given times |
| 16 | `tests/test_flow.py` | Modify | `Figures` sum and `project_spend` carry `times` |
| 17 | `tests/test_design_system.py` | Modify | `ui.goal` has a sample on `/design`; no page writes its own goal markup |
| 18 | `engine/tests/test_flows_desk.py` | Modify | The list: columns, sorts, cards, phone |
| 19 | `engine/tests/test_flow_desk.py` | Modify | The finding, the step section, the goals, the run anchor; `figures` imports no page module |
| 20 | `engine/tests/test_desk_links.py` | Modify | The crawl follows every figure link to a runs page that answers |
| 21 | `engine/tests/test_api.py` | Modify | The new fields are in the reads |
| 22 | `docs/tasks.md` | Modify | The `[figure]` block of an optimisation task (the one place it is described) |
| 23 | `plugins/factory/skills/draft-task/SKILL.md` | Modify | One line: an optimisation task states its baseline and target in that block (points at docs/tasks.md) |
| 24 | `docs/designs/desk.md` | Modify | The figures on the Flows pages, the `/runs` filter |
| 25 | `engine/engine/factory.py` | Modify | Export `flowstats` and `goals` like the other `sfactory` modules |
| 26 | `engine/tests/test_ops.py` | Modify | `moves` are step fields; `runs_behind` over one project and over a catalogue flow two projects use |
| 27 | `engine/tests/test_desk_design.py` | Modify | `/design` carries every sampled state of the figures, and their links answer `/design` |

## Technical Design

### What the ask needs, and where each part is answered

| The ask | Answer |
|---|---|
| Flows list: median start-to-finish, share that finish, share of approvals sent back, sortable | `FlowTimes.median_wall`, `finish_share`, `sent_back_share`; three columns, a card line and three `ui_list.Sort`s from `METRICS` |
| A flow's page: one plain finding of where the time goes | `flowstats.finding` + `figures.finding_words`, opening the page's "Time and rework" part above the steps (the cost `lede` stays the page's one finding) |
| Each step's panel: median and slowest, failed and retried share, answers, typical wait | `StepTimes` + section "Time and rework" next to Spend |
| Generic, agnostic to the flow | Nothing names a step or a flow: steps come from the run log and the plan's `kind`; every figure is one `Metric` row |
| Dig deeper: every figure links to the runs behind it, then step, output and log | `Metric.behind` picks the runs; `/runs?process&figure[&step]` with `project` (a flow page's figure: one project) or `home` (a Flows list row: every project the catalogue flow's `uses` names, as the row sums them) lists them with the step's reason; a run row links to its own project's `/run#step-<seq>` (outputs and the run's log are on that page) |
| Investigate: why a step failed or an approval was sent back | The words are already kept with the step (`outputs.note`: a failed step's `problem`, a person's note with an answer) but only readable one run at a time. `runlog.reasons` reads them for a whole window; the section and the runs page show them, and say "no reason recorded" when there is none |
| Change: the step's settings that could move the figure, right there | The section ends with one line naming the fields of `ops.step_fields` that move any of its figures (the union of their `Metric.moves`), and sits directly above the Settings form, which is the existing flow change (confirm, then one PR) |
| Close the loop: baseline and target | A `[figure]` block in the task body, read by `goals.parse`; the flow page's "Time and rework" part shows baseline, now, target and whether it moved (a step's goal names its step) |
| Phone width | A card line on the list; the section is facts and a short list; the samples on `/design` are looked at |

### Data flow

```
run log (runs, steps, outputs.note) ──runlog.runs / runlog.reasons──▶ flow.project_spend
        └─ flowstats.measure(runs, kinds, reasons) ─▶ spend["times"], spend["steps"][i]["times"]
                                                       │
flow.flow_figures ─▶ Figures(..., times) ─▶ ops.flows_figures (summed over projects) ─▶ readings "flows.figures"
                                                       │
Desk pages: flows_pages (list) · pages.flow_page (Time and rework: finding, figures, goals) · pages._panel (section)
            └─ every figure ─▶ /runs?figure=KEY&(project|home) ─▶ ops.runs_behind ─▶ Metric.behind(run, step, times)

API reads ─▶ api.encode ─▶ FlowTimes.as_dict / StepTimes.as_dict (key → value and backing, from METRICS; never samples)
```

Module direction on the Desk: `pages.py` and `flows_pages.py` import `figures.py`; `figures.py` imports only
`engine.ops` and `engine.factory` (`flowstats`, `goals`, `ui`, `ui_fmt`), never a Desk page module, so no import cycle.

The figures are a projection of the run log, rebuilt by reading again, like the spend beside them: the readings
layer (`flows.figures`, `flow.usage`) keeps them current, and the Desk changes nothing by showing them. The service
read `runs_behind` is a read too. No state changes anywhere in this task.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where the arithmetic lives | `flowstats.py`, a model with no I/O, over `runlog.Run` | The engine rules' model layer; one place to test every figure by hand |
| One registry | `METRICS`: a figure is one row (key, label, unit, the step kinds it applies to, value, what backs it, runs behind, settings that move it), in the order the panel shows them | The list columns, sorts, the step section, the "n runs" note, the runs link, the goal block and the API all read it; no other table is keyed by a metric's key; a new figure is one row (rule: fix the class) |
| What the API carries | `FlowTimes.as_dict()` / `StepTimes.as_dict()`: each metric's value and backing, from `METRICS`; a step's also its latest reasons, each with its project. `api.encode` encodes any value with `as_dict` by it | `encode` sends a dataclass's fields, which here are the raw samples; a client would have to recompute the medians, copying the model |
| Stored data | None: no schema change, no store version | `steps` already hold begin, end, result, cause, who, person, attempt; `outputs.note` holds the words. A new column would duplicate them |
| Reasons | Read by one query joined to the window, not moved to a new column | `note` is the one owner of a step's words (failed `problem`, a person's answer note); `reasons` only reads it |
| Median and slowest | Median of the attempts' seconds; slowest is the largest, with its run | The ask says median and slowest; a percentile of a handful of runs would mislead |
| Few runs | A figure is shown with its count when fewer than `MIN_RUNS` (3) runs back it ("4 h 10 min · 2 runs"); the finding refuses to name a step below it | The review point: not misleading on few runs |
| Finish share | Finished (`ok`) of runs that ended; open runs and refused starts (`skipped`) are left out; a stopped run counts as not finished | Matches the baseline's "10 finished, 11 failed, 2 stopped" |
| Sent back | Person's answers `changes` of all person's answers (`approved`, `changes`, `rejected`); an auto-approval is no answer | Matches "13 of 35 design approvals sent back" |
| Wait | A human step's open time, person's answers only | "Typical wait for a person" |
| Windows | The existing `FIGURES_DAYS` and `FLOW_WINDOW_DAYS` (30 days) | One window across the page |
| Goal block | A fenced `toml` `[figure]` table in the task body, values in the metric's base unit (seconds, or a share 0 to 1) | The task body is the ask and travels with the tracker; no new field in the tracker port (rules 2, 9); `toml` is how `design.md` already carries `[[look]]` |
| Skip-when | Not offered as a setting: the step's `when` is not a field of `ops.step_fields` today | Making it a settings kind is its own change; the section names only settings that exist |
| Split | One task | The slices share the registry; see Open Questions |

### Code Examples

```python
# plugins/factory/sfactory/flowstats.py
"""How long a flow's runs and steps take, how often a step fails, is retried or is sent back, and the words kept with
each failure and answer: worked out from the run log's `Run`s, nothing else. The model layer: no I/O, no flow's name,
no step's name. `measure` is the one place a figure is computed; `METRICS` is the one list of figures (the Desk's
columns, sorts, links to the runs behind a figure, the goals a task records and the API all read it).

A figure sums over projects (`__add__`): the samples are kept, never a median of medians."""

from __future__ import annotations

import dataclasses
import statistics
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from . import runlog

MIN_RUNS = 3  # fewer runs than this back a figure: it says how few, and the finding does not name a step
SHOWN_REASONS = 5  # the latest reasons a step shows (the panel and the API)
KINDS = ("agent", "script", "human", "flow")  # sdlc.KINDS, the step kinds of flow.plan (the contract test checks they agree)
SENT_BACK = "changes"  # a person's answer that sends the work back
ANSWERS = ("approved", "changes", "rejected")
WHY_RESULTS = ("failed", "changes", "rejected")  # a step attempt that ends so has a reason to read


class Span(NamedTuple):
    seconds: float
    run: str  # the run it happened in


@dataclass(frozen=True)
class Why:
    """One step attempt that ended badly or sent the work back, and the words kept with it ("" when none were)."""
    project: str  # the run's project: a figure summed over projects still links each reason to its own run
    run: str
    seq: int
    result: str
    cause: str
    text: str
    ended: str


def seconds(begun: str | None, ended: str | None) -> float | None:
    start, end = runlog.parse_ts(begun), runlog.parse_ts(ended)
    return max((end - start).total_seconds(), 0.0) if start and end else None


def median(spans: Iterable[Span]) -> float | None:
    values = [s.seconds for s in spans]
    return statistics.median(values) if values else None


def _merge(a: Mapping[str, int], b: Mapping[str, int]) -> dict[str, int]:
    return {k: a.get(k, 0) + b.get(k, 0) for k in (*a, *(k for k in b if k not in a))}


@dataclass(frozen=True)
class StepTimes:
    """One step over the window. `took`: each finished attempt of a script or agent step; `waits`: each answer a person
    gave a human step, from when it opened."""
    runs: int = 0  # runs in which the step began
    attempts: int = 0
    failed: int = 0  # attempts that ended `failed`
    retried: int = 0  # runs in which it ran more than once
    took: tuple[Span, ...] = ()
    waits: tuple[Span, ...] = ()
    answers: Mapping[str, int] = field(default_factory=dict)  # a person's answers by outcome
    whys: tuple[Why, ...] = ()

    @property
    def median_took(self) -> float | None:
        return median(self.took)

    @property
    def slowest(self) -> Span | None:
        return max(self.took, key=lambda s: (s.seconds, s.run), default=None)

    @property
    def median_wait(self) -> float | None:
        return median(self.waits)

    @property
    def failed_share(self) -> float | None:
        return self.failed / self.attempts if self.attempts else None

    @property
    def retried_share(self) -> float | None:
        return self.retried / self.runs if self.runs else None

    @property
    def answered(self) -> int:
        return sum(self.answers.values())

    @property
    def sent_back_share(self) -> float | None:
        return self.answers.get(SENT_BACK, 0) / self.answered if self.answered else None

    def __add__(self, other: StepTimes) -> StepTimes:
        return StepTimes(self.runs + other.runs, self.attempts + other.attempts, self.failed + other.failed,
                         self.retried + other.retried, self.took + other.took, self.waits + other.waits,
                         _merge(self.answers, other.answers),
                         tuple(sorted(self.whys + other.whys, key=lambda w: w.ended, reverse=True)))

    def as_dict(self) -> dict[str, Any]:
        """What a reader outside Python gets (api.encode): each step figure's value and backing, the answers, and the
        latest `SHOWN_REASONS` reasons; never the samples."""
        return {**summary(self, step=True), "answers": dict(self.answers),
                "whys": [dataclasses.asdict(w) for w in self.whys[:SHOWN_REASONS]]}


@dataclass(frozen=True)
class FlowTimes:
    """One flow over the window: its runs and each step's figures (by step id)."""
    started: int = 0  # runs, refused starts left out
    ended: int = 0
    finished: int = 0  # ended `ok`
    walls: tuple[Span, ...] = ()  # start to finish of each finished run
    steps: Mapping[str, StepTimes] = field(default_factory=dict)
    kinds: Mapping[str, str] = field(default_factory=dict)  # the plan's steps by id → kind, as `measure` read them

    @property
    def median_wall(self) -> float | None:
        return median(self.walls)

    @property
    def finish_share(self) -> float | None:
        return self.finished / self.ended if self.ended else None

    @property
    def answered(self) -> int:
        return sum(t.answered for t in self.steps.values())

    @property
    def sent_back_share(self) -> float | None:
        back = sum(t.answers.get(SENT_BACK, 0) for t in self.steps.values())
        return back / self.answered if self.answered else None

    def __add__(self, other: FlowTimes) -> FlowTimes:
        steps = {k: self.steps.get(k, StepTimes()) + other.steps.get(k, StepTimes())
                 for k in (*self.steps, *(k for k in other.steps if k not in self.steps))}
        return FlowTimes(self.started + other.started, self.ended + other.ended, self.finished + other.finished,
                         self.walls + other.walls, steps, {**self.kinds, **other.kinds})

    def as_dict(self) -> dict[str, Any]:
        """The flow's figures only (each step's travel with the step, `StepTimes.as_dict`): no samples, no reasons."""
        return summary(self, step=False)


def measure(runs: Iterable[runlog.Run], kinds: Mapping[str, str],
            reasons: Mapping[tuple[str, int], str]) -> FlowTimes:
    """The figures of `runs` of one flow. `kinds`: the flow's steps by id → agent, script or human (a step the flow
    no longer has is left out of the steps, its time stays in the run's); `reasons`: `runlog.reasons`."""
    started = ended = finished = 0
    walls: list[Span] = []
    acc: dict[str, dict[str, Any]] = {
        k: {"runs": 0, "attempts": 0, "failed": 0, "retried": 0, "took": [], "waits": [], "answers": {}, "whys": []}
        for k in kinds}
    for run in runs:
        if run.result == "skipped":
            continue
        started += 1
        if run.ended:
            ended += 1
            if run.result == "ok":
                finished += 1
                if (wall := seconds(run.started, run.ended)) is not None:
                    walls.append(Span(wall, run.id))
        seen: dict[str, int] = {}
        for s in run.steps:
            if s.step not in acc:
                continue
            a = acc[s.step]
            seen[s.step] = seen.get(s.step, 0) + 1
            a["attempts"] += 1
            if s.ended is None:
                continue
            took = seconds(s.begun, s.ended)
            if kinds[s.step] == "human":
                if s.person and not s.auto:
                    a["answers"][s.result] = a["answers"].get(s.result, 0) + 1
                    if took is not None:
                        a["waits"].append(Span(took, run.id))
            elif took is not None and s.result != "interrupted":
                a["took"].append(Span(took, run.id))
            if s.result == "failed":
                a["failed"] += 1
            if s.result in WHY_RESULTS and not (s.auto or kinds[s.step] == "human" and not s.person):
                a["whys"].append(Why(run.project, run.id, s.seq, s.result or "", s.cause, reasons.get((run.id, s.seq), ""),
                                     s.ended))
        for step, n in seen.items():
            acc[step]["runs"] += 1
            acc[step]["retried"] += n > 1
    steps = {k: StepTimes(a["runs"], a["attempts"], a["failed"], a["retried"], tuple(a["took"]), tuple(a["waits"]),
                          a["answers"], tuple(sorted(a["whys"], key=lambda w: w.ended, reverse=True)))
             for k, a in acc.items()}
    return FlowTimes(started, ended, finished, tuple(walls), steps, dict(kinds))


@dataclass(frozen=True)
class Finding:
    """Where the time in steps goes: the step with the most of it, its share, and the share that is people's waiting."""
    step: str
    share: float
    kind: str
    waiting: float
    runs: int


def finding(times: FlowTimes, kinds: Mapping[str, str]) -> Finding | None:
    """None below `MIN_RUNS` finished runs (the page says how few) or with no time recorded."""
    if times.finished < MIN_RUNS:
        return None
    spent = {k: sum(s.seconds for s in (*t.took, *t.waits)) for k, t in times.steps.items()}
    total = sum(spent.values())
    if total <= 0:
        return None
    top = max(spent, key=lambda k: (spent[k], k))
    waiting = sum(s.seconds for t in times.steps.values() for s in t.waits) / total
    return Finding(top, spent[top] / total, kinds.get(top, ""), waiting, times.started)  # every run whose step time counts


def _ran(run: runlog.Run, step: str) -> list[runlog.StepRow]:
    return [s for s in run.steps if s.step == step]


@dataclass(frozen=True)
class Metric:
    """One figure. `kinds`: the step kinds it applies to (empty: a figure of the whole flow). `value`: from the
    `FlowTimes` or `StepTimes`. `backing`: how many it rests on, counted in `noun`s (the "2 answers" beside a figure
    few back). `behind`: whether a run is one the figure counts in its numerator (the runs to dig into); its third
    argument is the figure's own times; `listed` says in words what those runs are. `moves`: the keys of the step
    settings that can move it (`ops.step_fields`)."""
    key: str
    label: str
    unit: str  # seconds | share
    kinds: tuple[str, ...]
    value: Callable[[Any], float | None]
    backing: Callable[[Any], int]
    noun: str  # run | attempt | answer
    behind: Callable[[runlog.Run, str, Any], bool]
    listed: str  # the runs behind it, in words: the head of /runs?figure=
    moves: tuple[str, ...] = ()

    @property
    def step(self) -> bool:
        return bool(self.kinds)


WORKS = ("agent", "script", "flow")  # the kinds whose time is work (a flow step: the flow it calls), not a person's wait
METRICS: tuple[Metric, ...] = (  # a step's figures in the order its panel shows them
    Metric("wall", "Median time", "seconds", (), lambda t: t.median_wall, lambda t: t.finished, "run",
           lambda r, _s, _t: r.result == "ok" and seconds(r.started, r.ended) is not None, "runs that finished"),
    Metric("finish", "Finished", "share", (), lambda t: t.finish_share, lambda t: t.ended, "run",
           lambda r, _s, _t: bool(r.ended) and r.result not in ("ok", "skipped"), "runs that did not finish"),
    Metric("sent-back", "Sent back", "share", (), lambda t: t.sent_back_share, lambda t: t.answered, "answer",
           lambda r, _s, t: any(t.kinds.get(s.step) == "human" and s.result == SENT_BACK and s.person and not s.auto
                                for s in r.steps),
           "runs where a person asked for changes"),
    Metric("took", "Median time", "seconds", WORKS, lambda t: t.median_took, lambda t: len(t.took), "attempt",
           lambda r, s, _t: any(x.result != "interrupted" and seconds(x.begun, x.ended) is not None for x in _ran(r, s)),
           "runs in which this step finished an attempt", ("model", "budget_minutes", "instructions", "makes")),
    Metric("slowest", "Slowest", "seconds", WORKS, lambda t: t.slowest.seconds if t.slowest else None,
           lambda t: len(t.took), "attempt", lambda r, _s, t: t.slowest is not None and r.id == t.slowest.run,
           "the run with the slowest attempt", ("model", "budget_minutes", "instructions")),
    Metric("failed", "Failed", "share", WORKS, lambda t: t.failed_share, lambda t: t.attempts, "attempt",
           lambda r, s, _t: any(x.result == "failed" for x in _ran(r, s)), "runs where this step failed",
           ("on_fail", "on_fail.retries", "instructions", "makes", "budget_minutes", "model")),
    Metric("retried", "Retried", "share", WORKS, lambda t: t.retried_share, lambda t: t.runs, "run",
           lambda r, s, _t: len(_ran(r, s)) > 1, "runs where this step ran more than once",
           ("on_fail", "on_fail.retries", "instructions", "makes")),
    Metric("wait", "Typical wait", "seconds", ("human",), lambda t: t.median_wait, lambda t: len(t.waits), "answer",
           lambda r, s, _t: any(x.person and not x.auto and seconds(x.begun, x.ended) is not None for x in _ran(r, s)),
           "runs where a person answered this step", ("asks",)),
    Metric("step-sent-back", "Sent back", "share", ("human",), lambda t: t.sent_back_share, lambda t: t.answered, "answer",
           lambda r, s, _t: any(x.result == SENT_BACK and x.person and not x.auto for x in _ran(r, s)),
           "runs where a person asked for changes at this step", ("asks", "instructions")),
)
BY_KEY = {m.key: m for m in METRICS}


def of_kind(kind: str) -> list[Metric]:
    """A step's figures, for a step of this kind, in panel order."""
    return [m for m in METRICS if kind in m.kinds]


def summary(times: Any, step: bool) -> dict[str, dict[str, float | int | None]]:
    """Each figure of this level: key → value and backing. The one way a figure leaves the model as data."""
    return {m.key: {"value": m.value(times), "backing": m.backing(times)} for m in METRICS if m.step == step}


def runs_behind(metric: Metric, runs: Iterable[runlog.Run], step: str, times: Any) -> list[runlog.Run]:
    """The runs a figure counts, newest first."""
    return sorted((r for r in runs if r.result != "skipped" and metric.behind(r, step, times)),
                  key=lambda r: r.started, reverse=True)
```

```python
# plugins/factory/sfactory/goals.py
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
```

```python
# plugins/factory/sfactory/runlog.py: new function, after `runs`
def reasons(project: str, since: dt.datetime | None = None) -> dict[tuple[str, int], str]:
    """The words kept with each step attempt of a project's runs (a failed step's problem, a person's note with an
    answer): (run id, step seq) → text, only where there are some. One query, so a window of runs is read at once."""
    con = connect()
    try:
        sql, args = ("SELECT o.run, o.seq, o.note FROM outputs o JOIN runs r ON r.id = o.run "
                     "WHERE r.project=? AND o.note != ''"), [project]
        if since:
            sql += " AND r.started >= ?"
            args.append(since.astimezone(dt.timezone.utc).isoformat(timespec="microseconds"))
        return {(run, seq): note for run, seq, note in con.execute(sql, args).fetchall()}
    finally:
        con.close()
```

```python
# plugins/factory/sfactory/flow.py: Figures gains `times`; both flow_figures and project_spend measure
from . import flowstats  # with the module's other imports


@dataclass(frozen=True)
class Figures:
    """One flow's use over a window, as `spend` counts it: summed over the projects that have the flow."""
    runs: int = 0
    tokens: int = 0
    plan: float = 0.0  # cost at API list rates (the subscription's equivalent)
    billed: float = 0.0  # cost charged per call
    counted: int = 0  # projects whose spend is in these figures
    missing: tuple[str, ...] = ()  # projects that have the flow but could not be counted (unread, or the flow unplannable)
    times: flowstats.FlowTimes = field(default_factory=flowstats.FlowTimes)  # how long, how often, how many sent back

    # uncounted, cost, avg_tokens and avg_cost stay as they are

    def __add__(self, other: Figures) -> Figures:
        return Figures(self.runs + other.runs, self.tokens + other.tokens, self.plan + other.plan,
                       self.billed + other.billed, self.counted + other.counted, self.missing + other.missing,
                       self.times + other.times)


# project_spend: `reasons` joins `runs` as what a caller that reads for many flows passes once
def project_spend(project: sdlc.Project, pid: str, since: dt.datetime, read: Usage | None = None,
                  runs: list[runlog.Run] | None = None,
                  reasons: Mapping[tuple[str, int], str] | None = None) -> dict[str, Any]:
    """`spend` over the usage store and the run log, with `times` (flowstats.measure) for the flow and each step."""
    read = read or usage(project, pid, since)
    runs = (runlog.runs(project.cfg.project, pid, read.since) if runs is None
            else [r for r in runs if r.process == pid])
    reasons = runlog.reasons(project.cfg.project, read.since) if reasons is None else reasons
    models = list(project.catalog.models)
    entries = plan(project, pid)
    key = (pid, str(project.processes[pid].get("name", pid)),
           tuple((e["id"], e["name"], e["kind"], e.get("skill")) for e in entries), tuple(models),
           tuple((r.id, r.ended, r.billing, tuple((x.step, x.begun, x.ended, x.result) for x in r.steps))
                 for r in runs),
           tuple(sorted((k, v) for k, v in reasons.items() if k[0] in {r.id for r in runs})))  # the words too:
    # a note written later for an attempt already in the window is a change
    if (kept := read.worked_out.get(key)) is not None:
        return kept
    records = list(read.records)
    out = spend(project, pid, records, runs)
    out["since"] = read.since.isoformat(timespec="seconds")
    out["runs"] = run_timelines(runs, records)
    times = flowstats.measure(runs, {e["id"]: e["kind"] for e in entries}, reasons)
    out["times"] = times
    for step in out["steps"]:
        step["estimate"] = estimate(step["spend"], models)
        step["times"] = times.steps[step["id"]]
    if len(read.worked_out) >= 32:
        read.worked_out.clear()
    read.worked_out[key] = out
    return out


def flow_figures(project: sdlc.Project, read: Usage) -> dict[str, Figures]:
    """Every flow of the project, as `project_spend` counts it, with the runs the run log holds in the window."""
    runs = runlog.runs(project.cfg.project, None, read.since)  # one query for the project, not one per flow
    reasons = runlog.reasons(project.cfg.project, read.since)
    out: dict[str, Figures] = {}
    for pid in sorted(project.processes):
        with contextlib.suppress(FlowError):  # a flow that can't be planned has no figure: the catalogue says why
            spent = project_spend(project, pid, read.since, read, runs, reasons)
            total = spent["total"]
            out[pid] = Figures(sum(r.process == pid for r in runs), int(total["tokens"]),
                               float(total["cost"]["plan"]), float(total["cost"]["billed"]), counted=1,
                               times=spent["times"])
    return out
```

```python
# engine/engine/desk/figures.py
"""The Desk's words for a flow's timing figures: one figure's cell, the finding sentence, a step's "Time and rework"
section, the goals a flow's tasks set, and the page of the runs behind a figure. The arithmetic is
sfactory/flowstats.py's; a page calls these and writes no figure markup of its own.

Imports no Desk page module: `pages.py` and `flows_pages.py` import this one, never the reverse. A link to a run
comes in as `run_href` from the page that owns run URLs."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import urlencode

from engine import ops
from engine.factory import flowstats, goals, ui, ui_fmt

KIND_WORDS = {"agent": "an agent step", "script": "a script step", "human": "a person's step",
              "flow": "a step that runs another flow"}
ANSWER_WORDS = {"approved": "Approved", "changes": "Changes asked", "rejected": "Rejected"}
PROGRESS_WORDS = {"unknown": "No figure yet", "reached": "Target reached", "unchanged": "Not moved",
                  "worse": "Moved the other way"}
REASON_CHARS = 160
RunHref = Callable[[flowstats.Why], str]  # a reason's run, at its step (pages.run_url_of + "#step-N")
Href = Callable[[str], str]  # a metric key → the page of its runs; every figure link comes from the caller, so a
# sample on /design links to /design and no function here builds a live URL itself (the crawl opens every link)


def _a(href: str, html: str) -> str:
    return f'<a href="{ui.e(href)}">{html}</a>'


def number(metric: flowstats.Metric, value: float | None) -> str:
    """A figure's value as text: "—" for none, a duration, or a whole percent."""
    if value is None:
        return str(ui_fmt.DASH)
    return ui_fmt.duration(value) if metric.unit == "seconds" else ui_fmt.share(value, 1)


def behind_url(process: str, key: str, step: str = "", project: str = "", home: str = "") -> str:
    """Where the runs behind a figure are listed (`ops.runs_behind`): `project` for one project's figure (the flow page,
    a step's panel), `home` for a Flows list row (every project the catalogue flow is used by). Exactly one is given."""
    where = {"project": project} if project else {"home": home}
    return "/runs?" + urlencode({**where, "process": process, "figure": key, **({"step": step} if step else {})})


def cell(metric: flowstats.Metric, times: Any, link_to: str = "") -> str:
    """A figure for a list or a fact row: the value (a link to its runs when `link_to`), and how few back it."""
    n = metric.backing(times)
    value = metric.value(times)
    text = ui.e(number(metric, value))
    shown = _a(link_to, text) if link_to and value is not None else text
    few = f' <span class="note">{ui.e(ui_fmt.plural(n, metric.noun))}</span>' if 0 < n < flowstats.MIN_RUNS else ""
    return shown + few


def finding_words(times: flowstats.FlowTimes, kinds: Mapping[str, str], names: Mapping[str, str],
                  window: int) -> str:
    """One plain sentence on where the time goes; says how few runs there are instead of guessing."""
    found = flowstats.finding(times, kinds)
    if found is None:
        if times.finished < flowstats.MIN_RUNS:
            return (f"Only {ui_fmt.plural(times.finished, 'run')} finished in the last {window} days; "
                    f"{flowstats.MIN_RUNS} are needed to say where the time goes.")
        return f"No step time was recorded in the last {window} days."
    said = (f"{names.get(found.step, found.step)}, {KIND_WORDS.get(found.kind, 'a step')}, takes "
            f"{ui_fmt.share(found.share, 1)} of the time spent in steps over {ui_fmt.plural(found.runs, 'run')} in "
            f"the last {window} days.")
    if found.kind != "human" and found.waiting >= 0.25:
        said += f" People's waiting is {ui_fmt.share(found.waiting, 1)} of all step time."
    return said


def reason_html(why: flowstats.Why, run_href: RunHref) -> str:
    """One attempt that went badly, with its words, or the plain fact that none were recorded."""
    word = {"failed": ("failed", "Failed"), "changes": ("degraded", "Changes asked"),
            "rejected": ("stopped", "Rejected")}[why.result]
    text = (ui.e(ui_fmt.clip(why.text, REASON_CHARS)) if why.text else '<span class="note">no reason recorded</span>')
    full = (f'<details><summary class="note">all of it</summary><pre class="text">{ui.e(why.text)}</pre></details>'
            if len(why.text) > REASON_CHARS else "")
    return f'<li>{ui.mark(*word)} {_a(run_href(why), f"<code>{ui.e(why.run)}</code>")}: {text}{full}</li>'


def step_section(entry: dict[str, Any], times: flowstats.StepTimes, fields: Sequence[ops.Field],
                 href: Href, run_href: RunHref, window: int) -> str:
    """The step's panel part, closed: the figures beside Spend, each linked to its runs, what was said about the bad
    ones, and the settings that move them. `fields`: `ops.step_fields` of the step. `href`: a metric key → its runs
    for this step (the panel passes `behind_url(process, key, step, project=...)`; `/design` passes its own URL).
    Which figures show is `Metric.kinds`. The closed fact is the step's first time and first share (median and
    failed; wait and sent back), so a failing step says so without opening."""
    if not times.runs:
        return str(ui.details("Time and rework", f'<p class="note">This step has not run in the last {window} days.</p>',
                              "no runs"))
    shown = flowstats.of_kind(entry["kind"])
    rows = [(m.label, cell(m, times, href(m.key))) for m in shown]
    if times.answered:
        back = href("step-sent-back")
        rows.append(("Answers", " · ".join(
            _a(back, f"{ui.e(ANSWER_WORDS[k])} {n}") if k == flowstats.SENT_BACK and n
            else f"{ui.e(ANSWER_WORDS[k])} {n}"
            for k, n in ((k, times.answers.get(k, 0)) for k in flowstats.ANSWERS))))  # fixed order, 0 where none
    lead = [m for u in ("seconds", "share") if (m := next((x for x in shown if x.unit == u), None))]
    fact = " · ".join(f"{m.label.lower()} {number(m, m.value(times))}" for m in lead)
    body = str(ui.facts(rows))
    if times.whys:
        items = "".join(reason_html(w, run_href) for w in times.whys[:flowstats.SHOWN_REASONS])
        more = (f'<p class="note">The latest {flowstats.SHOWN_REASONS} of {len(times.whys)}.</p>'
                if len(times.whys) > flowstats.SHOWN_REASONS else "")
        body += f'<h3>Why</h3><ul class="plain">{items}</ul>{more}'
    keys = {k for m in shown for k in m.moves}
    labels = [f.label.lower() for f in fields if f.key in keys]
    if labels:
        body += f'<p class="note">Settings that move these, just below: {ui.e(", ".join(labels))}.</p>'
    return str(ui.details("Time and rework", body, ui.e(fact)))


def flow_cells(times: flowstats.FlowTimes, href: Href) -> list[tuple[flowstats.Metric, str]]:
    """The flow's figures as linked cells, in registry order; `href`: a metric key → its runs (`behind_url`)."""
    return [(m, cell(m, times, href(m.key))) for m in flowstats.METRICS if not m.step]


def card_line(times: flowstats.FlowTimes, href: Href) -> str:
    """The card's figures line: each figure that has a value, linked, with its word ("43% finished"); "" when none."""
    return " · ".join(f"{c} {ui.e(m.label.lower())}" for m, c in flow_cells(times, href) if m.value(times) is not None)


def flow_section(times: flowstats.FlowTimes, kinds: Mapping[str, str], names: Mapping[str, str],
                 rows: Sequence[ops.GoalView], unusable: Sequence[str], href: Href, window: int) -> str:
    """The flow page's "Time and rework" part: where the time goes, the flow's figures, and the goals tracking it.
    `href`: a metric key → its runs (the flow page passes `behind_url(process, key, project=...)`)."""
    body = f"<p>{ui.e(finding_words(times, kinds, names, window))}</p>"
    body += str(ui.facts([(m.label, c) for m, c in flow_cells(times, href)]))
    if rows or unusable:
        body += "<h3>Tracked by</h3>" + goals_html(rows) + "".join(
            f'<p class="note">{ui.mark("unknown")} {ui.e(why)}</p>' for why in unusable)
    return str(ui.section("Time and rework", body))


def goals_html(rows: Sequence[ops.GoalView]) -> str:
    """The tasks that track this flow, each with where its figure is now."""
    out = ""
    for g in rows:
        metric = flowstats.BY_KEY[g.goal.metric]
        state = goals.progress(g.goal, g.now)
        words = (f"Moved {ui_fmt.share(state.fraction or 0, 1)} of the way" if state.state == "moved"
                 else PROGRESS_WORDS[state.state])
        where = metric.label.lower() + (f" of {g.step_name}" if g.goal.step else "")
        title = f'{_a(g.url, ui.e(g.title) + " ↗")} <span class="note">{ui.e(where)}</span>'
        out += str(ui.goal(title, words, number(metric, g.goal.baseline), number(metric, g.now),
                           number(metric, g.goal.target), state.fraction))
    return out


def behind_body(metric: flowstats.Metric, step_name: str, runs: Sequence[Any], times: Any, all_runs: str) -> str:
    """The head of the runs-behind page: which figure, its value, and what the listed runs are, in words
    ("Finished 43% over 30 runs. Listed: 13 runs that did not finish."). `all_runs`: the URL of every run of the flow."""
    what = metric.label + (f" of {step_name}" if step_name else "")
    listed = f"{len(runs)} {metric.listed}" if not metric.listed.startswith("the ") else metric.listed
    return (f'<p>{ui.e(what)}: {ui.e(number(metric, metric.value(times)))} over '
            f'{ui.e(ui_fmt.plural(metric.backing(times), metric.noun))}. Listed: {ui.e(listed)}. '
            f'{_a(all_runs, "All runs of this flow")}</p>')
```

`ops.py` additions (shapes; the build writes them to these signatures):

```python
# engine/engine/ops.py
@dataclass(frozen=True)
class GoalView:
    """A task that sets out to move a figure of this flow, and the figure now."""
    key: str
    title: str
    url: str
    goal: factory_goals.Goal
    step_name: str
    now: float | None


def flow_goals(settings: EngineSettings, view: FlowView,
               now: datetime | None = None) -> tuple[tuple[GoalView, ...], tuple[str, ...]]:
    """(the goals of this flow's tasks, a note for each task whose [figure] block cannot be used). Read from the
    tasks projection (`TaskStore.tasks`), tasks not dropped; the figure now is `Metric.value` of the flow's times."""
    ...


def runs_behind(settings: EngineSettings, process: str, figure: str, step: str = "", project: str = "",
                home: str = "", now: datetime | None = None
                ) -> tuple[factory_flowstats.Metric, list[factory_runlog.Run], Any, str]:
    """(the figure, the runs behind it newest first, its times, the step's name). `project`: that project's runs of the
    flow (a flow page's figure). `home`: every project the catalogue flow (home, process) is used by
    (`FlowsView.entries[].uses`), each measured and summed with `FlowTimes.__add__` as `flows_figures` sums the list
    row, so the runs listed are exactly the ones the row's figure counts; each run keeps its own project for its link.
    OpError for an unknown figure, neither or both of `project` and `home`, or a step figure with no step (and the
    reverse). `now`: the clock the window is counted back from (`FLOW_WINDOW_DAYS`), fixed by tests as in
    `flows_figures`."""
    ...
```

The page changes name these call sites: `pages.flow_page` leaves its cost `lede` as it is and puts
`figures.flow_section(..., href=lambda key: figures.behind_url(process, key, project=project))` after the meta line,
before `flow_body`; `pages._panel` (the step's panel) inserts `figures.step_section(...,
href=lambda key: figures.behind_url(process, key, step, project=project),
run_href=lambda w: run_url_of(w.project, process, w.run) + f"#step-{w.seq}", window=FLOW_WINDOW_DAYS)` just before the Settings section for every kind in a project's scope (not the base);
`flows_pages.figures_columns` adds the three flow figures through `figures.cell`, each linked with
`figures.behind_url(entry.id, key, home=entry.home)` (the row sums the projects that use the flow, so its runs are
theirs); the card (`FlowCard.lines`, which takes HTML) gains a line `figures.card_line(...)` of the same linked cells; the sorts come from `[m for m in METRICS if not m.step]`; `pages.run_page` writes `<a id="step-{seq}"></a>` in
each step row's first cell and a `<p class="note">` with the step's reason under a failed or sent-back row;
`server.py` `/runs` calls `ops.runs_behind` when `figure` is given and renders `figures.behind_body` plus the existing
`flow_runs_html` of those runs, each linked to its own project's run page (with a Reason column when the step's
reasons are known).

```python
# plugins/factory/sfactory/ui/html.py: a new component beside `shares`, exported as `ui.goal`
def goal(title: str, words: str, baseline: str, now: str, target: str, fraction: float | None) -> str:
    """A figure a task sets out to move: its title (HTML), where it stands in words, and baseline, now and target as
    figures, with one bar of how far it has gone. The words say it; the bar only shows it (no colour pair)."""
    pct = 0.0 if fraction is None else max(0.0, min(fraction, 1.0)) * 100
    bar = (f'<svg class="goal-bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">'
           f'<rect class="track" width="100" height="8"/><rect width="{pct:.1f}" height="8"/></svg>')
    return (f'<div class="goal"><p class="goal-title">{title}</p><p class="goal-words">{e(words)}</p>{bar}'
            f'{facts([("Baseline", e(baseline)), ("Now", e(now)), ("Target", e(target))], grid=True)}</div>')
```

with `GOAL_CSS` (a module constant added to the stylesheet list like the other `*_CSS`, tokens only):

```python
# plugins/factory/sfactory/ui/html.py
GOAL_CSS = (".goal{display:grid;gap:var(--space-xs);padding:var(--space-s) 0;border-top:1px solid var(--border)}"
            ".goal p{margin:0}.goal-words{font-weight:600}"
            ".goal-bar{width:100%;height:8px}.goal-bar rect{fill:var(--fg)}.goal-bar .track{fill:var(--track)}")
```

The tokens are those of `sfactory/ui/tokens.py` (`--space-*`, `--border`, `--fg`, `--track`); `tests/test_design_system.py`
already refuses a literal colour or size.

### Placement of the figures

Flows list, table view: columns `Median time`, `Finished`, `Sent back` after `Cost/run`, numeric, sortable (largest
first, a flow with no figure last); "—" for a flow with no figure (never a zero, never a link) and the count beside a
figure few back, in the metric's noun ("2 runs", "2 answers") (`figures.cell`). On a phone the table's rows stack into
labelled lines, as every Desk table does, and the figures stay links.

Flows list, cards view: the existing spend line stays as it is (`12 runs · $41 · $3.40 a run`); a new line under it,
`figures.card_line`, holds the three figures as the same linked cells with their words: `4 h 10 min median · 43%
finished · 37% sent back`. A figure with no value is left off the line (the table says "—"); a flow with none of the
three has no such line.

Flow page: the cost `lede` stays the page's one finding. Under the meta line a part "Time and rework"
(`figures.flow_section`, a `ui.section`) opens with the timing sentence (`finding_words`), then the flow's three figures
as facts, each linked to its runs (`project=`), then "Tracked by": the goals (`ui.goal` rows) of the tasks that track
this flow, and a note naming each task whose block cannot be used. Goals show here only, not in a step's panel: a step
goal names its step in its words.

Step panel (project scope only): "Time and rework", before Settings, always closed; its fact is the step's first time
and first share (`median time 42 min · failed 12%`; for a person's step `typical wait 3 h · sent back 37%`), so a
failing step says so without being opened.

## Constraints & Verification

- Names: `flowstats.py`, `goals.py`, `runlog.reasons`, `figures.py` (Desk), `ui.goal`, `ops.GoalView`,
  `ops.flow_goals`, `ops.runs_behind`, and the module-level names the code examples above give those new modules. No
  other new public name. Import `flowstats` and `goals` in the engine through `engine/factory.py`
  the way it exports the other `sfactory` modules.
- `flowstats` imports `runlog` only for `Run` and `parse_ts`; it opens no file and no database.
- Nothing names a flow or a step: the finding and the section read step ids, names and kinds from the plan.
- A figure is `None` when its denominator is zero, shown as "—"; never `0`. A count of few samples is shown beside it.
- `slowest` and `median` are over finished attempts of agent and script steps; an `interrupted` attempt (the machine
  slept) is no time of the step's. A human step's wait is a person's answer from its open time; an auto-approved step
  has none.
- A step that has run more than once in a run is `retried` once for that run; its failed attempts count each.
- A failed or sent-back attempt with no recorded words is shown as "no reason recorded": the page never invents one.
- `goals.parse` returns `None` for a body with no `[figure]` block, and raises `GoalError` (shown as a note under the
  goals, naming the task) for a block that does not fit; it never guesses a unit.
- The reasons are read for the window, not per run: `project_spend` and `flow_figures` call `runlog.reasons` once per
  project.
- The `/runs` filter: `figure` unknown, `step` given for a flow figure or missing for a step figure, neither or both of
  `project` and `home` → 404 page with the reason; a figure with no run behind it → "No run counts in this figure.";
  the page is a read and changes nothing. A Flows list figure links with `home` (the runs of every project the row
  sums); a flow page or step panel figure links with `project`.
- `engine/engine/desk/figures.py` imports no Desk page module; the pages import it.
- A `figures.py` function that writes a figure or reason link takes it from its caller (`href`, `run_href`); only
  the pages call `behind_url`, so the `/design` samples link to `/design` and the crawl finds no dead link.
- The API carries a figure's value and backing (`as_dict`), never the samples (`took`, `waits`, `walls`); a reason it
  carries names its project.
- No colour pair carries a meaning: results use `mark()` (shape and word); the goal bar is monochrome with words.
- Do not add a store version, a table or a column. Do not read the usage store for these figures.
- Do not hold a second copy of a metric's label, unit, step kinds, backing or settings anywhere but `METRICS`: no
  other table or condition is keyed by a metric's key (the panel's "Answers" row reads `answers`, not a metric).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `test_median_slowest_and_wait` | `tests/test_flowstats.py` | unit | Runs built with `runlog.Run` and fixed timestamps: a step took 60, 120, 600 s → median 120, slowest 600 with its run; a human answered after 100 and 300 s → wait 200 |
| 2 | `test_finish_share_counts_ended_ok` | `tests/test_flowstats.py` | unit | 10 ok, 11 failed, 2 stopped, 1 open, 1 skipped → 10 of 23 |
| 3 | `test_sent_back_is_persons_answers_only` | `tests/test_flowstats.py` | unit | 13 `changes` of 35 answers → 13/35; an auto approval is no answer |
| 4 | `test_failed_and_retried_shares` | `tests/test_flowstats.py` | unit | A step run twice in one run, once failed: attempts 2, failed 1, retried in 1 of the run |
| 5 | `test_interrupted_attempt_has_no_time` | `tests/test_flowstats.py` | unit | An `interrupted` attempt is not in `took` |
| 6 | `test_unknown_is_none` | `tests/test_flowstats.py` | unit | No runs, no answers, no attempts → every value `None`, not 0 |
| 7 | `test_sum_keeps_samples` | `tests/test_flowstats.py` | unit | `FlowTimes + FlowTimes` of two projects: the median is of all samples, not of medians; the reasons stay newest first and each keeps its project |
| 8 | `test_finding_names_top_step_and_refuses_few_runs` | `tests/test_flowstats.py` | unit | With two finished runs no finding; with three finished and one failed, the step holding most time, its share, the waiting share (an agent step 3600 s of 6000 s step time, people's waits 2400 s → 0.6 and 0.4) and `runs` 4 (every started run), all worked by hand; with runs but no step time, None |
| 9 | `test_metrics_contract` | `tests/test_flowstats.py` | unit | Every metric: key unique, unit seconds or share, `KINDS` equals `sdlc.KINDS`; `kinds` a subset of `KINDS` (empty only for a flow figure), `backing` an int and `value` a number or None on empty and on filled times, `behind` a bool on a run; every kind has at least one figure; `summary` holds every metric of its level; `as_dict` holds no sample; `runs_behind` is newest first |
| 10 | `test_whys_carry_the_words` | `tests/test_flowstats.py` | unit | A failed attempt with a recorded problem and one without: the text and "" |
| 10a | `test_runs_behind_agree_with_measure` | `tests/test_flowstats.py` | unit | For every metric in `METRICS`, the runs `runs_behind` returns are exactly the runs that add to that metric's numerator in `measure` (worked by hand per metric). The fixture holds a step the plan no longer has (with a `changes` answer), an auto-approval, an `interrupted` attempt, a `skipped` run and an open run |
| 11 | `test_parse_goal` | `tests/test_goals.py` | unit | A body with the block parses; with none returns None; other toml is ignored |
| 12 | `test_goal_refusals` | `tests/test_goals.py` | unit | Unknown metric, step missing or given wrongly, equal baseline and target, a share above 1, negative seconds, a bool, `figure` not a table, and a `[figure]` block that is not valid toml (GoalError, not None) |
| 13 | `test_progress` | `tests/test_goals.py` | unit | 5400 to 2700: now 4050 moved 0.5; 2700 reached; 5400 unchanged; 6000 worse; now None unknown; share going up works the same way |
| 14 | `test_reasons_reads_the_window` | `tests/test_runlog.py` | integration | Notes of two projects and two ages: only the project's and the window's, keyed (run, seq) |
| 15 | `test_figures_sum_times` | `tests/test_flow.py` | integration | `Figures.__add__` sums `times`; `flow_figures` gives each flow its own runs |
| 16 | `test_project_spend_has_times_per_step` | `tests/test_flow.py` | integration | `spend["times"]` and each step's `times`; a new reason, and a changed reason's words for the same attempt, are not served from the cache |
| 17 | `test_list_columns_sorts_cards` | `engine/tests/test_flows_desk.py` | integration | Three columns with worked values rendered: 15000 s → "4 h 10 min", 10 of 23 → "43%", 13 of 35 → "37%" (`ui_fmt.duration`, `ui_fmt.share`: whole percent, half up); "—" (not a link) for a flow with no run, sort order largest first with no-figure last; the card's figures line with its links, a figure with no value left off, no line for a flow with none |
| 18 | `test_list_few_runs_shows_count` | `engine/tests/test_flows_desk.py` | integration | A median of two runs carries "2 runs"; a sent-back share of two answers carries "2 answers" |
| 19 | `test_flow_page_finding_and_goals` | `engine/tests/test_flow_desk.py` | integration | The cost lede unchanged; the "Time and rework" part with the sentence for enough runs and the "Only 2 runs finished" sentence, the "People's waiting is 40% of all step time." sentence; "No step time was recorded in the last 30 days."; the three linked figures; a goal's words ("Moved 50% of the way", "Target reached", "Not moved", "Moved the other way", "No figure yet") and the note naming a task with an unusable block |
| 20 | `test_step_section` | `engine/tests/test_flow_desk.py` | integration | An agent step: its four figures with links, closed with "median time … · failed …"; the reasons, linked by run id, and "no reason recorded"; the settings line. A person's step: wait and sent back, the answers in the fixed order with 0 where none. Absent in the base scope |
| 21 | `test_run_page_step_anchor_and_reason` | `engine/tests/test_flow_desk.py` | integration | `id="step-N"`; the reason under a failed step and under a sent-back answer; "no reason recorded" under one with no note |
| 22 | `test_runs_behind_page` | `engine/tests/test_desk_links.py` | integration | Each figure's link, on the list, the flow page and in a panel, answers 200, says what the listed runs are ("runs that did not finish") and lists exactly the runs its metric counts; a figure with none says "No run counts in this figure."; unknown figure, `step` given for a flow figure, `step` missing for a step figure, and neither `project` nor `home`, each 404 with its reason |
| 23 | `test_moves_are_step_fields` | `engine/tests/test_ops.py` | integration | Every key in any `Metric.moves` is a field `ops.step_fields` offers for some step kind |
| 24 | `test_goal_component_sampled` | `tests/test_design_system.py` | unit | `ui.goal` is on `/design`; no page file writes `class="goal"` itself |
| 25 | `test_api_reads_carry_times` | `engine/tests/test_api.py` | integration | `flows` entries' figures and the flow read carry `times` as key → value and backing; no `took`, `waits` or `walls` in the JSON |
| 26 | `test_runs_behind_project_and_home` | `engine/tests/test_ops.py` | integration | A catalogue flow two projects use: with `home` the runs of both, matching the list row's summed figure, each with its own project; with `project` that project's only; both or neither, a flow figure with a step, a step figure without → OpError |
| 27 | `test_figures_imports_no_page` | `engine/tests/test_flow_desk.py` | unit | `engine.desk.figures` imports first in a fresh interpreter, and its source names no `engine.desk` module |
| 28 | `test_figure_block_described_once` | `tests/test_goals.py` | unit | `docs/tasks.md` holds the block's section once and its example parses with `goals.parse`; `draft-task/SKILL.md` links to that section |
| 29 | `test_design_samples_figures` | `engine/tests/test_desk_design.py` | integration | `/design` holds each state the Looks section lists: "Moved 50% of the way", "Target reached", "Not moved", "Moved the other way", "No figure yet", the unusable-block note, "Only 2 runs finished", "2 runs", "2 answers", a "—" figure cell, "no reason recorded", "This step has not run", an Answers row, "Listed:"; every figure and reason link in those samples is `/design` |

Time is fixed in every test. The model tests (1 to 10a) build `runlog.Run` and `runlog.StepRow` values in memory with
given timestamps; no store. The store and page tests write runs, steps and notes with given `started`/`begun`/`ended`
times relative to a fixed `NOW`, through one helper (`write_run(rows, now)`, in `tests/test_runlog.py`, importable by the
engine tests) that inserts into the `FACTORY_RUNS_DB` temp file, because `runlog.start`, `begin` and `end` stamp the real
clock; the window is counted back from that `NOW` through the `now` argument of `ops.flows_figures`, `ops.runs_behind`,
`ops.flow_goals` and the flow read the pages call. Reuse `engine/tests/repo_fixture.py` (a project with a flow and a run
log), including a second project that uses the same catalogue flow for tests 22 and 26, and the sample `Figures` the
existing list tests build. Every figure is worked
out by hand in the test (testing.figures), the failure paths sit beside it (testing.unknown-is-unknown), and the rule
cited by the proof plan is testing.proof-plan.

## Looks

```toml
[[look]]
id = "design-figures"
page = "/design"
widths = [1280, 390]
schemes = ["light", "dark"]
```

The look server (`[look] serve`, `engine/engine/desk/preview.py`) serves `/design` alone, with sample data and no
engine, so the Flows list and the flow page, which read live runs, cannot be looked at: their text is proved by the
Desk tests, and what a person sees of them is on `/design`, built by the same `figures.py` functions the pages call,
with `href` and `run_href` answering `/design` (as every other sample's links do), so the crawl of `/design` finds no
dead link. The samples, from sample `FlowTimes`/`StepTimes` built in `design_page.py`, carry the states that matter at
390 px:

- the list: the three figure columns added to the existing `ui.list_table` sample in `design_page.body`, so they
  stack into labelled rows on a phone as the real Flows table does; one row with every figure, one with a "—" cell,
  one with a figure carrying its "2 runs" and "2 answers" note;
- a card line with every figure, and one with a figure left off;
- the flow page's part twice: with the finding sentence and a goal in each state ("Moved 50% of the way", "Target
  reached", "Not moved", "Moved the other way", "No figure yet") plus the unusable-block note; and with the "Only 2
  runs finished…" sentence;
- a step's section for an agent step with a reason longer than `REASON_CHARS` opened, so the look shows the full
  words wrapping (`pre.text` already has `white-space:pre-wrap`), and one "no reason recorded"; a person's step with
  its Answers row; a step that has not run;
- the runs-behind page's head (`behind_body`).

The runs-behind page's runs table (the existing `flow_runs_html` with a Reason column) and the run page's reason note
under a step row are not sampled: they are the existing runs table and `note` markup, read from live runs, and their
words are proved by tests 21 and 22.

## Implementation Checklist

1. Create `tests/test_flowstats.py` (tests 1 to 10a), building runs in memory with fixed timestamps.
2. Create `plugins/factory/sfactory/flowstats.py` as specified, and see tests 1 to 10a go from failing to passing.
3. Create `tests/test_goals.py` (tests 11 to 13).
4. Create `plugins/factory/sfactory/goals.py` as specified.
5. Modify `tests/test_runlog.py`: the `write_run(rows, now)` helper and test 14.
6. Modify `plugins/factory/sfactory/runlog.py`: add `reasons`.
7. Modify `plugins/factory/sfactory/flow.py`: `Figures.times`, `project_spend` (its cache key holds the reasons' words), `flow_figures`.
8. Modify `tests/test_flow.py`: tests 15 and 16.
9. Modify `plugins/factory/sfactory/ui/html.py`: add `goal` and `GOAL_CSS` (tokens from `ui/tokens.py`), registered with the stylesheet like the other `*_CSS`.
10. Modify `engine/engine/factory.py` to export `flowstats` and `goals`.
11. Modify `engine/engine/ops.py`: `GoalView`, `flow_goals`, `runs_behind` (by `project` or by catalogue `home`), each with a `now` argument.
12. Create `engine/engine/desk/figures.py` as specified, importing no Desk page module.
13. Modify `engine/engine/desk/flows_pages.py`: columns and sorts from the registry, the card's figures line.
14. Modify `engine/engine/desk/pages.py`: the flow page's "Time and rework" part, the step section in `_panel`, the run page's anchor and reason, `runs_page` for the filter.
15. Modify `engine/engine/desk/server.py`: `/runs` with `process`, `step`, `figure` and one of `project` or `home`.
16. Modify `engine/engine/desk/design_page.py`: the samples and states the Looks section lists (the figure columns in the existing `ui.list_table` sample, card lines, the flow page's part, step sections, the runs-behind head, `ui.goal`), each built by the `figures.py` function the page calls with `href` and `run_href` answering `/design`.
17. Modify `engine/engine/api.py`: `encode` encodes a value with `as_dict` by it; the descriptions of the reads that carry `times`.
18. Modify `tests/test_design_system.py` (test 24) and the six engine test files (`test_flows_desk.py`, `test_flow_desk.py`, `test_desk_links.py`, `test_api.py`, `test_ops.py`, `test_desk_design.py`) for tests 17 to 23, 25 to 27 and 29.
19. Modify `docs/tasks.md`, `plugins/factory/skills/draft-task/SKILL.md` and `docs/designs/desk.md`, and add test 28 to `tests/test_goals.py`.
20. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [x] `sfactory/flowstats.py` has no I/O and names no flow or step; `measure` gives median, slowest, failed and retried share, answers and wait worked out as the tests state, and every figure's runs behind agree with what it counts (`tests/test_flowstats.py`, `test_runs_behind_agree_with_measure`).
- [x] The Flows list shows median time, finished share and sent-back share for each flow over 30 days, each sortable, "—" where there is no figure, with the count beside a figure fewer than 3 back (`test_list_columns_sorts_cards`, `test_list_few_runs_shows_count`, look:design-figures).
- [x] The flow page's "Time and rework" part says in one sentence where the time goes, or how few finished runs there are, and leaves the cost finding as the page's lede (`test_flow_page_finding_and_goals`).
- [x] Each step's panel has "Time and rework" above its Settings with median, slowest, failed, retried, answers and wait as they apply to its kind (`test_step_section`).
- [x] Every figure on the list and in the panel is a link that opens `/runs` listing exactly the runs the figure counts (on the list, across every project the flow's row sums), and each run links to its step on its own project's run page, where its outputs and log are (`test_runs_behind_page`, `test_runs_behind_project_and_home`, `test_run_page_step_anchor_and_reason`).
- [x] The API reads carry each figure's value and backing, never the raw samples (`test_api_reads_carry_times`).
- [x] A failed step and a sent-back approval show their recorded words or "no reason recorded" (`test_step_section`, `test_whys_carry_the_words`).
- [x] The panel names the step settings that move each figure, and every one is a field the Settings form offers (`test_moves_are_step_fields`).
- [x] A task body with a `[figure]` block shows on its flow's page with baseline, now, target and whether it moved; an unusable block is reported by task (`test_parse_goal`, `test_progress`, `test_flow_page_finding_and_goals`).
- [x] `/design` samples `ui.goal`, the list's figure columns and card lines, the flow page's part, step sections and the runs-behind head in the states the Looks section lists; they read at 1280 and 390 px, light and dark, with no sideways scroll, and every link on `/design` answers (`test_design_samples_figures`, look:design-figures, `test_desk_links.py`'s existing crawl).
- [x] No store, table or column is added; `runlog.reasons` reads the existing `outputs.note` (`tests/test_runlog.py`).
- [x] No result or state is told by red against green alone (`tests/test_design_system.py`).
- [x] `docs/tasks.md` describes the `[figure]` block once and `draft-task` points at it (`test_figure_block_described_once`).

## Open Questions

- [ ] Split? The design touches about 27 files in four slices: the model and its tests, the list, the flow and step pages, and the goals. Recommended: do not split. The slices share one registry and none is usable alone as the principal asked for it ("no dead-end number"); if the build is judged too large, the cut is (1) model + list, (2) step section + runs-behind page, (3) goals.
- [ ] Should the figures be a projection a flow writes (a table kept current by a flow) instead of figures worked out when read? Recommended: no. Rule 9 asks that reads come from projections flows keep current; the Spend figures beside these are read through the same `flows.figures` reading and rebuilt by reading the run log again, in well under a second for 30 days. A stored projection would be a second record of the run log that could drift.
- [ ] "Skip when" is not a setting a person can change in the Desk today (`ops.step_fields` has no `when` field), so the step's section cannot name it. Recommended: a separate task makes `when` a settings kind (`sfactory/settingskinds.py`); the section then lists it by adding the key to the `moves` of the right metrics.
- [ ] Every failure path must leave its words (`FlowStepInput.problem`), or the page says "no reason recorded". The baseline's "5 steps failed for a missing hand-off file" suggests some paths do not. Recommended: after this lands, read the figures for steps that show "no reason recorded" and file a task per path.
- [ ] A goal's values are in base units (seconds, a share from 0 to 1) in the block. Recommended: keep it so; `draft-task` writes them from the figures on the page. Accepting "2 h" or "35%" is a convenience that can follow.
- [ ] `write_run` lives in `tests/test_runlog.py` and the engine tests import it, which brings in `tests/isolation.py`; that dropped the engine tests' pin (`FACTORY_CODE`, set by `engine.factory`) and failed `engine/tests/test_pin.py` in the full suite. Recommended (built): `tests/isolation.py` keeps a pin that names this checkout's own `plugins/factory` (the code under test) and drops any other.
- [ ] The finish share counts a run the person stopped as not finished. Recommended: yes, as the baseline does; a stopped run is named in the runs-behind page's Result column.
- [ ] (build) `ops.runs_behind` takes `home: str | None = None`, not `home: str = ""`: a library flow's home is `""`,
  so `""` cannot also mean "not given". Recommended: keep it so; the server passes `home` only when the query has the
  key (`home=` for a library flow).
- [ ] (build) `ops.flow_goals` keeps its `now` argument but does not use it: the figure now comes with the view, whose
  spend was read for its own window, and `ops.flow_view` has no `now`. Page tests therefore count their runs back from
  the real clock read once at the test's start; the `ops` tests pass `now`. Recommended: give `flow_view` a `now`
  argument in its own change if a fixed clock is wanted there too.
- [ ] (build) A task with no tracker URL links to its Backlog drawer (`/backlog?project=…&task=…`). Recommended: keep.
- [ ] (build) A `[figure]` block that cannot be used is reported on a flow's page only when its text names that flow
  (`flow = "<id>"`), so a broken block for one flow does not show on every flow. Recommended: keep.
- [ ] (build) `pages.runs_page` takes the figure as a tuple `behind` (metric, times, step, step name, URL of every
  run) rather than a new public dataclass, as the design allows no other new public name. Recommended: keep.
- [ ] (build) `api.encode` now encodes every value with `as_dict` by it, so a run read (`runlog.Run.as_dict`) no longer
  carries `root` (a checkout path), and the usage and org values use their own JSON shapes. Recommended: keep; that is
  each type's stated JSON form.
- [ ] (build) The Implementation Checklist is a numbered list with no `- [ ]` boxes, so the build ticked nothing in it;
  all 20 items are done.

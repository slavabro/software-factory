"""The factory's signal kinds and operations, and a project's own beside them. A new one is one entry here or in the
project's `[support]`."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from factory_runtime.support.bindings.command.operator import HOLE, holes
from factory_runtime.support.core.operations import ALWAYS, TRIAGE, WORLD, Operation
from factory_runtime.support.core.policy import Policy
from factory_runtime.support.core.signals import Kind, events

from engine.factory import flow as flow_mod, supportsettings

# run causes that say the world failed, not the work
WORLD_RUN = frozenset({"transient", "engine", "interrupted"})
# their signals are ignored: no loops
OWN_FLOWS = frozenset({"support", "support-diagnose", "support-sync", "support-close"})


def _need(data: Mapping[str, str], *names: str) -> str:
    return "/".join(data[n] for n in names) if all(data.get(n) for n in names) else ""


def _run_says(event: str, d: Mapping[str, str]) -> str:
    flow = d.get("flow", "").replace("-", " ").capitalize()
    subject = d.get("subject", "")
    on = f" on {'#' if subject.isdigit() else ''}{subject}" if subject else ""
    if event == "schedule.paused":
        return f"{flow} is paused after repeated failures{on}"
    return f"{flow} {'is stuck' if event == 'run.stuck' else 'failed'}{on}"


def _pr_says(event: str, d: Mapping[str, str]) -> str:
    what = "conflicts with the default branch" if event == "pr.conflicted" else "is behind the default branch"
    return f"Pull request #{d.get('pr')} {what}"


KINDS: tuple[Kind, ...] = (
    Kind("run", ("run.failed", "run.stuck", "schedule.paused"), ("run.succeeded",),
         lambda d: f"{d['flow']}:{d.get('subject', '')}" if d.get("flow") else "", _run_says,
         lambda event, d: d.get("cause", "") in WORLD_RUN or d.get("held") == "spend", recurs="the next run"),
    Kind("ci", ("ci.failed", "ci.branch_failed"), ("ci.passed", "ci.branch_passed"),
         lambda d: f"{d['workflow']}:{d.get('branch', '')}" if d.get("workflow") else "",
         lambda event, d: f"CI workflow {d.get('workflow')} failed on {d.get('branch')}",
         lambda event, d: d.get("cause", "") == "world", recurs="the next CI run"),
    Kind("pr", ("pr.conflicted", "pr.behind"), ("pr.clean", "pr.merged"), lambda d: d.get("pr", ""), _pr_says),
    Kind("production", ("production.down", "production.degraded"), ("production.recovered",),
         lambda d: _need(d, "environment", "instance"),
         lambda event, d: f"{d.get('instance')} in {d.get('environment')} is {d.get('health')}"),
    Kind("rollout", ("rollout.failed",), ("rollout.succeeded",), lambda d: _need(d, "environment", "instance"),
         lambda event, d: f"A rollout failed on {d.get('instance')} in {d.get('environment')}"),
    Kind("reported", ("support.reported",), ("support.cleared",), lambda d: d.get("key", ""),
         lambda event, d: d.get("title", d.get("key", ""))),
)

OPERATIONS: tuple[Operation, ...] = (
    Operation("resume-run", "resume the run", ("run",), known=WORLD, needs=("run",), events=("run.failed",)),
    Operation("resume-schedule", "resume the paused schedules", ("run",), known=WORLD, events=("schedule.paused",)),
    Operation("release-hold", "release the held run", ("run",), known=WORLD, needs=("run",), when={"held": "spend"}),
    Operation("rerun-ci", "run CI again", ("ci",), known=WORLD, needs=("run",)),
    Operation("sync-branch", "bring the branch up to date", ("pr",), known=ALWAYS, needs=("pr", "branch")),
)


def kinds(settings: supportsettings.SupportSettings) -> list[Kind]:
    out = list(KINDS)
    for extra in settings.signals:
        def key(d: Mapping[str, str], extra: Any = extra) -> str:
            return ":".join([extra.raise_, *(d.get(n, "") for n in extra.key)])

        def says(event: str, d: Mapping[str, str], extra: Any = extra) -> str:
            return HOLE.sub(lambda m: d.get(m.group(1), "(unknown)"), extra.says)
        out.append(Kind(extra.kind, (extra.raise_,), (extra.clear,) if extra.clear else (), key, says))
    return out


def operations(settings: supportsettings.SupportSettings) -> list[Operation]:
    return [*OPERATIONS, *(Operation(c.id, c.says, c.kinds, known=ALWAYS if c.when == "always" else TRIAGE,
                                     needs=holes(c.run), default=c.mode) for c in settings.commands)]


def problems(settings: supportsettings.SupportSettings) -> list[str]:
    """What the parse cannot see, in words: names that clash with the factory's, or that nothing has."""
    own, ids = {k.name for k in KINDS}, [o.id for o in operations(settings)]
    named = own | {s.kind for s in settings.signals}
    return [*(f"support.signal: {s.kind} is one of the factory's own kinds" for s in settings.signals if s.kind in own),
            *(f"support.operation: {i} is defined twice" for i in sorted({i for i in ids if ids.count(i) > 1})),
            *(f"support.operation {c.id}: nothing raises {k}" for c in settings.commands for k in c.kinds
              if k not in named),
            *(f"support.operations: there is no operation {i}" for i in settings.modes if i not in ids)]


def policy(settings: supportsettings.SupportSettings) -> Policy:
    return Policy(settings.max_handling, settings.attempts, settings.verify_minutes, settings.reopen_hours,
                  dict(settings.modes))


def wanted(processes: Mapping[str, dict[str, Any]], settings: supportsettings.SupportSettings) -> set[str]:
    """Every event a project needs read: what its flows listen for, and support's. The one answer for the schedules,
    the GitHub poll and the production watch."""
    listened: set[str] = flow_mod.events_listened(dict(processes))
    return listened | events(kinds(settings)) if settings.enabled else listened

"""The factory's signal kinds and operations, and a project's own beside them. Which there are is data, the one list the
stdlib side checks a project's `[support]` against (plugins/factory/sfactory/support.toml, `supportsettings.OWN`); here
is how each kind is read (`READS`). A new one is an entry there (and its reading here, for a kind; its doing in
`adapters.EngineOperator`, for an operation), or one in the project's `[support]`."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from factory_runtime.support.bindings.command.operator import HOLE, holes
from factory_runtime.support.core.operations import ALWAYS, TRIAGE, Operation
from factory_runtime.support.core.policy import AUTO, Policy
from factory_runtime.support.core.signals import Kind, events

from engine.factory import flow as flow_mod, supportsettings

# run causes that say the world failed, not the change: its class (sfactory/causes.py), or the machine slept
WORLD_RUN = frozenset({"world", "interrupted"})
OWN_FLOWS = supportsettings.OWN_FLOWS  # their signals are ignored: no loops


def _need(data: Mapping[str, str], *names: str) -> str:
    return "/".join(data[n] for n in names) if all(data.get(n) for n in names) else ""


def _run_says(event: str, d: Mapping[str, str]) -> str:
    flow = d.get("flow", "").replace("-", " ").capitalize()
    subject = d.get("subject", "")
    on = f" on {'#' if subject.isdigit() else ''}{subject}" if subject else ""
    if event == "schedule.paused":
        return f"{flow} is paused after repeated failures{on}"
    return f"{flow} {RUN_SAYS.get(event, 'failed')}{on}"


RUN_SAYS = {"run.stuck": "is stuck", "run.again": "failed the same way again"}


def _pr_says(event: str, d: Mapping[str, str]) -> str:
    what = "conflicts with the default branch" if event == "pr.conflicted" else "is behind the default branch"
    return f"Pull request #{d.get('pr')} {what}"


# how each of the factory's kinds is read: the cause its data names ("" none), its sentence, and whether the world failed
READS: dict[str, dict[str, Any]] = {
    "run": {"key": lambda d: f"{d['flow']}:{d.get('subject', '')}" if d.get("flow") else "", "says": _run_says,
            "world": lambda event, d: d.get("cause", "") in WORLD_RUN or d.get("held") == "spend"},
    "ci": {"key": lambda d: f"{d['workflow']}:{d.get('branch', '')}" if d.get("workflow") else "",
           "says": lambda event, d: f"CI workflow {d.get('workflow')} failed on {d.get('branch')}",
           "world": lambda event, d: d.get("cause", "") == "world"},
    "pr": {"key": lambda d: d.get("pr", ""), "says": _pr_says},
    "production": {"key": lambda d: _need(d, "environment", "instance"),
                   "says": lambda event, d: f"{d.get('instance')} in {d.get('environment')} is {d.get('health')}"},
    "rollout": {"key": lambda d: _need(d, "environment", "instance"),
                "says": lambda event, d: f"A rollout failed on {d.get('instance')} in {d.get('environment')}"},
    "reported": {"key": lambda d: d.get("key", ""), "says": lambda event, d: d.get("title", d.get("key", ""))},
}

KINDS: tuple[Kind, ...] = tuple(
    Kind(k["name"], tuple(k["raises"]), tuple(k.get("clears", ())), recurs=k.get("recurs", ""), **READS[k["name"]])
    for k in supportsettings.OWN["kind"])

OPERATIONS: tuple[Operation, ...] = tuple(
    Operation(o["id"], o["says"], tuple(o["kinds"]), known=o["known"], needs=tuple(o.get("needs", ())),
              events=tuple(o.get("events", ())), when=dict(o.get("when", {})), default=o.get("mode", AUTO))
    for o in supportsettings.OWN["operation"])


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
    """What the parse cannot see, in words: the stdlib side's answer (`supportsettings.problems`), from the same data
    `KINDS` and `OPERATIONS` are built from."""
    said: list[str] = supportsettings.problems(settings)
    return said


def policy(settings: supportsettings.SupportSettings) -> Policy:
    return Policy(settings.max_handling, settings.verify_minutes, settings.reopen_hours,
                  dict(settings.modes))


def wanted(processes: Mapping[str, dict[str, Any]], settings: supportsettings.SupportSettings,
           waited: Iterable[str] = ()) -> set[str]:
    """Every event a project needs read: what its flows listen for, what their steps may wait on (`waited`,
    flow.events_waited), and support's. The one answer for the schedules, the GitHub poll and the production watch."""
    listened: set[str] = flow_mod.events_listened(dict(processes)) | set(waited)
    return listened | events(kinds(settings)) if settings.enabled else listened

"""How releases reach each environment: the delivery policy, as one registry every face reads (docs/designs/deployments.md
§4). Each setting is declared once here, with its words: what it is, the question it answers, each option and what
it means. The reader (`settings.parse`), the writer (`write.apply`), the Desk's form and its before → after, the API
and the docs table (checked by tests/test_deploy.py) all take them from here, so a new option or a new setting is one
entry, and every face shows it. What an option does is in its entry too where it is a fact (a gate option's `alone`:
whether a release passes it with no one asked); an option with new behaviour (a deploy window, say) adds that
behaviour where it acts: delivery control (engine/delivery.py) for a gate, a source (releases.py) for a release.

    release        (project)                what becomes a release: merges · each merge to the default branch whose CI
                                            gate passes
    gate           (environment, instance)  auto · a release goes out by itself · ask · it waits for a person's yes
    soak_minutes   (environment)            how long each wave stays healthy before the next one starts
    yes_within_days (environment)           how long a wave waits for a person's yes before its rollout stops
    replay_check   (environment, instance)  report · enforce: what the deployer does with a failing replay check

Where a release comes from is not a setting: the first environment in `order` takes releases, each later one takes
what finished its rollout in the one before it (build once, promote the same release).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PROJECT, ENVIRONMENT, GROUP = "project", "environment", "group"  # a group: the instances with one label


@dataclass(frozen=True)
class Option:
    value: str
    label: str  # the option as a person names it: "Ships by itself"
    means: str  # what it does, as a sentence's end: "a release goes out as soon as it is ready"
    alone: bool = False  # a gate option: a release passes it with no one asked


@dataclass(frozen=True)
class Setting:
    key: str  # its key in [deploy] at each level
    label: str  # "Release gate"
    question: str  # what it decides: "When does a release go out?"
    levels: tuple[str, ...]  # where it may be set: project | environment | group (a group's overrides its environment's)
    default: str | int
    options: tuple[Option, ...] = ()  # a choice; none: a whole number
    unit: str = ""  # a number's unit, as a page shows it ("min")
    least: int = 0
    explains: str = ""  # what a number does, as a sentence's end (a choice's options say it each)

    def option(self, value: Any) -> Option | None:
        return next((o for o in self.options if o.value == value), None)

    def check(self, value: Any) -> str | int:
        """`value` as this setting holds it; ValueError saying what it may be."""
        if self.options:
            if self.option(value) is None:
                raise ValueError(f"{value!r}: one of {', '.join(o.value for o in self.options)}")
            return str(value)
        if isinstance(value, bool) or not isinstance(value, int) or value < self.least:
            raise ValueError(f"a whole number{' of ' + self.unit if self.unit else ''}, at least {self.least}")
        return value

    def words(self, value: Any) -> str:
        """The value as a page shows it: an option's label, or the number with its unit."""
        if self.options:
            got = self.option(value)
            return got.label if got else str(value)
        return f"{value} {self.unit}".strip()

    def means(self, value: Any) -> str:
        """What the value does, as a sentence's end."""
        got = self.option(value)
        return got.means if got else self.explains


RELEASE = Setting(
    "release", "What becomes a release", "Which commits can ship?", (PROJECT,), "merges",
    (Option("merges", "Each merge that passes CI",
            "each merge to the default branch whose CI gate passes is a release; the newest one ships"),))
GATE = Setting(
    "gate", "Release gate", "When does a release go out?", (ENVIRONMENT, GROUP), "auto",
    (Option("auto", "Ships by itself", "a release goes out as soon as it is ready, with no one asked", alone=True),
     Option("ask", "Waits for your yes", "a release waits until a person says yes, on the Desk or through the API")))
SOAK = Setting(
    "soak_minutes", "Bake time", "How long must a release stay healthy before it goes further?", (ENVIRONMENT,), 30,
    unit="min", explains="a release stays healthy this long in each wave before the next wave, or the next environment, "
                         "gets it")
# a rollout has no stop of its own yet (on the Desk, the API or the CLI): its wait for a yes ends here
YES_WITHIN = Setting(
    "yes_within_days", "Wait for a yes", "How long does a wave wait for your yes?", (ENVIRONMENT,),
    7,  # chosen: a rollout has no stop of its own yet; a wave nobody answers must not hold the line
    unit="days", least=1,
    explains="a wave waiting for a person's yes this long stops its rollout, saying so; the next release goes again")
REPLAY_CHECK = Setting(
    "replay_check", "Replay check", "What happens when a release fails its replay check?", (ENVIRONMENT, GROUP),
    "report",
    (Option("report", "Reports it", "a failing check is reported and the release still ships"),
     Option("enforce", "Stops the release", "a failing check stops the release before it goes live")))

SETTINGS: tuple[Setting, ...] = (RELEASE, GATE, SOAK, YES_WITHIN, REPLAY_CHECK)
BY_KEY = {s.key: s for s in SETTINGS}


def alone(gate: str) -> bool:
    """Whether a release passes this gate with no one asked (its option's `alone`)."""
    option = GATE.option(gate)
    return bool(option and option.alone)


def at(level: str) -> tuple[Setting, ...]:
    """The settings that may be set at `level`, in the registry's order."""
    return tuple(s for s in SETTINGS if level in s.levels)

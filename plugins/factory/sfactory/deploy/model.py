"""What production is, as every face shows it (docs/designs/deployments.md §2): a rollout and its steps, an instance's
health. Plain types; the readers fill them (records.py, health.py).

States are words with a shape each (sfactory/status.py), never a colour alone:
    a rollout: deployed · running · failed · superseded (an earlier release, replaced since) · rolled-back
    a step:    passed · running · failed
    health:    healthy · degraded · down · unknown
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Step:
    name: str
    state: str  # passed | running | failed
    seconds: float | None = None


@dataclass(frozen=True)
class Rollout:
    """One attempt to put a release on an instance, as its deployer reported it."""

    version: str  # the commit
    started: str  # ISO time
    outcome: str  # deployed | running | failed | superseded
    ended: str | None = None
    says: str = ""  # the deployer's own last words ("verified by smoke; replay check pass")
    pr: int | None = None
    title: str = ""
    steps: tuple[Step, ...] = ()
    url: str = ""  # where to read more (the deployment's log, the PR)
    id: str = ""  # the record's own id for this attempt (what a request returns, so its progress can be read)

    def took(self) -> float | None:
        if not self.ended or self.ended == self.started:  # a record that keeps one time keeps no duration
            return None
        return (datetime.fromisoformat(self.ended) - datetime.fromisoformat(self.started)).total_seconds()

    @property
    def release(self) -> str:
        """How a page names the release: its PR when known, else its short commit."""
        return f"#{self.pr}" if self.pr else self.version[:7]


@dataclass(frozen=True)
class Health:
    state: str  # healthy | degraded | down | unknown
    says: str = ""  # why, in words: "answered 503", "worker: disconnected"
    parts: dict[str, str] = field(default_factory=dict)  # each service → healthy | degraded | down


def running(rollouts: tuple[Rollout, ...] | list[Rollout]) -> Rollout | None:
    """The release the instance runs now: its newest deployed rollout (newest first)."""
    return next((r for r in rollouts if r.outcome == "deployed"), None)

"""Which rollout carries a landed commit, and how it went: read from the project's deploy record (`[deploy]`), the
way the Production page reads it. The lane records it for each change it landed, and `factory pr landed` waits on it.

A rollout carries a commit when the release it put on the instance has that commit in its history: the first such
rollout, oldest first, is the one that brought the change to production. Its outcome, in the lane's words:

    healthy   deployed (its soak held), or deployed and since replaced by a later release
    failed    failed, or rolled back
    running   still rolling out
    waiting   no rollout carries it yet
    none      the project ships nothing: a change is done once it lands
"""

from __future__ import annotations

from collections.abc import Callable

from ..config import Config
from ..deploy.model import Rollout, through_previous

HEALTHY, FAILED, RUNNING, WAITING, NONE = "healthy", "failed", "running", "waiting", "none"
FINAL = (HEALTHY, FAILED, NONE)
OUTCOMES = {"deployed": HEALTHY, "superseded": HEALTHY, "failed": FAILED, "rolled-back": FAILED, "running": RUNNING}

Read = Callable[[], list[Rollout]]  # the production rollouts, newest first
Contains = Callable[[str, str], bool]  # (a commit, one that may be in its history)


def reader(cfg: Config) -> Read | None:
    """The rollouts of the last environment in `[deploy] order` (production), every instance's, newest first; None
    when the project declares no deploy (it ships nothing). Raises what the record raises when it cannot be read."""
    deploy = cfg.deploy
    if not deploy.declared or not deploy.environments:
        return None
    from ..deploy import inventory, records

    record = records.RECORDS[deploy.record]
    production = deploy.environments[-1].name

    def read() -> list[Rollout]:
        found = [r for inst in inventory.instances(deploy, cfg.root, record, production)
                 for r in record.rollouts(cfg.root, inst.record_name, through_previous)]
        return sorted(found, key=lambda r: r.started, reverse=True)
    return read


def carrying(rollouts: list[Rollout], sha: str, contains: Contains) -> Rollout | None:
    """The first rollout, oldest first, whose release has `sha` in its history. A release not known here is skipped."""
    for r in sorted(rollouts, key=lambda r: r.started):
        try:
            if r.version and contains(r.version, sha):
                return r
        except Exception:  # noqa: BLE001 — a release this checkout has not got is no answer about this one
            continue
    return None


def state(rollout: Rollout | None) -> str:
    return OUTCOMES.get(rollout.outcome, RUNNING) if rollout else WAITING


def newest_failed(rollouts: list[Rollout]) -> Rollout | None:
    """The newest finished rollout, when it failed: production is not where the last change meant it to be."""
    done = next((r for r in sorted(rollouts, key=lambda r: r.started, reverse=True) if r.outcome != "running"), None)
    return done if done and state(done) == FAILED else None

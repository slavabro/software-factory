"""CI control for every project the engine serves that declares `[ci]` (sfactory/ci/control.py): route each by its
order and re-run what is stuck. One project's failure never stops the others."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

from temporalio import activity

from engine.factory import ci
from engine.models import CiControlResult
from engine.schedules import fetch_default, read_committed
from engine import settings as settings_mod
from engine.settings import EngineSettings


def declared(root: Path) -> tuple[str, bool]:
    """(project name, whether its default branch declares [ci], fetched first so a [ci] merged a minute ago is
    steered now): only those are steered; every project is shown. A project whose setup can't be read is left alone
    (its page says why)."""
    if root.is_dir():
        fetch_default(root)
    repo = read_committed(root)
    return repo.project, repo.problem is None and bool(repo.cfg.ci.declared)


class CiActivities:
    """`load` reads engine.toml at each tick: a repo added or removed after the worker started (`factory engine repo
    add`, the Desk) is steered from the next minute, without a restart."""

    def __init__(self, load: Callable[[], EngineSettings] = settings_mod.load) -> None:
        self.load = load

    @activity.defn(name="ci_control")
    async def ci_control(self) -> CiControlResult:
        def run_all() -> CiControlResult:
            out = CiControlResult()
            for root in self.load().repo_paths():
                name, steered = declared(root)
                if not steered:
                    continue
                try:
                    said = ci.tick(root, who="control")
                except Exception as e:  # noqa: BLE001 — said, and tried again next minute
                    out.failed[name] = str(e)[:300]
                    activity.logger.warning(f"ci control {name}: {e}")
                    continue
                if said:
                    out.said[name] = said
                    for line in said:
                        activity.logger.info(f"ci control {name}: {line}")
            return out

        return await asyncio.to_thread(run_all)

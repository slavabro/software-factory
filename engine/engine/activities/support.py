"""Activities of SupportSignal: a signal into its project's case log, then a sweep of that project (engine/support).

    support_take   the event read as a signal by the project's merged `[support]`, and written; safe twice: the log
                   keeps each signal's id; `behind` when that config needs a newer engine build, its wait
                   recorded first (engine/behind.py)
    support_sweep  one look at the project's cases; safe twice: a woken case is leased, and a run starts once per key
"""

from __future__ import annotations

import asyncio
import datetime as dt
from pathlib import Path

from temporalio import activity
from temporalio.client import Client
from temporalio.exceptions import ApplicationError

from engine import behind
from engine.factory import config, install
from engine.models import BEHIND, SignalInput, SweepInput
from engine.settings import EngineSettings
from engine.support import catalog, service


class SupportActivities:
    def __init__(self, client: Client, settings: EngineSettings) -> None:
        self.client, self.settings = client, settings

    @activity.defn(name="support_take")
    async def support_take(self, inp: SignalInput) -> str:
        """What became of the signal, in a word. A locked log is tried again; a repo ahead of this build is `behind`,
        which the workflow takes to the next build; a config that this build refuses fails at once, and trouble reading it
        (git, the disk) is tried again. Settings that read but have a
        problem (an unknown operation id) still record the signal: none is lost while they are mended."""
        me = activity.info().workflow_id or ""
        work = f"support\n{me}"  # each signal waits on its own: none is another's

        def go() -> str:
            root = Path(inp.repo)
            try:
                support = config.load_committed(root).support
                wrong = catalog.problems(support) if support.enabled else []
            except Exception as e:  # noqa: BLE001 — the reader's own words
                if install.newer_reads(root, f"origin/{config.default_branch(root)}"):
                    activity.logger.info("the repo is ahead of this engine build: %s", str(e)[:300])
                    behind.wait(self.settings, work, me, lambda _: True)
                    return BEHIND
                if isinstance(e, ValueError):  # the config itself (its TOML, a refused key): a retry cannot change it
                    raise ApplicationError(str(e)[:500], non_retryable=True) from e
                raise  # passing trouble (git, the disk): tried again
            behind.went_on(self.settings, work, me)
            if wrong:  # still recorded: the sweep acts on no case while the settings have a problem
                activity.logger.warning("support settings have problems: %s", "; ".join(wrong)[:500])
            got = service.signal_of(support, inp.event, inp.data, inp.id, dt.datetime.fromisoformat(inp.at))
            if got is None:
                return "not a signal here"
            _, what = service.case_log(self.settings).take(inp.project, got, service.now(), catalog.policy(support))
            return str(what)

        return await asyncio.to_thread(go)

    @activity.defn(name="support_sweep")
    async def support_sweep(self, inp: SweepInput) -> list[str]:
        return await service.sweep(self.client, self.settings, Path(inp.repo), service.now())

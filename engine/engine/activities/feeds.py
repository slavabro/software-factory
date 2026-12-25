"""The feed's activity (engine/workflows/feed.py): one read of one feed, whatever it keeps (engine/feeds.py: its kind
says how), then the events it fires started (the flows that follow `task.created`, `task.done`, …).

A read that fails leaves what it keeps as it was, with why and when (a page shows its age and the reason); it is
never retried in a storm: the next pull tries again. The first read of a project's tasks fires nothing (everything
would be "created"). The source is the record: a full read (reconcile) also drops what it no longer has.
"""

from __future__ import annotations

from collections.abc import Callable

from temporalio import activity
from temporalio.client import Client

from engine import settings as settings_mod
from engine.activities.flows import emit
from engine.models import FeedResult, FeedState
from engine.readings import Readings
from engine.settings import EngineSettings


class FeedActivities:
    def __init__(self, client: Client, settings: EngineSettings,
                 load: Callable[[], EngineSettings] = settings_mod.load) -> None:
        self.client, self.settings, self.load = client, settings, load
        self.readings = Readings(background=False)  # kept between reads: each refreshed by its own reader (delivery's)

    @activity.defn(name="feed_read")
    async def feed_read(self, state: FeedState) -> FeedResult:
        from engine import feeds  # the kinds import the activities package: imported here, not at module load

        kind = feeds.kinds().get(state.ref.kind)
        if kind is None:  # a feed of a kind this build does not know (an older run): said, never raised
            return FeedResult(ok=False, message=f"this build has no feed kind {state.ref.kind!r}")
        settings = self.load()  # a repo added or a policy merged applies from this read
        if not state.reconciled_at:
            self.readings.stale()  # a full read: everything it keeps is read again
        for name, subject in state.stale:  # what pushed events said changed: kept values are behind them
            self.readings.stale(name, subject)
        result, events = await kind.read(feeds.Context(self.client, settings, self.readings), state.ref,
                                         not state.reconciled_at)
        for event in events:
            await emit(self.client, settings, event)
        return result

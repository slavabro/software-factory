"""FeedWorkflow: keeps one source's copy current (docs/designs/platform.md §5, "Feeds"; D-43). An entity workflow,
`feed/<subject>/<kind>` (engine/feeds.py: a project's tasks, delivery's reads), kept running by `feeds.ensure` like the
schedules; what it reads is its kind's (engine/feedkinds.py):

    loop: feed_read (what changed since the cursor; everything when a reconcile is due) → wait for the earlier of
          a push (the `poke` signal: the webhook route (hooks.py), a task step's own write, `factory task sync`) or the pull
          interval → … ; continue as new when Temporal suggests it (the history grows long), so it stays small

`configure` brings new intervals to a running feed; `reconcile` asks for a full read now; `stale` names the readings a
pushed event changed, which the next read reads again (a full read reads everything again). A read that fails is said
(`status`) and the next turn tries again: the feed never ends on its own. `recorded` (an Update, engine/recorded.py)
answers once the read that follows what it was told (its start, a `poke` or `reconcile`) has ended.

It is the engine's own upkeep (engine/workflows/__init__.py, UPKEEP), Pinned like every workflow, and moves to a new
build by continuing as new: at a deploy `move` (ops.move_upkeep) ends the run after the read in flight, and the next
run starts on the current build, its history never replayed by other code.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import VersioningBehavior
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from factory_runtime.process import STEP_RETRY
    from engine.models import FeedRef, FeedResult, FeedState

MOVE = "move"  # the signal that moves it to the current build


@workflow.defn(name="FeedWorkflow", versioning_behavior=VersioningBehavior.PINNED)
class FeedWorkflow:
    @workflow.init
    def __init__(self, state: FeedState) -> None:
        self.ref = state.ref
        self.poked = False
        self.full = False
        self.stale: list[list[str]] = list(state.stale)  # [reading kind, subject] pushed events said changed
        self.moving = False
        self.last: FeedResult | None = None
        self.read_at: float | None = None  # workflow time (epoch s) of the last read that ended
        self.changed_at: float | None = None  # ... and of the last that found a change
        self.told = 0  # what `recorded` answers by: the pokes told, and how many of them the last read that ended
        self.read_after: int | None = None  # began after (None: none has ended yet)
        self.ending = False  # it goes on as new: a poke it has not read is the next run's first read

    @workflow.signal
    def poke(self) -> None:
        self.poked = True
        self.told += 1

    @workflow.signal(name="stale")
    def told_stale(self, names: list[list[str]]) -> None:
        """A pushed event: the readings it changed, read again by the next read (`poke` follows it)."""
        self.stale += [n for n in names if n not in self.stale]

    @workflow.signal
    def reconcile(self) -> None:
        self.full = self.poked = True
        self.told += 1

    @workflow.update(name="recorded")
    async def recorded(self) -> bool:
        """True once a read that began after everything it was told so far has ended; False when the run goes on as
        new first (the next run reads at once): sent, not yet seen. Its own reads decide it, never a time."""
        told = self.told
        await workflow.wait_condition(lambda: self._read_after(told) or self.ending)
        return self._read_after(told)

    def _read_after(self, told: int) -> bool:
        return self.read_after is not None and self.read_after >= told

    @workflow.signal
    def configure(self, ref: FeedRef) -> None:
        self.ref = ref

    @workflow.signal(name=MOVE)
    def move(self) -> None:
        self.moving = True

    @workflow.query
    def status(self) -> dict[str, object]:
        last = self.last
        return {"kind": self.ref.kind, "pull_seconds": self.ref.pull_seconds,
                "reconcile_seconds": self.ref.reconcile_seconds, "ok": last.ok if last else None,
                "changed": last.changed if last else 0, "message": last.message if last else "",
                "verdict": last.verdict if last else "",
                "read_at": self.read_at, "changed_at": self.changed_at}

    @workflow.run
    async def run(self, state: FeedState) -> None:
        reconciled = state.reconciled_at
        while not workflow.info().is_continue_as_new_suggested():
            now = workflow.time()
            full = self.full or not reconciled or now - reconciled >= self.ref.reconcile_seconds
            self.poked = self.full = False
            stale, self.stale = self.stale, []
            reading_after = self.told
            try:
                self.last = await workflow.execute_activity(
                    "feed_read", FeedState(ref=self.ref, reconciled_at=0.0 if full else reconciled, stale=stale),
                    result_type=FeedResult,
                    retry_policy=STEP_RETRY,
                    summary="read everything" if full else "read what changed")
            except ActivityError as e:  # e.g. a config this build can't read: said, and tried again next turn
                self.last = FeedResult(ok=False, message=str(e.cause or e))
                self.stale += [n for n in stale if n not in self.stale]  # still stale: the next read reads them
            self.read_at = workflow.time()
            self.read_after = reading_after
            if self.last.ok and self.last.changed:
                self.changed_at = self.read_at
            if full and self.last.ok:
                reconciled = now
            try:
                await workflow.wait_condition(lambda: self.poked or self.moving,
                                              timeout=timedelta(seconds=self.ref.pull_seconds))
            except asyncio.TimeoutError:
                pass
            if self.moving:
                break
        # The next run's first task goes to the current build (and is pinned there): how a feed moves to a new build.
        # A full read asked for (`reconcile`) and not yet done goes with it, and so do the readings still stale; every
        # `recorded` asked is answered first.
        self.ending = True
        await workflow.wait_condition(workflow.all_handlers_finished)
        workflow.continue_as_new(FeedState(ref=self.ref, reconciled_at=0.0 if self.full else reconciled,
                                           stale=self.stale),
                                 initial_versioning_behavior=workflow.ContinueAsNewVersioningBehavior.AUTO_UPGRADE)

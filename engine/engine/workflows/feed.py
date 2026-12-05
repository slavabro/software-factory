"""FeedWorkflow: keeps one project's tasks' projection current from its tracker (docs/designs/backlog.md §6;
platform.md §5, "Feeds"). An entity workflow, `feed/<project>/tasks`, one per project with a tracker, kept running
by `backlog.ensure_feeds` like the schedules:

    loop: feed_read (what changed since the cursor; everything when a reconcile is due) → wait for the earlier of
          a push (the `poke` signal: the webhook route, a task step's own write, `factory task sync`) or the pull
          interval → … ; continue as new every TURNS reads, so its history stays small

`configure` brings new intervals to a running feed; `reconcile` asks for a full read now. It moves to the current
build at its next task (auto-upgrade), so a deploy never waits for it to drain.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior

with workflow.unsafe.imports_passed_through():
    from engine.models import FeedRef, FeedResult, FeedState

TURNS = 300  # reads before it continues as new
READ = timedelta(minutes=5)


@workflow.defn(name="FeedWorkflow", versioning_behavior=VersioningBehavior.AUTO_UPGRADE)
class FeedWorkflow:
    @workflow.init
    def __init__(self, state: FeedState) -> None:
        self.ref = state.ref
        self.poked = False
        self.full = False
        self.last: FeedResult | None = None

    @workflow.signal
    def poke(self) -> None:
        self.poked = True

    @workflow.signal
    def reconcile(self) -> None:
        self.full = self.poked = True

    @workflow.signal
    def configure(self, ref: FeedRef) -> None:
        self.ref = ref

    @workflow.query
    def status(self) -> dict[str, object]:
        last = self.last
        return {"pull_seconds": self.ref.pull_seconds, "reconcile_seconds": self.ref.reconcile_seconds,
                "ok": last.ok if last else None, "changed": last.changed if last else 0,
                "message": last.message if last else ""}

    @workflow.run
    async def run(self, state: FeedState) -> None:
        reconciled = state.reconciled_at
        for _ in range(TURNS):
            now = workflow.time()
            full = self.full or not reconciled or now - reconciled >= self.ref.reconcile_seconds
            self.poked = self.full = False
            self.last = await workflow.execute_activity(
                "feed_read", FeedState(ref=self.ref, reconciled_at=0.0 if full else reconciled), result_type=FeedResult,
                start_to_close_timeout=READ, retry_policy=RetryPolicy(maximum_attempts=2),
                summary="read everything" if full else "read what changed")
            if full and self.last.ok:
                reconciled = now
            try:
                await workflow.wait_condition(lambda: self.poked, timeout=timedelta(seconds=self.ref.pull_seconds))
            except asyncio.TimeoutError:
                pass
        workflow.continue_as_new(FeedState(ref=self.ref, reconciled_at=reconciled))

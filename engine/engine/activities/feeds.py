"""The feed's activity (engine/workflows/feed.py): read a project's tracker into its tasks' projection, then start
the flows that follow what moved (`task.created`, `task.started`, `task.done`, …).

A read that fails leaves the projection as it was, with why and when (the board shows its age and the reason); it is
never retried in a storm: the next pull tries again. The first read of a project fires nothing (everything would be
"created"). The tracker is the record: a full read (reconcile) also drops what it no longer has.
"""

from __future__ import annotations

import asyncio

from temporalio import activity
from temporalio.client import Client

from engine.activities.flows import emit, merged
from engine.factory import tasks_port, tasks_settings, tasks_store
from engine.models import EmitInput, FeedResult, FeedState, FlowRef
from engine.settings import EngineSettings

MAX_EVENTS = 50  # events one read fires; more is a bulk change (a move job), which flows don't follow one by one


class FeedActivities:
    def __init__(self, client: Client, settings: EngineSettings) -> None:
        self.client = client
        self.settings = settings

    @activity.defn(name="feed_read")
    async def feed_read(self, state: FeedState) -> FeedResult:
        ref = state.ref
        full = not state.reconciled_at

        def read() -> tuple[FeedResult, list[tuple[str, str]]]:
            with merged(FlowRef(repo=ref.repo, project_id=ref.project_id, process="")) as project:
                try:
                    settings = tasks_settings.load(project.cfg)
                except tasks_settings.SettingsError as e:
                    return FeedResult(ok=False, message=str(e)), []
                if settings is None:
                    return FeedResult(ok=False, message="no tasks.toml on the default branch: no tracker"), []
                root = project.cfg.root
            store = tasks_store.TaskStore()
            where = settings.tracker_kind
            try:
                tracker = tasks_port.open_tracker(settings, root, ref.project_id)
                where = tracker.where()
                feed = store.feed(ref.project_id)
                first = feed is None or not feed.read_at
                if feed is not None and feed.source != where:  # another tracker now: start the copy again
                    store.forget(ref.project_id)
                    first, feed = True, None
                if full or first or "changes" not in tracker.can or not (feed and feed.cursor):
                    found, cursor = tracker.changes("") if "changes" in tracker.can else (tracker.tasks(), "")
                    moved = store.apply(ref.project_id, where, found, cursor, full=True, buckets=tracker.buckets())
                else:
                    found, cursor = tracker.changes(feed.cursor)
                    moved = store.apply(ref.project_id, where, found, cursor)
            except tasks_port.TrackerError as e:
                store.failed(ref.project_id, where, str(e))
                return FeedResult(ok=False, message=str(e)), []
            events = [] if first else [(m.event, m.task.key) for m in moved if m.event][:MAX_EVENTS]
            return FeedResult(ok=True, changed=len(moved), events=[e for e, _ in events],
                              message=f"{len(found)} read, {len(moved)} changed"), events

        result, events = await asyncio.to_thread(read)
        for event, key in events:
            await emit(self.client, self.settings, EmitInput(event=event, repo=ref.repo, data={"task": key}))
        return result

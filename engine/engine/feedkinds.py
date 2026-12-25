"""The kinds of feed (engine/feeds.py): each is declared here, once, with what it keeps current and which webhook
events concern it. A new one is one `register(Kind(...))`.

- **tasks**: a project's tracker, read into the tasks' projection, firing `task.*` events for the flows that follow
  them (docs/designs/backlog.md §6). One per project that keeps its tasks in a tracker.
- **delivery**: what ships next into every product's environments, and the production events seen meanwhile
  (engine/delivery.py, engine/watch.py). One for the machine; the product's merge, CI and deployment events push it.
- **support**: a project's support cases (engine/support): each read is one sweep. One per project with support on, or
  with a support question still open.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from engine import backlog, delivery, ops, schedules, watch
from engine.activities.flows import merged, repo_refs
from engine.factory import config, deploy_releases, enginedeploy, enginesource, install, tasks_port, tasks_settings, tasks_store
from engine.feeds import Context, Kind, Subject, register
from engine.models import MACHINE, EmitInput, FeedRef, FeedResult, FlowRef
from engine.settings import EngineSettings
from engine.support import service as support_service

MAX_EVENTS = 50  # events one read fires; more is a bulk change (a move job), which flows don't follow one by one


def _served(settings: EngineSettings) -> dict[str, str]:
    """Each repo the engine serves by its project id, lowercased (a webhook names its repo as GitHub does)."""
    return {name.lower(): name for _, name in repo_refs(settings)}


# ---- tasks ---------------------------------------------------------------------------------------------------------

async def _tasks_subjects(settings: EngineSettings) -> list[Subject]:
    def found() -> list[Subject]:
        return [Subject(project_id, str(root)) for root, project_id in repo_refs(settings)
                if backlog.has_tracker(settings, project_id)]
    return await asyncio.to_thread(found)


async def _tasks_read(ctx: Context, ref: FeedRef, full_read: bool) -> tuple[FeedResult, list[EmitInput]]:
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
            if full_read or first or "changes" not in tracker.can or not (feed and feed.cursor):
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
    return result, [EmitInput(event=event, repo=ref.repo, data={"task": key}) for event, key in events]


def _tasks_hook(settings: EngineSettings, event: str, payload: dict[str, Any]) -> list[str]:
    """GitHub: an issue, its comments and its labels are a GitHub Issues tracker's changes: the project's tasks are read."""
    if event not in ("issues", "issue_comment", "label"):
        return []
    name = str((payload.get("repository") or {}).get("full_name", "")).lower()
    served = _served(settings)
    return [served[name]] if name in served else []


register(Kind("tasks", "a project's tasks, from its tracker", pull=60, reconcile=3600, subjects=_tasks_subjects,
              read=_tasks_read, hooks={"github": _tasks_hook}))


# ---- delivery ------------------------------------------------------------------------------------------------------

async def _delivery_subjects(settings: EngineSettings) -> list[Subject]:
    """The machine's, while some project's [deploy] takes requests or some flow listens for a production event (and
    while a repo can't be read: it may be one of them)."""
    want = await asyncio.to_thread(schedules.desired, settings)
    return [Subject(MACHINE)] if want.delivery or want.unreadable else []


LOOK_BACK = 10  # merges looked at for the newest that passed CI when the engine is behind


def rescue(settings: EngineSettings) -> list[str]:
    """A repo merged ahead of the engine is one delivery can't read: this build refuses its config (a key it predates), so
    it can't tell what to ship, though the deploy source's code can. That is the one thing delivery can't do alone, and
    waiting for a person would stop the engine updating itself at every new setting. So the engine's own release goes out
    here (after fetching the source, since a source that predates the key cannot tell "ahead" from "wrong"): the deploy source's newest commit whose checks all passed (the repo's own CI gate can't be read by this
    build), once per commit, never back, never while a deploy runs. Anything else (a fetch that fails, CI still running,
    a commit already tried) is left for the next read or for a person: said by the Desk's "engine is older" finding."""
    if not schedules.desired(settings).unreadable:
        return []  # every repo reads: none is ahead of the engine, and nothing is fetched for nothing
    try:
        source = install.deploy_source()
        source.refresh()  # a repo refused because it is ahead is only seen as such by a source that has the newer code
    except enginesource.SourceError:
        return []
    want = schedules.desired(settings)  # judged again against what the source has now (a read is kept per source commit)
    behind = sorted(project for project, problem in want.unreadable.values() if problem.kind == schedules.BEHIND)
    if not behind:
        return []  # refused by the source's code too: the repo's own mistake, said by the Desk's finding
    head, build = source.head(), install.current_build()
    running = install.build_commit(build) if build else None
    if head is None or head == running:
        return []
    try:
        passed = next((r.version for r in deploy_releases.merges(source.root, source.branch(), deploy_releases.Policy(),
                                                                    LOOK_BACK)
                       if r.ci == deploy_releases.PASSED), None)
    except Exception:  # noqa: BLE001 — GitHub unreachable or `gh` missing: the next read tries again
        return []
    if passed is None or passed == running or any(d.commit == passed for d in enginedeploy.recent(settings.state, 50)):
        return []  # nothing passed yet, nothing newer, or this one was tried (and a person decides what comes of it)
    if running and enginesource.git(source.root, "merge-base", "--is-ancestor", running, passed).returncode:
        return []  # never back: the running commit is not in its history (a rewritten history, an unmerged branch)
    try:
        run = enginedeploy.start(settings.state, passed)
    except enginedeploy.DeployError:
        return []  # a deploy is running, or the source can't place it: the next read looks again
    ops.log_action(settings, "engine", "deploy", str(run.meta.get("source", "")), run.meta.get("commit"), passed)
    return [f"{', '.join(behind)} is ahead of the engine: deploying {passed[:7]} ({run.deploy_id})"]


async def _delivery_read(ctx: Context, ref: FeedRef, full_read: bool) -> tuple[FeedResult, list[EmitInput]]:
    """Each environment whose next release ships by itself starts its rollout, then production's changes are sent as
    events (watch.py). A pull, a push and a full read are the same read: what each product is now. A product ahead of
    the engine is shipped to it first (`rescue`)."""
    said = await asyncio.to_thread(rescue, ctx.settings)
    said += await delivery.deliver(ctx.client, ctx.settings, ctx.readings)
    said += await watch.watch(ctx.client, ctx.settings, ctx.readings)
    return FeedResult(ok=True, changed=len(said), message="; ".join(said[:3])), []


DELIVERY_PUSH = ("push", "check_suite", "workflow_run", "deployment_status", "status")


def _delivery_hook(settings: EngineSettings, event: str, payload: dict[str, Any]) -> list[str]:
    """GitHub: a merge to a served repo's default branch, a CI run or check suite that finished, a deployment's status:
    each can make a release shippable or tell how a rollout went, so delivery reads now."""
    if event not in DELIVERY_PUSH:
        return []
    repo = payload.get("repository") or {}
    if str(repo.get("full_name", "")).lower() not in _served(settings):
        return []
    if event == "push" and payload.get("ref") != f"refs/heads/{repo.get('default_branch', 'main')}":
        return []
    if event in ("check_suite", "workflow_run") and payload.get("action") != "completed":
        return []
    return [MACHINE]


def _delivery_stale(settings: EngineSettings, event: str, payload: dict[str, Any]) -> list[tuple[str, str]]:
    """What a GitHub event changed of what delivery keeps: a deployment's status, the record's rollouts (what a rollout
    follows, engine/watch.py); a merge or a finished check, what can ship."""
    project = _served(settings).get(str((payload.get("repository") or {}).get("full_name", "")).lower())
    if project is None:
        return []
    if event == "deployment_status":
        return [("deploy.record", project)]
    return [("deploy.releases", project)] if event in DELIVERY_PUSH else []


register(Kind("delivery", "what ships next into each product's environments, and production's changes",
              pull=60, reconcile=3600, subjects=_delivery_subjects, read=_delivery_read,
              hooks={"github": _delivery_hook}, stale={"github": _delivery_stale}))


# ---- support -------------------------------------------------------------------------------------------------------

async def _support_subjects(settings: EngineSettings) -> list[Subject]:
    """Each config is read once: a repo whose config cannot be read is left out here, as every feed and schedule leaves
    it (`repo_refs`; the Desk says why), and never holds back another project's feed."""
    def found() -> list[Subject]:
        out = []
        for root in settings.repo_paths():
            try:
                cfg = config.load_committed(root)
            except Exception:  # noqa: BLE001 — whatever the reader refuses: one repo's trouble is its own
                continue
            if cfg.support.enabled or support_service.questions(cfg.project):
                out.append(Subject(cfg.project, str(root)))
        return out
    return await asyncio.to_thread(found)


async def _support_read(ctx: Context, ref: FeedRef, full_read: bool) -> tuple[FeedResult, list[EmitInput]]:
    said = await support_service.sweep(ctx.client, ctx.settings, Path(ref.repo), support_service.now())
    return FeedResult(ok=True, changed=len(said), message="; ".join(said[:3])), []


register(Kind("support", "a project's support cases", pull=60, reconcile=3600, subjects=_support_subjects,
              read=_support_read))

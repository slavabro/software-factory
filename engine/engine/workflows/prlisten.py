"""PrListen: one project's streams on the pull requests its runs wait on (engine/prlisten.py), `pr-listen/<project>`.

    pr_wanted (the run log's set) → empty: end; else pr_listen (one stream for each, `serve`) → on each `look` (a step
    began or stopped waiting), pr_poke: the running streams read the set again themselves, starting the missing ones
    and stopping the unwanted; once none is left the activity ends, and an empty set ends the workflow

A set whose every stream the forge refused waits for the next `look` that changes it: nothing tries again on a clock,
the poll hears those meanwhile. It is the engine's own upkeep (workflows.UPKEEP): it holds no awake hold and no run
place, so a run waiting on CI never keeps the machine awake; on wake each stream's attach reads what stands. At a
deploy `move` stops its streams and it continues as new onto the current build, whose attach reads catch up."""

from __future__ import annotations

import asyncio

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from engine.models import PrListenInput, PrListenResult
    from engine.workflows.flow import HEARTBEAT_TIMEOUT, STATE, UNTIL_IT_ENDS

LOOK = "look"  # a step of the project began or stopped waiting on a pull request: read the set again
MOVE = "move"  # the signal that moves it to the current build
READ = STATE  # pr_wanted's and pr_poke's time: a run-log read, a poke in the worker
ONCE = RetryPolicy(maximum_attempts=1)  # a failed pass waits for the next look, never a retry on a clock
LONGEST = HEARTBEAT_TIMEOUT + READ  # the longest a moving listener's run stays open: its streams stopping (UPKEEP_LONGEST)


@workflow.defn(name="PrListen", versioning_behavior=VersioningBehavior.PINNED)
class PrListen:
    @workflow.init
    def __init__(self, project: str) -> None:
        self.looks = 0
        self.moving = False
        self.serving: list[str] = []
        self.refused: dict[str, str] = {}

    @workflow.signal(name=LOOK)
    def look(self) -> None:
        self.looks += 1

    @workflow.signal(name=MOVE)
    def move(self) -> None:
        self.moving = True

    @workflow.query
    def status(self) -> dict[str, object]:
        return {"serving": self.serving, "refused": self.refused}

    async def _wanted(self, project: str) -> list[str]:
        got: list[str] = await workflow.execute_activity("pr_wanted", project, result_type=list[str],
                                                         start_to_close_timeout=READ, retry_policy=ONCE,
                                                         summary="what runs wait on")
        return sorted(got)

    async def _poke(self, project: str) -> bool:
        poked: bool = await workflow.execute_activity("pr_poke", project, result_type=bool,
                                                      start_to_close_timeout=READ, retry_policy=ONCE,
                                                      summary="the streams read the set again")
        return poked

    @workflow.run
    async def run(self, project: str) -> None:
        wanted = await self._wanted(project)
        while wanted:
            if self.moving or workflow.info().is_continue_as_new_suggested():
                workflow.continue_as_new(project)
            self.serving, looked = wanted, self.looks
            task = workflow.start_activity(
                "pr_listen", PrListenInput(project=project, urls=wanted), result_type=PrListenResult,
                start_to_close_timeout=UNTIL_IT_ENDS, heartbeat_timeout=HEARTBEAT_TIMEOUT, retry_policy=ONCE,
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                summary="the streams on the pull requests runs wait on")
            restart = False
            while not restart:
                await workflow.wait_condition(lambda: task.done() or self.looks != looked or self.moving)
                if self.moving:
                    break
                if task.done():  # no stream left: none waited on, or the forge refused the rest
                    try:
                        self.refused = task.result().refused
                    except ActivityError:
                        pass  # said in its history: the next look serves the set again
                    if await self._wanted(project) != wanted or not wanted:
                        break
                    await workflow.wait_condition(lambda: self.looks != looked or self.moving)
                    looked = self.looks
                    restart = self.moving or await self._wanted(project) != wanted
                    continue
                looked = self.looks
                if not await self._poke(project):  # its streams run in no worker that hears the poke: start again
                    restart = await self._wanted(project) != wanted
            if not task.done():
                task.cancel()
                try:
                    await task
                except (ActivityError, asyncio.CancelledError):
                    pass  # stopped, as asked: its streams ended with it
            wanted = await self._wanted(project)
        self.serving = []

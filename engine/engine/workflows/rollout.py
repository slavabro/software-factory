"""RolloutWorkflow: a release through one environment, wave by wave (docs/designs/deployments.md §4). Each wave's
instances are asked for the release through their record; the next wave starts only once every instance of this one
runs it and has stayed healthy for the environment's soak time. A wave with an instance whose gate asks waits for a
person's yes (`approve`); the first wave's yes is the person's who started the rollout, when a person did (delivery
control starts the ones no one asked for).

It stops where it is, saying why, when an instance fails to deploy, is paused, no longer runs the release (rolled back
by hand) or doesn't stay healthy: the product's own deployer rolls back what it must (it works while the factory is
down). The factory never deploys: it asks, then reads. Reads are retried until a deadline, so a GitHub blip or the
control plane going down stalls the rollout in a safe state (nothing new is asked) rather than ending it. A request
is asked once: a retried POST could ask twice.

One rollout per environment at a time: its workflow id is `rollout/<project>/<environment>`. Where it is is kept in
its memo (`progress`), which the server answers with no worker (production.rollout_run); the `progress` query says
the same; its result is the same, ended. `recorded` (an Update, engine/recorded.py) answers once it has acted on what
it was told: its plan is read, and a yes to the wave it waits at has moved it on."""

from __future__ import annotations

from datetime import datetime, timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from engine.models import RolloutCheck, RolloutInput, RolloutPlan, RolloutProgress
    from engine.workflows.flow import HEARTBEAT_TIMEOUT, UNTIL_IT_ENDS

POLL = timedelta(seconds=30)
DEPLOY_WITHIN = timedelta(hours=2)  # an instance that hasn't run the release by then: the rollout stops
YES_WITHIN = timedelta(days=7)  # a wave waiting for a person's yes this long: the rollout stops
READ_TIME = timedelta(minutes=2)
READ_RETRY = RetryPolicy()  # Temporal's own backoff, until the read's own deadline (DEPLOY_WITHIN)
ASK_ONCE = RetryPolicy(maximum_attempts=1)


def turn_ended(activity: str, result: object) -> bool:
    """After this activity the rollout has no work in flight (engine/awake.py): it is over, or a wave waits for a
    person's yes."""
    return activity in ("production_done", "production_waits")


class Stop(Exception):
    """The rollout ends here: (outcome, why)."""

    def __init__(self, outcome: str, says: str) -> None:
        super().__init__(says)
        self.outcome, self.says = outcome, says


def _why(e: ActivityError) -> str:
    return str(e.cause) if e.cause is not None else str(e)


def rollout_id(project: str, environment: str) -> str:
    return f"rollout/{project}/{environment}"


@workflow.defn(name="RolloutWorkflow", versioning_behavior=VersioningBehavior.PINNED)
class RolloutWorkflow:
    def __init__(self) -> None:
        self._p = RolloutProgress(version="", by="")
        self._yes = 1  # the highest wave a person said yes to (run sets it from who started it)

    @workflow.query(name="progress")
    def progress(self) -> RolloutProgress:
        return self._p

    @workflow.signal(name="approve")
    def approve(self, wave: int) -> None:
        """A person's yes to wave `wave` (the one it waits at: a yes is never given ahead)."""
        if wave == self._p.wave and self._p.doing == "waiting":
            self._yes = max(self._yes, wave)

    @workflow.update(name="recorded")
    async def recorded(self) -> None:
        """Answers once the start and every yes are acted on: no longer planning, and not at a wave whose yes it has.
        Its own state decides it, never a time."""
        await workflow.wait_condition(lambda: self._p.doing != "planning"
                                      and not (self._p.doing == "waiting" and self._yes >= self._p.wave))

    def _doing(self, what: str, says: str = "") -> None:
        self._p.doing, self._p.since, self._p.says = what, workflow.now().isoformat(), says
        if workflow.patched("rollout-progress-memo"):  # kept by the server: a page reads it with no worker
            workflow.upsert_memo({"progress": self._p})

    @workflow.run
    async def run(self, inp: RolloutInput) -> RolloutProgress:
        self._p = RolloutProgress(version=inp.version, by=inp.by)
        self._yes = inp.yes
        self._doing("planning")
        try:
            await self._roll(inp)
            self._p.outcome = "done"
            says = f"{len(self._p.reached)} instance(s) run {inp.version[:12]}, each healthy for its soak"
        except Stop as stop:
            self._p.outcome, says = stop.outcome, stop.says
        self._doing("ended", says)
        try:
            await workflow.execute_activity(
                "production_done", args=[inp.project, inp.environment, self._p], start_to_close_timeout=READ_TIME,
                retry_policy=ASK_ONCE, summary="log how it ended")
        except ActivityError:
            pass  # the action log is a record of it, not part of it: the result says the same
        await workflow.wait_condition(workflow.all_handlers_finished)  # every `recorded` asked is answered
        return self._p

    async def _roll(self, inp: RolloutInput) -> None:
        try:
            plan: RolloutPlan = await workflow.execute_activity(
                "production_plan", args=[inp.project, inp.environment], result_type=RolloutPlan,
                start_to_close_timeout=READ_TIME, schedule_to_close_timeout=DEPLOY_WITHIN, retry_policy=READ_RETRY,
                summary=f"plan {inp.environment}'s waves")
        except ActivityError as e:
            raise Stop("stopped", f"its plan can't be read: {_why(e)}") from None
        self._p.waves, self._p.soak_minutes = len(plan.waves), plan.soak_minutes
        for n, wave in enumerate(plan.waves, 1):
            self._p.wave = n
            if wave.asks and n > self._yes:
                self._doing("waiting", f"wave {n} ({', '.join(wave.instances)}) waits for your yes")
                if workflow.patched("rollout-says-it-waits"):  # in the action log; the machine is not held for it
                    await workflow.execute_activity(
                        "production_waits", args=[inp.project, inp.environment, self._p], start_to_close_timeout=READ_TIME,
                        retry_policy=ASK_ONCE, summary=f"log that wave {n} waits for a yes")
                if not await self._waited(lambda: self._yes >= n, YES_WITHIN):
                    raise Stop("stopped", f"wave {n} had no yes within {YES_WITHIN.days} days")
            self._doing("asking")
            asked: dict[str, str] = {}
            for key in wave.instances:
                try:
                    asked[key] = await workflow.execute_activity(
                        "production_request", args=[inp.project, key, inp.version, inp.by], result_type=str,
                        start_to_close_timeout=UNTIL_IT_ENDS, heartbeat_timeout=HEARTBEAT_TIMEOUT, retry_policy=ASK_ONCE,
                        summary=f"ask {key} for {inp.version[:7]}")
                except ActivityError as e:
                    raise Stop("stopped", f"wave {n}: {key} couldn't be asked: {_why(e)}") from None
            self._doing("deploying")
            await self._until_deployed(inp, n, asked)
            self._doing("soaking")
            await self._soak(inp, n, asked, plan.soak_minutes)
            self._p.reached += wave.instances

    async def _waited(self, cond: object, within: timedelta) -> bool:
        try:
            await workflow.wait_condition(cond, timeout=within)  # type: ignore[arg-type]
            return True
        except TimeoutError:
            return False

    async def _check(self, inp: RolloutInput, n: int, key: str, rollout: str) -> RolloutCheck:
        try:
            got: RolloutCheck = await workflow.execute_activity(
                "production_check", args=[inp.project, key, rollout], result_type=RolloutCheck,
                start_to_close_timeout=READ_TIME, schedule_to_close_timeout=DEPLOY_WITHIN, retry_policy=READ_RETRY,
                summary=f"read {key}")
        except ActivityError as e:
            raise Stop("stopped", f"wave {n}: {key} can't be read: {_why(e)}") from None
        if got.paused:
            raise Stop("stopped", f"wave {n}: {key} was paused ({got.paused})")
        return got

    async def _until_deployed(self, inp: RolloutInput, n: int, asked: dict[str, str]) -> None:
        deadline = workflow.now() + DEPLOY_WITHIN
        while True:
            checks = {k: await self._check(inp, n, k, rid) for k, rid in asked.items()}
            failed = [k for k, c in checks.items() if c.outcome == "failed"]
            if failed:
                raise Stop("failed", f"wave {n}: {', '.join(failed)} failed to deploy {inp.version[:12]}")
            replaced = [k for k, c in checks.items() if c.outcome == "superseded"]
            if replaced:
                raise Stop("stopped", f"wave {n}: {', '.join(replaced)} got another release before this one ran")
            if all(c.outcome == "deployed" for c in checks.values()):
                return
            if workflow.now() >= deadline:
                waiting = [k for k, c in checks.items() if c.outcome != "deployed"]
                raise Stop("stopped", f"wave {n}: {', '.join(waiting)} did not run {inp.version[:12]} within "
                                      f"{DEPLOY_WITHIN}")
            await workflow.sleep(POLL)

    async def _soak(self, inp: RolloutInput, n: int, asked: dict[str, str], minutes: int) -> None:
        """Every instance healthy (or without a health check) for `minutes` in a row, counted from a healthy read,
        and still running the release."""
        if minutes <= 0:
            return
        soak = timedelta(minutes=minutes)
        deadline = workflow.now() + soak + DEPLOY_WITHIN
        healthy_since: datetime | None = None
        while True:
            checks = {k: await self._check(inp, n, k, rid) for k, rid in asked.items()}
            gone = [k for k, c in checks.items() if c.outcome != "deployed"]
            if gone:
                raise Stop("stopped", f"wave {n}: {', '.join(gone)} no longer runs {inp.version[:12]} (rolled back?)")
            unwell = {k: c.health for k, c in checks.items() if c.health not in ("healthy", "unchecked")}
            if unwell:
                healthy_since = None  # the soak starts again from the next healthy read
            elif healthy_since is None:
                healthy_since = workflow.now()
            if healthy_since is not None and workflow.now() - healthy_since >= soak:
                return
            if workflow.now() >= deadline:
                which = ", ".join(f"{k} {h}" for k, h in unwell.items())
                if unwell and all(h == "unknown" for h in unwell.values()):
                    raise Stop("stopped", f"wave {n}: its health can't be read ({which})")
                raise Stop("stopped", f"wave {n}: did not stay healthy for {minutes} min in a row"
                                      + (f" ({which})" if which else ""))
            await workflow.sleep(POLL)

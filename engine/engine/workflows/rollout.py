"""RolloutWorkflow: a release through one environment, wave by wave (docs/designs/deployments.md §4). Each wave's
instances are asked for the release through their record; the next wave starts only once every instance of this one
runs it and has stayed healthy for the environment's soak time. A wave with an instance whose gate asks waits for a
person's yes (`approve`); the first wave's yes is the person's who started the rollout, when a person did (delivery
control starts the ones no one asked for).

It stops where it is, saying why, when an instance fails to deploy, is paused, no longer runs the release (rolled back
by hand), or falls (degraded or down, as the feed's debounced health holds it) in its soak, which fails it to the
person: the product's own deployer rolls back what it must (it works while the factory is down). The factory never
deploys: it asks, then follows. It reads nothing from the record itself: what the delivery feed holds of each instance
(engine/watch.py `held`), at the start of each wait and at each `look` the feed sends when that changes. No clock of its
own decides anything but the soak's minutes (the environment's policy): a deploy ends when its record reports it, and
until then the rollout says who hasn't reported, since when, and a person stops it. A read that fails is the feed's,
said in its status and tried at its next turn. Its plan (waves, gates, soak) comes in its input, read with the request
(production.rollout_plan), so a started rollout never fails on a read and a plan edited meanwhile doesn't change it. A
request is asked once: a retried POST could ask twice.

Its shape changed with `look` (no poll, no deadline); it is PINNED, so a rollout started on an older build ends there.

One rollout per environment at a time: its workflow id is `rollout/<project>/<environment>`. Where it is is kept in
its memo (`progress`), which the server answers with no worker (production.rollout_run); the `progress` query says
the same; its result is the same, ended. `recorded` (an Update, engine/recorded.py) answers once it has acted on what
it was told: its plan is read, and a yes to the wave it waits at has moved it on."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, VersioningBehavior
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from engine.models import RolloutCheck, RolloutInput, RolloutProgress
    from engine.workflows.flow import HEARTBEAT_TIMEOUT, UNTIL_IT_ENDS

YES_WITHIN = timedelta(days=7)  # a wave waiting for a person's yes this long: the rollout stops
READ_TIME = timedelta(minutes=2)
ASK_ONCE = RetryPolicy(maximum_attempts=1)
FALLEN = ("degraded", "down")  # a debounced health that fails a soak (watch.py WORSE)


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
        self._looks = 0  # how many times the delivery feed said what this rollout reads changed

    @workflow.query(name="progress")
    def progress(self) -> RolloutProgress:
        return self._p

    @workflow.signal(name="approve")
    def approve(self, wave: int) -> None:
        """A person's yes to wave `wave` (the one it waits at: a yes is never given ahead)."""
        if wave == self._p.wave and self._p.doing == "waiting":
            self._yes = max(self._yes, wave)

    @workflow.signal(name="look")
    def look(self) -> None:
        """The delivery feed: what this rollout reads of its instances changed (watch.py)."""
        self._looks += 1

    async def _looked(self, seen: int, within: timedelta | None = None) -> None:
        """Until a look after `seen` (or `within` has passed)."""
        try:
            await workflow.wait_condition(lambda: self._looks > seen, timeout=within)
        except TimeoutError:
            pass

    @workflow.update(name="recorded")
    async def recorded(self) -> None:
        """Answers once the start and every yes are acted on: no longer planning, and not at a wave whose yes it has.
        Its own state decides it, never a time."""
        await workflow.wait_condition(lambda: self._p.doing != "planning"
                                      and not (self._p.doing == "waiting" and self._yes >= self._p.wave))

    def _doing(self, what: str, says: str = "") -> None:
        self._p.doing, self._p.since = what, workflow.now().isoformat()
        self._say(says, always=True)

    def _say(self, says: str, always: bool = False) -> None:
        """What it waits for, kept by the server when it changed: a page reads it with no worker."""
        if says == self._p.says and not always:
            return
        self._p.says = says
        if workflow.patched("rollout-progress-memo"):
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
        plan = inp.plan  # read with the request: fixed for this rollout's life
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
            self._p.asked = dict(asked)  # the feed reads these by id when its listing no longer holds them
            self._doing("deploying")
            await self._until_deployed(inp, n, asked)
            self._doing("soaking")
            await self._soak(inp, n, asked, plan.soak_minutes)
            self._p.reached += wave.instances
            self._p.asked = {}

    async def _waited(self, cond: object, within: timedelta) -> bool:
        try:
            await workflow.wait_condition(cond, timeout=within)  # type: ignore[arg-type]
            return True
        except TimeoutError:
            return False

    async def _held(self, inp: RolloutInput, n: int, asked: dict[str, str]) -> dict[str, RolloutCheck]:
        """What the feed holds of each asked instance (a local read: the engine's own state)."""
        checks: dict[str, RolloutCheck] = {}
        for key, rollout in asked.items():
            got: RolloutCheck = await workflow.execute_activity(
                "production_held", args=[inp.project, key, rollout], result_type=RolloutCheck,
                start_to_close_timeout=READ_TIME, summary=f"read what is held of {key}")
            if got.paused:
                raise Stop("stopped", f"wave {n}: {key} was paused ({got.paused})")
            checks[key] = got
        return checks

    async def _until_deployed(self, inp: RolloutInput, n: int, asked: dict[str, str]) -> None:
        since = workflow.now()
        while True:
            seen = self._looks
            checks = await self._held(inp, n, asked)
            failed = [k for k, c in checks.items() if c.outcome == "failed"]
            if failed:
                raise Stop("failed", f"wave {n}: {', '.join(failed)} failed to deploy {inp.version[:12]}")
            replaced = [k for k, c in checks.items() if c.outcome == "superseded"]
            if replaced:
                raise Stop("stopped", f"wave {n}: {', '.join(replaced)} got another release before this one ran")
            if all(c.outcome == "deployed" for c in checks.values()):
                return
            waiting = [k for k, c in checks.items() if c.outcome != "deployed"]
            self._say(f"{', '.join(waiting)} {'hasn' if len(waiting) == 1 else 'haven'}'t reported "
                      f"{inp.version[:12]} yet (asked {since:%Y-%m-%d %H:%M} UTC)")
            await self._looked(seen)

    async def _soak(self, inp: RolloutInput, n: int, asked: dict[str, str], minutes: int) -> None:
        """`minutes` (the environment's policy) with every instance still running the release and none fallen
        (degraded or down, as the feed's debounced health holds it): a fall fails the rollout to the person, at once."""
        if minutes <= 0:
            return
        end = workflow.now() + timedelta(minutes=minutes)
        while True:
            seen = self._looks
            checks = await self._held(inp, n, asked)
            gone = [k for k, c in checks.items() if c.outcome != "deployed"]
            if gone:
                raise Stop("stopped", f"wave {n}: {', '.join(gone)} no longer runs {inp.version[:12]} (rolled back?)")
            fallen = [f"{k} is {c.health}" for k, c in checks.items() if c.health in FALLEN]
            if fallen:
                raise Stop("failed", f"wave {n}: {', '.join(fallen)} in its soak")
            if workflow.now() >= end:
                return
            await self._looked(seen, end - workflow.now())

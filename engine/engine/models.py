"""Every input and output that crosses a workflow, activity or message boundary: one Pydantic model per call.
Pure (no I/O), so workflows import it through the sandbox as a passthrough module."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

Reason = Literal["schedule", "ci_red", "deploy_failed", "incident", "merged", "decision", "manual"]
Outcome = Literal["done", "failed", "interrupted", "skipped"]
SEEN_LIMIT = 200  # event ids a team remembers for dedupe


class Wake(BaseModel):
    reason: Reason
    event_id: str
    details: dict[str, str] = Field(default_factory=dict)


class TeamRef(BaseModel):
    repo: str  # absolute path of the repo's main checkout
    repo_name: str
    team: str

    @property
    def workflow_id(self) -> str:
        return f"team/{self.repo_name}/{self.team}"

    @property
    def schedule_id(self) -> str:
        return f"schedule/{self.repo_name}/{self.team}"


class TeamInput(BaseModel):
    ref: TeamRef
    pending: list[Wake] = Field(default_factory=list)  # carried across continue-as-new
    seen: list[str] = Field(default_factory=list)
    runs: int = 0


class RunPaths(BaseModel):
    worktree: str
    branch: str
    log: str
    report: str


class ResolveInput(BaseModel):
    ref: TeamRef
    run_id: str
    day: str  # YYYYMMDD, from workflow time


class TeamPlan(BaseModel):
    enabled: bool
    reason: str = ""  # why not enabled
    prompt: str = ""
    budget_minutes: int = 90
    paths: RunPaths | None = None


class BudgetAnswer(BaseModel):
    verdict: Literal["go", "wait", "stop"]
    until: AwareDatetime | None = None  # with "wait"; timezone-aware, so workflow time arithmetic is safe
    reason: str = ""


class StepInput(BaseModel):
    ref: TeamRef
    paths: RunPaths
    prompt: str = ""
    model: str = ""  # a flow step's model (the agent command's [agent] model_args); "" = the agent's default


class StepResult(BaseModel):
    ok: bool
    message: str = ""


class OutcomeInput(BaseModel):
    ref: TeamRef
    run_id: str
    outcome: Outcome
    summary: str
    reasons: list[Reason]
    timed_out: bool = False  # a step timed out: interrupted if a sleep ate into the budget, else failed
    log: str | None = None  # the run's log; a sleep leaves a marker next to it
    budget_minutes: int = 0


class OutcomeResult(BaseModel):
    outcome: Outcome  # as recorded (a timeout across a sleep becomes interrupted)
    consecutive_failures: int
    paused: bool


class TeamResult(BaseModel):
    outcome: Outcome
    summary: str
    reasons: list[Reason] = Field(default_factory=list)  # who woke the run (runs before this field read as none)


class WakeTeamInput(BaseModel):
    ref: TeamRef
    wake: Wake
    bypass_pause: bool = False  # `factory engine run-now`


class WakeTeamResult(BaseModel):
    woken: bool
    reason: str = ""


class TickInput(BaseModel):
    ref: TeamRef


# ---- flows: a project's SDLC process run by the engine (docs/designs/flow-slice.md, sfactory/flow.py) -------------

Trigger = Literal["manual", "schedule", "event", "answer"]


class FlowRef(BaseModel):
    repo: str  # absolute path of the repo's main checkout
    repo_name: str
    process: str

    def team(self) -> TeamRef:
        """The ref the worktree and agent activities take: a flow runs as the pseudo-team `flow-<process>`."""
        return TeamRef(repo=self.repo, repo_name=self.repo_name, team=f"flow-{self.process}")

    @property
    def workflow_prefix(self) -> str:
        return f"flow/{self.repo_name}/{self.process}"

    def schedule_id(self, index: int) -> str:
        """The Temporal Schedule of the flow's `index`-th `schedule:` trigger."""
        return f"schedule/{self.repo_name}/flow-{self.process}-{index}"


class FlowInput(BaseModel):
    ref: FlowRef
    run_id: str = ""  # "" starts a new run; set when an answer continues one
    task: str = ""
    trigger: Trigger = "manual"
    event: str = ""  # the event that started it, with `data`
    data: dict[str, str] = Field(default_factory=dict)
    depth: int = 0  # flows started by events from flows: stops at the catalog's chain_depth
    answer_step: str = ""  # with trigger "answer": the human step answered, and how
    answer: str = ""


class FlowStart(BaseModel):
    ok: bool
    reason: str = ""  # why it didn't start
    run_id: str = ""
    paths: RunPaths | None = None


class FlowNext(BaseModel):
    state: Literal["step", "done"]
    result: str = ""  # with done
    step: str = ""
    kind: str = ""
    how: str = ""  # conversation | subagent | exec | ask | engine
    prompt: str = ""
    model: str = ""
    budget_minutes: int = 30
    paths: RunPaths | None = None


class FlowStepInput(BaseModel):
    ref: FlowRef
    run_id: str
    step: str = ""
    result: str = ""  # an agent step's ok / failed
    outcome: str = ""  # a human step's answer
    timed_out: bool = False  # an agent step's session ran out of time (interrupted when the machine slept through it)


class FlowStepResult(BaseModel):
    ok: bool
    message: str = ""


class FlowResult(BaseModel):
    state: str  # ok, failed, stopped, a human outcome that ended it, waiting, skipped, budget
    run_id: str = ""
    summary: str = ""


class EmitInput(BaseModel):
    event: str
    repo: str = ""  # a repo's path: only its flows; "" = every repo the engine serves
    data: dict[str, str] = Field(default_factory=dict)
    depth: int = 0


class EmitResult(BaseModel):
    started: list[str] = Field(default_factory=list)  # workflow ids
    stopped: str = ""  # why nothing started past the chain depth

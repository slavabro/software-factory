"""The decision's models: what a person is asked, what they answered, and the states in between.

Lifted from FamilyOffice's `common/models/decision_models.py`, byte-compatible: the same field names, defaults and JSON
shapes, because recorded workflow histories and stored rows carry them (docs/designs/decisions-module.md §1). Standard
library and pydantic only. What stays in a product: the origin vocabulary, `DecisionExecutionContext`, the views.

Fields that name a product's domain (`lot_selection`, `specific_lot_ids`, `matter_id`, `memo`) are kept, as they are in
every stored decision, and move to opaque `refs` in a later, additive change (§6).
"""

from pydantic import BaseModel, Field, ConfigDict, model_validator
from dataclasses import dataclass, field
from typing import Any, ClassVar, Dict, List, Literal, Optional
from datetime import datetime
from uuid import UUID, uuid4
from enum import Enum, StrEnum



# =============================================================================
# ENUMS
# =============================================================================


class ExecutionMode(str, Enum):
    """How an action executes after decision approval."""

    EXTERNAL = "external"  # User executes outside, records via signal
    INTERNAL = "internal"  # Workflow executes activity automatically
    APPROVAL_ONLY = "approval_only"  # Approval completes the action


class DecisionActionStatus(str, Enum):
    """Execution status of an action."""

    PENDING = "pending"
    EXECUTED = "executed"
    SKIPPED = "skipped"
    FAILED = "failed"


class DecisionStatus(str, Enum):
    """Decision workflow status."""

    PENDING = "PENDING"  # Waiting for approval signal
    APPROVED = "APPROVED"  # Approved, executing actions
    REJECTED = "REJECTED"  # Rejected by user, workflow complete
    REWORK = "REWORK"  # Sent back for rework
    EXPIRED = "EXPIRED"  # Timed out waiting for approval
    EXECUTED = "EXECUTED"  # All actions processed, workflow complete
    NO_ACTION = "NO_ACTION"  # Nothing to decide — early return
    CANCELLED = "CANCELLED"  # Workflow cancelled before it reached a terminal status
    SUPERSEDED = "SUPERSEDED"  # Replaced by a newer proposal on its topic (`supersede`)
    WITHHELD = "WITHHELD"  # Matched a refusal the principal kept; never raised (task 1.100a)


class RefusalScope(StrEnum):
    """What a reject keeps (task 1.100a). ONCE keeps nothing and is never stored (the column stays NULL)."""

    EXACT = "exact"
    MATCHING = "matching"
    ONCE = "once"


class CompletionMode(str, Enum):
    """How the decision completes after approval."""

    WAIT_ALL = "wait_all"  # Wait for all EXTERNAL actions to be processed
    FLEXIBLE = "flexible"  # Allow early completion via complete() signal
    AUTO = "auto"  # Complete immediately after approval


# The `decision` step's shape in a process file: the keys it must and may have, and the check of its values.
# One owner for the process loader (common/utilities/yaml_utils.py) and the interpreters' step type
# (workflows/interpreters/step_types.py), so a file is validated the same way when it loads and when a run starts.
DECISION_STEP_REQUIRED_KEYS = frozenset({"subject"})
DECISION_STEP_OPTIONAL_KEYS = frozenset(
    {
        "origin",
        "process_name",
        "insight",
        "content",
        "content_type",
        "content_data",
        "timeout_days",
        "completion_mode",
        "notify",
        "topic_key",
    }
)


def check_decision_step(step: Dict[str, Any]) -> List[str]:
    """Problems with a decision step's values (its keys are checked by the engine)."""
    problems = []
    mode = step.get("completion_mode")
    if mode is not None and not isinstance(mode, str):
        problems.append(
            f"`completion_mode:` must be one word (known: {sorted(m.value for m in CompletionMode)})"
        )
    elif mode is not None and mode not in {m.value for m in CompletionMode}:
        problems.append(
            f"unknown `completion_mode: {mode}` (known: {sorted(m.value for m in CompletionMode)})"
        )
    if "content" in step and ("content_type" in step or "content_data" in step):
        problems.append(
            "`content:` (by reference) or `content_type:`/`content_data:` (inline), not both"
        )
    return problems


# =============================================================================
# ACTION MODEL
# =============================================================================


# =============================================================================
# ORIGIN — who raised a decision (one codec: built and read only here)
# =============================================================================



class DecisionAction(BaseModel):
    """
    Generic action within a decision.

    Examples:
        # Trade (external)
        DecisionAction(
            action_type="sell",
            execution_mode=ExecutionMode.EXTERNAL,
            target_type="investment",
            target_id=UUID("..."),
            parameters={"symbol": "AAPL", "quantity": 10},
        )

        # Config change (internal)
        DecisionAction(
            action_type="update_allocation",
            execution_mode=ExecutionMode.INTERNAL,
            target_type="config",
            target_ref="allocations.equities",
            parameters={"new_value": 0.55},
        )
    """

    id: UUID = Field(default_factory=uuid4)
    action_type: str
    execution_mode: ExecutionMode = ExecutionMode.EXTERNAL

    # Generic target
    target_type: str
    target_id: Optional[UUID] = None
    target_ref: Optional[str] = None

    # Display
    display_name: Optional[str] = None
    description: Optional[str] = None

    # Type-specific data
    parameters: Dict[str, Any] = Field(default_factory=dict)

    # Execution tracking
    status: DecisionActionStatus = DecisionActionStatus.PENDING
    execution_result: Optional[Dict[str, Any]] = None
    executed_at: Optional[datetime] = None
    error_message: Optional[str] = None
    skip_reason: Optional[str] = None

    # Future: Tax lot tracking (for 2.12)
    lot_selection: Optional[Literal["fifo", "lifo", "specific"]] = None
    specific_lot_ids: Optional[List[UUID]] = None

    model_config = ConfigDict(use_enum_values=True)


# =============================================================================
# DECISION CONTENT
# =============================================================================


class InternalActionsBatchInput(BaseModel):
    """The one input of execute_batch_internal_actions_activity: the approved INTERNAL actions and the
    decision's origin (workflow state, deterministic)."""

    actions: List[DecisionAction]
    origin: str




class MemoRef(BaseModel):
    """The versioned document a decision presents (decision content `memo`): its id, version and digest. Kept under
    this name and these fields for byte-compatibility with stored decisions."""

    memo_id: UUID
    version: int
    digest: str


class DecisionContent(BaseModel):
    """
    Polymorphic content container.

    The `type` field indicates the content schema. The `data` field contains
    the actual content. For type-safe access, use typed content classes below.
    """

    type: str
    data: Dict[str, Any]


class DecisionOption(BaseModel):
    """One alternative the principal can switch to before approving: a view of a memo alternative that changes
    something (common/memos/decision.memo_decision_content). `choose_option` swaps the decision's actions for its."""

    key: str
    label: str
    actions: List[DecisionAction] = Field(default_factory=list)


class ActionsDecisionContent(BaseModel):
    """
    Content for decisions with a list of actions.

    A decision built from a memo carries `memo` (the version it presents) and its options are the memo's
    alternatives that change something; `chosen_option` names the one whose actions are in `actions`. Decisions not
    yet built from a memo (#306, #307, #308 move them) use `summary` and `metadata`.
    """

    type: Literal["actions"] = "actions"
    actions: List[DecisionAction] = Field(default_factory=list)
    summary: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    options: List[DecisionOption] = Field(default_factory=list)
    chosen_option: Optional[str] = None
    memo: Optional[MemoRef] = None

    def to_decision_content(self) -> DecisionContent:
        """Convert to generic DecisionContent for workflow input."""
        return DecisionContent(
            type=self.type,
            data={
                "actions": [a.model_dump(mode="json") for a in self.actions],
                "summary": self.summary,
                "metadata": self.metadata,
                "options": [o.model_dump(mode="json") for o in self.options],
                "chosen_option": self.chosen_option,
                "memo": self.memo.model_dump(mode="json") if self.memo else None,
            },
        )


class AcknowledgmentContent(BaseModel):
    """Content for approval-only decisions (policy acknowledgment, sign-off)."""

    type: Literal["acknowledgment"] = "acknowledgment"
    document_ref: str
    text: str
    metadata: Dict[str, Any] = Field(default_factory=dict)

    def to_decision_content(self) -> DecisionContent:
        return DecisionContent(type=self.type, data=self.model_dump(mode="json", exclude={"type"}))


# =============================================================================
# DATABASE CRUD MODELS
# =============================================================================


class HumanDecisionCreate(BaseModel):
    """Data for creating a new decision record in the database."""

    id: Optional[UUID] = None  # If None, will be generated
    workflow_id: Optional[str] = None  # Temporal workflow ID for deduplication
    origin: str
    process_name: str
    subject: str
    content: DecisionContent
    insight: str
    topic_key: Optional[str] = None  # one open proposal per topic (1.113c); None = no topic
    # The docket matter it decides (1.121e: MatterWorkflow sets it); None: a decision not on the docket
    matter_id: Optional[UUID] = None
    process_workflow_id: Optional[str] = (
        None  # the process run that raised it (None: started outside a workflow)
    )
    status: DecisionStatus = (
        DecisionStatus.PENDING
    )  # WITHHELD when the first write is already final
    decided_at: Optional[datetime] = None  # set with WITHHELD (the gate reads it)
    withheld_by_id: Optional[UUID] = (
        None  # the rejected decision whose kept refusal withheld this one
    )

    @model_validator(mode="after")
    def _born_pending_or_withheld(self):
        """Mirrors ck_human_decisions_withheld_names_refused."""
        if self.status not in (DecisionStatus.PENDING, DecisionStatus.WITHHELD):
            raise ValueError("a decision is created PENDING or WITHHELD")
        if (self.status == DecisionStatus.WITHHELD) != (self.withheld_by_id is not None):
            raise ValueError("a withheld decision names the refused decision, and only it does")
        return self


class HumanDecisionUpdate(BaseModel):
    """Data for updating an existing decision record."""

    status: Optional[str] = None
    user_comment: Optional[str] = None
    decided_at: Optional[datetime] = None
    executed_at: Optional[datetime] = None
    execution_data: Optional[Dict[str, Any]] = None
    content: Optional[DecisionContent] = None  # For updating action statuses
    # What a reject kept (task 1.100a) — written by the reject's status update only; ONCE is never stored
    kept_refusal: Optional[Literal[RefusalScope.EXACT, RefusalScope.MATCHING]] = None


# =============================================================================
# PYDANTIC MODEL FOR DATABASE ENTITY
# =============================================================================


class HumanDecision(BaseModel):
    """Human-in-the-Loop decision item (Pydantic model for database entity)."""

    id: UUID = Field(default_factory=uuid4, description="Unique decision identifier")
    workflow_id: Optional[str] = Field(None, description="Temporal workflow ID for deduplication")
    origin: str = Field(..., min_length=1, description="Who raised it (see describe_origin)")
    process_name: str = Field(..., min_length=1, description="The process that raised it")
    subject: str = Field(..., min_length=1, description="What the principal is approving")
    content: DecisionContent = Field(..., description="Polymorphic decision content")
    insight: str = Field(..., min_length=1, description="Agent reasoning or summary")
    created_at: Optional[datetime] = Field(None, description="Decision creation timestamp")
    status: str = Field(default="PENDING", description="Current decision status")
    user_comment: Optional[str] = Field(
        None, max_length=1000, description="User comment or feedback"
    )
    decided_at: Optional[datetime] = Field(None, description="Timestamp when decision was made")
    execution_data: Optional[Dict[str, Any]] = Field(None, description="Execution results")
    executed_at: Optional[datetime] = Field(None, description="Timestamp when execution completed")
    topic_key: Optional[str] = Field(
        None, description="Topic with at most one open proposal (a newer one supersedes it)"
    )
    process_workflow_id: Optional[str] = Field(
        None, description="Workflow id of the process run that raised it"
    )
    matter_id: Optional[UUID] = Field(
        default=None,
        description="The docket matter this decision was raised on (1.121a); None for a decision outside the docket",
    )
    # Task 1.100a — a refusal kept on this (rejected) decision, its lift, and a withheld decision's refused one
    kept_refusal: Optional[RefusalScope] = Field(None, description="What its reject kept")
    refusal_lifted_at: Optional[datetime] = Field(None, description="When its refusal was lifted")
    refusal_lifted_by: Optional[str] = Field(None, description="Who lifted its refusal (an origin)")
    withheld_by_id: Optional[UUID] = Field(
        None, description="On a WITHHELD decision: the rejected decision that withheld it"
    )

    model_config = ConfigDict(from_attributes=True)

    @property
    def is_kept_refusal(self) -> bool:
        """A refusal the office enforces now: kept on a reject and not lifted."""
        return self.kept_refusal is not None and self.refusal_lifted_at is None


# =============================================================================
# WORKFLOW INPUT/OUTPUT
# =============================================================================


class DecisionWorkflowInput(BaseModel):
    """Input to start a DecisionWorkflow."""

    origin: str = Field(..., description="Who raised it — built by department_origin() etc.")
    process_name: str = Field(
        ..., min_length=1, description="The process that raised it ('Portfolio Rebalancing')"
    )
    subject: str = Field(
        ...,
        min_length=1,
        description="What the principal is approving, in words ('Rebalance the portfolio') — "
        "the decision's title and the notification's 'For your approval: <subject>'",
    )
    content: DecisionContent
    insight: str

    # Timeouts - use None to get defaults from settings at runtime
    timeout_days: Optional[int] = Field(
        default=None,
        description="Days until auto-expiration (defaults to settings.decision_default_timeout_days)",
    )

    # Completion behavior - use None to get default from settings
    completion_mode: Optional[CompletionMode] = Field(
        default=None,
        description="How the decision completes after approval (defaults to settings.decision_default_completion_mode)",
    )

    # Notification control — default on, YAML steps can opt out with notify: false
    notify: bool = Field(
        default=True,
        description="Send decision notifications (pending, no-action). Set false to suppress.",
    )

    # One open proposal per topic (1.113c): a decision step that sets it first supersedes every PENDING decision on
    # the topic; a topic decision must be persisted (the row is the no-repeat gate's only view of it)
    topic_key: Optional[str] = Field(
        default=None,
        description="Topic of this decision; at most one PENDING decision per topic stays open",
    )

    # The docket matter it decides (1.121e: MatterWorkflow, its parent, sets it); None: not on the docket
    matter_id: Optional[UUID] = None

    # Future: Multi-department approval (for 2.7 CoS Mediator)
    approval_chain_id: Optional[str] = None
    required_approvers: Optional[List[str]] = None

    model_config = ConfigDict(use_enum_values=True)

    def approval_title(self) -> str:
        """The pending-decision notification title: "For your approval: <what is approved>"."""
        return f"For your approval: {self.subject}"


class DecisionWorkflowResult(BaseModel):
    """Result returned when DecisionWorkflow completes."""

    decision_id: str
    status: DecisionStatus
    decided_at: Optional[datetime] = None
    executed_at: Optional[datetime] = None
    execution_summary: Optional[Dict[str, Any]] = None
    user_comment: Optional[str] = None

    model_config = ConfigDict(use_enum_values=True)


class RefusalCheckInput(BaseModel):
    """find_refusal_activity's input: who raised the proposal and what it would do (task 1.100a)."""

    origin: str
    actions: List[DecisionAction]


DecisionStepOutcome = Literal[
    "approved", "rejected", "rework", "expired", "no_action", "superseded", "withheld"
]


@dataclass(frozen=True)
class DecisionStatusSpec:
    """What one status means to readers outside DecisionWorkflow's own state machine (the YAML decision step, the
    decision DAL's "open" filter, the no-repeat gate, the Strategy page's open-proposal words). Readers branch on
    these flags, never on a member (rule 3)."""

    step_outcome: DecisionStepOutcome  # what a YAML `decision` step reports when the child ends in this status
    open: bool = False  # not yet terminal: the topic's open proposal (at most one per topic)
    awaiting_principal: bool = (
        False  # waiting for the verdict — the only status a newer proposal may supersede
    )
    declined: bool = (
        False  # the principal said no: the gate's quiet period after a decline runs from decided_at
    )


# One entry per member, pinned by tests/standalone/test_decision_step_outcomes.py; there is no default. PENDING and
# CANCELLED never come back from a finished DecisionWorkflow (a cancelled one re-raises); their step outcome reads
# "rejected", as the step's old `.get(..., "rejected")` fallback did.
DECISION_STATUSES: Dict[DecisionStatus, DecisionStatusSpec] = {
    DecisionStatus.PENDING: DecisionStatusSpec("rejected", open=True, awaiting_principal=True),
    DecisionStatus.APPROVED: DecisionStatusSpec(
        "approved", open=True
    ),  # actions still being carried out
    DecisionStatus.EXECUTED: DecisionStatusSpec("approved"),  # approved and its actions completed
    DecisionStatus.REJECTED: DecisionStatusSpec("rejected", declined=True),
    DecisionStatus.REWORK: DecisionStatusSpec("rework"),
    DecisionStatus.EXPIRED: DecisionStatusSpec("expired"),
    DecisionStatus.NO_ACTION: DecisionStatusSpec("no_action"),
    DecisionStatus.CANCELLED: DecisionStatusSpec("rejected"),
    DecisionStatus.SUPERSEDED: DecisionStatusSpec("superseded"),
    # Declined on the principal's standing word: the gate's quiet period runs from its decided_at
    DecisionStatus.WITHHELD: DecisionStatusSpec("withheld", declined=True),
}

OPEN_DECISION_STATUSES: frozenset[DecisionStatus] = frozenset(
    status for status, spec in DECISION_STATUSES.items() if spec.open
)


class DecisionStepResult(BaseModel):
    """
    Result for Phase 2 YAML workflow integration.

    When a `decision` step completes in a YAML workflow, this result
    tells the interpreter what happened and how to proceed.
    """

    decision_id: str
    outcome: DecisionStepOutcome
    execution_summary: Optional[Dict[str, Any]] = None
    user_comment: Optional[str] = None


# =============================================================================
# SIGNAL DATA (for workflow.signal handlers)
# Dataclasses are preferred for Temporal signals as they serialize cleanly.
# =============================================================================


@dataclass
class ApprovalSignal:
    """Signal to approve a decision."""

    comment: Optional[str] = None


@dataclass
class RejectionSignal:
    """Signal to reject a decision. `refusal`: what the office keeps from it (task 1.100a). Only the reject panel
    and a confirmed `decide` send a scope; every other caller keeps the default, which keeps nothing."""

    comment: Optional[str] = None
    refusal: RefusalScope = RefusalScope.ONCE


@dataclass
class ReworkSignal:
    """Signal to send decision back for rework."""

    comment: Optional[str] = None
    instructions: Optional[str] = None


@dataclass
class ExecutionRecordSignal:
    """Signal to record execution of an EXTERNAL action."""

    action_id: str
    execution_date: str  # ISO format
    result: Dict[str, Any] = field(default_factory=dict)
    notes: Optional[str] = None


@dataclass
class SkipActionSignal:
    """Signal to skip an action."""

    action_id: str
    reason: Optional[str] = None


@dataclass
class ChooseOptionSignal:
    """Swap a pending decision's actions for one of its options."""

    option_key: str


@dataclass
class SupersedeSignal:
    """Replace a pending decision with a newer one on its topic (`supersede` update; PENDING only)."""

    superseded_by: str  # the new decision's workflow id, for the audit trail


@dataclass
class SupersedeTopicInput:
    """supersede_topic_decision_activity input: every PENDING decision on `topic_key` is superseded by the decision
    `superseded_by` (its workflow id, about to start)."""

    topic_key: str
    superseded_by: str


@dataclass
class CompleteSignal:
    """Signal to mark decision as complete."""

    notes: Optional[str] = None


@dataclass
class BulkExecutionRecordSignal:
    """Signal to record execution of multiple actions at once."""

    executions: List[Dict[str, Any]] = field(default_factory=list)
    # Each dict: {action_id, execution_date, result, notes}


@dataclass
class BulkSkipSignal:
    """Signal to skip multiple actions at once."""

    action_ids: List[str] = field(default_factory=list)
    reason: Optional[str] = None


# =============================================================================
# SIGNAL HISTORY (for audit trail)
# =============================================================================


@dataclass
class SignalHistoryEntry:
    """Record of a signal received by the workflow."""

    signal_type: str
    timestamp: str  # ISO format
    data: Dict[str, Any] = field(default_factory=dict)


# =============================================================================
# QUERY RESPONSES
# =============================================================================


class DecisionStatusResponse(BaseModel):
    """Response for get_status query."""

    decision_id: str
    status: DecisionStatus
    origin: str
    process_name: str
    subject: str
    insight: str
    created_at: datetime
    decided_at: Optional[datetime] = None
    user_comment: Optional[str] = None

    model_config = ConfigDict(use_enum_values=True)


class ActionsStatusResponse(BaseModel):
    """Response for get_actions query."""

    actions: List[DecisionAction]
    summary: Dict[str, int]  # {pending: N, executed: N, skipped: N, failed: N}


# =============================================================================
# WORKFLOW ID HELPER
# =============================================================================


def generate_decision_workflow_id(
    origin: str, process_name: str, unique_id: Optional[str] = None
) -> str:
    """
    Generate a consistent, meaningful decision workflow ID.

    Format: decision-{origin}-{process_name}-{unique_id}

    Args:
        origin: The department/agent creating the decision
        process_name: Name of the process
        unique_id: Optional unique identifier (8-char UUID prefix if not provided)

    Returns:
        Workflow ID string
    """
    uid = unique_id or str(uuid4())[:8]
    # Sanitize for Temporal workflow ID (alphanumeric, hyphens, underscores)
    safe_origin = origin.replace(" ", "_").replace("/", "-")
    safe_process = process_name.replace(" ", "_").replace("/", "-")
    return f"decision-{safe_origin}-{safe_process}-{uid}"


# =============================================================================
# DECISION FROM AN OPERATION
# =============================================================================



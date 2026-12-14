# factory_runtime/decisions/bindings/temporal/workflow.py
# The run loop and every handler are frozen: a decision can wait for weeks and replays on whatever code runs when it
# wakes (docs/designs/decisions-module.md §1, §3). Change nothing here that a recorded history would not replay.
"""
DecisionWorkflow - Temporal workflow for human-in-the-loop decisions.

This workflow:
1. Resolves host-side defaults through an activity (no `settings` reads here)
2. Persists the decision to the database (for querying)
3. Waits for a human verdict (approve / reject / rework) or expiry; while pending, the
   person may swap the actions for one of the decision's options (choose_option)
4. On approval, executes INTERNAL actions via activities
5. For EXTERNAL actions, optionally waits for execution to be recorded
6. Completes when all actions are processed or the user marks it complete

Based on Temporal HITL patterns:
- https://docs.temporal.io/evaluate/use-cases-design-patterns#human-in-the-loop
- https://docs.temporal.io/develop/python/message-passing

Key design decisions:
- Human interactions are workflow *updates*: each has a validator that rejects
  a call the current state does not allow (the caller sees the reason), and
  each returns the post-handler state so callers need no follow-up query
- Signals with the same names remain as thin fire-and-forget aliases for
  callers that cannot wait on a result (signal_workflow_activity, operation
  factories). They share the update handlers' internal methods
- Handlers are idempotent: a repeated call after the state moved on is a no-op
- Async handlers that run activities are serialized by a lock so state changes
  and DB syncs never interleave
- Actions stored as typed List[DecisionAction], not raw dicts
- Signal/update history tracked for audit trail
- Distinct EXPIRED status for timeout vs user rejection; CANCELLED persisted
  when the workflow itself is cancelled
"""

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError, is_cancelled_exception
from datetime import timedelta
from typing import Callable, Optional, Dict, Any, List, Set
from dataclasses import asdict
import asyncio

# Workflow-safe imports
with workflow.unsafe.imports_passed_through():
    from factory_runtime.decisions.core import (
        DecisionWorkflowInput,
        DecisionWorkflowResult,
        DecisionStatus,
        DecisionActionStatus,
        ExecutionMode,
        CompletionMode,
        DecisionAction,
        InternalActionsBatchInput,
        ApprovalSignal,
        RefusalCheckInput,
        RefusalScope,
        RejectionSignal,
        ReworkSignal,
        ExecutionRecordSignal,
        SkipActionSignal,
        ChooseOptionSignal,
        SupersedeSignal,
        CompleteSignal,
        BulkExecutionRecordSignal,
        BulkSkipSignal,
        SignalHistoryEntry,
        NEEDS_YOU,
        decision_link,
    )


# Human-readable state, used in validator rejection messages
_STATE_DESCRIPTIONS = {
    DecisionStatus.PENDING: "pending approval",
    DecisionStatus.APPROVED: "already approved",
    DecisionStatus.REJECTED: "already rejected",
    DecisionStatus.REWORK: "already sent back for rework",
    DecisionStatus.EXPIRED: "expired",
    DecisionStatus.EXECUTED: "already executed",
    DecisionStatus.CANCELLED: "cancelled",
    DecisionStatus.NO_ACTION: "a no-action decision",
    DecisionStatus.SUPERSEDED: "replaced by a newer proposal",
    DecisionStatus.WITHHELD: "withheld (you declined this before)",
}

# A cancel lets the activity in flight finish and writes CANCELLED last (see `_call`): a run started before it replays
# without it. Keep the id for ever: `patch_report` says when it can go.
CANCEL_SETTLE_PATCH = "decision-cancel-settle"

# The refusal check before the first persist: a run started before it replays without it
REFUSAL_CHECK_PATCH = "decision-refusal-check"

# Persisting the row: ~1 min of retries so a short DB blip does not throw away a plan and its review.
# create_decision is idempotent on workflow_id, so a retry after a lost reply inserts nothing twice.
_PERSIST_RETRY = RetryPolicy(
    maximum_attempts=5, initial_interval=timedelta(seconds=2), backoff_coefficient=2.0
)


@workflow.defn(name="DecisionWorkflow")
class DecisionWorkflow:
    """
    Long-running workflow that waits for human decision.

    Supports configurable completion modes and both individual/bulk action operations.

    Updates (validated; return post-handler state):
        - approve(ApprovalSignal) -> get_status()
        - reject(RejectionSignal) -> get_status()
        - rework(ReworkSignal) -> get_status()
        - complete(CompleteSignal) -> get_status()
        - choose_option(ChooseOptionSignal) -> {**get_status(), "actions": get_actions()}  (PENDING only; no signal alias)
        - supersede(SupersedeSignal) -> get_status()  (PENDING only; no signal alias)
        - record_execution(ExecutionRecordSignal) -> {**get_status(), "actions": get_actions()}
        - skip_action(SkipActionSignal) -> same shape
        - record_execution_bulk(BulkExecutionRecordSignal) -> same shape
        - skip_action_bulk(BulkSkipSignal) -> same shape

    Signals: same names and payloads as the updates, fire-and-forget (no
    validation feedback; an inapplicable signal is ignored).

    Queries:
        - get_status() -> Dict[str, Any]
        - get_actions() -> Dict[str, Any]
        - get_content() -> Dict[str, Any]
        - get_summary() -> Dict[str, Any]  (status + content with live actions, for lists)
        - get_signal_history() -> List[Dict[str, Any]]
    """

    @workflow.init
    def __init__(self, input_data: Dict[str, Any]) -> None:
        # Handlers may run before run() (an update delivered with the first task): every attribute they touch lives
        # here, the input included, so an early approve still reports the decision's origin and subject.
        self._status: DecisionStatus = DecisionStatus.PENDING
        self._input: DecisionWorkflowInput = DecisionWorkflowInput(**input_data)
        self._actions: List[DecisionAction] = self._parse_actions(
            self._input.content.data.get("actions", [])
        )
        self._created_at: Optional[str] = None  # ISO format string
        self._decided_at: Optional[str] = None
        self._executed_at: Optional[str] = None
        self._user_comment: Optional[str] = None
        self._completion_notes: Optional[str] = None

        # Database ID (may differ from workflow ID); _persisted flips once the
        # DB row exists so cancellation knows whether there is anything to update
        self._db_id: Optional[str] = None
        self._persisted: bool = False

        # Host-resolved defaults (resolve_decision_defaults_activity), set in run()
        self._completion_mode: Optional[CompletionMode] = None
        self._activity_timeout: Optional[timedelta] = None
        self._internal_action_timeout: Optional[timedelta] = None

        # FLEXIBLE-mode early completion
        self._complete_received: bool = False

        # Options (content.data.options): the one whose actions are in _actions; a choice the
        # main loop has not persisted yet (the update handler is sync and cannot run activities)
        self._chosen_option: Optional[str] = self._input.content.data.get("chosen_option")
        self._needs_persist: bool = False

        # Serializes the async handlers that run activities
        self._handler_lock = asyncio.Lock()

        # Audit trail
        self._signal_history: List[SignalHistoryEntry] = []

        # Activities in flight, and whether this run lets them finish on a cancel (the patch, decided at its first call)
        self._settle: Optional[bool] = None
        self._inflight: Set[asyncio.Future[Any]] = set()
        self._finished: Dict[str, asyncio.Future[Any]] = {}  # the last run of each activity that ended while settled

        # Refusals: the scope the landed reject kept; the refused decision that withheld this one
        self._refusal: RefusalScope = RefusalScope.ONCE
        self._withheld_by_id: Optional[str] = None

    # =========================================================================
    # ACTIVITIES: THEY FINISH, EVEN WHEN THE DECISION IS CANCELLED
    # =========================================================================

    async def _call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        """Run an activity. A decision that is cancelled while one is in flight used to cancel it too, and a cancel that
        meets an activity being scheduled or resolved in the same step is refused by the server (`ACTIVITY_UNKNOWN`): the
        run wedged and recorded nothing. Now the activity is not cancelled: the awaiting code is released at once and the
        activity runs to its end, then `run()` writes CANCELLED last, so no write is lost and none lands after it.
        Runs recorded before the patch keep the old behaviour, which is what their history says."""
        if self._settle is None:
            self._settle = workflow.patched(CANCEL_SETTLE_PATCH)
        if not self._settle:
            return await workflow.execute_activity(name, *args, **kwargs)
        task: asyncio.Future[Any] = asyncio.ensure_future(workflow.execute_activity(name, *args, **kwargs))
        self._inflight.add(task)
        task.add_done_callback(self._inflight.discard)
        task.add_done_callback(lambda done: self._finished.__setitem__(name, done))
        task.add_done_callback(lambda done: done.cancelled() or done.exception())  # retrieved: no 'never retrieved' noise
        return await asyncio.shield(task)

    def _adopt_persist_that_finished_unseen(self) -> None:
        """The row may have been written while the cancel was being delivered: the activity finished, the code that
        awaited it never saw the result. The row exists all the same, and CANCELLED is written over it."""
        done = self._finished.get("persist_decision_activity")
        if done is not None and not self._persisted and not done.cancelled() and done.exception() is None:
            self._persisted = True
            result = done.result()
            if isinstance(result, dict) and result.get("id"):
                self._db_id = result["id"]

    async def _settle_inflight(self) -> None:
        """Wait, without cancelling them, for the activities still in flight (`wait_condition`: the SDK's own wait, which
        the sandbox allows and which cancels nothing); nobody is waiting on their results any more."""
        await workflow.wait_condition(lambda: not self._inflight)

    # =========================================================================
    # NOTIFICATION HELPER
    # =========================================================================

    async def _send_notification(self, title: str, body: str = "") -> None:
        """Best-effort notification — fires only when self._input.notify is True."""
        if not self._input.notify:
            return
        try:
            await self._call(
                "send_notification_activity",
                {
                    "title": title,
                    "body": body,
                    # Names this decision, so the note is filed under its to-do, never as news
                    "link": decision_link(workflow.info().workflow_id),
                    # A decision waits on a person
                    "severity": NEEDS_YOU,
                },
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=2, initial_interval=timedelta(seconds=5)),
                summary="Send decision notification",
            )
        except Exception:
            workflow.logger.warning(f"Failed to send decision notification: {title}")

    # =========================================================================
    # MAIN WORKFLOW
    # =========================================================================

    @workflow.run
    async def run(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Main workflow execution.

        1. Initialize state and resolve defaults
        2. Persist to database
        3. Wait for a verdict (or expiry)
        4. On approval, process actions
        5. Return result

        Cancellation persists CANCELLED (shielded from the cancel) and re-raises.
        """
        try:
            return await self._run()
        except BaseException as exc:
            # A cancel that lands while an activity/child is in flight arrives as
            # ActivityError/ChildWorkflowError with a CancelledError cause, not as
            # asyncio.CancelledError — is_cancelled_exception covers both.
            if not is_cancelled_exception(exc):
                raise
            workflow.logger.info("Decision workflow cancelled; persisting CANCELLED status")
            if self._settle:
                await self._settle_inflight()
                self._adopt_persist_that_finished_unseen()
            self._status = DecisionStatus.CANCELLED
            if self._persisted:
                await asyncio.shield(self._persist_status_update())
            raise

    async def _run(self) -> Dict[str, Any]:
        # ── No-action guard ──
        # Nothing to decide is not news: the NO_ACTION row is the record.
        if self._input.content.type == "no_action":
            rationale = self._input.content.data.get("rationale", "Nothing to act on")
            workflow.logger.info(f"Decision has nothing to decide: {rationale}")
            return await self._finish(
                DecisionWorkflowResult(
                    decision_id=workflow.info().workflow_id,
                    status=DecisionStatus.NO_ACTION,
                    execution_summary=self._input.content.data,
                )
            )

        self._created_at = workflow.now().isoformat()

        # Defaults come from host settings via an activity: the result is in
        # history, so replay is deterministic and workflow code never reads settings
        defaults = await self._call(
            "resolve_decision_defaults_activity",
            start_to_close_timeout=timedelta(seconds=10),
            retry_policy=RetryPolicy(maximum_attempts=3),
            summary="Resolve decision defaults",
        )
        timeout_days = self._input.timeout_days or defaults["timeout_days"]
        self._completion_mode = self._completion_mode_or(defaults["completion_mode"])
        self._activity_timeout = timedelta(seconds=defaults["activity_timeout_seconds"])
        self._internal_action_timeout = timedelta(
            seconds=defaults["internal_action_timeout_seconds"]
        )
        execution_timeout = timedelta(days=defaults["execution_timeout_days"])

        # ── Withhold what a person refused ──
        # Only while no human message has landed: a verdict or chosen option before run() or during the check is
        # the person's and stands, so it is tested again after the await. `patched` is evaluated last, so a run
        # with no actions or an early verdict writes no marker (replay-identical to before).
        if self._actions and not self._signal_history and workflow.patched(REFUSAL_CHECK_PATCH):
            refused = await self._call(
                "find_refusal_activity",
                RefusalCheckInput(origin=self._input.origin, actions=self._actions),
                start_to_close_timeout=self._activity_timeout,
                retry_policy=_PERSIST_RETRY,  # its failure fails the decision: ride out a DB blip like the persist
                summary="Check the person's refusals",
            )
            if refused and not self._signal_history:
                self._status = DecisionStatus.WITHHELD
                self._withheld_by_id = refused["id"]
                self._decided_at = workflow.now().isoformat()

        # Persist to database. Tolerated for a decision without a topic (a product's inbox lists running decisions from
        # Temporal). A topic decision's row is the no-repeat gate's only view of it, so failing to write it fails
        # this workflow — and the process step that started it — instead of leaving a proposal no check can see.
        try:
            persist_result = await self._call(
                "persist_decision_activity",
                {
                    "decision_id": workflow.info().workflow_id,
                    "input": self._input.model_dump(mode="json"),
                    "created_at": self._created_at,
                    "process_workflow_id": self._parent_workflow_id(),
                    # A withheld decision is born final in this one write; otherwise PENDING (an early verdict
                    # keeps the row-born-PENDING-then-status-update path)
                    "status": (
                        self._status.value if self._withheld_by_id else DecisionStatus.PENDING.value
                    ),
                    "decided_at": self._decided_at if self._withheld_by_id else None,
                    "withheld_by_id": self._withheld_by_id,
                },
                start_to_close_timeout=self._activity_timeout,
                retry_policy=_PERSIST_RETRY,
                summary="Persist decision",
            )
            self._persisted = True
            # Store the database ID for later updates
            if persist_result and persist_result.get("id"):
                self._db_id = persist_result["id"]
        except Exception as e:
            if self._input.topic_key:
                raise ApplicationError(
                    f"Decision on topic '{self._input.topic_key}' could not be recorded: {e}",
                    type="TopicDecisionNotPersisted",
                    non_retryable=True,
                ) from e
            workflow.logger.warning(f"Failed to persist decision to DB: {e}")

        if self._status == DecisionStatus.WITHHELD:
            return await self._finish(
                self._build_result()
            )  # never raised: no notification, no wait

        # Notify the person of a pending decision (gated on notify flag)
        await self._send_notification(self._input.approval_title(), self._input.insight or "")

        # Wait for a verdict (approve / reject / rework) or expiry. A chosen option is persisted as
        # it lands; the deadline is fixed once, so choosing never extends it.
        deadline = workflow.now() + timedelta(days=timeout_days)
        while self._status == DecisionStatus.PENDING:
            remaining = deadline - workflow.now()
            if remaining <= timedelta(0):
                break
            try:
                await workflow.wait_condition(
                    lambda: self._status != DecisionStatus.PENDING or self._needs_persist,
                    timeout=remaining,
                    timeout_summary="Decision approval deadline",
                )
            except asyncio.TimeoutError:
                break
            if self._needs_persist and self._status == DecisionStatus.PENDING:
                self._needs_persist = False
                await self._persist_status_update()

        if self._status == DecisionStatus.PENDING:
            # Nobody decided in time - distinct from user rejection
            self._status = DecisionStatus.EXPIRED
            await self._persist_status_update()
            return await self._finish(self._build_result())

        if self._status in (
            DecisionStatus.REJECTED,
            DecisionStatus.REWORK,
            DecisionStatus.SUPERSEDED,  # no notification: the newer decision notifies
        ):
            await self._persist_status_update()
            return await self._finish(self._build_result())

        # Approved: persist immediately, then process actions by execution mode
        await self._persist_status_update()
        await self._process_actions_on_approval()

        # Handle completion based on completion_mode
        if self._completion_mode == CompletionMode.WAIT_ALL:
            # Wait for ALL external actions to be executed/skipped
            await self._wait_for_execution(
                lambda: not self._has_pending_external_actions(), execution_timeout
            )
        elif self._completion_mode == CompletionMode.FLEXIBLE:
            # Wait for user to either process all actions OR mark complete
            if self._has_pending_external_actions():
                await self._wait_for_execution(
                    lambda: self._complete_received or not self._has_pending_external_actions(),
                    execution_timeout,
                )
        # AUTO: all actions already processed, finish immediately

        # Let running handlers finish before finalizing so their side effects
        # (like cash balance updates) land before the final status is persisted
        await workflow.wait_condition(workflow.all_handlers_finished)

        # Finalize
        self._status = DecisionStatus.EXECUTED
        self._executed_at = workflow.now().isoformat()
        await self._persist_status_update()

        return await self._finish(self._build_result())

    async def _finish(self, result: DecisionWorkflowResult) -> Dict[str, Any]:
        """Drain in-flight handlers before the workflow closes, then return."""
        await workflow.wait_condition(workflow.all_handlers_finished)
        return result.model_dump(mode="json")

    async def _wait_for_execution(self, condition: Callable[[], bool], timeout: timedelta) -> None:
        try:
            await workflow.wait_condition(
                condition, timeout=timeout, timeout_summary="Action execution deadline"
            )
        except asyncio.TimeoutError:
            workflow.logger.warning("Execution timeout reached with pending actions")

    @staticmethod
    def _parent_workflow_id() -> Optional[str]:
        """The process run that started this decision as a child (None when started directly — an operation
        decision, a meeting). Read from workflow info, never an input field, so no starter can misstate it."""
        parent = workflow.info().parent
        return parent.workflow_id if parent else None

    @staticmethod
    def _parse_actions(raw_actions: List[Any]) -> List[DecisionAction]:
        """Parse actions from content into typed Action objects."""
        workflow.logger.debug(f"Raw actions count: {len(raw_actions)}")
        actions: List[DecisionAction] = []
        for i, a in enumerate(raw_actions):
            if isinstance(a, dict):
                try:
                    actions.append(DecisionAction(**a))
                except Exception as e:
                    workflow.logger.error(f"Failed to parse action {i}: {e}")
                    workflow.logger.error(f"Action data: {a}")
                    raise
            else:
                actions.append(a)
        return actions

    # =========================================================================
    # VALIDATION HELPERS (used by update validators; must not block or mutate)
    # =========================================================================

    def _describe_state(self) -> str:
        return _STATE_DESCRIPTIONS[self._status]

    def _require_pending(self, verb: str) -> None:
        if self._status != DecisionStatus.PENDING:
            raise ValueError(f"Cannot {verb}: decision is {self._describe_state()}")

    def _require_approved(self, verb: str) -> None:
        if self._status != DecisionStatus.APPROVED:
            raise ValueError(f"Cannot {verb}: decision is {self._describe_state()}")

    def _require_pending_action(self, action_id: str) -> None:
        action = self._find_action(action_id)
        if not action:
            raise ValueError(f"Unknown action {action_id}")
        if action.status != DecisionActionStatus.PENDING:
            raise ValueError(f"Action {action_id} is already {action.status}")

    def _require_some_pending_actions(self, action_ids: List[Optional[str]]) -> None:
        """Bulk calls need every id known and at least one still pending."""
        if not action_ids:
            raise ValueError("No actions given")
        unknown = [str(i) for i in action_ids if not self._find_action(i)]
        if unknown:
            raise ValueError(f"Unknown action(s): {', '.join(unknown)}")
        if not any(self._find_action(i).status == DecisionActionStatus.PENDING for i in action_ids):  # type: ignore[union-attr]
            raise ValueError("None of the given actions is pending")

    # =========================================================================
    # UPDATE HANDLERS (validated) + SIGNAL ALIASES (fire-and-forget)
    # =========================================================================

    def _record_signal(self, signal_type: str, data: Dict[str, Any]) -> None:
        """Record signal/update in history for audit trail."""
        self._signal_history.append(
            SignalHistoryEntry(
                signal_type=signal_type,
                timestamp=workflow.now().isoformat(),
                data=data,
            )
        )

    # ── Verdicts: state only; run() persists and continues ──────────────────

    def _apply_verdict(self, name: str, status: DecisionStatus, signal: Any) -> None:
        if self._status != DecisionStatus.PENDING:
            return  # Idempotent: a verdict already landed
        self._record_signal(name, asdict(signal) if signal else {})
        self._status = status
        self._decided_at = workflow.now().isoformat()
        self._user_comment = getattr(signal, "comment", None)

    @workflow.update(name="approve")
    def approve(self, signal: ApprovalSignal) -> Dict[str, Any]:
        """Approve the decision. Returns the post-handler status."""
        self._apply_verdict("approve", DecisionStatus.APPROVED, signal)
        return self.get_status()

    @approve.validator
    def _validate_approve(self, signal: ApprovalSignal) -> None:
        self._require_pending("approve")

    @workflow.update(name="choose_option")
    def choose_option(self, signal: ChooseOptionSignal) -> Dict[str, Any]:
        """Swap the actions for one of the decision's options (idempotent: the same key twice is the same state).
        Returns the post-handler status with the new actions."""
        option = self._options()[signal.option_key]
        if signal.option_key != self._chosen_option:
            self._actions = self._parse_actions(option.get("actions", []))
            self._chosen_option = signal.option_key
            self._needs_persist = True
        self._record_signal("choose_option", {"option_key": signal.option_key})
        return {**self.get_status(), "actions": self.get_actions()}

    @choose_option.validator
    def _validate_choose_option(self, signal: ChooseOptionSignal) -> None:
        self._require_pending("choose an option for")
        options = self._options()
        if signal.option_key not in options:
            raise ValueError(f"Unknown option '{signal.option_key}'")
        if not options[signal.option_key].get("actions"):
            raise ValueError(f"Option '{signal.option_key}' has nothing to do")

    def _options(self) -> Dict[str, Dict[str, Any]]:
        return {o["key"]: o for o in self._input.content.data.get("options") or []}

    @workflow.signal(name="approve")
    def approve_signal(self, signal: ApprovalSignal) -> None:
        self._apply_verdict("approve", DecisionStatus.APPROVED, signal)

    def _keep_refusal(self, signal: RejectionSignal) -> None:
        """Before _apply_verdict: only the first landed verdict sets what the reject keeps."""
        if self._status == DecisionStatus.PENDING:
            self._refusal = RefusalScope(signal.refusal)

    @workflow.update(name="reject")
    def reject(self, signal: RejectionSignal) -> Dict[str, Any]:
        """Reject the decision. Returns the post-handler status."""
        self._keep_refusal(signal)
        self._apply_verdict("reject", DecisionStatus.REJECTED, signal)
        return self.get_status()

    @reject.validator
    def _validate_reject(self, signal: RejectionSignal) -> None:
        self._require_pending("reject")

    @workflow.signal(name="reject")
    def reject_signal(self, signal: RejectionSignal) -> None:
        self._keep_refusal(signal)
        self._apply_verdict("reject", DecisionStatus.REJECTED, signal)

    @workflow.update(name="rework")
    def rework(self, signal: ReworkSignal) -> Dict[str, Any]:
        """Send decision back for rework. Returns the post-handler status."""
        self._apply_verdict("rework", DecisionStatus.REWORK, signal)
        return self.get_status()

    @rework.validator
    def _validate_rework(self, signal: ReworkSignal) -> None:
        self._require_pending("request rework")

    @workflow.signal(name="rework")
    def rework_signal(self, signal: ReworkSignal) -> None:
        self._apply_verdict("rework", DecisionStatus.REWORK, signal)

    @workflow.update(name="supersede")
    def supersede(self, signal: SupersedeSignal) -> Dict[str, Any]:
        """Replace this pending decision with a newer one on its topic. Sync and state-only like reject: run()
        leaves its wait, persists SUPERSEDED and returns; the parent's decision step reports `superseded`. No signal
        alias (as for choose_option)."""
        self._apply_verdict("supersede", DecisionStatus.SUPERSEDED, signal)
        return self.get_status()

    @supersede.validator
    def _validate_supersede(self, signal: SupersedeSignal) -> None:
        self._require_pending("supersede")

    # ── Completion (FLEXIBLE mode) ──────────────────────────────────────────

    def _apply_complete(self, signal: CompleteSignal) -> None:
        if self._status != DecisionStatus.APPROVED or self._complete_received:
            return
        self._record_signal("complete", asdict(signal) if signal else {})
        self._complete_received = True
        self._completion_notes = signal.notes if signal else None

    @workflow.update(name="complete")
    async def complete(self, signal: CompleteSignal) -> Dict[str, Any]:
        """Mark decision as complete (done processing actions)."""
        # The validator rejects whenever the mode is already known. Only a default mode still
        # being resolved by run() gets here unchecked, so check again once it is.
        await self._await_initialized()
        if self._status != DecisionStatus.APPROVED:  # timed out or cancelled during the wait
            raise ApplicationError(
                f"Cannot complete: decision is {self._describe_state()}", non_retryable=True
            )
        if self._completion_mode != CompletionMode.FLEXIBLE:
            raise ApplicationError(
                self._not_flexible_reason(self._completion_mode), non_retryable=True  # type: ignore[arg-type]
            )
        if self._complete_received:  # a second complete() passed the validator during the wait
            raise ApplicationError(
                "Cannot complete: completion already requested", non_retryable=True
            )
        self._apply_complete(signal)
        return self.get_status()

    def _completion_mode_or(self, default: Optional[str]) -> Optional[CompletionMode]:
        """The one resolution rule: an explicit input mode wins, else the host default."""
        raw = self._input.completion_mode or default
        return CompletionMode(raw) if raw else None

    def _known_completion_mode(self) -> Optional[CompletionMode]:
        """The mode as soon as it is known: an explicit input mode needs no defaults activity."""
        return self._completion_mode or self._completion_mode_or(None)

    @staticmethod
    def _not_flexible_reason(mode: CompletionMode) -> str:
        return (
            f"Cannot complete: completion mode is {mode.value}; "
            "execute or skip the remaining actions instead"
        )

    @complete.validator
    def _validate_complete(self, signal: CompleteSignal) -> None:
        self._require_approved("complete")
        mode = self._known_completion_mode()
        if mode is not None and mode != CompletionMode.FLEXIBLE:
            raise ValueError(self._not_flexible_reason(mode))
        if self._complete_received:
            raise ValueError("Cannot complete: completion already requested")

    @workflow.signal(name="complete")
    def complete_signal(self, signal: CompleteSignal) -> None:
        self._apply_complete(signal)

    # ── Action-level (run activities; serialized by the handler lock) ───────

    def _action_state(self) -> Dict[str, Any]:
        return {**self.get_status(), "actions": self.get_actions()}

    async def _await_initialized(self) -> None:
        """Handlers can run before run() resolved defaults; wait for it.

        Only called by handlers whose validator required a state run() sets after
        parsing the input (an approved decision, a found action), so run() is about
        to (or did) resolve defaults and this never waits long.
        """
        await workflow.wait_condition(lambda: self._activity_timeout is not None)

    async def _apply_record_execution(self, signal: ExecutionRecordSignal) -> None:
        action = self._find_action(signal.action_id)
        if (
            self._status != DecisionStatus.APPROVED
            or not action
            or action.status != DecisionActionStatus.PENDING
        ):
            workflow.logger.info(
                f"Action {signal.action_id} not pending, ignoring record_execution"
            )
            return

        await self._await_initialized()
        self._record_signal("record_execution", asdict(signal))

        # Side effects first: if they fail the action stays pending and can be retried
        await self._apply_execution_side_effects(action, signal)

        action.status = DecisionActionStatus.EXECUTED
        action.execution_result = {
            "execution_date": signal.execution_date,
            "notes": signal.notes,
            **signal.result,
        }
        action.executed_at = workflow.now()

        # Sync action state to database for real-time UI updates
        await self._persist_status_update()

    @workflow.update(name="record_execution")
    async def record_execution(self, signal: ExecutionRecordSignal) -> Dict[str, Any]:
        """Record execution of an EXTERNAL action. Returns status + actions."""
        async with self._handler_lock:
            await self._apply_record_execution(signal)
        return self._action_state()

    @record_execution.validator
    def _validate_record_execution(self, signal: ExecutionRecordSignal) -> None:
        self._require_approved("record execution")
        self._require_pending_action(signal.action_id)

    @workflow.signal(name="record_execution")
    async def record_execution_signal(self, signal: ExecutionRecordSignal) -> None:
        async with self._handler_lock:
            await self._apply_record_execution(signal)

    async def _apply_skip_action(self, signal: SkipActionSignal) -> None:
        action = self._find_action(signal.action_id)
        if (
            self._status != DecisionStatus.APPROVED
            or not action
            or action.status != DecisionActionStatus.PENDING
        ):
            return

        await self._await_initialized()
        self._record_signal("skip_action", asdict(signal))
        action.status = DecisionActionStatus.SKIPPED
        action.skip_reason = signal.reason

        # Sync action state to database for real-time UI updates
        await self._persist_status_update()

    @workflow.update(name="skip_action")
    async def skip_action(self, signal: SkipActionSignal) -> Dict[str, Any]:
        """Skip an action. Returns status + actions."""
        async with self._handler_lock:
            await self._apply_skip_action(signal)
        return self._action_state()

    @skip_action.validator
    def _validate_skip_action(self, signal: SkipActionSignal) -> None:
        self._require_approved("skip action")
        self._require_pending_action(signal.action_id)

    @workflow.signal(name="skip_action")
    async def skip_action_signal(self, signal: SkipActionSignal) -> None:
        async with self._handler_lock:
            await self._apply_skip_action(signal)

    async def _apply_record_execution_bulk(self, signal: BulkExecutionRecordSignal) -> None:
        if self._status != DecisionStatus.APPROVED:
            return

        self._record_signal("record_execution_bulk", asdict(signal))

        # First pass: collect the still-pending actions
        pending: List[tuple[DecisionAction, Dict[str, Any]]] = []
        for exec_data in signal.executions:
            action = self._find_action(exec_data.get("action_id"))
            if action and action.status == DecisionActionStatus.PENDING:
                pending.append((action, exec_data))
        if not pending:
            return

        await self._await_initialized()

        # Second pass: side effects in one batch activity, before any state change
        await self._call(
            "process_bulk_external_executions_activity",
            {
                "actions": [
                    {
                        "action": action.model_dump(mode="json"),
                        "execution_result": exec_data.get("result", {}),
                    }
                    for action, exec_data in pending
                ]
            },
            start_to_close_timeout=self._activity_timeout * len(pending),  # type: ignore[operator]
            heartbeat_timeout=self._activity_timeout,
            retry_policy=RetryPolicy(maximum_attempts=3),
            summary=f"Apply side effects for {len(pending)} executed actions",
        )

        for action, exec_data in pending:
            action.status = DecisionActionStatus.EXECUTED
            action.execution_result = {
                "execution_date": exec_data.get("execution_date"),
                "notes": exec_data.get("notes"),
                **exec_data.get("result", {}),
            }
            action.executed_at = workflow.now()

        # Sync action state to database for real-time UI updates
        await self._persist_status_update()

    @workflow.update(name="record_execution_bulk")
    async def record_execution_bulk(self, signal: BulkExecutionRecordSignal) -> Dict[str, Any]:
        """Record execution of multiple actions at once. Returns status + actions."""
        async with self._handler_lock:
            await self._apply_record_execution_bulk(signal)
        return self._action_state()

    @record_execution_bulk.validator
    def _validate_record_execution_bulk(self, signal: BulkExecutionRecordSignal) -> None:
        self._require_approved("record executions")
        self._require_some_pending_actions([e.get("action_id") for e in signal.executions])

    @workflow.signal(name="record_execution_bulk")
    async def record_execution_bulk_signal(self, signal: BulkExecutionRecordSignal) -> None:
        async with self._handler_lock:
            await self._apply_record_execution_bulk(signal)

    async def _apply_skip_action_bulk(self, signal: BulkSkipSignal) -> None:
        if self._status != DecisionStatus.APPROVED:
            return

        pending = [
            a
            for a in map(self._find_action, signal.action_ids)
            if a and a.status == DecisionActionStatus.PENDING
        ]
        if not pending:
            return

        await self._await_initialized()
        self._record_signal("skip_action_bulk", asdict(signal))

        for action in pending:
            action.status = DecisionActionStatus.SKIPPED
            action.skip_reason = signal.reason

        # Sync action state to database for real-time UI updates
        await self._persist_status_update()

    @workflow.update(name="skip_action_bulk")
    async def skip_action_bulk(self, signal: BulkSkipSignal) -> Dict[str, Any]:
        """Skip multiple actions at once. Returns status + actions."""
        async with self._handler_lock:
            await self._apply_skip_action_bulk(signal)
        return self._action_state()

    @skip_action_bulk.validator
    def _validate_skip_action_bulk(self, signal: BulkSkipSignal) -> None:
        self._require_approved("skip actions")
        self._require_some_pending_actions(list(signal.action_ids))

    @workflow.signal(name="skip_action_bulk")
    async def skip_action_bulk_signal(self, signal: BulkSkipSignal) -> None:
        async with self._handler_lock:
            await self._apply_skip_action_bulk(signal)

    # =========================================================================
    # QUERY HANDLERS
    # =========================================================================

    @workflow.query(name="get_status")
    def get_status(self) -> Dict[str, Any]:
        """Get current decision status."""
        return {
            "decision_id": workflow.info().workflow_id,
            "status": self._status.value,
            "origin": self._input.origin,
            "process_name": self._input.process_name,
            "subject": self._input.subject,
            "insight": self._input.insight,
            "created_at": self._created_at,
            "decided_at": self._decided_at,
            "executed_at": self._executed_at,
            "user_comment": self._user_comment,
            "chosen_option": self._chosen_option,
        }

    @workflow.query(name="get_actions")
    def get_actions(self) -> Dict[str, Any]:
        """Get actions and their execution status."""
        summary = {
            "pending": sum(1 for a in self._actions if a.status == DecisionActionStatus.PENDING),
            "executed": sum(1 for a in self._actions if a.status == DecisionActionStatus.EXECUTED),
            "skipped": sum(1 for a in self._actions if a.status == DecisionActionStatus.SKIPPED),
            "failed": sum(1 for a in self._actions if a.status == DecisionActionStatus.FAILED),
        }
        return {
            "actions": [a.model_dump(mode="json") for a in self._actions],
            "summary": summary,
        }

    @workflow.query(name="get_content")
    def get_content(self) -> Dict[str, Any]:
        """Get full decision content."""
        return self._input.content.model_dump(mode="json")

    @workflow.query(name="get_summary")
    def get_summary(self) -> Dict[str, Any]:
        """One-call snapshot for list views: status fields + content with live actions."""
        content = self.get_content()
        return {
            **self.get_status(),
            "content": {
                "type": content.get("type", "actions"),
                "data": {
                    **content.get("data", {}),
                    "actions": self.get_actions()["actions"],
                    "chosen_option": self._chosen_option,
                },
            },
        }

    @workflow.query(name="get_signal_history")
    def get_signal_history(self) -> List[Dict[str, Any]]:
        """Get history of all signals/updates received (for audit trail)."""
        return [asdict(entry) for entry in self._signal_history]

    # =========================================================================
    # INTERNAL HELPERS
    # =========================================================================

    def _find_action(self, action_id: Optional[str]) -> Optional[DecisionAction]:
        """Find action by ID."""
        if action_id is None:
            return None
        return next((a for a in self._actions if str(a.id) == str(action_id)), None)

    def _has_pending_external_actions(self) -> bool:
        """Check if there are pending EXTERNAL actions."""
        return any(
            a.execution_mode == ExecutionMode.EXTERNAL and a.status == DecisionActionStatus.PENDING
            for a in self._actions
        )

    async def _process_actions_on_approval(self) -> None:
        """Process actions immediately after approval.

        APPROVAL_ONLY: marked executed synchronously.
        INTERNAL: batched into a single activity for shared-resource atomicity.
        EXTERNAL: remain PENDING for the user to record.
        """
        internal_actions = []

        for action in self._actions:
            if action.execution_mode == ExecutionMode.APPROVAL_ONLY:
                # Approval completes the action
                action.status = DecisionActionStatus.EXECUTED
                action.execution_result = {"approved": True}
                action.executed_at = workflow.now()
            elif action.execution_mode == ExecutionMode.INTERNAL:
                internal_actions.append(action)
            # EXTERNAL actions remain PENDING - wait for user

        # Batch-execute all INTERNAL actions in a single activity. The decision's origin travels with them
        # (workflow state from the input: deterministic) so each action learns who raised it.
        batch_result = None  # type: ignore[var-annotated, unused-ignore]
        if internal_actions:
            try:
                batch_result = await self._call(
                    "execute_batch_internal_actions_activity",
                    InternalActionsBatchInput(actions=internal_actions, origin=self._input.origin),
                    start_to_close_timeout=self._internal_action_timeout * len(internal_actions),  # type: ignore[operator]
                    heartbeat_timeout=self._internal_action_timeout,
                    retry_policy=RetryPolicy(maximum_attempts=3),
                    summary=f"Execute {len(internal_actions)} internal actions",
                )
                # Map results back to action statuses
                results_by_id = {r["action_id"]: r for r in batch_result.get("results", [])}
                for action in internal_actions:
                    r = results_by_id.get(str(action.id), {})
                    if r.get("status") == "applied":
                        action.status = DecisionActionStatus.EXECUTED
                        action.execution_result = r.get("result", {})
                        action.executed_at = workflow.now()
                    else:
                        action.status = DecisionActionStatus.FAILED
                        action.error_message = r.get("error", "Batch execution failed")
            except Exception as e:
                # If the entire batch activity fails, mark all INTERNAL as failed
                for action in internal_actions:
                    action.status = DecisionActionStatus.FAILED
                    action.error_message = str(e)
        # What the applied actions changed: the batch merged their notices; emitted after (never inside)
        # the batch try, so a failed batch emits nothing and a failed emit never marks an applied action FAILED
        if batch_result is not None and batch_result.get("changed"):
            try:
                await self._call(
                    "emit_changes_activity",
                    batch_result[
                        "changes"
                    ],  # dict; the data converter decodes it into ChangeNotice
                    start_to_close_timeout=timedelta(
                        seconds=30
                    ),  # literal, not settings (workflow code)
                    retry_policy=RetryPolicy(maximum_attempts=2),
                    summary="Tell subscribers what the approved actions changed",
                )
            except Exception:  # a lost notice is caught by the subscribers' nightly backstop
                workflow.logger.warning(
                    "change notice after decision actions not sent", exc_info=True
                )

    async def _apply_execution_side_effects(
        self, action: DecisionAction, signal: ExecutionRecordSignal
    ) -> None:
        """
        Apply side effects for executed actions.

        Dispatches to the generic side effects activity which routes
        to process-specific handlers registered in Phase 2.
        """
        await self._call(
            "process_external_execution_activity",
            {
                "action": action.model_dump(mode="json"),
                "execution_result": signal.result,
            },
            start_to_close_timeout=self._activity_timeout,
            retry_policy=RetryPolicy(maximum_attempts=3),
            summary=f"Apply side effects for {action.action_type}",
        )

    async def _persist_status_update(self) -> None:
        """Persist status change to database (best effort)."""
        if self._activity_timeout is None:
            workflow.logger.warning("Decision defaults not resolved; skipping DB status update")
            return

        # Use database ID if available, otherwise the workflow ID
        decision_id = self._db_id or workflow.info().workflow_id

        try:
            await self._call(
                "update_decision_status_activity",
                {
                    "decision_id": decision_id,
                    "status": self._status.value,
                    "decided_at": self._decided_at,
                    "executed_at": self._executed_at,
                    "user_comment": self._user_comment,
                    "actions": [a.model_dump(mode="json") for a in self._actions],
                    "chosen_option": self._chosen_option,
                    # What the reject kept: only a REJECTED row with actions keeps a scope; never ONCE
                    **(
                        {"kept_refusal": self._refusal.value}
                        if self._status == DecisionStatus.REJECTED
                        and self._refusal != RefusalScope.ONCE
                        and self._actions
                        else {}
                    ),
                },
                start_to_close_timeout=self._activity_timeout,
                retry_policy=RetryPolicy(maximum_attempts=3),
                summary=f"Persist decision status {self._status.value}",
            )
        except Exception as e:
            # DB update is optional - log but don't fail
            workflow.logger.warning(f"Failed to update decision status in DB: {e}")

    def _build_result(self) -> DecisionWorkflowResult:
        """Build workflow result."""
        execution_summary = None
        if self._status == DecisionStatus.EXECUTED:
            execution_summary = {
                "total": len(self._actions),
                "executed": sum(
                    1 for a in self._actions if a.status == DecisionActionStatus.EXECUTED
                ),
                "skipped": sum(
                    1 for a in self._actions if a.status == DecisionActionStatus.SKIPPED
                ),
                "failed": sum(1 for a in self._actions if a.status == DecisionActionStatus.FAILED),
                "pending": sum(
                    1 for a in self._actions if a.status == DecisionActionStatus.PENDING
                ),
                "notes": self._completion_notes,
            }

        return DecisionWorkflowResult(
            decision_id=workflow.info().workflow_id,
            status=self._status,
            decided_at=self._decided_at,  # type: ignore[arg-type]
            executed_at=self._executed_at,  # type: ignore[arg-type]
            execution_summary=execution_summary,
            user_comment=self._user_comment,
        )

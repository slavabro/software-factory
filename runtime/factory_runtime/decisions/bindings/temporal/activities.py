"""The decision workflow's activities, as one class that takes the ports. Lifted from FamilyOffice's
`workflows/decisions/decision_activities.py`.

Names are what a recorded history stores, so every method carries `@activity.defn(name=…)` with the name FamilyOffice
has always registered; a bound method registers like the module-level function it replaces. Argument and result shapes
are unchanged. A product builds one instance in its composition root and registers `activities()` with its worker.

Not here, because they are the product's and the workflow calls them by name (`HOST_ACTIVITIES`): the notification
(`send_notification_activity`), the change notice (`emit_changes_activity`), and FamilyOffice's own
`supersede_matter_decisions_activity` and `execute_internal_action_activity`."""

import asyncio
from dataclasses import asdict
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional
from uuid import UUID

from temporalio import activity
from temporalio.client import Client, WorkflowUpdateFailedError
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode

from factory_runtime.decisions.core import (
    DECISION_STATUSES,
    ActionCatalog,
    DecisionContent,
    DecisionDefaults,
    DecisionFilter,
    DecisionNotFound,
    DecisionStatus,
    ExecutionRun,
    HumanDecisionCreate,
    InternalActionsBatchInput,
    RefusalCheckInput,
    RefusalScope,
    ReferenceNotFound,
    StatusRecord,
    SupersedeSignal,
    SupersedeTopicInput,
    find_refusal,
)
from factory_runtime.decisions.ports import ActionExecutor, DecisionStore
from factory_runtime.temporal import DATA_SHAPE_ERRORS

# Activities the workflow schedules by name that the product registers itself: `replay_check` takes them as external.
HOST_ACTIVITIES = ("send_notification_activity", "emit_changes_activity")
ACTIVITY_NAMES = (
    "persist_decision_activity",
    "update_decision_status_activity",
    "find_refusal_activity",
    "supersede_topic_decision_activity",
    "execute_batch_internal_actions_activity",
    "process_external_execution_activity",
    "process_bulk_external_executions_activity",
    "resolve_decision_defaults_activity",
)


class DecisionActivities:
    def __init__(
        self,
        store: DecisionStore,
        executor: ActionExecutor,
        catalog: ActionCatalog,
        defaults: DecisionDefaults,
        client: Callable[[], Awaitable[Client]],
    ) -> None:
        self._store, self._executor, self._catalog = store, executor, catalog
        self._defaults, self._client = defaults, client

    def activities(self) -> List[Callable[..., Any]]:
        """The bound methods to register with a worker, in `ACTIVITY_NAMES` order."""
        return [
            self.persist_decision,
            self.update_decision_status,
            self.find_refusal,
            self.supersede_topic_decision,
            self.execute_batch_internal_actions,
            self.process_external_execution,
            self.process_bulk_external_executions,
            self.resolve_decision_defaults,
        ]

    @activity.defn(name="persist_decision_activity")
    async def persist_decision(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Persist the decision for querying. Optional for a decision without a topic (visibility lists it too);
        required for a topic decision: the workflow fails when this activity's retries are spent."""
        decision_id = data["decision_id"]
        input_data = data["input"]
        try:  # a UUID is the id too; any other string is the readable workflow id, the store makes the id
            parsed_id = UUID(decision_id)
        except ValueError:
            parsed_id = None
        create_data = HumanDecisionCreate(
            id=parsed_id,
            workflow_id=decision_id,
            origin=input_data["origin"],
            process_name=input_data["process_name"],
            subject=input_data["subject"],
            content=DecisionContent(**input_data["content"]),
            insight=input_data["insight"],
            topic_key=input_data.get("topic_key"),
            matter_id=input_data.get("matter_id"),
            process_workflow_id=data.get("process_workflow_id"),
            status=DecisionStatus(data.get("status") or DecisionStatus.PENDING.value),
            decided_at=datetime.fromisoformat(data["decided_at"]) if data.get("decided_at") else None,
            withheld_by_id=UUID(data["withheld_by_id"]) if data.get("withheld_by_id") else None,
        )
        try:
            decision = await asyncio.to_thread(self._store.create, create_data)
        except ReferenceNotFound as e:  # the refused decision or the matter is gone: a retry cannot bring it back
            raise ApplicationError(
                f"Decision not persisted: {e}", type="ReferencedEntityNotFoundError", non_retryable=True
            ) from e
        return {"persisted": True, "id": str(decision.id), "workflow_id": decision_id}

    @activity.defn(name="update_decision_status_activity")
    async def update_decision_status(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """One status write, whole: the store merges the live actions and the chosen option into the content in its
        own transaction."""
        decision_id = data["decision_id"]
        kept = data.get("kept_refusal")
        record = StatusRecord(
            ref=decision_id,
            status=data["status"],
            user_comment=data.get("user_comment"),
            decided_at=datetime.fromisoformat(data["decided_at"]) if data.get("decided_at") else None,
            executed_at=datetime.fromisoformat(data["executed_at"]) if data.get("executed_at") else None,
            actions=data.get("actions", []),
            chosen_option=data.get("chosen_option"),
            has_refusal="kept_refusal" in data,
            kept_refusal=RefusalScope(kept) if kept else None,
        )
        try:
            await asyncio.to_thread(self._store.record, record)
        except DecisionNotFound as e:
            # Permanent: persist failed or the row was deleted. Non-retryable, or it would retry for ever.
            message = (
                f"Decision not found for update: decision_id={decision_id}. "
                f"This indicates persist_decision_activity failed or the decision was deleted."
            )
            activity.logger.error(message)
            raise ApplicationError(message, non_retryable=True) from e
        return {"updated": True}

    @activity.defn(name="find_refusal_activity")
    async def find_refusal(self, data: RefusalCheckInput) -> Optional[Dict[str, Any]]:
        """The kept refusal this proposal matches, as {"id", "subject"}, or None. Read-only, so a retry repeats
        nothing. A malformed stored action is non-retryable; a store outage stays retryable."""
        if not self._catalog.may_be_withheld(data.origin) or not data.actions:
            return None
        refused = await asyncio.to_thread(self._store.kept_refusals)
        try:
            match = find_refusal(data.actions, refused, self._catalog)
        except DATA_SHAPE_ERRORS as e:
            raise ApplicationError(f"Refusal check impossible: {e}", non_retryable=True) from e
        return {"id": str(match.id), "subject": match.subject} if match else None

    @activity.defn(name="supersede_topic_decision_activity")
    async def supersede_topic_decision(self, data: SupersedeTopicInput) -> Dict[str, Any]:
        """Send `supersede` to every decision on a topic still awaiting a person, before a newer one starts. Every
        one, not just the newest: a double-open left by an earlier failed supersede heals here. A decision whose
        workflow closed (NOT_FOUND) or that was decided meanwhile (the validator refused) has nothing open to replace:
        skipped, which also makes a retried attempt harmless."""
        awaiting = [s.value for s, spec in DECISION_STATUSES.items() if spec.awaiting_principal]
        pending = await asyncio.to_thread(
            self._store.find, DecisionFilter(statuses=awaiting, topic_key=data.topic_key)
        )
        client = await self._client()
        superseded: List[str] = []
        skipped: List[str] = []
        for decision in pending:
            if decision.workflow_id is None or decision.workflow_id == data.superseded_by:
                skipped.append(str(decision.id))
                continue
            try:
                await client.get_workflow_handle(decision.workflow_id).execute_update(
                    "supersede", SupersedeSignal(superseded_by=data.superseded_by)
                )
            except WorkflowUpdateFailedError as e:
                activity.logger.info(
                    f"Decision {decision.workflow_id} on topic '{data.topic_key}' is no longer pending: {e}"
                )
                skipped.append(decision.workflow_id)
                continue
            except RPCError as e:
                if e.status != RPCStatusCode.NOT_FOUND:
                    raise
                activity.logger.warning(
                    f"Decision {decision.workflow_id} on topic '{data.topic_key}' has no running workflow "
                    "(its row was not closed); nothing to supersede"
                )
                skipped.append(decision.workflow_id)
                continue
            superseded.append(decision.workflow_id)
        return {"superseded": superseded, "skipped": skipped}

    @activity.defn(name="execute_batch_internal_actions_activity")
    def execute_batch_internal_actions(self, data: InternalActionsBatchInput) -> Dict[str, Any]:
        """All INTERNAL actions of a decision in one activity. SYNC on purpose: an operation's execute blocks, so the
        worker runs this on its activity_executor thread pool, never the event loop, and heartbeats keep flowing. The
        product's executor owns how (shared resources, per-action context, the change notice)."""
        run = ExecutionRun(workflow_id=activity.info().workflow_id, origin=data.origin, heartbeat=activity.heartbeat)
        return self._executor.run_internal(data.actions, run)

    @activity.defn(name="process_external_execution_activity")
    async def process_external_execution(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The side effects of one EXTERNAL action a person recorded as done."""
        action = data["action"]
        action_type = action.get("action_type")
        activity.logger.info(f"Applying side effects for action_type={action_type}")
        try:
            result = await self._executor.after_external(action, data.get("execution_result", {}))
            activity.logger.info(f"Side effect applied for {action_type}: applied={result.get('applied')}")
            return result
        except Exception as e:
            activity.logger.error(f"Side effect handler failed for {action_type}: {e}")
            return {"applied": False, "reason": f"handler_error: {e}"}

    @activity.defn(name="process_bulk_external_executions_activity")
    async def process_bulk_external_executions(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """The same for several actions in one call, with a heartbeat after each to keep the activity alive."""
        actions = data.get("actions", [])
        results = []
        for i, action_data in enumerate(actions):
            action = action_data["action"]
            action_type = action.get("action_type")
            activity.heartbeat(f"Processing {i + 1}/{len(actions)}: {action_type}")
            try:
                result = await self._executor.after_external(action, action_data.get("execution_result", {}))
            except Exception as e:
                activity.logger.error(f"Side effect failed for {action_type}: {e}")
                result = {"applied": False, "reason": f"handler_error: {e}"}
            results.append({"action_id": action.get("id"), "result": result})
        return {"processed": len(results), "results": results}

    @activity.defn(name="resolve_decision_defaults_activity")
    async def resolve_decision_defaults(self) -> Dict[str, Any]:
        """The workflow's defaults from the product's settings. Workflow code must not read settings (sandbox and
        determinism); the result lands in history, so a replay reuses what the original run saw."""
        return asdict(self._defaults)

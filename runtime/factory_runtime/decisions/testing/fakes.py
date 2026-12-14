"""In-memory stand-ins for the three ports, honest enough to run the real workflow against: a product's tests use them,
and the conformance cases (`store_cases.py`) hold them to the same behaviour as the product's own adapter."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from factory_runtime.decisions.core import (
    ActionCatalog,
    DecisionAction,
    DecisionContent,
    DecisionFilter,
    DecisionNotFound,
    ReferenceNotFound,
    StateConflict,
    ExecutionRun,
    HumanDecision,
    HumanDecisionCreate,
    RefusalScope,
    StatusRecord,
)


class InMemoryStore:
    """A `DecisionStore` over a list. One lock-free writer, as a single test needs."""

    def __init__(self) -> None:
        self.rows: List[HumanDecision] = []
        self.writes: List[str] = []

    def create(self, data: HumanDecisionCreate) -> HumanDecision:
        if data.workflow_id is not None:
            for row in self.rows:
                if row.workflow_id == data.workflow_id:
                    return row.model_copy(deep=True)
        if data.withheld_by_id is not None and not any(r.id == data.withheld_by_id for r in self.rows):
            raise ReferenceNotFound(f"the refused decision {data.withheld_by_id}")
        row = HumanDecision(
            id=data.id or uuid4(),
            workflow_id=data.workflow_id,
            origin=data.origin,
            process_name=data.process_name,
            subject=data.subject,
            content=data.content,
            insight=data.insight,
            created_at=datetime.now(timezone.utc),
            status=data.status.value if hasattr(data.status, "value") else data.status,
            decided_at=data.decided_at,
            topic_key=data.topic_key,
            process_workflow_id=data.process_workflow_id,
            **(data.model_extra or {}),  # a product's own fields, as a store adapter would keep them
            withheld_by_id=data.withheld_by_id,
        )
        self.rows.append(row)
        self.writes.append(f"create:{row.status}")
        return row.model_copy(deep=True)

    def _row(self, ref: str) -> Optional[HumanDecision]:
        for row in self.rows:
            if row.workflow_id == ref or str(row.id) == ref:
                return row
        return None

    def get(self, ref: str) -> Optional[HumanDecision]:
        row = self._row(ref)
        return row.model_copy(deep=True) if row else None  # a copy, as a database returns

    def record(self, update: StatusRecord) -> None:
        row = self._row(update.ref)
        if row is None:
            raise DecisionNotFound(update.ref)
        if update.has_refusal and update.kept_refusal is not None and update.status != "REJECTED":
            raise StateConflict("a refusal is kept only on a rejected decision")
        row.status = update.status
        row.user_comment = update.user_comment
        row.decided_at = update.decided_at
        row.executed_at = update.executed_at
        row.execution_data = {"actions": update.actions}
        if update.actions or update.chosen_option:  # merged inside the write, as an adapter's transaction does
            data: Dict[str, Any] = {**row.content.data}
            if update.actions:
                data["actions"] = update.actions
            if update.chosen_option:
                data["chosen_option"] = update.chosen_option
            row.content = DecisionContent(type=row.content.type, data=data)
        if update.has_refusal:
            row.kept_refusal = update.kept_refusal
        self.writes.append(f"record:{update.status}")

    def find(self, selection: DecisionFilter) -> List[HumanDecision]:
        found = [
            r for r in self.rows
            if (selection.statuses is None or r.status in selection.statuses)
            and (selection.topic_key is None or r.topic_key == selection.topic_key)
            and (selection.origin is None or r.origin == selection.origin)
        ]
        found = sorted(found, key=lambda r: (r.created_at, str(r.id)))
        found = found[: selection.limit] if selection.limit is not None else found
        return [r.model_copy(deep=True) for r in found]

    def kept_refusals(self) -> List[HumanDecision]:
        kept = [r for r in self.rows if r.is_kept_refusal and r.status == "REJECTED"]
        kept.sort(key=lambda r: (r.decided_at or datetime.max.replace(tzinfo=timezone.utc), str(r.id)))
        return [r.model_copy(deep=True) for r in kept]


class RecordingExecutor:
    """An `ActionExecutor` that applies every INTERNAL action and records what it was asked."""

    def __init__(self, fail: Optional[set[str]] = None, known: Optional[set[str]] = None,
                 changes: Optional[Dict[str, Any]] = None) -> None:
        self.known = known  # None: every action type is known
        self.changes = changes  # a change notice the batch reports (`{"changed": True, "changes": {...}}`), or none
        self.ran: List[ExecutionRun] = []
        self.batches: List[List[DecisionAction]] = []
        self.external: List[Dict[str, Any]] = []
        self.fail = fail or set()

    def run_internal(self, actions: List[DecisionAction], run: ExecutionRun) -> Dict[str, Any]:
        self.ran.append(run)
        self.batches.append(list(actions))
        results = []
        for i, action in enumerate(actions):
            run.heartbeat(f"Processing {i + 1}/{len(actions)}: {action.action_type}")
            if self.known is not None and action.action_type not in self.known:
                results.append({"action_id": str(action.id), "status": "failed",
                                "error": f"Unknown action type: {action.action_type}"})
                continue
            ok = action.action_type not in self.fail
            entry: Dict[str, Any] = {"action_id": str(action.id), "status": "applied" if ok else "failed"}
            if ok:
                entry["result"] = {}
            else:
                entry["error"] = "refused"
            results.append(entry)
        return {"processed": len(results), "results": results, **(self.changes or {})}

    async def after_external(self, action: Dict[str, Any], execution_result: Dict[str, Any]) -> Dict[str, Any]:
        self.external.append({"action": action, "execution_result": execution_result})
        kind = action.get("action_type")
        if self.known is not None and kind not in self.known:
            return {"applied": False, "reason": f"no_spec_for_{kind}"}
        return {"applied": True}


class StaticCatalog:
    """An `ActionCatalog` over a table: action type -> (descriptive params, the parameter naming the target)."""

    def __init__(self, table: Optional[Dict[str, tuple[frozenset[str], Optional[str]]]] = None,
                 approver: str = "approver") -> None:
        self.table = table or {}
        self.approver = approver

    def descriptive_params(self, action_type: str) -> frozenset[str]:
        return self.table.get(action_type, (frozenset(), None))[0]

    def target_of(self, action_type: str, parameters: dict[str, Any]) -> Optional[str]:
        key = self.table.get(action_type, (frozenset(), None))[1]
        return str(parameters[key]) if key and key in parameters else None

    def may_be_withheld(self, origin: Optional[str]) -> bool:
        return origin != self.approver


assert isinstance(StaticCatalog(), object)  # an ActionCatalog structurally; `ActionCatalog` is a Protocol
_ = (ActionCatalog, RefusalScope, UUID)  # imported for the types adapters write against

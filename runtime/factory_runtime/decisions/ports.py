"""What the decision workflow asks of the product that runs it. Plain synchronous `Protocol`s: the activities call them
with `asyncio.to_thread` (the batch activity is itself sync, on the worker's thread pool, so heartbeats keep flowing).

Three ports and a value (`DecisionDefaults`). Not ports, on purpose: the notification (a host activity the workflow calls
by name, with today's payload), the link (a pure core function), the origin vocabulary (the product's views)."""

from typing import Any, Dict, List, Optional, Protocol

from .core.models import DecisionAction, HumanDecision, HumanDecisionCreate
from .core.records import DecisionFilter, ExecutionRun, StatusRecord
from .core.refusals import ActionCatalog

__all__ = ["ActionCatalog", "ActionExecutor", "DecisionStore"]


class DecisionStore(Protocol):
    """Where decisions live. **A write is the atomic unit**: whatever else a product must change in the same transaction
    (a record that follows the decision, notes settled) it does inside these methods, in its adapter. Errors are the
    module's: `DecisionNotFound`, `ReferenceNotFound`, `StateConflict` (core.errors)."""

    def create(self, data: HumanDecisionCreate) -> HumanDecision:
        """Write a decision, idempotent on `data.workflow_id`: a second call returns the row that is there, also when two
        retried calls race (use the database's ON CONFLICT, or catch the unique violation and read). A `workflow_id` of
        None is never a duplicate. A `withheld_by_id` that names nothing raises `ReferenceNotFound`; a kept refusal on
        a decision that is not REJECTED, `StateConflict`."""

    def record(self, update: StatusRecord) -> None:
        """Apply one status write in one transaction (it overwrites: see `StatusRecord`). Raises DecisionNotFound when
        `update.ref` names nothing, StateConflict when it keeps a refusal on a decision that is not REJECTED."""

    def get(self, ref: str) -> Optional[HumanDecision]:
        """By uuid or workflow id."""

    def find(self, selection: DecisionFilter) -> List[HumanDecision]:
        """Decisions matching every set field of the filter, oldest first, ties by id. No default limit."""

    def kept_refusals(self) -> List[HumanDecision]:
        """Rejected decisions whose refusal is kept and not lifted, by `decided_at` then id: `find_refusal` names the oldest
        match. (Lifting a refusal is the product's business: no workflow reads it.)"""


class ActionExecutor(Protocol):
    """Carries out what an approved decision says. The product's adapter owns how (its registry, its shared resources)."""

    def run_internal(self, actions: List[DecisionAction], run: ExecutionRun) -> Dict[str, Any]:
        """Execute the INTERNAL actions as one batch (SYNC: it blocks). Returns `{"processed": n, "results": [...],
        **changes}` exactly as the recorded activity result has it; a per-action failure is in `results`, not raised."""

    async def after_external(self, action: Dict[str, Any], execution_result: Dict[str, Any]) -> Dict[str, Any]:
        """The side effects of an EXTERNAL action a person recorded as done. Returns `{"applied": bool, ...}`."""

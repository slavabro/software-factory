"""What crosses the ports: the arguments of a store and an executor, and the defaults a run starts with.

New in the module (FamilyOffice's DAL took these as loose arguments); no field of a recorded history is among them."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from .models import RefusalScope


@dataclass(frozen=True)
class StatusRecord:
    """One status write, whole. The store applies it in a single transaction, merging the live actions and the chosen
    option into the decision's content itself (a read-modify-write across two sessions would race)."""

    ref: str  # a decision's uuid or its workflow id
    status: str
    user_comment: Optional[str] = None
    decided_at: Optional[datetime] = None
    executed_at: Optional[datetime] = None
    actions: List[Dict[str, Any]] = field(default_factory=list)
    chosen_option: Optional[str] = None
    # What a reject kept: written only when the workflow sent it (`has_refusal`), so other updates leave it alone
    has_refusal: bool = False
    kept_refusal: Optional[RefusalScope] = None


@dataclass(frozen=True)
class DecisionFilter:
    """What `DecisionStore.find` selects; every field narrows. A new need adds a field, never a method."""

    statuses: Optional[List[str]] = None
    topic_key: Optional[str] = None
    origin: Optional[str] = None
    limit: Optional[int] = None


@dataclass(frozen=True)
class ExecutionRun:
    """What an executor needs from the activity that calls it, passed in because an adapter cannot reach the
    activity's context: the decision's workflow id (the same on every attempt), who raised it, and the heartbeat."""

    workflow_id: str
    origin: str
    heartbeat: Callable[..., None]


@dataclass(frozen=True)
class DecisionDefaults:
    """What a run starts with, read once by `resolve_decision_defaults_activity` and recorded in history, so a replay
    reuses the values the original run saw. A product builds it from its settings."""

    timeout_days: int
    completion_mode: str
    activity_timeout_seconds: int
    execution_timeout_days: int
    internal_action_timeout_seconds: int

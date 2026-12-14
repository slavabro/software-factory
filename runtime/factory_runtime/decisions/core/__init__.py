"""The decision core: models, rules, links and the matcher. Standard library and pydantic only (the contract check
enforces it). The workflow's sandbox passes this package through (PASSTHROUGH_MODULES)."""

from .errors import DecisionNotFound, ReferenceNotFound, StateConflict
from .links import DECISION_QUERY_KEY, INBOX_PATH, NEEDS_YOU, decision_link
from .models import *  # noqa: F401,F403 — the whole model surface
from .records import DecisionDefaults, DecisionFilter, ExecutionRun, StatusRecord
from .refusals import ActionCatalog, find_refusal, offered_refusal, refusal_matches, refusal_options

from . import models as _models

__all__ = [
    *_models.__all__,
    "ActionCatalog", "DECISION_QUERY_KEY", "DecisionDefaults", "DecisionFilter", "DecisionNotFound", "ExecutionRun",
    "INBOX_PATH", "NEEDS_YOU", "PASSTHROUGH_MODULES", "ReferenceNotFound", "StateConflict", "StatusRecord",
    "decision_link", "find_refusal", "offered_refusal", "refusal_matches", "refusal_options",
]

PASSTHROUGH_MODULES = ("factory_runtime.decisions.core",)

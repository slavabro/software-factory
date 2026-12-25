"""The process engine: processes written as YAML steps, run by Temporal workflows a product declares on
`ProcessWorkflowBase`, and the schedules and on-demand runs that start them (docs/designs/process-engine.md).

This package exports only workflow-side code (it imports nothing but temporalio and the standard library), so the
workflow sandbox sees no client code. The client side is imported from its modules: `factory_runtime.process.files`
(loading and discovery), `.schedules` (Temporal Schedules from process files), `.runs` (on-demand runs) and
`.settings` (`ProcessSettings`).
"""

from factory_runtime.process.base import ProcessWorkflowBase
from factory_runtime.process.errors import (
    PROCESS_DEFINITION_ERROR,
    ProcessValidationError,
    definition_error,
)
from factory_runtime.process.once import once_per_cause
from factory_runtime.process.steps import (
    ACTIVITY_OPTIONS,
    BUILTIN_STEP_TYPES,
    COMMON_STEP_KEYS,
    STEP_RETRY,
    StepContext,
    StepFn,
    StepType,
    activity_step,
    build_step_retry_policy,
    for_each_step,
    pause_step,
    workflow_step,
)
from factory_runtime.process.templates import (
    ConditionError,
    evaluate_condition,
    resolve_argument,
    safe_eval_condition,
)
from factory_runtime.process.validation import PARALLEL_INTERPRETERS, process_problems, validate_process

__all__ = [
    "ACTIVITY_OPTIONS",
    "BUILTIN_STEP_TYPES",
    "COMMON_STEP_KEYS",
    "ConditionError",
    "PARALLEL_INTERPRETERS",
    "PROCESS_DEFINITION_ERROR",
    "ProcessValidationError",
    "STEP_RETRY",
    "ProcessWorkflowBase",
    "StepContext",
    "StepFn",
    "StepType",
    "activity_step",
    "build_step_retry_policy",
    "definition_error",
    "evaluate_condition",
    "for_each_step",
    "once_per_cause",
    "pause_step",
    "process_problems",
    "resolve_argument",
    "safe_eval_condition",
    "validate_process",
    "workflow_step",
]


def __getattr__(name: str) -> object:
    """`DEFAULT_STEP_MAX_ATTEMPTS` is retired: STEP_RETRY says how a step is retried (one try). Kept readable, with a
    warning, so a product that imports it still loads."""
    if name == "DEFAULT_STEP_MAX_ATTEMPTS":
        import warnings

        warnings.warn("DEFAULT_STEP_MAX_ATTEMPTS is retired: use STEP_RETRY (Temporal tries a step once)",
                      DeprecationWarning, stacklevel=2)
        return STEP_RETRY.maximum_attempts
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

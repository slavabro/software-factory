"""The `decision` step: the human-in-the-loop gate, as a step type of the process engine (`factory_runtime.process`).
The one product convention it needs, the origin a process stands for when a step names none, is an argument
(`make_decision_step`).

It starts `DecisionWorkflow` as a child and waits for the verdict: the defaults activity at most once per run (decision
steps running at once in a parallel process share the one call) and only when a step leaves a defaulted key out, the
supersede activity only for a step with a `topic_key`, then the child with `REQUEST_CANCEL`. A child that ends in a status
the step doesn't know fails the step with a non-retryable `DecisionStatusError`."""

from datetime import timedelta
from typing import Any, Awaitable, Callable, Dict, Optional

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ApplicationError

from factory_runtime.process import DEFAULT_STEP_MAX_ATTEMPTS, ProcessWorkflowBase, StepContext, StepType

# Pure Pydantic models: share the host's module objects instead of re-importing them in the sandbox on every load.
with workflow.unsafe.imports_passed_through():
    from factory_runtime.decisions.core import (
        DECISION_STATUSES,
        CompletionMode,
        DecisionContent,
        DecisionStatus,
        DecisionStepResult,
        DECISION_STEP_OPTIONAL_KEYS,
        DECISION_STEP_REQUIRED_KEYS,
        DecisionWorkflowInput,
        SupersedeTopicInput,
        check_decision_step,
        generate_decision_workflow_id,
    )

# The one activity a decision step with a `topic_key` runs before its child (never for a step without one, so existing
# processes replay unchanged).
SUPERSEDE_TOPIC_ACTIVITY = "supersede_topic_decision_activity"
SUPERSEDE_TOPIC_TIMEOUT = timedelta(seconds=30)

# The product's activity that resolves the decision defaults (origin, process_name, insight, content_type). Workflow code
# never reads settings: the result lands in history, so replay stays deterministic.
PROCESS_DEFAULTS_ACTIVITY = "resolve_process_defaults_activity"
PROCESS_DEFAULTS_TIMEOUT = timedelta(seconds=10)

_DEFAULTS_KEY = "decision_defaults"  # key in `wf.step_state` holding this run's defaults (`wf.once`)
DECISION_STATUS_ERROR = "DecisionStatusError"  # a child status the step doesn't know fails the step with this type


async def _process_defaults(wf: ProcessWorkflowBase) -> Dict[str, Any]:
    """The decision defaults, fetched once per run (`wf.once`: in the run's `step_state`, never on a module)."""

    async def fetch() -> Dict[str, Any]:
        found: Dict[str, Any] = await workflow.execute_activity(
            PROCESS_DEFAULTS_ACTIVITY,
            start_to_close_timeout=PROCESS_DEFAULTS_TIMEOUT,
            retry_policy=RetryPolicy(maximum_attempts=DEFAULT_STEP_MAX_ATTEMPTS),
            result_type=dict,
        )
        return found

    result: Dict[str, Any] = await wf.once(_DEFAULTS_KEY, fetch)
    return result


def make_decision_step(
    origin_for: Callable[[Dict[str, Any]], Optional[str]],
) -> Callable[[ProcessWorkflowBase, Dict[str, Any], StepContext], Awaitable[Dict[str, Any]]]:
    """The step function. `origin_for(metadata)` is the origin string a process's decisions carry when a step names none,
    read from the process's `metadata` (None when it says nothing): the one convention a product brings."""

    async def decision_step(wf: ProcessWorkflowBase, step: Dict[str, Any], ctx: StepContext) -> Dict[str, Any]:
        """Start DecisionWorkflow for this step and return its DecisionStepResult (as JSON).

        `subject` is required (what the person approves). Omitted `origin` is `origin_for(process metadata)`;
        omitted `process_name` / `insight` / `content_type` (and `origin` when that says nothing) come from the defaults
        activity. The decision id uses `ctx.unique_id`, so each `for_each` iteration gets its own."""
        content_ref = step.get("content")
        step_origin = step.get("origin") or origin_for(ctx.process_def.get("metadata") or {})
        needs_defaults = (
            step_origin is None
            or any(step.get(key) is None for key in ("process_name", "insight"))
            or (not content_ref and step.get("content_type") is None)
        )
        defaults = await _process_defaults(wf) if needs_defaults else {}

        origin = ctx.resolve(step_origin or defaults.get("decision_origin"))
        process_name = ctx.resolve(step.get("process_name", defaults.get("decision_process_name")))
        subject = ctx.resolve(step["subject"])  # what the person approves has no default: every decision step says it
        insight = ctx.resolve(step.get("insight", defaults.get("decision_insight")))

        workflow.logger.debug(f"Decision step content_ref: {content_ref}")
        if content_ref:  # Option A: reference pre-built content
            resolved_content = ctx.resolve(content_ref)
            workflow.logger.debug(f"Resolved content type: {type(resolved_content).__name__}")
            if isinstance(resolved_content, dict):
                workflow.logger.debug(f"Resolved content keys: {list(resolved_content.keys())}")
                if "data" in resolved_content and isinstance(resolved_content["data"], dict):
                    workflow.logger.debug(f"Content data keys: {list(resolved_content['data'].keys())}")
                    if "actions" in resolved_content["data"]:
                        actions = resolved_content["data"]["actions"]
                        workflow.logger.debug(f"Actions count: {len(actions)}")
                        if actions and isinstance(actions[0], dict):
                            workflow.logger.debug(f"First action keys: {list(actions[0].keys())}")
                if "type" in resolved_content and "data" in resolved_content:
                    content = DecisionContent(**resolved_content)
                else:  # raw data dict without DecisionContent structure: wrap it
                    content = DecisionContent(type="data", data=resolved_content)
            else:
                content = resolved_content
        else:  # Option B: build inline
            content_type = step.get("content_type", defaults.get("decision_content_type"))
            content = DecisionContent(type=content_type, data=ctx.resolve(step.get("content_data", {})))  # type: ignore[arg-type]

        timeout_days = step.get("timeout_days")
        completion_mode_str = step.get("completion_mode")
        completion_mode = CompletionMode(completion_mode_str) if completion_mode_str else None
        notify = step.get("notify", True)  # default True, matching DecisionWorkflowInput
        topic_key = ctx.resolve(step.get("topic_key"))  # at most one PENDING decision per topic

        decision_input = DecisionWorkflowInput(
            origin=origin,
            process_name=process_name,
            subject=subject,
            content=content,
            insight=insight,
            timeout_days=timeout_days,
            completion_mode=completion_mode,
            notify=notify,
            topic_key=topic_key,
        )

        # Decision id linked to the parent workflow; the unique id carries the for_each index, so each iteration gets
        # its own decision.
        parent_workflow_id = workflow.info().workflow_id
        decision_id = generate_decision_workflow_id(
            origin=origin,
            process_name=process_name,
            unique_id=f"{ctx.unique_id}-{parent_workflow_id[-8:]}",
        )

        # A newer proposal on the topic replaces the open one. Best effort: a final failure is logged and the new
        # decision still starts (two may then be open until one ends or the next proposal supersedes both).
        if topic_key:
            try:
                await workflow.execute_activity(
                    SUPERSEDE_TOPIC_ACTIVITY,
                    SupersedeTopicInput(topic_key=topic_key, superseded_by=decision_id),
                    start_to_close_timeout=SUPERSEDE_TOPIC_TIMEOUT,
                    retry_policy=RetryPolicy(maximum_attempts=DEFAULT_STEP_MAX_ATTEMPTS),
                    summary="Supersede open decision",
                )
            except Exception as e:
                workflow.logger.warning(f"Could not supersede open decisions on topic '{topic_key}': {e}")

        workflow.logger.debug(f"Starting decision workflow '{decision_id}' for step '{ctx.unique_id}'")

        # REQUEST_CANCEL (not the TERMINATE default) lets the decision persist CANCELLED on its way out when this
        # process is cancelled.
        result = await workflow.execute_child_workflow(
            "DecisionWorkflow",
            decision_input.model_dump(mode="json"),
            id=decision_id,
            task_queue=workflow.info().task_queue,
            parent_close_policy=workflow.ParentClosePolicy.REQUEST_CANCEL,
        )

        # The final status becomes the step's outcome (one spec per status; no default)
        try:
            status = DecisionStatus(result.get("status"))
        except ValueError:
            raise ApplicationError(
                f"Decision {decision_id} ended in status {result.get('status')!r}, which the decision step doesn't "
                f"know (known: {sorted(s.value for s in DecisionStatus)})",
                type=DECISION_STATUS_ERROR,
                non_retryable=True,
            ) from None
        step_result = DecisionStepResult(
            decision_id=decision_id,
            outcome=DECISION_STATUSES[status].step_outcome,
            execution_summary=result.get("execution_summary"),
            user_comment=result.get("user_comment"),
        )
        return step_result.model_dump(mode="json")

    return decision_step


def decision_step_type(origin_for: Callable[[Dict[str, Any]], Optional[str]]) -> StepType:
    """The `decision` step type for a product's process engine: its shape (the keys a step must and may have, and the
    check of their values) with `make_decision_step`'s function. Allowed inside `for_each`."""
    return StepType(
        make_decision_step(origin_for),
        for_each=True,
        required=DECISION_STEP_REQUIRED_KEYS,
        optional=DECISION_STEP_OPTIONAL_KEYS,
        check=check_decision_step,
    )

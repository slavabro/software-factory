"""What Temporal's visibility can find a flow's workflow by: the engine's search attributes (Keyword), one owner.

`ops.ensure_namespace` registers KEYS on the namespace; every FlowWorkflow start sets `at_start`, and the workflow sets
RUN once its run is made. A query across runs (`list_workflows`) reads these, not a copy of them kept here.
"""

from __future__ import annotations

from temporalio.common import SearchAttributeKey, SearchAttributePair, TypedSearchAttributes

from engine.models import FlowInput

PROJECT = SearchAttributeKey.for_keyword("FactoryProject")  # the project id the flow belongs to
PROCESS = SearchAttributeKey.for_keyword("FactoryProcess")  # the flow's id
RUN = SearchAttributeKey.for_keyword("FactoryRun")  # the run log's id of the run the workflow drives
TRIGGER = SearchAttributeKey.for_keyword("FactoryTrigger")  # what started it: manual, schedule or event
# a flow that decides at its trigger (sdlc.trigger_read): how its read there ended, one of READ_ENDS; its words in the
# memo's `read`. Each read is one execution (a coalesced flow's chain goes on as new for each), so visibility counts them
READ = SearchAttributeKey.for_keyword("FactoryRead")
READ_ENDS = ("started", "idle", "refused")  # a run started; it found nothing to do; the start was refused after it
KEYS = (PROJECT, PROCESS, RUN, TRIGGER, READ)


def read_end(started: bool, idle: bool) -> str:
    return "started" if started else "idle" if idle else "refused"


def at_start(inp: FlowInput) -> TypedSearchAttributes:
    """What a FlowWorkflow is started with (its run is made inside it, so RUN comes later)."""
    return TypedSearchAttributes([SearchAttributePair(PROJECT, inp.ref.project_id),
                                  SearchAttributePair(PROCESS, inp.ref.process), SearchAttributePair(TRIGGER, inp.trigger)])

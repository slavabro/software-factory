"""The one way a face changes a project's settings (CLAUDE.md rule 9): the Tasks page, CI's settings, the delivery
policy and a template override each check and preview the change themselves, then call `change`, which starts the
catalog's `settings.change` action (its flow opens the PR: sfactory/settingskinds.py) and waits briefly for its link.
A refusal is an `ops.OpError` with the reason in words.
"""

from __future__ import annotations

import asyncio
import json

from temporalio.client import Client

from engine import actions, ops
from engine.factory import runlog as factory_runlog
from engine.settings import EngineSettings

ACTION = "settings.change"


def _link(run_id: str) -> str:
    """The PR the run's step left as its link ("" when it left none)."""
    for out in reversed(factory_runlog.outputs(run_id)):
        for link in out.get("links") or []:
            if isinstance(link, dict) and link.get("url"):
                return str(link["url"])
    return ""


def _said(run_id: str) -> str:
    """Why the run's step failed, as it said it (its note, else its summary)."""
    for out in reversed(factory_runlog.outputs(run_id)):
        if out.get("note") or out.get("summary"):
            return str(out.get("note") or out.get("summary"))
    return ""


async def change(client: Client, settings: EngineSettings, project_id: str, kind: str, name: str,
                 fields: dict[str, str], who: str, person: bool) -> dict[str, str]:
    """Start settings.change, wait for it, and return {"url", "workflow"} from the step's link. A run still going after
    `actions.LIGHT_RUN_WAIT` gives url "" (the change was started: its run says how it ends); a failed run is an
    OpError with the run's summary."""
    from engine.workflows.flow import FlowWorkflow

    acted = await actions.act(client, settings, project_id, ACTION,
                              given={"kind": kind, "name": name, "values": json.dumps(fields) if fields else ""},
                              who=who, person=person)
    handle = client.get_workflow_handle_for(FlowWorkflow.run, acted.workflow_id)
    try:
        ended = await asyncio.wait_for(handle.result(), actions.LIGHT_RUN_WAIT)
    except TimeoutError:
        return {"url": "", "workflow": acted.workflow_id}
    if ended.state != "ok":
        said = ended.summary or await asyncio.to_thread(_said, ended.run_id)
        raise ops.OpError(f"{acted.plan.flow_name} {ended.state}: {said or 'see its run'}")
    url = await asyncio.to_thread(_link, ended.run_id)
    return {"url": url, "workflow": acted.workflow_id}

"""The one way a face changes a project's settings (CLAUDE.md rule 9): the Tasks page, CI's settings, the delivery
policy and a template override each check and preview the change themselves, then call `change`, which starts the
catalog's `settings.change` action (its flow opens the PR: sfactory/settingskinds.py) and returns once its run is
recorded; the run's page and Runs show the PR as it is opened.
A refusal is an `ops.OpError` with the reason in words.
"""

from __future__ import annotations

import json

from temporalio.client import Client

from engine import actions
from engine.settings import EngineSettings

ACTION = "settings.change"


async def change(client: Client, settings: EngineSettings, project_id: str, kind: str, name: str,
                 fields: dict[str, str], who: str, person: bool) -> dict[str, str]:
    """Start settings.change and return {"url", "workflow"} once its run is recorded, never waiting on the run: the
    PR's link ("url") is the run's to give, on its page and in Runs, which show it as it goes. A refused start is an
    OpError with why."""
    acted = await actions.act(client, settings, project_id, ACTION,
                              given={"kind": kind, "name": name, "values": json.dumps(fields) if fields else ""},
                              who=who, person=person)
    return {"url": "", "workflow": acted.workflow_id}

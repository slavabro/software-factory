"""A step hands work over: the engine starts the actions it names, on any target, through the same action service a
person's Start uses (engine/actions.py). The step's block says which actions it may start (`hands_over`); a start that
takes a slot is held to the limit where the run is recorded (runlog.Slots). Safe to run twice: each start carries
`handover` = <run>.<step>.<attempt>.<n> in its run's data and as its once-only workflow key."""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from temporalio.client import Client
from temporalio.exceptions import WorkflowAlreadyStartedError

from engine import actions, ops
from engine.factory import runlog as factory_runlog
from engine.settings import EngineSettings


def _done(project_id: str, handover: str) -> bool:
    return any(r.data.get("handover") == handover for r in factory_runlog.runs(project_id))


async def hand_over(client: Client, settings: EngineSettings, project_id: str, source: str,
                    allowed: Collection[str], starts: Sequence[Mapping[str, Any]], depth: int = 0,
                    held: str = "") -> list[str]:
    """Start each of `starts`; one that can't start never stops the others. What happened to each, in words.
    `held`: why nothing more may start now ("" when it may); what an earlier try started is still said."""
    said = []
    for n, item in enumerate(starts):
        handover, action, subject, flow = f"{source}.{n}", item["action"], item["subject"], item["flow"]
        what = subject or action
        if action not in allowed:
            said.append(f"{what} not started: this step may not start {action}")
            continue
        if await asyncio.to_thread(_done, project_id, handover):  # an earlier try of this step started it
            said.append(f"{what} started")
            continue
        if held:
            said.append(f"{what} not started: {held}")
            continue
        try:
            checked = await asyncio.to_thread(actions.plan, settings, project_id, action, subject, flow, item["given"])
            if checked.ok and checked.held_for_spend:
                said.append(f"{what} not started: the spend switch is off")
                continue
            await actions.act(client, settings, project_id, action, subject, flow, item["given"], who="factory",
                              person=False, extra={**item["data"], "handover": handover, "started_because": item["note"]},
                              key=f"handover-{handover}", capped=True, depth=depth)
            said.append(f"{what} started in {checked.flow}")
        except ops.OpError as e:
            said.append(f"{what} not started: {e}")
        except WorkflowAlreadyStartedError:  # an earlier try asked for it, and no run of it is recorded
            said.append(f"{what} was already handed over: see Runs")
    return said

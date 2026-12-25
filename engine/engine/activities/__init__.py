"""Every activity the engine's worker registers, by the string names workflows call them with."""

from __future__ import annotations

from typing import Any, Callable

from temporalio.client import Client

from engine.activities.agent import run_agent_session
from engine.activities.ci import CiActivities
from engine.activities.feeds import FeedActivities
from engine.activities.flows import FlowActivities
from engine.activities.production import ProductionActivities
from engine.activities.repo import deliver_report, prepare_worktree, remove_worktree
from engine.activities.support import SupportActivities
from engine.activities.upkeep import sweep_test_servers
from engine.settings import EngineSettings


def all_activities(client: Client, settings: EngineSettings) -> list[Callable[..., Any]]:
    flows = FlowActivities(client, settings)
    feeds = FeedActivities(client, settings)
    prod = ProductionActivities()
    support = SupportActivities(client, settings)
    return [
        prepare_worktree,
        run_agent_session,
        deliver_report,
        remove_worktree,
        flows.flow_start,
        flows.flow_next,
        flows.flow_hold,
        flows.flow_place,
        flows.flow_away,
        flows.flow_begin,
        flows.flow_check,
        flows.flow_end,
        flows.flow_close,
        flows.flow_fail,
        flows.flow_exec,
        flows.pr_wanted,
        flows.pr_listen,
        flows.pr_poke,
        flows.flow_wait,
        flows.flow_answer,
        flows.flow_resume,
        flows.flow_wake,
        flows.emit_event,
        flows.poll_events,
        flows.send_missed,
        feeds.feed_read,
        CiActivities().ci_control,
        prod.plan,
        prod.request,
        prod.check,
        prod.waits,
        prod.done,
        sweep_test_servers,
        support.support_take,
        support.support_sweep,
    ]

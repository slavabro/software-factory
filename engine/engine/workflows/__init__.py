import sys
from datetime import timedelta

from engine.workflows.ci import CiControl
from engine.workflows.delivery import DeliveryControl
from engine.workflows.events import EventPoll
from engine.workflows.feed import MOVE, FeedWorkflow
from engine.workflows.flow import FlowWorkflow
from engine.workflows.rollout import RolloutWorkflow
from engine.workflows.upkeep import AutoDeploy, TestServerSweep

WORKFLOWS = [FlowWorkflow, EventPoll, CiControl, TestServerSweep, AutoDeploy, FeedWorkflow, RolloutWorkflow,
             DeliveryControl]

# The engine's own upkeep: never a person's run nor a flow's, so none may keep an old build alive. At a deploy each
# moves to the new build (ops.move_upkeep): an entity that runs on (a feed) takes the MOVE signal and continues as new
# onto the current build; a scheduled pass ends within minutes, and the next one starts on the new build. Every other
# workflow (a flow's run, a rollout) finishes on the build it started on.
UPKEEP = (FeedWorkflow, CiControl, DeliveryControl, EventPoll, TestServerSweep, AutoDeploy)
MOVES = tuple(w for w in UPKEEP if callable(getattr(w, MOVE, None)))  # those that take MOVE; the others end
# The longest an upkeep run stays open on its build: each workflow's module owns its own (LONGEST, from the timeouts
# its activities run with); a deploy waits for upkeep at most this and a margin (ops.upkeep_patience()).
UPKEEP_LONGEST: timedelta = max(sys.modules[w.__module__].LONGEST for w in UPKEEP)

__all__ = ["MOVE", "MOVES", "UPKEEP", "UPKEEP_LONGEST", "WORKFLOWS", "CiControl", "DeliveryControl", "EventPoll", "FeedWorkflow",
           "FlowWorkflow", "RolloutWorkflow", "TestServerSweep", "AutoDeploy"]

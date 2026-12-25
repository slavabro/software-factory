
from engine.workflows.ci import CiControl
from engine.workflows.events import EventPoll
from engine.workflows.feed import MOVE, FeedWorkflow
from engine.workflows.flow import FlowWorkflow
from engine.workflows.prlisten import PrListen
from engine.workflows.rollout import RolloutWorkflow
from engine.workflows.support import SupportSignal
from engine.workflows.upkeep import TestServerSweep

WORKFLOWS = [FlowWorkflow, EventPoll, CiControl, TestServerSweep, FeedWorkflow, RolloutWorkflow, SupportSignal, PrListen]

# The engine's own upkeep: never a person's run nor a flow's, so none may keep an old build alive. At a deploy each
# moves to the new build (ops.move_upkeep): an entity that runs on (a feed, a project's pull request streams) takes
# the MOVE signal and continues as new onto the current build; a scheduled pass ends within minutes, and the next one
# starts on the new build. Every other workflow (a flow's run, a rollout) finishes on the build it started on.
UPKEEP = (FeedWorkflow, CiControl, EventPoll, TestServerSweep, PrListen)
MOVES = tuple(w for w in UPKEEP if callable(getattr(w, MOVE, None)))  # those that take MOVE; the others end

__all__ = ["MOVE", "MOVES", "UPKEEP", "WORKFLOWS", "CiControl", "EventPoll", "FeedWorkflow",
           "FlowWorkflow", "PrListen", "RolloutWorkflow", "SupportSignal", "TestServerSweep"]

from engine.workflows.ci import CiControl
from engine.workflows.events import EventPoll
from engine.workflows.feed import FeedWorkflow
from engine.workflows.flow import FlowWorkflow
from engine.workflows.upkeep import TestServerSweep

WORKFLOWS = [FlowWorkflow, EventPoll, CiControl, TestServerSweep, FeedWorkflow]

__all__ = ["WORKFLOWS", "CiControl", "EventPoll", "FeedWorkflow", "FlowWorkflow", "TestServerSweep"]

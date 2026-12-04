from engine.workflows.ci import CiControl
from engine.workflows.events import EventPoll
from engine.workflows.flow import FlowWorkflow
from engine.workflows.upkeep import TestServerSweep

WORKFLOWS = [FlowWorkflow, EventPoll, CiControl, TestServerSweep]

__all__ = ["WORKFLOWS", "CiControl", "EventPoll", "FlowWorkflow", "TestServerSweep"]

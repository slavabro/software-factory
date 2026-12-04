from engine.workflows.ci import CiControl
from engine.workflows.events import EventPoll
from engine.workflows.flow import FlowWorkflow

WORKFLOWS = [FlowWorkflow, EventPoll, CiControl]

__all__ = ["WORKFLOWS", "CiControl", "EventPoll", "FlowWorkflow"]

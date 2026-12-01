from engine.workflows.events import EventPoll
from engine.workflows.flow import FlowWorkflow

WORKFLOWS = [FlowWorkflow, EventPoll]

__all__ = ["WORKFLOWS", "EventPoll", "FlowWorkflow"]

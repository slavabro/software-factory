"""What support asks of the system that runs it. Each has conformance cases in testing/cases.py."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from typing import Protocol

from .core import model
from .core.operations import Operation, Outcome
from .core.policy import Policy
from .core.signals import Signal

Rule = Callable[[model.Case], model.Case | None]


class CaseLog(Protocol):
    def take(self, project: str, signal: Signal, now: dt.datetime, policy: Policy) -> tuple[model.Case | None, str]:
        """Apply `model.take` atomically, and keep when a cause last cleared whether or not a case is open. The same
        signal id again changes nothing: (its case, "duplicate")."""

    def move(self, case_id: int, rule: Rule, attempt: model.Attempt | None = None) -> model.Case | None:
        """Apply a rule of model.py to the case as it is now, atomically: the case after, kept with the attempt, which
        replaces the one of the same run and level. A rule that gives None, or no such case: nothing is kept, None."""

    def get(self, case_id: int) -> model.Case | None: ...

    def cases(self, project: str, closed: bool = False) -> list[model.Case]:
        """A project's open cases, or with `closed` all of them, oldest first."""

    def attempts(self, case_id: int) -> list[model.Attempt]: ...


class Operator(Protocol):
    def run(self, operation: Operation, case: model.Case) -> Outcome:
        """Do it. Support calls it at most once per try. Never raises for a thing that cannot be done: `done` is False
        and `says` why."""


class Tickets(Protocol):
    def file_once(self, marker: str, title: str, body: str, kind: str) -> str:
        """The key of the ticket that carries `marker`, made open (never approved) when there is none."""

    def status(self, key: str) -> str:
        """"open", "done" or "dropped"."""


class Notifier(Protocol):
    def send(self, title: str, message: str) -> bool:
        """Whether it was delivered; never raises."""

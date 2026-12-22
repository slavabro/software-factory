"""The module's ports in memory, for a product's tests and the module's own conformance cases."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from dataclasses import replace

from ..core import model
from ..core.operations import Operation, Outcome
from ..core.policy import Policy
from ..core.signals import Signal
from ..ports import Rule


class MemoryCaseLog:
    def __init__(self) -> None:
        self._cases: dict[int, model.Case] = {}
        self._attempts: list[model.Attempt] = []
        self._seen: dict[tuple[str, str], int] = {}
        self._cleared: dict[tuple[str, str], str] = {}

    def take(self, project: str, signal: Signal, now: dt.datetime, policy: Policy) -> tuple[model.Case | None, str]:
        if (project, signal.id) in self._seen:
            return self.get(self._seen[(project, signal.id)]), "duplicate"
        mine = [c for c in self.cases(project, closed=True) if c.key == signal.key]
        open_case = next((c for c in mine if c.state != model.CLOSED), None)
        last_closed = max((c for c in mine if c.state == model.CLOSED), key=lambda c: c.closed, default=None)
        cause = (project, signal.key)
        case, what = model.take(open_case, last_closed, self._cleared.get(cause, ""), signal, project, now, policy)
        if signal.clears:
            self._cleared[cause] = max(signal.at, self._cleared.get(cause, ""))
        if case is None:
            return None, what
        if not case.id:
            case = replace(case, id=len(self._cases) + 1)
        self._cases[case.id] = case
        self._seen[(project, signal.id)] = case.id
        return case, what

    def move(self, case_id: int, rule: Rule, attempt: model.Attempt | None = None) -> model.Case | None:
        held = self._cases.get(case_id)
        case = rule(held) if held is not None else None
        if case is None:
            return None
        self._cases[case_id] = case
        if attempt is not None:
            same = (attempt.case, attempt.run, attempt.level)
            self._attempts = [a for a in self._attempts if (a.case, a.run, a.level) != same] + [attempt]
        return case

    def get(self, case_id: int) -> model.Case | None:
        return self._cases.get(case_id)

    def cases(self, project: str, closed: bool = False) -> list[model.Case]:
        return [c for _, c in sorted(self._cases.items())
                if c.project == project and (closed or c.state != model.CLOSED)]

    def attempts(self, case_id: int) -> list[model.Attempt]:
        return [a for a in self._attempts if a.case == case_id]


class MemoryOperator:
    """Records what it is asked to do; `outcomes`: what comes of an operation, by id (done, unless it says)."""

    def __init__(self, outcomes: Mapping[str, Outcome] | None = None) -> None:
        self.outcomes = dict(outcomes or {})
        self.calls: list[tuple[str, int]] = []

    def run(self, operation: Operation, case: model.Case) -> Outcome:
        self.calls.append((operation.id, case.id))
        return self.outcomes.get(operation.id, Outcome(True, operation.says))


class MemoryTickets:
    def __init__(self) -> None:
        self.filed: dict[str, dict[str, str]] = {}  # by key
        self._by_marker: dict[str, str] = {}

    def file_once(self, marker: str, title: str, body: str, kind: str) -> str:
        if marker not in self._by_marker:
            key = f"T-{len(self.filed) + 1}"
            self._by_marker[marker] = key
            self.filed[key] = {"marker": marker, "title": title, "body": body, "kind": kind, "status": "open"}
        return self._by_marker[marker]

    def status(self, key: str) -> str:
        return self.filed[key]["status"] if key in self.filed else "open"


class MemoryNotifier:
    def __init__(self, delivers: bool = True) -> None:
        self.delivers = delivers
        self.sent: list[tuple[str, str]] = []

    def send(self, title: str, message: str) -> bool:
        self.sent.append((title, message))
        return self.delivers

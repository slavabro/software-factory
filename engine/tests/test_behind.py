"""Runs that wait for the engine's build to catch up with their repo (engine/behind.py): each waiter is recorded before
it waits, so the deploy that makes a new build current tells every one of them (`tell`) whichever comes first; a
second start of the same flow on the same subject joins the open waiter instead of waiting beside it; and no time
decides any of it."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from typing import Any

from temporalio.client import WorkflowExecutionStatus
from temporalio.service import RPCError, RPCStatusCode

import isolation  # noqa: F401 — the user's state is never touched
from engine import behind
from engine.settings import EngineSettings


class Handle:
    def __init__(self, client: "Client", workflow_id: str) -> None:
        self.client, self.workflow_id = client, workflow_id

    async def signal(self, name: str) -> None:
        if self.workflow_id in self.client.gone:
            raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")
        self.client.told.append((self.workflow_id, name))

    async def describe(self) -> Any:
        if self.workflow_id in self.client.gone:
            raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")
        status = WorkflowExecutionStatus.TERMINATED if self.workflow_id in self.client.closed \
            else WorkflowExecutionStatus.RUNNING
        return type("Described", (), {"status": status})()


class Client:
    def __init__(self) -> None:
        self.told: list[tuple[str, str]] = []
        self.gone: set[str] = set()  # never known to the server, or no longer kept
        self.closed: set[str] = set()  # ended (a person terminated it)

    def get_workflow_handle(self, workflow_id: str) -> Handle:
        return Handle(self, workflow_id)


class Behind(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = EngineSettings(state=Path(tmp.name))
        self.client = Client()

    def is_open(self, workflow_id: str) -> bool:
        return asyncio.run(behind.is_open(self.client, workflow_id))  # type: ignore[arg-type]

    def test_a_waiter_is_recorded_and_a_second_start_of_the_same_work_joins_it(self) -> None:
        key = behind.flow_key("local/demo", "demo", "task", "T-1")
        self.assertEqual(behind.wait(self.settings, key, "w1", self.is_open), "")
        self.assertEqual(behind.wait(self.settings, key, "w2", self.is_open), "w1")  # no second waiter beside it
        self.assertEqual(behind.wait(self.settings, key, "w1", self.is_open), "")  # the waiter itself, asked again
        other = behind.flow_key("local/demo", "demo", "task", "T-2")
        self.assertEqual(behind.wait(self.settings, other, "w3", self.is_open), "")  # other work waits on its own
        self.assertEqual(sorted(behind.waiters(self.settings)), ["w1", "w3"])

    def test_a_waiter_that_ended_without_going_on_is_replaced_by_the_next_start(self) -> None:
        key = behind.flow_key("local/demo", "demo", "task", "T-1")
        behind.wait(self.settings, key, "w1", self.is_open)
        self.client.closed.add("w1")  # terminated by hand: it never went on
        self.assertEqual(behind.wait(self.settings, key, "w2", self.is_open), "")
        self.assertEqual(behind.waiters(self.settings), ["w2"])

    def test_a_waiter_that_went_on_is_no_longer_one_and_another_s_record_stays(self) -> None:
        key = behind.flow_key("local/demo", "demo", "task", "T-1")
        behind.wait(self.settings, key, "w1", self.is_open)
        behind.went_on(self.settings, key, "w2")  # not its record
        self.assertEqual(behind.waiters(self.settings), ["w1"])
        behind.went_on(self.settings, key, "w1")
        self.assertEqual(behind.waiters(self.settings), [])

    def test_the_new_build_tells_every_waiter_once_and_forgets_those_the_server_no_longer_has(self) -> None:
        for n in (1, 2, 3):
            behind.wait(self.settings, behind.flow_key("local/demo", "demo", "task", f"T-{n}"), f"w{n}", self.is_open)
        self.client.gone.add("w2")
        told = asyncio.run(behind.tell(self.client, self.settings))  # type: ignore[arg-type]
        self.assertEqual((sorted(told), sorted(self.client.told)),
                         (["w1", "w3"], [("w1", behind.SIGNAL), ("w3", behind.SIGNAL)]))
        self.assertEqual(behind.waiters(self.settings), [])  # each told once: the next deploy tells none again
        self.assertEqual(asyncio.run(behind.tell(self.client, self.settings)), [])  # type: ignore[arg-type]


class NoTimer(unittest.TestCase):
    def test_a_run_waits_on_its_signal_alone_never_on_a_timer_beside_it(self) -> None:
        """A run's waits (for the build, the spend switch, a run place, an event) end on their signal; one that could
        be lost is sent again by the upkeep pass (ops.tell_waiters), never made up by a timer in the workflow."""
        import ast

        root = Path(__file__).resolve().parents[1] / "engine" / "workflows"
        for name in ("flow.py", "support.py"):
            timed = [n.lineno for n in ast.walk(ast.parse((root / name).read_text())) if isinstance(n, ast.Call)
                     and getattr(n.func, "attr", "") == "wait_condition" and any(k.arg == "timeout" for k in n.keywords)]
            self.assertEqual(timed, [], name)

    def test_no_wait_for_the_engine_s_build_has_a_timer_or_a_deadline(self) -> None:
        root = Path(__file__).resolve().parents[1] / "engine"
        for path in (root / "behind.py", root / "workflows" / "flow.py", root / "workflows" / "support.py"):
            text = path.read_text()
            for gone in ("BEHIND_RECHECK", "BEHIND_LIMIT", "WAIT_FOR_BUILD", "BUILD_DEADLINE"):
                self.assertNotIn(gone, text, path.name)


if __name__ == "__main__":
    unittest.main()

"""Read your writes (engine/recorded.py) and the readings a change makes old."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path
from unittest import mock

from temporalio.client import WorkflowUpdateFailedError
from temporalio.service import RPCError, RPCStatusCode

from engine import process
from engine.readings import Readings
from engine.recorded import confirmed, recorded


class RecordedTest(unittest.IsolatedAsyncioTestCase):
    async def test_it_waits_for_the_record_and_gives_up_in_time(self):
        looks = iter([False, False, True])
        self.assertTrue(await recorded(lambda: next(looks)))
        self.assertFalse(await recorded(lambda: False, timeout=0.2))

    async def test_the_machine_is_held_from_a_start_until_the_record_shows_it(self):
        """A run that waited on a person, or a new one, holds nothing until the worker's first activity: the face holds
        the machine while it waits for the record, which the worker writes, holding it by then (engine/awake.py)."""
        held, looks = object(), []
        with mock.patch.object(process, "keep_awake", return_value=held) as hold, \
                mock.patch.object(process, "stop") as stop:
            def seen() -> bool:
                looks.append(hold.called and not stop.called)  # held at every look
                return len(looks) == 3
            self.assertTrue(await recorded(seen))
            stop.assert_called_once_with(held)
            stop.reset_mock()
            self.assertFalse(await recorded(lambda: False, timeout=0.2))
            stop.assert_called_once_with(held)  # however the wait ended
        self.assertEqual(looks, [True, True, True])

    async def test_a_record_read_from_the_engine_is_awaited(self):
        looks = [False, True]

        async def seen() -> bool:
            return looks.pop(0)
        self.assertTrue(await recorded(seen))
        self.assertEqual(looks, [])  # the first look said not yet

    def test_after_a_change_the_next_look_at_the_factorys_record_reads_it_again(self):
        readings, now = Readings(background=False), {"runs": 1, "prs": 1}
        self.assertEqual(readings.ask("flow.runs", "p", lambda: now["runs"]).value, 1)
        self.assertEqual(readings.ask("github.prs", "p", lambda: now["prs"]).value, 1)
        now.update(runs=2, prs=2)
        self.assertEqual(readings.ask("flow.runs", "p", lambda: now["runs"]).value, 1)  # kept while nothing changed
        readings.changed()
        self.assertEqual(readings.ask("flow.runs", "p", lambda: now["runs"]).value, 2)  # no second look needed
        self.assertEqual(readings.ask("github.prs", "p", lambda: now["prs"]).value, 1)  # a slow source keeps its pace

    async def test_a_write_is_confirmed_by_the_workflow_itself_and_by_nothing_when_no_worker_runs(self):
        """`confirmed`: the workflow's `recorded` Update answers once its record shows the change. With no worker
        polling, nothing could answer: not seen yet, at once, and nothing is sent. A workflow of an older build that
        has no such Update, or one that ended, answers at once too."""
        class Client:
            namespace = "default"

            def __init__(self, pollers: int, update: Exception | None = None) -> None:
                self.asked: list[str] = []
                self.update = update
                outer = self

                class Service:
                    async def describe_task_queue(self, req: object) -> object:
                        return mock.Mock(pollers=[object()] * pollers)
                self.workflow_service = Service()

                class Handle:
                    async def execute_update(self, name: str) -> None:
                        outer.asked.append(name)
                        if outer.update is not None:
                            raise outer.update
                self.handle = Handle()

            def get_workflow_handle(self, workflow_id: str) -> object:
                return self.handle

        with mock.patch.object(process, "keep_awake", return_value=object()), mock.patch.object(process, "stop"):
            idle = Client(pollers=0)
            self.assertFalse(await confirmed(idle, "w"))  # type: ignore[arg-type]
            self.assertEqual(idle.asked, [])
            working = Client(pollers=1)
            self.assertTrue(await confirmed(working, "w"))  # type: ignore[arg-type]
            self.assertEqual(working.asked, ["recorded"])
            older = Client(pollers=1, update=WorkflowUpdateFailedError(Exception("no handler for recorded")))
            self.assertFalse(await confirmed(older, "w"))  # type: ignore[arg-type]
            ended = Client(pollers=1, update=RPCError("workflow execution already completed", RPCStatusCode.NOT_FOUND, b""))
            self.assertTrue(await confirmed(ended, "w"))  # type: ignore[arg-type]

    def test_no_page_waits_on_a_run(self):
        """A face returns once the change is recorded; the run's page shows how it goes on. No HTTP request waits on a
        run's result, however light the run."""
        root = Path(__file__).resolve().parents[1] / "engine"
        for path in [root / "settings_change.py", *sorted((root / "desk").glob("*.py"))]:
            tree = ast.parse(path.read_text())
            waits = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                     and n.func.attr == "result" and not n.args and "handle" in ast.unparse(n.func.value)]
            self.assertEqual(waits, [], path.name)

    def test_every_service_change_waits_for_its_record(self):
        """A service function that starts or signals a workflow waits for the record, or says here why it need not:
        the wait is also what holds the machine until the worker holds it (recorded)."""
        exempt = {"move_upkeep": "the engine's own upkeep: no page waits",
                  "_tell_held": "the signal alone: release_held waits for its record; the upkeep pass has no page"}
        missing = []
        for name in ("ops.py", "actions.py", "backlog.py", "production.py"):
            tree = ast.parse((Path(__file__).resolve().parents[1] / "engine" / name).read_text())
            for fn in (n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)):
                calls = {c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", "")
                         for c in ast.walk(fn) if isinstance(c, ast.Call)}
                if calls & {"start_flow", "start_workflow", "signal", "poke", "emit"} and not calls & {"recorded", "started",
                                                                                         "confirmed"}:
                    if fn.name not in exempt:
                        missing.append(f"{name}:{fn.name}")
        self.assertEqual(missing, [], "wait with engine.recorded before returning, so the next read shows the change")


if __name__ == "__main__":
    unittest.main()

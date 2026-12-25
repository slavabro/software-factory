"""Read your writes (engine/recorded.py) and the readings a change makes old."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path
from unittest import mock

from engine import process
from engine.readings import Readings
from engine.recorded import recorded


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
                if calls & {"start_flow", "start_workflow", "signal", "poke", "emit"} and not calls & {"recorded", "started"}:
                    if fn.name not in exempt:
                        missing.append(f"{name}:{fn.name}")
        self.assertEqual(missing, [], "wait with engine.recorded before returning, so the next read shows the change")


if __name__ == "__main__":
    unittest.main()

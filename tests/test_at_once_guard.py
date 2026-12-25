"""Wherever several things run at once, how many is a setting (engineering rules §6, CLAUDE.md rule 10).

A count of things at once is a policy of the machine's: how much of its cores, of a forge's patience, of the engine's
Temporal server a person lets the factory take. So it is never a number in the code: it is a setting with one owner,
whose default is derived (the machine's cores, or every one that is planned), and the person may raise or lower it.

What this holds the code in engine/, plugins/factory/sfactory/ and runtime/ to:
  - a pool of threads or processes, a semaphore and a fan-out (`asyncio.gather` over a starred list) are made in one
    place each: `sfactory/atonce.py` (threads, processes, a slot count) and `factory_runtime/fanout.py` (a bounded
    gather, usable in a workflow). A gather of a fixed set of awaitables (`gather(errors(), events())`) is a join of
    parts of one thing, not a fan-out, and is left alone; so is waiting for tasks already running (`asyncio.wait`);
  - every call into those owners gives its count as an expression with no number in it: a setting read, never `8`;
  - the engine's Temporal worker is given every `max_concurrent_*` the same way;
  - each concurrency setting's default is derived: the cores, all that are planned (None), or a cited outside limit."""

from __future__ import annotations

import ast
import os
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
FACTORY = ROOT / "plugins" / "factory"
CODE = [FACTORY / "sfactory", ROOT / "engine" / "engine", ROOT / "runtime" / "factory_runtime"]
OWNERS = {FACTORY / "sfactory" / "atonce.py", ROOT / "runtime" / "factory_runtime" / "fanout.py"}
MADE_BY_OWNERS = {"ThreadPoolExecutor", "ProcessPoolExecutor", "Semaphore", "BoundedSemaphore"}
# an owner's function → where its count is given (keyword, place)
TAKES_A_COUNT = {("atonce", "run"): ("n", 2), ("atonce", "slots"): ("n", 0), ("fanout", "gather"): ("n", 0)}
WORKER_COUNTS = ("max_concurrent_activities", "max_concurrent_workflow_tasks", "max_concurrent_local_activities")


def _name(func: ast.AST) -> str:
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _numbered(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Constant) and type(n.value) in (int, float) for n in ast.walk(node))


def _sources():
    for top in CODE:
        for path in sorted(top.rglob("*.py")):
            yield path, ast.parse(path.read_text(), str(path))


def _owner_call(node: ast.Call) -> tuple[str, str] | None:
    """The owner's function a call is (`atonce.run(...)`: ("atonce", "run")), or None."""
    f = node.func
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and (f.value.id, f.attr) in TAKES_A_COUNT:
        return (f.value.id, f.attr)
    return None


def _count(node: ast.Call, name: tuple[str, str]) -> ast.AST | None:
    """The count a call to an owner's function gives: its `n=`, else the argument in that place."""
    keyword, position = TAKES_A_COUNT[name]
    for kw in node.keywords:
        if kw.arg == keyword:
            return kw.value
    return node.args[position] if len(node.args) > position else None


class EveryConcurrencyLimitIsASetting(unittest.TestCase):
    def test_pools_semaphores_and_fan_outs_are_made_only_by_their_owners(self):
        found = []
        for path, tree in _sources():
            if path in OWNERS:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                name, rel = _name(node.func), path.relative_to(ROOT)
                if name in MADE_BY_OWNERS:
                    found.append(f"{rel}:{node.lineno} {name}(...): make it with atonce")
                elif name == "gather" and any(isinstance(a, ast.Starred) for a in node.args):
                    found.append(f"{rel}:{node.lineno} gather(*...): a fan-out, bounded by fanout.gather")
        self.assertEqual(found, [], "\n".join(found))

    def test_every_count_given_to_an_owner_is_a_setting_never_a_number(self):
        found = []
        for path, tree in _sources():
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and (name := _owner_call(node)):
                    count = _count(node, name)
                    if count is None or _numbered(count):
                        found.append(f"{path.relative_to(ROOT)}:{node.lineno} {'.'.join(name)}: its count from a setting")
        self.assertEqual(found, [], "\n".join(found))

    def test_the_engines_worker_is_given_each_of_its_counts_from_a_setting(self):
        source = ast.parse((ROOT / "engine" / "engine" / "worker.py").read_text())
        workers = [n for n in ast.walk(source) if isinstance(n, ast.Call) and _name(n.func) == "Worker"]
        self.assertTrue(workers)
        for call in workers:
            given = {kw.arg: kw.value for kw in call.keywords}
            for count in WORKER_COUNTS:
                with self.subTest(count):
                    self.assertIn(count, given)
                    self.assertFalse(_numbered(given[count]), f"{count}: from a setting, not a number")

    def test_each_concurrency_setting_has_a_derived_default(self):
        from sfactory import atonce, config

        cores = os.cpu_count() or 1
        got = atonce.AtOnce()
        self.assertEqual((got.local, got.temporal, got.streams), (cores, None, None))  # the cores; all planned
        # cited outside limits: a forge's concurrent requests, Temporal's own worker slots
        self.assertEqual(got.remote, atonce.FORGE_CONCURRENT)
        self.assertEqual({got.activities, got.workflow_tasks, got.local_activities}, {atonce.TEMPORAL_SLOTS})
        self.assertEqual(atonce.places({}), cores)  # engine.toml max_parallel: the run places on this machine
        self.assertIsNone(config.Dispatch().max_parallel)  # a project's own: none unless the person sets it
        self.assertIsNone(config.Review().lenses_at_once)  # every chosen lens at once


class TheCountsAreThePersons(unittest.TestCase):
    def test_a_count_set_is_in_effect_and_one_left_empty_is_its_derived_default_again(self):
        from sfactory import atonce

        raw = atonce.changed({"repos": ["~/x"]}, {"local": "3", "streams": "2", "max_parallel": "4"})
        self.assertEqual(raw, {"repos": ["~/x"], "max_parallel": 4, "at_once": {"local": 3, "streams": 2}})
        got = {s.count.key: s for s in atonce.shown(raw)}
        self.assertEqual((got["local"].value, got["local"].chosen, got["local"].default), (3, True, atonce.cores()))
        self.assertEqual((got["temporal"].value, got["temporal"].chosen), (None, False))  # every one planned
        self.assertEqual(got["max_parallel"].value, 4)
        back = atonce.changed(raw, {"local": "", "streams": "", "max_parallel": ""})
        self.assertEqual(back, {"repos": ["~/x"]})  # nothing left that the person set: the table goes too
        self.assertEqual([s.count.key for s in atonce.shown({})], [c.key for c in atonce.COUNTS])

    def test_a_count_is_a_whole_number_of_at_least_one_and_only_a_known_one(self):
        from sfactory import atonce

        for changes in ({"local": "0"}, {"local": "two"}, {"nowhere": "2"}, {}):
            with self.subTest(changes), self.assertRaises(ValueError):
                atonce.changed({}, changes)
        for table in ({"local": 0}, {"local": True}, {"nowhere": 2}, ["local"]):
            with self.subTest(table), self.assertRaises(ValueError):
                atonce.parse(table, "engine.toml")


class TheOwnersBound(unittest.TestCase):
    def test_run_keeps_its_order_and_runs_no_more_than_it_is_given_at_once(self):
        import threading

        from sfactory import atonce

        now, most, lock, go = [0], [0], threading.Lock(), threading.Event()

        def one(i: int) -> int:
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
                if most[0] >= 2:
                    go.set()
            go.wait()
            with lock:
                now[0] -= 1
            return i * 2

        self.assertEqual(atonce.run(one, range(6), 2), [0, 2, 4, 6, 8, 10])
        self.assertEqual(most[0], 2)
        self.assertEqual(atonce.run(one, [], 2), [])

    def test_gather_keeps_its_order_and_runs_no_more_than_it_is_given_at_once(self):
        import asyncio
        import sys

        sys.path.insert(0, str(ROOT / "runtime"))
        from factory_runtime import fanout

        now, most = [0], [0]

        async def one(i: int) -> int:
            now[0] += 1
            most[0] = max(most[0], now[0])
            await asyncio.sleep(0)  # a turn of the loop: the others may start
            now[0] -= 1
            return i

        self.assertEqual(asyncio.run(fanout.gather(3, (one(i) for i in range(7)))), list(range(7)))
        self.assertEqual(most[0], 3)
        most[0] = 0
        self.assertEqual(asyncio.run(fanout.gather(None, (one(i) for i in range(7)))), list(range(7)))
        self.assertEqual(most[0], 7)  # None: every one that is planned


if __name__ == "__main__":
    unittest.main()

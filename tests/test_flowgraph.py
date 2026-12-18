"""The picture of a flow as data (sfactory/ui/flowgraph.py): steps by stage, a call's and a group's steps nested,
numbers for a loop back, short names, and a call's state from its steps'.
Run: python3 -m unittest discover -s tests"""

import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory.ui import flowgraph  # noqa: E402


def entry(sid, kind="script", name="", calls=(), group="", **more):
    return {"id": sid, "kind": kind, "face": more.pop("face", kind), "name": name or sid.rsplit(".", 1)[-1].capitalize(),
            "calls": calls, "group": group, **more}


LAND = (("land", "land-change"),)
# A hand-written plan: a stage, a stage that opens with a call (holding a nested call), one that opens with a group.
PLAN = [
    entry("design", "agent", face="agent"),
    entry("approve", "human", face="gate", exits={"approved": "next", "changes": "design", "rejected": "end"}),
    entry("land.open", calls=LAND),
    entry("land.ship.push", face="production", calls=(*LAND, ("land.ship", "ship"))),
    entry("land.merge", calls=LAND, on_fail={"back_to": "design"}),
    entry("left", group="both"),
    entry("right", group="both"),
    entry("done-it", name="A step whose name is far too long for its box"),
]
STAGES = [("Design", ["design", "approve"]), ("Land", ["land.open", "land.ship.push", "land.merge"]),
          ("Finish", ["both", "done-it"])]
TITLES = {"land-change": "Land a change", "ship": "Ship"}


class NodesTests(unittest.TestCase):
    def setUp(self):
        self.top = flowgraph.nodes(PLAN, STAGES, lambda f: TITLES.get(f, f))

    def test_stage_nodes_hold_their_steps(self):
        self.assertEqual([(n.kind, n.title) for n in self.top], [("stage", "Design"), ("stage", "Land"),
                                                                ("stage", "Finish")])
        design, land, finish = self.top
        self.assertEqual([(n.id, n.kind, n.number) for n in design.inside],
                         [("design", "agent", 1), ("approve", "human", 2)])
        self.assertEqual(design.inside[1].exits, (("changes", "design"), ("rejected", "end")))

    def test_a_stage_that_opens_with_a_call_nests_it_and_its_inner_call(self):
        land = self.top[1]
        [call] = land.inside
        self.assertEqual((call.id, call.kind, call.title, call.flow), ("land", "flow", "Land a change", "land-change"))
        self.assertEqual([n.id for n in call.inside], ["land.open", "land.ship", "land.merge"])
        inner = call.inside[1]
        self.assertEqual((inner.kind, inner.title, [n.id for n in inner.inside]), ("flow", "Ship", ["land.ship.push"]))
        self.assertEqual(inner.inside[0].kind, "production")
        self.assertEqual(call.inside[2].exits, (("failure", "design"),))

    def test_a_stage_that_opens_with_a_group(self):
        finish = self.top[2]
        group, last = finish.inside
        self.assertEqual((group.id, group.kind, [n.id for n in group.inside]), ("both", "parallel", ["left", "right"]))
        self.assertEqual(last.id, "done-it")

    def test_numbers_answer_a_call_and_a_group_with_their_first_step(self):
        known = flowgraph.numbers(self.top)
        self.assertEqual(known["design"], (1, "Design"))
        self.assertEqual(known["land"], (3, "Open"))
        self.assertEqual(known["land.ship"], (4, "Push"))
        self.assertEqual(known["both"], (6, "Left"))

    def test_a_long_name_becomes_its_ids_words_with_the_whole_kept(self):
        last = self.top[2].inside[1]
        self.assertEqual((last.title, last.full), ("Done it", "A step whose name is far too long for its box"))
        self.assertEqual(self.top[0].inside[0].full, "")

    def test_steps_before_the_first_stage_stand_alone(self):
        top = flowgraph.nodes([entry("a"), entry("b")], [("", ["a", "b"])], str)
        self.assertEqual([(n.id, n.kind) for n in top], [("a", "script"), ("b", "script")])


class CallStateTests(unittest.TestCase):
    def test_a_calls_state_from_its_steps(self):
        self.assertEqual(flowgraph.call_state(["done", "failed"]), "failed")
        self.assertEqual(flowgraph.call_state(["running", "waiting", "failed"]), "waiting")
        self.assertEqual(flowgraph.call_state(["done", "skipped"]), "done")
        self.assertEqual(flowgraph.call_state(["", ""]), "")
        self.assertEqual(flowgraph.call_state([]), "")
        self.assertEqual(flowgraph.call_state(["done", ""]), "")


if __name__ == "__main__":
    unittest.main()

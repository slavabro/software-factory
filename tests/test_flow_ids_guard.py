"""Code reads a property of a flow, a step or a block, never its id.

A flow, a block and a step are the project's to name: a project renames a shipped flow, replaces a block with its own
(`repo:`, `skill:`) or adds a flow the code has never heard of. Code that compares a run's process with "dispatch", or
a step's block with "factory:verify", works for the shipped names only, and silently stops working for the rest. What
the code needs to know is a property the flow or block file declares (a block's `role`, a flow's `simple`, a catalog
action's flow through the project's bindings), read wherever it is decided.

What fails, in engine/, plugins/factory/sfactory/ and runtime/:
  - a comparison with a shipped block's ref (`factory:<id>`): a ref names one block, whatever the other side is;
  - a comparison with a shipped flow's id where the other side reads a process, a flow or a block;
  - a shipped flow's id or block's ref given to a keyword that names one (`process=`, `flow=`, `block=`, ...).

Where a name is the contract it may stay, each place with its reason in ALLOWED: the one block of kind `flow`, and the
pages that show samples of what a flow looks like."""

from __future__ import annotations

import ast
import re
import textwrap
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
SDLC = ROOT / "plugins" / "factory" / "sdlc"
CODE = [ROOT / "plugins" / "factory" / "sfactory", ROOT / "engine" / "engine", ROOT / "runtime" / "factory_runtime"]
# Files that may name a flow or a block, and why
ALLOWED = {
    "plugins/factory/sfactory/callflow.py": "BLOCK is the one block of kind `flow` (sdlc refuses the kind elsewhere)",
    "engine/engine/desk/samples.py": "a sample flow, to show what a page looks like",
    "engine/engine/desk/design_page.py": "a sample flow, to show what a page looks like",
    "engine/engine/desk/preview.py": "a sample flow, to show what a page looks like",
}
READS = re.compile(r"\b\w*(process|flow|block|pid)\w*\b", re.I)  # an expression that reads a flow's or block's name
KEYWORDS = frozenset({"process", "flow", "flow_id", "pid", "block", "ref"})


def shipped() -> tuple[frozenset[str], frozenset[str]]:
    """The shipped flows' ids and the shipped blocks' refs, from their files."""
    flows = frozenset(p.stem for d in ("flows", "processes") for p in (SDLC / d).glob("*.json"))
    blocks = frozenset(f"factory:{p.stem}" for p in (SDLC / "blocks").rglob("*.toml"))
    return flows, blocks


def _strings(node: ast.AST) -> list[str]:
    items = node.elts if isinstance(node, (ast.Tuple, ast.List, ast.Set)) else [node]
    return [e.value for e in items if isinstance(e, ast.Constant) and isinstance(e.value, str)]


def named(source: str, flows: frozenset[str], blocks: frozenset[str]) -> list[str]:
    """Where `source` decides by a flow's id or a block's ref: "line: what"."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare):
            sides = [node.left, *node.comparators]
            if any(value in blocks or value in flows and READS.search(" ".join(
                    ast.unparse(s) for m, s in enumerate(sides) if m != n))
                   for n, side in enumerate(sides) for value in _strings(side)):
                found.append(f"{node.lineno}: {ast.unparse(node)}")
        elif isinstance(node, ast.keyword) and node.arg in KEYWORDS:
            if any(v in flows or v in blocks for v in _strings(node.value)):
                found.append(f"{node.value.lineno}: {node.arg}={ast.unparse(node.value)}")
    return found


class FlowIdsGuard(unittest.TestCase):
    def test_code_decides_by_a_flows_or_blocks_property_never_by_its_name(self):
        flows, blocks = shipped()
        self.assertTrue(flows and blocks, "the shipped flows and blocks are where this guard reads them")
        found = []
        for top in CODE:
            for path in sorted(top.rglob("*.py")):
                rel = path.relative_to(ROOT).as_posix()
                if "tests" in path.parts or rel in ALLOWED:
                    continue
                found += [f"{rel}:{line}" for line in named(path.read_text(), flows, blocks)]
        self.assertEqual(found, [], "read the property the flow or block file declares (a block's `role`, a flow's "
                                    "setting, a catalog action through the bindings) instead of its name")

    def test_the_guard_finds_a_name_planted_in_each_way(self):
        flows, blocks = frozenset({"dispatch"}), frozenset({"factory:verify"})
        planted = textwrap.dedent("""
            if run.process == "dispatch": pass
            if step.get("block") in ("factory:verify", "x"): pass
            if "factory:verify" == anything: pass
            runlog.find(project, process="dispatch")
        """)
        self.assertEqual([f.split(":")[0] for f in named(planted, flows, blocks)], ["2", "3", "4", "5"])

    def test_a_command_or_a_section_that_shares_a_flows_name_is_not_one(self):
        flows, blocks = frozenset({"dispatch", "upgrade"}), frozenset()
        fine = textwrap.dedent("""
            if args.cmd == "upgrade": pass
            if argv[0:1] == ["dispatch"]: pass
            section = raw.get("dispatch", {})
        """)
        self.assertEqual(named(fine, flows, blocks), [])

    def test_every_allowed_file_is_still_there(self):
        self.assertEqual([p for p in ALLOWED if not (ROOT / p).is_file()], [])


if __name__ == "__main__":
    unittest.main()

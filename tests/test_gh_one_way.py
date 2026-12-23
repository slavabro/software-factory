"""Factory code reaches GitHub through `gh.call` only (sfactory/gh.py): never a prompt, no colour codes, and gh's hints
for people dropped from what it captures. A source scan: no module of the factory or the engine runs `gh <command>`
itself."""

import ast
import unittest
from pathlib import Path

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
SCANNED = (ROOT / "plugins" / "factory" / "sfactory", ROOT / "engine" / "engine")
OWNER = ROOT / "plugins" / "factory" / "sfactory" / "gh.py"
COMMANDS = {"api", "auth", "issue", "label", "pr", "release", "repo", "run", "search", "secret", "variable",
            "workflow", "cache", "gist", "project", "ruleset"}
# a machine being set up may be another one (over ssh): `host.run` runs there, where gh.call cannot
ELSEWHERE = {"run"}


def _gh(node: ast.expr) -> bool:
    return (isinstance(node, ast.Constant) and node.value == "gh") or (isinstance(node, ast.Name) and node.id == "gh")


def _runs_gh(items: list[ast.expr]) -> bool:
    """`items` start as a gh command line: gh (or a variable `gh` naming it) and one of its commands."""
    return (len(items) >= 2 and _gh(items[0]) and isinstance(items[1], ast.Constant)
            and items[1].value in COMMANDS)


def _on_a_host(node: ast.Call) -> bool:
    f = node.func
    return isinstance(f, ast.Attribute) and f.attr in ELSEWHERE and isinstance(f.value, ast.Name) and f.value.id == "host"


def offenders() -> list[str]:
    found = []
    for base in SCANNED:
        for path in sorted(base.rglob("*.py")):
            if path == OWNER:
                continue
            tree = ast.parse(path.read_text(), str(path))
            allowed = {id(a) for n in ast.walk(tree) if isinstance(n, ast.Call) and _on_a_host(n) for a in n.args}
            for node in ast.walk(tree):
                items = node.elts if isinstance(node, (ast.List, ast.Tuple)) else \
                    node.args if isinstance(node, ast.Call) else None
                if items is not None and id(node) not in allowed and _runs_gh(items):
                    found.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    return found


class OneWayToGitHub(unittest.TestCase):
    def test_no_module_runs_gh_but_through_gh_call(self):
        self.assertEqual(offenders(), [], "run gh through sfactory/gh.py (`gh.call`, `gh.run`, `gh.api`)")

    def test_the_scan_finds_one(self):
        tree = ast.parse('subprocess.run(["gh", "pr", "list"])\nself._text("gh", "pr", "edit")\n'
                         'host.run(["gh", "auth", "status"])\nTWO = ("gh", "orca")\n')
        hits = [n for n in ast.walk(tree) if isinstance(n, (ast.List, ast.Tuple, ast.Call))
                and _runs_gh(n.elts if not isinstance(n, ast.Call) else n.args)]
        self.assertEqual(len(hits), 3)  # the list, the call's arguments, the host's list (allowed by `offenders`)


if __name__ == "__main__":
    unittest.main()

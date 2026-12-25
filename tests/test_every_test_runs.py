"""Every test the repo writes is one a runner collects: a `test_` function sits directly in a TestCase class, never
nested in a block (an `if __name__ == "__main__":` below the class once held two tests no run ever ran) or another
function. Run: python3 -m unittest discover -s tests"""

import ast
import unittest
from pathlib import Path

import isolation  # noqa: F401 — the user's state is never touched

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("tests", "engine/tests", "runtime/tests")


def stray(tree: ast.Module) -> list[tuple[int, str]]:
    """Each `test_` function that is not a method of a class at the module's top level."""
    placed = {id(f) for c in tree.body if isinstance(c, ast.ClassDef) for f in c.body
              if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return [(n.lineno, n.name) for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
            and id(n) not in placed]


class EveryTestRuns(unittest.TestCase):
    def test_no_test_hides_where_a_runner_never_looks(self):
        found = [f"{path.relative_to(ROOT)}:{line} {name}" for folder in FOLDERS
                 for path in sorted((ROOT / folder).rglob("test_*.py"))
                 for line, name in stray(ast.parse(path.read_text()))]
        self.assertEqual(found, [])

    def test_the_check_finds_a_test_under_the_main_guard(self):
        code = "import unittest\nclass T(unittest.TestCase):\n    pass\nif __name__ == '__main__':\n    def test_x(self):\n        pass\n"
        self.assertEqual(stray(ast.parse(code)), [(5, "test_x")])


if __name__ == "__main__":
    unittest.main()

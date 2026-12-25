"""Every test the repo writes is one a runner collects: a `test_` function sits directly in a TestCase class, never
nested in a block (an `if __name__ == "__main__":` below the class once held two tests no run ever ran) or another
function, and none comes after the `__main__` guard, where the file run directly never reaches it. Run: python3 -m unittest discover -s tests"""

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


def main_guard(node: ast.stmt) -> bool:
    """`if __name__ == "__main__":`."""
    test = node.test if isinstance(node, ast.If) else None
    return (isinstance(test, ast.Compare) and isinstance(test.left, ast.Name) and test.left.id == "__name__"
            and any(isinstance(c, ast.Constant) and c.value == "__main__" for c in test.comparators))


def after_guard(tree: ast.Module) -> list[tuple[int, str]]:
    """Each class or function defined after the module's `__main__` guard: the file run directly (`python x.py`) runs
    its tests at the guard, before these exist, so it never runs them."""
    guard = next((i for i, n in enumerate(tree.body) if main_guard(n)), len(tree.body))
    return [(n.lineno, n.name) for n in tree.body[guard + 1:]
            if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]


class EveryTestRuns(unittest.TestCase):
    def found(self, check) -> list[str]:  # noqa: ANN001
        return [f"{path.relative_to(ROOT)}:{line} {name}" for folder in FOLDERS
                for path in sorted((ROOT / folder).rglob("test_*.py"))
                for line, name in check(ast.parse(path.read_text()))]

    def test_no_test_hides_where_a_runner_never_looks(self):
        self.assertEqual(self.found(stray), [])

    def test_the_check_finds_a_test_under_the_main_guard(self):
        code = "import unittest\nclass T(unittest.TestCase):\n    pass\nif __name__ == '__main__':\n    def test_x(self):\n        pass\n"
        self.assertEqual(stray(ast.parse(code)), [(5, "test_x")])

    def test_the_main_guard_comes_after_every_test(self):
        self.assertEqual(self.found(after_guard), [])

    def test_the_check_finds_a_class_after_the_main_guard(self):
        code = ("import unittest\nclass T(unittest.TestCase):\n    pass\nif __name__ == '__main__':\n    unittest.main()\n"
                "class U(unittest.TestCase):\n    def test_x(self):\n        pass\n")
        self.assertEqual(after_guard(ast.parse(code)), [(6, "U")])


if __name__ == "__main__":
    unittest.main()

"""Every SQLite store opens one way: a new file is made whole (WAL, then its schema) under a name of its own and linked
into place, so no connection ever switches a file's journal mode, the one change SQLite refuses at once (database is
locked) while another connection holds the file. The factory's way is `stores.open_db`; the runtime, a package of its
own, has its own `open_db`. No other code names the journal mode."""

import ast
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import isolation  # noqa: F401 — the user's state is never touched (tests/isolation.py)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import usage  # noqa: E402
from sfactory.tasks.store import TaskStore  # noqa: E402

OPENERS = {("plugins/factory/sfactory/stores.py", "open_db"),
           ("runtime/factory_runtime/support/bindings/sqlite/store.py", "open_db")}


def journal_mode_names() -> set[tuple[str, str]]:
    """(file, enclosing function) of every string in the product's code that names the journal mode."""
    found = set()
    for top in ("engine", "plugins/factory/sfactory", "runtime"):
        for path in (ROOT / top).rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            if "/tests/" in f"/{rel}":
                continue
            tree = ast.parse(path.read_text(), rel)

            def walk(node: ast.AST, where: str) -> None:
                for child in ast.iter_child_nodes(node):
                    name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
                    if isinstance(child, ast.Constant) and isinstance(child.value, str) \
                            and "journal_mode" in child.value.lower():
                        found.add((rel, where))
                    walk(child, name)
            walk(tree, "")
    return found


class OneWayToOpen(unittest.TestCase):
    def test_only_the_open_functions_name_the_journal_mode(self):
        self.assertEqual(journal_mode_names() - OPENERS, set())

    def first_opens(self, open_once) -> list[str]:
        """16 threads, released together, each opening a store that does not exist yet."""
        gate, failed = threading.Barrier(16), []

        def opens():
            gate.wait()
            try:
                open_once()
            except Exception as e:  # noqa: BLE001 — any failure is the finding
                failed.append(repr(e))
        threads = [threading.Thread(target=opens) for _ in range(16)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        return failed

    def test_many_first_opens_of_a_new_task_store_all_succeed(self):
        for _ in range(10):
            with tempfile.TemporaryDirectory() as tmp:
                store = TaskStore(Path(tmp) / "tasks.db")
                self.assertEqual(self.first_opens(lambda: store.tasks("p")), [])

    def test_many_first_opens_of_a_new_usage_store_all_succeed(self):
        for _ in range(10):
            with tempfile.TemporaryDirectory() as tmp:
                db = Path(tmp) / "usage.db"
                self.assertEqual(self.first_opens(lambda: usage.connect(db).close()), [])


if __name__ == "__main__":
    unittest.main()

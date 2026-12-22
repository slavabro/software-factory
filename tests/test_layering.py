"""The layers keep to their own side (software-factory engineering rules): the factory's plugin is standard library only
and never reaches into the runtime, which ships apart from it and has its own dependencies."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "factory"
sys.path.insert(0, str(PLUGIN))
from sfactory import hostos  # noqa: E402
IMPORT = re.compile(r"^\s*(?:from|import)\s+factory_runtime\b", re.M)


class Layering(unittest.TestCase):
    def test_nothing_under_the_plugin_imports_the_runtime(self):
        found = [str(p.relative_to(PLUGIN)) for p in PLUGIN.rglob("*.py") if IMPORT.search(p.read_text())]
        self.assertEqual(found, [], "plugins/factory is standard library only: the runtime's OS facts are host.py's")

    def test_supports_rules_name_nothing_of_who_runs_them(self):
        """The module every system composes for itself (docs/designs/modules.md): no engine, store, host or forge in its
        rules and ports, and SQL in its sqlite binding alone."""
        module = PLUGIN.parents[1] / "runtime" / "factory_runtime" / "support"
        rules = [*(module / "core").glob("*.py"), module / "ports.py", module / "events.py"]
        self.assertGreater(len(rules), 2)
        names = re.compile(r"temporalio|sqlite|subprocess|sfactory|github|\.factory\.toml", re.I)
        self.assertEqual([p.name for p in rules if names.search(p.read_text())], [])
        sql = re.compile(r"\bsqlite3\b|\b(?:SELECT|INSERT INTO|UPDATE \w+ SET|DELETE FROM)\b")
        self.assertEqual([str(p.relative_to(module)) for p in module.rglob("*.py") if sql.search(p.read_text())],
                         ["bindings/sqlite/store.py"])

    def test_the_look_core_reaches_a_browser_only_through_its_port(self):
        """settings, spec, port and run import nothing from look/providers/ (run's default `chrome.open` excepted):
        `run` takes every look through a `Driver`."""
        look = PLUGIN / "sfactory" / "look"
        providers = re.compile(r"^\s*from\s+(?:\.providers|\.\.look\.providers|sfactory\.look\.providers)(?:\.(\w+))?"
                               r"\s+import\s+([\w, ]+)|^\s*import\s+sfactory\.look\.providers", re.M)
        for name in ("settings.py", "spec.py", "port.py", "run.py"):
            text = (look / name).read_text()
            found = [m.group(0).strip() for m in providers.finditer(text)]
            allowed = ["from .providers import chrome"] if name == "run.py" else []
            with self.subTest(name):
                self.assertEqual(found, allowed)
        run = (look / "run.py").read_text()
        self.assertEqual(re.findall(r"\bchrome\.(\w+)", run), ["open"], "run.py uses the provider only to open a Driver")

    def test_only_hostos_knows_where_a_browser_lives(self):
        """No browser name or app path of hostos.BROWSERS appears in plugins/ outside hostos.py, besides the install
        commands of the machine's tool catalog (the catalog owns every tool's install commands)."""
        names = sorted({entry for entries in hostos.BROWSERS.values() for entry in entries}, key=len, reverse=True)
        pattern = re.compile("|".join(rf"(?<![\w-]){re.escape(n)}(?![\w-])" for n in names))
        install = re.compile(r"^\s*(?:brew|apt|dnf|pacman|default)\s*=")
        found = []
        for path in PLUGIN.rglob("*"):
            if not path.is_file() or path.suffix in (".pyc",) or path == PLUGIN / "sfactory" / "hostos.py":
                continue
            try:
                lines = path.read_text().splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            tools = path == PLUGIN / "sfactory" / "machine" / "tools.toml"
            found += [f"{path.relative_to(PLUGIN)}:{n}" for n, line in enumerate(lines, 1)
                      if pattern.search(line) and not (tools and install.match(line))]
        self.assertEqual(found, [], "where a browser lives is hostos.BROWSERS's alone")


if __name__ == "__main__":
    unittest.main()

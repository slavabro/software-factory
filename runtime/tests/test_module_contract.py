"""The module contract (docs/designs/modules.md §3), checked on the real package and on synthetic modules that each break
one rule (factory_runtime/testing/contract.py)."""

import tempfile
import unittest
from pathlib import Path

import factory_runtime
from factory_runtime.testing import contract


def build(files: dict[str, str]) -> Path:
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name) / "factory_runtime"
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    build.keep.append(tmp)
    return root


build.keep = []


class RealPackageTest(unittest.TestCase):
    def test_every_module_of_the_runtime_follows_the_contract(self):
        root = Path(factory_runtime.__file__).parent
        self.assertEqual(contract.check(root), [])

    def test_the_packages_that_predate_the_contract_are_listed_not_silently_skipped(self):
        root = Path(factory_runtime.__file__).parent
        present = {p.name for p in root.iterdir() if p.is_dir() and (p / "__init__.py").is_file()}
        modules = {m.name for m in contract.modules(root)}
        self.assertEqual(present - modules - set(contract.EXEMPT), set(), "a package is neither a module nor exempt")


class RulesTest(unittest.TestCase):
    CLEAN = {
        "a/__init__.py": "", "a/core/__init__.py": "", "a/core/m.py": "import json\nfrom pydantic import BaseModel\n"
        "from . import n\n", "a/core/n.py": "import enum\n", "a/ports.py": "from typing import Protocol\n"
        "from factory_runtime.a.core.m import BaseModel\n", "a/bindings/__init__.py": "",
        "a/bindings/temporal/__init__.py": "", "a/bindings/temporal/w.py": "import temporalio\nfrom factory_runtime.a.core import m\n"
        "from factory_runtime.temporal import client\nfrom factory_runtime.process import StepType\n",
    }

    def problems(self, **change) -> list[str]:
        files = {**self.CLEAN, **{k.replace("__", "/").replace("_py", ".py"): v for k, v in change.items()}}
        return contract.check(build(files))

    def test_a_clean_module_passes(self):
        self.assertEqual(contract.check(build(self.CLEAN)), [])

    def test_core_may_not_import_a_framework(self):
        found = contract.check(build({**self.CLEAN, "a/core/m.py": "import temporalio\n"}))
        self.assertEqual(len(found), 1)
        self.assertIn("temporalio", found[0])

    def test_ports_and_events_are_pure_too(self):
        found = contract.check(build({**self.CLEAN, "a/ports.py": "import sqlalchemy\n", "a/events.py": "import fastapi\n"}))
        self.assertEqual(len(found), 2)

    def test_core_may_not_import_what_sits_above_it(self):
        found = contract.check(build({**self.CLEAN, "a/core/m.py": "from ..bindings import temporal\n"}))
        self.assertIn("sit above", found[0])
        found = contract.check(build({**self.CLEAN, "a/core/m.py": "import factory_runtime.a.bindings.temporal.w\n"}))
        self.assertEqual(len(found), 1)

    def test_core_may_not_read_the_environment(self):
        for line in ("import os\nx = os.environ['A']\n", "import os\nx = os.getenv('A')\n", "from os import environ\n"):
            with self.subTest(line=line):
                self.assertTrue(contract.check(build({**self.CLEAN, "a/core/m.py": line})))

    def test_a_binding_may_read_the_environment_and_use_its_framework(self):
        files = {**self.CLEAN, "a/bindings/temporal/w.py": "import os\nimport temporalio\nx = os.environ.get('A')\n"}
        self.assertEqual(contract.check(build(files)), [])

    def test_a_module_never_imports_another(self):
        files = {**self.CLEAN, "b/__init__.py": "", "b/core/__init__.py": "", "b/core/m.py": "",
                 "b/bindings/__init__.py": "", "b/bindings/x.py": "from factory_runtime.a.core import m\n"}
        found = contract.check(build(files))
        self.assertEqual(len(found), 1)
        self.assertIn("never imports another", found[0])

    def test_only_a_binding_gets_the_process_modules_step_api(self):
        files = {**self.CLEAN, "a/core/m.py": "", "a/ports.py": "from factory_runtime.process import StepType\n"}
        self.assertTrue(contract.check(build(files)))

    def test_a_package_without_a_core_is_not_a_module(self):
        files = {"legacy/__init__.py": "", "legacy/x.py": "import temporalio\nimport os\ny = os.environ\n"}
        self.assertEqual(contract.check(build(files)), [])


if __name__ == "__main__":
    unittest.main()

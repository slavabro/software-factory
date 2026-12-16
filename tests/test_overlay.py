"""sfactory/overlay.py: the one resolver for files the factory ships and a project may override by name. The contract runs
once per kind that registers on it (document templates, report templates), and once more on a synthetic kind with two
suffixes, so a new kind costs one `Kind` and no new tests."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import overlay, templates  # noqa: E402
from sfactory.reports import layout  # noqa: E402


class Contract:
    """What every kind keeps. A subclass names its kind and a factory file that exists."""

    kind: overlay.Kind
    name: str

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.folder = self.project / self.kind.folder
        self.folder.mkdir()
        self.suffix = self.kind.suffixes[0]

    def put(self, name: str, text: str) -> Path:
        path = self.folder / f"{name}{self.suffix}"
        path.write_text(text)
        return path

    def test_a_factory_file_is_the_factorys_when_the_project_has_none(self):
        found = overlay.files(self.kind, self.project)[self.name]
        self.assertEqual((found.source, found.copied, found.factory_changed), ("factory", "", False))

    def test_a_project_file_of_the_same_name_overrides_and_wins(self):
        self.put(self.name, "mine")
        found = overlay.files(self.kind, self.project)[self.name]
        self.assertEqual((found.source, found.path.read_text()), ("overridden", "mine"))

    def test_a_project_file_with_a_new_name_is_the_projects_own(self):
        self.put("theirs", "x")
        self.assertEqual(overlay.files(self.kind, self.project)["theirs"].source, "project")

    def test_an_override_says_which_version_it_was_copied_from_and_when_that_moved(self):
        text = overlay.override_text(self.kind, self.name)
        self.assertTrue(text.startswith(self.kind.marker.format(name=self.name, hash=overlay.digest(overlay.factory_files(self.kind)[self.name].read_text()))))
        self.put(self.name, text)
        self.assertFalse(overlay.files(self.kind, self.project)[self.name].factory_changed)
        self.put(self.name, self.kind.marker.format(name=self.name, hash="0" * 12) + "\n" + "old copy")
        found = overlay.files(self.kind, self.project)[self.name]
        self.assertEqual((found.copied, found.factory_changed), ("0" * 12, True))

    def test_the_marker_round_trips_and_text_without_one_is_left_alone(self):
        copied, body = overlay.split_marker(self.kind, self.kind.marker.format(name=self.name, hash="a" * 12) + "\nbody")
        self.assertEqual((copied, body), ("a" * 12, "body"))
        self.assertEqual(overlay.split_marker(self.kind, "body"), ("", "body"))

    def test_only_valid_names_are_files(self):
        self.put("Bad_Name", "x")
        self.put("9nope", "x")
        self.assertNotIn("Bad_Name", overlay.files(self.kind, self.project))
        self.assertNotIn("9nope", overlay.files(self.kind, self.project))

    def test_an_unknown_name_cannot_be_overridden(self):
        with self.assertRaises(KeyError):
            overlay.override_text(self.kind, "no-such-file")

    def test_no_project_means_the_factorys_files_alone(self):
        self.assertEqual({f.source for f in overlay.files(self.kind, None).values()}, {"factory"})


def _contract_for(kind: overlay.Kind) -> type:
    """One run of the contract per registered kind: a kind registered anywhere is tested, with no test written for it."""
    return type(f"Contract_{kind.label.replace(' ', '_')}", (Contract, unittest.TestCase),
                {"kind": kind, "name": sorted(overlay.factory_files(kind))[0]})


for _kind in overlay.KINDS:
    globals()[f"Registered{len(globals())}"] = _contract_for(_kind)


class Registry(unittest.TestCase):
    def test_both_shipped_kinds_are_registered_and_so_under_the_contract(self):
        self.assertIn(templates.KIND, overlay.KINDS)
        self.assertIn(layout.KIND, overlay.KINDS)

    def test_a_kind_defined_in_the_factory_and_not_registered_is_found(self):
        """Every `Kind` held by a factory module is registered: a new kind cannot skip the contract by forgetting to."""
        import sfactory.templates, sfactory.reports.layout  # noqa: F401 — import what the factory defines
        loose = [f"{name}.{attr}" for name, mod in sys.modules.items() if name.startswith("sfactory")
                 for attr, value in vars(mod).items() if isinstance(value, overlay.Kind) and value not in overlay.KINDS]
        self.assertEqual(loose, [])

    def test_a_marker_without_its_name_and_hash_is_refused_at_once(self):
        for marker in ("<!-- x -->", "<!-- {name} -->", "<!-- {hash} -->"):
            with self.assertRaisesRegex(ValueError, "needs {name} and {hash}"):
                overlay.Kind("bad", Path("."), "x", (".md",), marker)


class SuffixOrder(unittest.TestCase):
    def test_where_one_name_has_two_suffixes_the_first_listed_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "factory").mkdir()
            (root / "project" / "x").mkdir(parents=True)
            kind = overlay.Kind("test", root / "factory", "x", (".html", ".md"), "<!-- {name} {hash} -->")
            (root / "project" / "x" / "a.md").write_text("md")
            (root / "project" / "x" / "a.html").write_text("html")
            self.assertEqual(overlay.files(kind, root / "project")["a"].path.suffix, ".html")


if __name__ == "__main__":
    unittest.main()

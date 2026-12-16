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


class DocumentTemplates(Contract, unittest.TestCase):
    kind = templates.KIND
    name = "design-doc"


class ReportTemplates(Contract, unittest.TestCase):
    kind = layout.KIND
    name = "default"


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

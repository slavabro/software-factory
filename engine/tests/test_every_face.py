"""Every setting is seen and changed in all three faces: the Desk, the API and the CLI (CLAUDE.md rule 12, engineering
rules §8).

The three faces are one table (engine/api.py): the API serves it, `factory engine get|do` runs it, and the Desk posts
its forms to the same actions. So a setting has its faces when

  - a read of the table shows it with its value (`Read.settings`): the API and the CLI read it, and
  - an action of the table changes it (`Action.settings`) and the Desk offers that action (desk/pages.py ACTIONS): the
    Desk shows the form with the value in force, and the API and the CLI make the same change through the same
    service, which checks and previews it.

A setting no face may change (`api.SHOWN_ONLY`) is still shown, and says why it is fixed.

Every setting a reader declares counts, taken from the readers' own key sets, so a new one can't be left out: each
file's (`.factory.toml` through config.declared(), tasks.toml, engine.toml, deploy-source.toml and the user's
factory.toml). What has no face today is in engine/tests/faces_gaps/, one file per group, each naming the face that
closes it: "read" (no read shows it), "change" (no action changes it) or "change on the Desk" (an action does, but the
Desk does not offer it). The list only shrinks: a setting short of a face and not listed fails, and so does a line
whose face has landed.
"""

from __future__ import annotations

import fnmatch
import tomllib
import unittest
from pathlib import Path

from engine import api
from engine import settings as settings_mod
from engine.desk import pages
from engine.factory import config, enginesource, tasks_settings
from sfactory import costconfig, org
from sfactory.machine import settings as machine_settings

GAPS = Path(__file__).with_name("faces_gaps")  # one file per group


def declared() -> set[str]:
    """Every setting a reader takes, as `<file>:<section>.<key>`."""
    user = {*(f"cost.{k}" for k in costconfig.COST_KEYS), *(f"org.{k}" for k in org.ORG_KEYS), "budgets",
            *(f"machine.{k}" for k in machine_settings.LOCAL_KEYS)}
    return {*(f".factory.toml:{n}" for n in config.declared()),
            *(f"tasks.toml:{k}" for k in tasks_settings.TOP_KEYS),
            *(f"engine.toml:{k}" for k in settings_mod.KEYS),
            *(f"deploy-source.toml:{s.key}" for s in enginesource.SETTINGS),
            *(f"factory.toml:{n}" for n in user)}


def named(patterns: tuple[str, ...], every: set[str]) -> set[str]:
    return {s for s in every if any(fnmatch.fnmatchcase(s, p) for p in patterns)}


def missing() -> dict[str, str]:
    """Each declared setting short of a face, and which: "read", "change", "change on the Desk", joined by "and"."""
    every = declared()
    shown = set().union(*(named(r.settings, every) for r in api.READS.values()))
    changed = set().union(*(named(a.settings, every) for a in api.ACTIONS.values()))
    on_desk = set().union(*(named(a.settings, every) for a in api.ACTIONS.values() if a.name in pages.ACTIONS))
    out = {}
    for s in sorted(every):
        fixed = s in api.SHOWN_ONLY
        short = [face for face, has in (("read", s in shown), ("change", s in changed or fixed),
                                        ("change on the Desk", s in on_desk or fixed or s not in changed)) if not has]
        if short:
            out[s] = " and ".join(short)
    return out


def gaps() -> list[dict]:
    return [tomllib.loads(p.read_text()) | {"file": p.name} for p in sorted(GAPS.glob("*.toml"))]


def listed() -> dict[str, str]:
    out: dict[str, str] = {}
    for group in gaps():
        for line in group["entries"]:
            name, _, short = (part.strip() for part in line.partition("|"))
            out[name] = short
    return out


class EverySettingHasEveryFace(unittest.TestCase):
    def test_every_setting_is_shown_and_changed_through_the_one_table_or_listed(self):
        now, known = missing(), listed()
        new = {s: f for s, f in now.items() if known.get(s) != f}
        self.assertEqual(new, {}, "a setting without its read or its action: add it to the read that shows it and "
                                  "the action that changes it (engine/api.py, Read.settings and Action.settings)")

    def test_the_list_names_only_what_is_still_missing(self):
        now = missing()
        closed = {s: f for s, f in listed().items() if now.get(s) != f}
        self.assertEqual(closed, {}, "its face landed, or the setting is gone: delete its line from engine/tests/faces_gaps/"
                                     " (a setting short of fewer faces is listed again with what it still lacks)")

    def test_a_setting_is_listed_once_and_each_group_names_the_face_that_closes_it(self):
        lines = [line.partition("|")[0].strip() for g in gaps() for line in g["entries"]]
        self.assertEqual(sorted(s for s in set(lines) if lines.count(s) > 1), [])
        for group in gaps():
            with self.subTest(group["file"]):
                self.assertTrue(group.get("name", "").strip() and group.get("closes", "").strip())

    def test_every_name_the_table_gives_is_a_setting(self):
        every = declared()
        for entry in (*api.READS.values(), *api.ACTIONS.values()):
            for pattern in entry.settings:
                with self.subTest(entry=entry.name, pattern=pattern):
                    self.assertTrue(named((pattern,), every), "no such setting: a reader's key sets name them")

    def test_a_setting_no_face_may_change_is_shown_and_says_why(self):
        every = declared()
        shown = set().union(*(named(r.settings, every) for r in api.READS.values()))
        changed = set().union(*(named(a.settings, every) for a in api.ACTIONS.values()))
        for setting, why in api.SHOWN_ONLY.items():
            with self.subTest(setting):
                self.assertIn(setting, every)
                self.assertIn(setting, shown)
                self.assertNotIn(setting, changed)
                self.assertGreater(len(why.split()), 5, "say why no face may change it")

    def test_every_section_a_reader_takes_is_counted(self):
        """A section `.factory.toml` takes (its own, a reader's apart, cost's) has its keys in config.declared()."""
        sections = {n.split(".")[0] for n in config.declared()}
        self.assertEqual(sorted({*config.SECTIONS, *config.APART, *config.COST_SECTIONS, "lens"} - sections), [])

    def test_a_pattern_finds_every_key_of_its_table_and_nothing_else(self):
        every = {".factory.toml:limits.window", ".factory.toml:limits.lead_hours", ".factory.toml:landing.unasked",
                 "engine.toml:repos"}
        self.assertEqual(named((".factory.toml:limits.*",), every),
                         {".factory.toml:limits.window", ".factory.toml:limits.lead_hours"})
        self.assertEqual(named(("engine.toml:*",), every), {"engine.toml:repos"})


if __name__ == "__main__":
    unittest.main()

"""The person's own settings in ~/.config/solo/factory.toml ([cost], [org], [[budgets]], this machine's [machine]):
every one is shown, and changed by one writer that keeps the rest of the file as written, checks the result with
the readers every run uses, and writes it whole or not at all (CLAUDE.md rule 12).
Run: python3 -m unittest discover -s tests -p 'test_usersettings.py'"""

import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))

from sfactory import costconfig, org, usersettings  # noqa: E402
from sfactory.machine import settings as machine_settings  # noqa: E402

FILE = """# my spend
[cost]
plan_monthly_usd = 200   # the Max plan

[org]
name = "Acme"

[machine]
package_manager = "brew"
"""


class TheUsersOwnSettings(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "factory.toml"
        self.path.write_text(FILE)

    def test_every_setting_the_readers_take_is_shown_with_what_the_file_says(self):
        expected = {*(f"cost.{k}" for k in costconfig.COST_KEYS), *(f"org.{k}" for k in org.ORG_KEYS), "budgets",
                    *(f"machine.{k}" for k in machine_settings.LOCAL_KEYS)}
        got = usersettings.shown(self.path)
        rows = {r["name"]: r for r in got["settings"]}
        self.assertEqual(set(rows), expected)
        self.assertEqual(got["file"], str(self.path))
        self.assertEqual((rows["cost.plan_monthly_usd"]["written"], rows["cost.plan_monthly_usd"]["table"]), (200, False))
        self.assertIsNone(rows["cost.stale_hours"]["written"])
        self.assertTrue(rows["budgets"]["table"] and rows["org.departments"]["table"] and rows["cost.prices"]["table"])
        self.assertEqual(rows["budgets"]["toml"], "")

    def test_a_change_keeps_the_rest_of_the_file_and_is_checked_by_the_readers(self):
        rows = usersettings.edit({"cost.plan_monthly_usd": "100", "cost.stale_hours": "1.5", "org.name": "",
                                  "budgets": '[[budgets]]\nname = "all"\nmonthly_spend_usd = 300\n'}, self.path)
        text = self.path.read_text()
        self.assertIn("# my spend", text)
        self.assertIn("plan_monthly_usd = 100   # the Max plan", text)
        self.assertEqual([r[0] for r in rows], ["cost.plan_monthly_usd", "cost.stale_hours", "org.name", "budgets"])
        read = costconfig.load_user(self.path)
        self.assertEqual((read.settings.plan_monthly_usd, read.settings.stale_hours), (100, 1.5))
        self.assertEqual([b.name for b in read.budgets], ["all"])
        self.assertNotIn("name", tomllib.loads(text)["org"])
        self.assertEqual(usersettings.edit({"cost.plan_monthly_usd": "100"}, self.path), [])  # holds already

    def test_what_a_reader_refuses_is_never_written(self):
        for fields, said in (({"cost.stale_hours": "soon"}, "a number"),
                             ({"budgets": '[[budgets]]\nname = "x"\nmonthly_spend_usd = 9\nwarn = 95\n'
                                          'danger = 90\n'}, "warn < danger"),
                             ({"machine.package_manager": "x", "cost.nope": "1"}, "no such setting"),
                             ({"org.agents": "[limits]\nwindow = 3\n"}, "give only org.agents"),
                             ({}, "at least one setting")):
            with self.subTest(fields), self.assertRaisesRegex(usersettings.UserSettingsError, said):
                usersettings.edit(fields, self.path)
            self.assertEqual(self.path.read_text(), FILE)

    def test_a_missing_file_is_made_with_what_is_set(self):
        self.path.unlink()
        self.assertTrue(all(r["written"] is None for r in usersettings.shown(self.path)["settings"]))
        usersettings.edit({"machine.package_manager": "apt"}, self.path)
        self.assertEqual(machine_settings.local(self.path).package_manager, "apt")


if __name__ == "__main__":
    unittest.main()

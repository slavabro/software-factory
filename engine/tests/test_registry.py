"""The fleet's registry: machines and their roles (engine/registry.py, docs/designs/fleet.md)."""

from __future__ import annotations

import contextlib
import io
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path

from engine import cli, ops, registry, tokens
from engine.settings import EngineSettings


class RegistryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = EngineSettings(state=Path(tmp.name), machine="home-mbp", time_zone="UTC")

    def add(self, machine_id: str, roles: list[str]) -> None:
        with registry._db(self.settings) as con:  # joining is phase 4's; here a second machine is put in directly
            con.execute("INSERT INTO machines (id, label, roles, joined_at) VALUES (?, ?, ?, '2026-12-05')",
                        (machine_id, machine_id, registry.json.dumps(roles)))

    def test_the_registry_and_the_tokens_wait_on_a_busy_lock_for_the_liveness_bound(self):
        bounded = replace(self.settings, heartbeat_timeout_seconds=7)
        for db in (registry._db, tokens._db):
            with db(bounded) as con:
                self.assertEqual(con.execute("PRAGMA busy_timeout").fetchone()[0], 7000, db.__module__)

    def test_a_fleet_of_one_is_the_control_plane_itself(self):
        [me] = ops.fleet(self.settings)
        self.assertEqual((me.id, me.label, me.roles), ("home-mbp", "home-mbp", ("control-plane", "agents")))
        self.assertEqual(ops.here(self.settings), me)
        self.assertEqual(len(ops.fleet(self.settings)), 1)  # read again: registered once

    def test_label_and_roles_are_the_only_choices_and_each_is_logged(self):
        change = ops.fleet_set(self.settings, "home-mbp", label="Home MacBook Pro", roles=["agents", "control-plane"])
        self.assertEqual(change.after, {"label": "Home MacBook Pro", "roles": ["control-plane", "agents"]})
        self.assertEqual([(c.action, c.target) for c in ops.read_actions(self.settings)], [("fleet-set", "home-mbp")])
        for kwargs, words in (({"roles": ["agents"]}, "control plane"), ({"roles": ["boss"]}, "unknown role"),
                              ({"label": " "}, "1 to 60"), ({"label": "x" * 61}, "1 to 60")):
            with self.assertRaises(ops.OpError) as caught:
                ops.fleet_set(self.settings, "home-mbp", **kwargs)
            self.assertIn(words, str(caught.exception))
        with self.assertRaises(ops.OpError):
            ops.fleet_set(self.settings, "nowhere", label="x")

    def test_the_control_plane_is_the_machine_that_holds_the_registry(self):
        ops.fleet(self.settings)
        self.add("minipc", ["ci"])
        with self.assertRaises(ops.OpError) as caught:
            ops.fleet_set(self.settings, "minipc", roles=["control-plane", "ci"])  # it moves with the registry itself
        self.assertIn("export", str(caught.exception))
        self.assertEqual([m.id for m in ops.fleet(self.settings)], ["home-mbp", "minipc"])  # the control plane first

    def test_a_new_id_for_this_machine_keeps_its_place_label_and_history(self):
        ops.fleet_set(self.settings, "home-mbp", label="Home MacBook Pro")
        renamed = replace(self.settings, machine="studio")
        self.assertEqual([(m.id, m.label, m.roles) for m in ops.fleet(renamed)],
                         [("studio", "Home MacBook Pro", ("control-plane", "agents"))])

    def test_pages_reading_it_at_once_register_this_machine_once(self):
        errors: list[BaseException] = []

        def read() -> None:
            try:
                ops.here(self.settings)
                ops.fleet(self.settings)
            except BaseException as e:  # noqa: BLE001 — collected for the assertion
                errors.append(e)

        threads = [threading.Thread(target=read) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual((errors, len(ops.fleet(self.settings))), ([], 1))

    def test_a_registry_that_cant_be_read_still_names_this_machine(self):
        (self.settings.state / "registry.db").write_text("not a database")
        self.assertEqual(ops.here(self.settings).id, "home-mbp")

    def test_nothing_changed_is_nothing_logged(self):
        ops.fleet_set(self.settings, "home-mbp", label="home-mbp")
        self.assertEqual(ops.read_actions(self.settings), [])

    def test_the_cli_lists_each_machine_with_what_its_roles_mean(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.cmd_fleet(self.settings, cli.parser().parse_args(["fleet"]))
            cli.cmd_fleet(self.settings, cli.parser().parse_args(["fleet", "set", "home-mbp", "--label", "Home Mac"]))
        text = out.getvalue()
        self.assertIn("home-mbp  [home-mbp]  (here)", text)
        self.assertIn("control-plane: runs the schedules, the Desk and the API", text)
        self.assertIn("home-mbp: label 'home-mbp' → 'Home Mac'", text)


if __name__ == "__main__":
    unittest.main()

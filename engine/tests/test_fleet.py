"""Machines join the fleet with a one-time code, report through the API, and show on the Fleet page; a silent one
says so (engine/registry.py, sfactory/agent.py, docs/designs/fleet.md)."""

from __future__ import annotations

import os
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from engine import api, ops, registry, tokens
from engine import settings as settings_mod
from engine.desk import pages
from engine.factory import agent, install
from tests.test_desk import Isolated, Served


class FleetTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        base = self.isolate(self)
        self.state = base / "state"
        self.settings = replace(settings_mod.EngineSettings(time_zone="UTC", server_port=1), machine="home-mbp",
                                state=self.state)
        self.serve(self, self.settings)  # the control plane: its settings fixed, the joiner's file is its own
        self.url = f"http://localhost:{self.port}"
        joiner = base / "minipc"
        joiner.mkdir()
        for name, value in (("TOKEN", joiner / "machine.token"), ("API_TOKEN", joiner / "api.token")):
            patch = mock.patch.object(agent, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.joiner_settings = joiner / "engine.toml"

    def code(self) -> str:
        return api.ACTIONS["fleet-code"].run(api.Ctx(self.settings, "cli", lambda op: None), {})["code"]

    def as_joiner(self):
        return mock.patch.object(install, "SETTINGS", self.joiner_settings)

    def test_a_machine_joins_with_a_code_reports_and_shows_on_the_fleet_page(self):
        code = self.code()
        with self.as_joiner():
            joined = agent.join(self.url, "minipc", code, "Home mini PC")
            agent.report_once()
        self.assertEqual((joined["id"], joined["label"], joined["roles"]), ("minipc", "Home mini PC", []))
        self.assertEqual(oct(os.stat(agent.TOKEN).st_mode & 0o777), "0o600")
        self.assertIn('control_plane_url = "' + self.url + '"', self.joiner_settings.read_text())
        registry.report(self.settings, "home-mbp", agent.observe())  # what the Desk's own loop does each beat
        mini = registry.get(self.settings, "minipc")
        self.assertEqual((mini.report["cores"], mini.reported_at is not None), (os.cpu_count(), True))
        page = pages.fleet_page(self.settings, ops.fleet(self.settings), "tok", time.time())
        self.assertIn("Home mini PC", page)
        self.assertIn("2 machines, all reporting.", page)
        self.assertIn("the Desk runs here", page)
        with self.as_joiner(), self.assertRaises(agent.AgentError) as caught:
            agent.join(self.url, "laptop", code)  # a code works once
        self.assertIn("not valid", str(caught.exception))

    def test_a_machine_reports_only_for_itself_and_a_removed_one_no_longer_can(self):
        with self.as_joiner():
            agent.join(self.url, "minipc", self.code())
        token = agent.TOKEN.read_text().strip()
        registry.join(self.settings, "laptop", "Laptop")
        with self.assertRaises(agent.AgentError) as caught:
            agent._call(self.url, "/machines/laptop/report", {"load": 1}, token)
        self.assertIn("only laptop reports for itself", str(caught.exception))
        with self.assertRaises(agent.AgentError):
            agent._call(self.url, "/machines/minipc/report", {"load": 1}, tokens.make(self.settings, "pc", "act", "script"))
        ops.read_actions(self.settings)
        api.ACTIONS["fleet-remove"].run(api.Ctx(self.settings, "desk", lambda op: None), {"machine": "minipc"})
        with self.as_joiner(), self.assertRaises(agent.AgentError) as caught:
            agent.report_once()
        self.assertIn("token", str(caught.exception).lower())
        with self.assertRaises(api.Refused):  # the control plane holds the registry: it can't leave
            api.ACTIONS["fleet-remove"].run(api.Ctx(self.settings, "desk", lambda op: None), {"machine": "home-mbp"})

    def test_the_cli_on_a_joined_machine_reads_and_acts_through_the_api(self):
        with self.as_joiner():
            agent.join(self.url, "minipc", self.code())
            with self.assertRaises(agent.AgentError):  # a person's token first: the machine's may only report
                agent.remote("get", "/machines", [])
            agent._keep(agent.API_TOKEN, tokens.make(self.settings, "me-on-minipc", "act", "person"))
            machines = agent.remote("get", "/machines", [])
            self.assertEqual({m["id"] for m in machines}, {"home-mbp", "minipc"})
            preview = agent.remote("do", "fleet-remove", ["machine=minipc"], preview=True)
            self.assertEqual(preview["removes"], "minipc")
            agent.remote("do", "fleet-set", ["machine=minipc", "label=Home mini PC", "roles=ci"])
        self.assertEqual(registry.get(self.settings, "minipc").roles, ("ci",))
        self.assertEqual(ops.read_actions(self.settings)[-1].who, "token:me-on-minipc")

    def test_a_report_is_checked_before_it_is_kept_and_a_bad_id_costs_no_code(self):
        with self.as_joiner():
            code = self.code()
            with self.assertRaises(agent.AgentError):
                agent.join(self.url, "Bad Id", code)  # refused before the code is used up
            agent.join(self.url, "minipc", code)
        token = agent.TOKEN.read_text().strip()
        for bad in ({"memory_bytes": "x"}, {"cores": True}, {"cores": 0}, {"system": "x" * 101}, {"evil": 1}):
            with self.assertRaises(agent.AgentError, msg=str(bad)):
                agent._call(self.url, "/machines/minipc/report", bad, token)
        pages.fleet_page(self.settings, ops.fleet(self.settings), "tok", time.time())  # still renders
        with self.assertRaises(tokens.TokenError):
            tokens.make(self.settings, "machine-minipc", "act", "script")  # a machine's name is its own token's

    def test_a_token_never_crosses_a_network_in_clear_text_by_accident(self):
        with self.as_joiner():
            with self.assertRaises(agent.AgentError) as caught:
                agent.join("http://desk.lan:8245", "minipc", "x")
            self.assertIn("clear text", str(caught.exception))
            install.set_setting("network_encrypts", True)
            with self.assertRaises(agent.AgentError) as caught:  # allowed now; the host just isn't there
                agent.join("http://desk.invalid:8245", "minipc", "x")
            self.assertNotIn("clear text", str(caught.exception))

    def test_a_removed_machines_agent_stops(self):
        with self.as_joiner():
            agent.join(self.url, "minipc", self.code())
        api.ACTIONS["fleet-remove"].run(api.Ctx(self.settings, "desk", lambda op: None), {"machine": "minipc"})
        with self.as_joiner(), mock.patch.object(agent.time, "sleep", side_effect=AssertionError("kept going")):
            self.assertEqual(agent.main(["agent"]), 0)

    def test_a_join_code_ends_when_used_when_a_newer_one_is_made_or_past_its_setting(self):
        first, second = tokens.join_code(self.settings), tokens.join_code(self.settings)
        self.assertFalse(tokens.redeem(self.settings, first))  # one open code at a time: the newer ends it
        self.assertTrue(tokens.redeem(self.settings, second))
        self.assertFalse(tokens.redeem(self.settings, second))  # once
        code = tokens.join_code(replace(self.settings, join_minutes=1))
        with mock.patch.object(tokens.time, "time", return_value=time.time() + 61):
            self.assertFalse(tokens.redeem(self.settings, code))
        self.assertIn("join_minutes", settings_mod.KEYS)  # shown and changed with the engine's other settings

    def test_a_reporting_machine_reports_within_every_liveness_bound_so_it_never_reads_as_silent(self):
        class Slept(Exception):
            pass
        with self.as_joiner():
            agent.join(self.url, "minipc", self.code())
            install.set_setting("heartbeat_timeout_seconds", 600)
            with mock.patch.object(agent.time, "sleep", side_effect=Slept) as slept, self.assertRaises(Slept):
                agent.main(["agent"])
        self.assertEqual(slept.call_args.args[0], 600 * 0.8)  # the bound's own beat, as a worker's heartbeat
        self.assertLess(slept.call_args.args[0], 600)

    def test_a_machine_that_stops_reporting_reads_as_silent(self):
        registry.join(self.settings, "laptop", "Laptop")
        page = pages.fleet_page(self.settings, ops.fleet(self.settings), "tok", time.time())
        self.assertIn("Never reported", page)
        registry.report(self.settings, "laptop", {"cores": 8, "load": 0.5})
        later = time.time() + 2 * 86400
        page = pages.fleet_page(self.settings, ops.fleet(self.settings), "tok", later)
        self.assertIn("Silent for 2 days", page)
        self.assertIn("silent: ", page)
        self.assertIn('data-state="degraded"', page)  # a shape with the word, never colour alone


if __name__ == "__main__":
    unittest.main()

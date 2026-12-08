"""The live inventory (docs/designs/instances.md): an instance joins, is held, changes hands and is retired, the same
way through every record that keeps instances (a conformance suite, run for each), and an entry survives its trip
through the record."""

from __future__ import annotations

import json
import sys
import time
import tomllib
import unittest
import urllib.parse
from dataclasses import replace
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory import gh  # noqa: E402
from sfactory.deploy import inventory, records, settings  # noqa: E402
from sfactory.deploy.inventory import Entry, InventoryError  # noqa: E402

CONFIG = '''
[deploy]
order = ["production"]
[deploy.environments.production]
url = "https://{machine}.example"
max_instances = 2
min_instances = 1
'''
HERE = settings.Place("machine", {"machine": "m1"})


class GitHubStandIn:
    """GitHub's environments and their variables, as `gh api` answers them."""

    def __init__(self):
        self.envs: dict[str, dict[str, str]] = {}

    def api(self, root, path, method="GET", body=None, **_):
        path = path.replace("repos/{owner}/{repo}/", "")
        if path.startswith("environments?"):
            return {"environments": [{"name": n} for n in sorted(self.envs)]}
        parts = path.split("/")
        env = urllib.parse.unquote(parts[1])
        if len(parts) == 2 and method == "PUT":
            self.envs.setdefault(env, {})
            return {}
        if env not in self.envs:
            raise gh.GhError("GitHub said: Not Found (HTTP 404)")
        variables = self.envs[env]
        if len(parts) == 3 and method == "POST":
            variables[body["name"]] = body["value"]
            return None
        name = parts[3]
        if method == "PATCH":
            variables[name] = body["value"]
            return None
        if method == "DELETE":
            variables.pop(name, None)
            return None
        if name not in variables:
            raise gh.GhError("GitHub said: Not Found (HTTP 404)")
        return {"name": name, "value": variables[name]}


class Conformance(unittest.TestCase):
    """Every record that can `join` keeps instances the same way."""

    def setUp(self):
        self.deploy = settings.parse(tomllib.loads(CONFIG)["deploy"], "f.toml")
        self.github = GitHubStandIn()
        p = mock.patch.object(records.gh, "api", self.github.api)
        p.start()
        self.addCleanup(p.stop)
        self.records = {name: r for name, r in records.RECORDS.items() if "join" in r.can}

    def test_every_record_that_keeps_instances_is_tested_here(self):
        self.assertEqual(sorted(self.records), ["github-deployments"])

    def test_an_instance_joins_reads_back_and_is_listed(self):
        for name, rec in self.records.items():
            with self.subTest(record=name):
                got = inventory.join(self.deploy, Path("."), rec, "production", "m1", HERE, "m1", ("canary",))
                self.assertEqual((got.holder, got.generation, got.labels), ("m1", 1, ("canary",)))
                self.assertEqual(rec.entry(Path("."), "production/m1"), got)
                [inst] = inventory.instances(self.deploy, Path("."), rec)
                self.assertEqual((inst.key, inst.url, inst.labels), ("production/m1", "https://m1.example",
                                                                     ("canary",)))

    def test_its_holder_keeps_it_another_machine_is_refused_and_a_take_moves_the_generation_on(self):
        for name, rec in self.records.items():
            with self.subTest(record=name):
                inventory.join(self.deploy, Path("."), rec, "production", "m1", HERE, "m1")
                again = inventory.join(self.deploy, Path("."), rec, "production", "m1", HERE, "m1")
                self.assertEqual(again.generation, 1)  # running setup again changes nothing
                there = settings.Place("machine", {"machine": "m2"})
                with self.assertRaises(InventoryError) as caught:
                    inventory.join(self.deploy, Path("."), rec, "production", "m1", there, "m2")
                self.assertIn("held by m1", str(caught.exception))
                with self.assertRaises(InventoryError) as caught:
                    inventory.join(self.deploy, Path("."), rec, "production", "m1", there, "m2", take=True,
                                   alive=lambda i: True)
                self.assertIn("answers healthy on m1", str(caught.exception))
                taken = inventory.join(self.deploy, Path("."), rec, "production", "m1", there, "m2", take=True)
                self.assertEqual((taken.holder, taken.generation), ("m2", 2))

    def test_a_retired_instance_stays_in_the_record_and_leaves_the_inventory(self):
        for name, rec in self.records.items():
            with self.subTest(record=name):
                inventory.join(self.deploy, Path("."), rec, "production", "m1", HERE, "m1")
                with self.assertRaises(InventoryError):
                    inventory.retire(Path("."), rec, "production", "m1", "m2")  # not its holder
                gone = inventory.retire(Path("."), rec, "production", "m1", "m1")
                self.assertTrue(gone.retired and not gone.holder)
                self.assertEqual(inventory.instances(self.deploy, Path("."), rec), [])
                self.assertIsNone(inventory.retire(Path("."), rec, "production", "m1", "m1"))
                back = inventory.join(self.deploy, Path("."), rec, "production", "m1", HERE, "m1")
                self.assertEqual(back.generation, 2)  # joined again: a new hold

    def test_the_limit_and_the_floor(self):
        for name, rec in self.records.items():
            with self.subTest(record=name):
                self.assertEqual(inventory.short(self.deploy, []), ["production has 0 of at least 1 instances"])
                for m in ("a", "b"):
                    inventory.join(self.deploy, Path("."), rec, "production", m,
                                   settings.Place("machine", {"machine": m}), m)
                with self.assertRaises(InventoryError) as caught:
                    inventory.join(self.deploy, Path("."), rec, "production", "c",
                                   settings.Place("machine", {"machine": "c"}), "c")
                self.assertIn("at most 2", str(caught.exception))

    def test_a_place_the_environment_doesnt_admit_and_a_bad_name_are_refused(self):
        pinned = settings.parse(tomllib.loads(CONFIG.replace(
            "max_instances = 2", 'places = [{ kind = "machine", machine = "m9" }]'))["deploy"], "f.toml")
        for name, rec in self.records.items():
            with self.subTest(record=name):
                with self.assertRaises(InventoryError) as caught:
                    inventory.join(pinned, Path("."), rec, "production", "m1", HERE, "m1")
                self.assertIn("admits instances from machine machine=m9", str(caught.exception))
                with self.assertRaises(InventoryError):
                    inventory.join(self.deploy, Path("."), rec, "production", "Not A Name", HERE, "m1")


class SilenceTest(unittest.TestCase):
    """An instance its deployer stopped checking in for is silent: rollouts skip it, the floor doesn't count it, and
    a person retires it; it is never retired by itself."""

    def setUp(self):
        self.deploy = settings.parse(tomllib.loads(CONFIG)["deploy"], "f.toml")
        self.env = self.deploy.environments[0]
        self.now = 1_800_000_000.0

    def entry(self, seen_minutes_ago: float | None, joined_minutes_ago: float = 600) -> Entry:
        def iso(minutes: float) -> str:
            return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now - minutes * 60))
        return Entry("production", "m1", HERE, holder="m1", generation=1, since=iso(joined_minutes_ago),
                     seen=iso(seen_minutes_ago) if seen_minutes_ago is not None else "")

    def test_silent_after_its_environments_minutes_since_its_last_check_in_or_its_joining(self):
        self.assertEqual(self.env.silent_after_minutes, 15)
        self.assertFalse(inventory.silent(self.env, self.entry(2), self.now))
        self.assertTrue(inventory.silent(self.env, self.entry(30), self.now))
        self.assertFalse(inventory.silent(self.env, self.entry(None, joined_minutes_ago=5), self.now))  # just joined
        self.assertTrue(inventory.silent(self.env, self.entry(None), self.now))  # joined long ago, never checked in
        self.assertFalse(inventory.silent(self.env, Entry("production", "m1", HERE), self.now))  # no times: unknown

    def test_the_inventory_leaves_silent_ones_out_unless_asked_and_the_check_in_stays_out_of_the_entry(self):
        class Record:
            def entries(record, root, environment):  # noqa: N805
                return [replace(self.entry(30), instance="gone"), replace(self.entry(1), instance="here")]
        with mock.patch.object(inventory.time, "time", lambda: self.now):
            self.assertEqual([i.name for i in inventory.instances(self.deploy, Path("."), Record())], ["here"])
            every = inventory.instances(self.deploy, Path("."), Record(), with_silent=True)
        self.assertEqual([(i.name, i.silent) for i in every], [("gone", True), ("here", False)])
        self.assertNotIn("seen", json.loads(self.entry(1).to_json()))

    def test_github_keeps_the_check_in_beside_the_entry(self):
        github = GitHubStandIn()
        with mock.patch.object(records.gh, "api", github.api):
            rec = records.RECORDS["github-deployments"]
            inventory.join(self.deploy, Path("."), rec, "production", "m1", HERE, "m1")
            github.envs["production/m1"][records.SEEN] = "2026-12-08T10:00:00Z"
            self.assertEqual(rec.entry(Path("."), "production/m1").seen, "2026-12-08T10:00:00Z")

    def test_the_minutes_are_checked(self):
        for bad in ("1", "true", '"soon"'):
            with self.subTest(bad=bad), self.assertRaises(settings.DeploySettingsError):
                settings.parse(tomllib.loads(CONFIG + f"silent_after_minutes = {bad}\n")["deploy"], "f.toml")


class EntryTest(unittest.TestCase):
    def test_an_entry_survives_its_trip_through_the_record(self):
        e = Entry("production", "minipc", settings.Place("machine", {"machine": "minipc"}), ("canary",),
                  "https://x", "minipc", 3, "2026-12-08T00:00:00Z")
        self.assertEqual(Entry.from_json(e.to_json()), e)
        self.assertIsNone(Entry.from_json("not json"))
        self.assertIsNone(Entry.from_json(json.dumps({"environment": "p", "instance": "x", "place": {"kind": "vm"}})))

    def test_the_engine_is_one_instance_where_it_is_installed(self):
        with mock.patch("sfactory.engine.machine_id", lambda: "box"):
            [e] = records.RECORDS["factory-engine"].entries(Path("."), "production")
        self.assertEqual((e.instance, e.holder, e.place.machine), ("engine", "box", "box"))
        self.assertNotIn("join", records.RECORDS["factory-engine"].can)

    def test_the_product_contract_says_which_instance_and_which_hold(self):
        env = settings.parse(tomllib.loads(CONFIG)["deploy"], "f.toml").environments[0]
        inst = inventory.resolve(env, Entry("production", "m1", HERE, ("canary",), holder="m1", generation=2))
        self.assertEqual(inventory.contract(inst, "m1"),
                         {"environment": "production", "instance": "m1", "record_name": "production/m1",
                          "machine": "m1", "labels": ["canary"], "url": "https://m1.example", "generation": 2})


if __name__ == "__main__":
    unittest.main()

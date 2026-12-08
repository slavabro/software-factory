"""The live inventory (docs/designs/instances.md): an instance joins, is held, changes hands and is retired, the same
way through every record that keeps instances (a conformance suite, run for each), and an entry survives its trip
through the record."""

from __future__ import annotations

import json
import sys
import tomllib
import unittest
import urllib.parse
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

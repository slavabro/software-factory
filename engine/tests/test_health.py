"""The engine's own health (engine/health.py): the three facts that make it up, answered at `GET /api/v1/health` in the format
every product's health check is read in, so the factory's `[deploy]` declares it like any product's."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from engine import health, settings as settings_mod
from engine.settings import EngineSettings
from engine.desk import pages
from engine.desk.server import Desk
from engine.factory import deploy_health, deploy_settings, install
from engine.readings import Stamped
from tests import STATE
from tests.test_desk import Isolated, Served


POLLING = object()  # the default: the build's worker is polling


def live(*, reachable: bool = True, build: str | None = "b1", server_current: bool = True,
         pollers: Any = POLLING, pollers_error: str = "", snap: bool = True, reading: bool = False) -> pages.Live:
    """What the Desk read from Temporal, as far as the vitals look at it."""
    builds = [SimpleNamespace(build_id="b1", server=SimpleNamespace(current=server_current))]
    shot = SimpleNamespace(current_build=build, builds=builds,
                           settings=SimpleNamespace(machine="home-mbp", repos=(), state=Path("/"),
                                                    heartbeat_timeout_seconds=EngineSettings.heartbeat_timeout_seconds))
    return SimpleNamespace(snap=shot if snap else None, error="refused", reachable=reachable, reading=reading,  # type: ignore[return-value]
                           pollers={"b1": 0} if pollers is POLLING else pollers, pollers_error=pollers_error)


class VitalsTest(unittest.TestCase):
    def test_each_way_the_engine_can_be_unwell_is_one_word_with_its_reason_and_the_fact_that_failed(self):
        cases = {
            "running": (live(), "healthy", {"temporal": "healthy", "build": "healthy", "worker": "healthy"}),
            "stopped": (live(reachable=False), "down", {"temporal": "down", "build": "unknown", "worker": "unknown"}),
            "no state": (live(snap=False), "degraded", {"temporal": "healthy", "build": "unknown", "worker": "unknown"}),
            "no build": (live(build=None), "degraded", {"temporal": "healthy", "build": "down", "worker": "unknown"}),
            "not routed": (live(server_current=False), "degraded",
                           {"temporal": "healthy", "build": "degraded", "worker": "unknown"}),
            "pollers unread": (live(pollers=None, pollers_error="timed out"), "degraded",
                               {"temporal": "healthy", "build": "healthy", "worker": "unknown"}),
            "no worker": (live(pollers={"other": 0}), "degraded",
                          {"temporal": "healthy", "build": "healthy", "worker": "down"}),
        }
        for name, (given, status, parts) in cases.items():
            doc = health.document(health.vitals(given))
            self.assertEqual((doc["status"], doc["services"]), (status, parts), name)
            self.assertEqual(bool(doc["says"]), status != "healthy", name)  # a reason whenever it is not healthy

    def test_an_engine_being_read_is_neither_up_nor_degraded(self):
        v = health.vitals(live(snap=False, reading=True))  # the Desk's first read is past its wait: nothing known yet
        self.assertEqual((v.key, v.word, v.why), ("reading", "Engine being read", ""))  # neutral, and no alert
        self.assertEqual(health.document(v)["services"], {"temporal": "unknown", "build": "unknown", "worker": "unknown"})

    def test_the_being_read_engine_is_drawn_as_reading(self):
        self.assertEqual(health.READING.key, "reading")  # its own state on a page, never `unknown`
        self.assertEqual(health.document(health.READING)["status"], "unknown")  # the probe still says unknown

    def test_the_desks_header_says_what_the_endpoint_says(self):
        for given in (live(), live(reachable=False), live(pollers={})):
            key, word, why = pages.health(given)
            v = health.vitals(given)
            self.assertEqual((key, word, why), (v.key, v.word, v.why))  # one owner of what "running" means


class HealthEndpointTest(unittest.TestCase, Isolated, Served):
    """The route as a probe meets it: over HTTP, with no token, read by the same code that reads any product's."""

    def setUp(self):
        base = self.isolate(self)
        os.environ["FACTORY_ENGINE_STATE"] = str(base / "state")
        self.addCleanup(os.environ.__setitem__, "FACTORY_ENGINE_STATE", STATE)
        install.SETTINGS.write_text('repos = []\ntime_zone = "UTC"\nserver_port = 1\nmachine = "home-mbp"\n')
        self.settings = settings_mod.load()
        self.serve(self)
        self.probe = deploy_settings.HealthRule("/api/v1/health", parts="services").at(f"http://localhost:{self.port}")

    def test_a_probe_with_no_token_reads_the_engines_vitals_the_way_it_reads_any_products(self):
        assert self.probe is not None
        with mock.patch.object(Desk, "_live_read", lambda desk, settings: Stamped(live(), 0.0)):  # the probe reads now, never kept
            got = deploy_health.probe(self.probe)
        self.assertEqual((got.state, got.parts), ("healthy", {"temporal": "healthy", "build": "healthy", "worker": "healthy"}))
        with mock.patch.object(Desk, "_live_read", lambda desk, settings: Stamped(live(pollers={}), 0.0)):
            got = deploy_health.probe(self.probe)
        self.assertEqual((got.state, got.parts["worker"]), ("degraded", "down"))  # which fact, in the probe's own words
        self.assertIn("worker: down", got.says)

    def test_a_server_that_does_not_answer_reads_as_down_through_the_same_probe(self):
        assert self.probe is not None
        got = deploy_health.probe(self.probe)  # no Temporal server here: the real read, not a stand-in
        self.assertEqual(got.state, "down")
        self.assertIn("temporal: down", got.says)

    def test_it_is_still_host_checked_and_answers_facts_not_data(self):
        status, headers, body = self.get("/api/v1/health", host="evil.example", cookie="")
        self.assertEqual(status, 403)  # a page on another site can't read it through this machine's loopback
        status, headers, body = self.get("/api/v1/health", cookie="")
        self.assertEqual((status, headers["content-type"].split(";")[0]), (200, "application/json"))
        self.assertEqual(set(__import__("json").loads(body)), {"status", "says", "services"})
        self.assertNotIn("token", body.lower())


class AddressTest(unittest.TestCase):
    def test_the_address_the_deploy_record_gives_the_engine_is_the_one_the_settings_say(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "engine.toml"
        for text in ('repos = []\n', 'repos = []\nlisten = "127.0.0.1:9001"\n',
                     'repos = []\npublic_url = "https://desk.example.ts.net/"\nlisten = "127.0.0.1:9001"\n'):
            path.write_text(text)
            with mock.patch.object(install, "SETTINGS", path):
                self.assertEqual(install.desk_url(), settings_mod.load().desk_url, text)  # one fact, two readers

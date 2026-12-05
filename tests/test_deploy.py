"""Production as the factory reads it: [deploy], rollouts from a record, health from outside
(sfactory/deploy, docs/designs/deployments.md)."""

from __future__ import annotations

import http.server
import json
import sys
import threading
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory.deploy import health, model, records, settings  # noqa: E402

FO = '''
[deploy]
record = "github-deployments"
order = ["production"]
[deploy.services]
api = {}
db = { data = true }
[deploy.environments.production.instances.default]
places = [{ kind = "machine", machine = "home-mbp" }]
record_name = "production"
url = "http://localhost:3000"
[deploy.environments.production.instances.default.health]
url = "http://localhost:8000/health"
parts = "services"
'''


def parse(text: str) -> settings.DeploySettings:
    return settings.parse(tomllib.loads(text).get("deploy"), "f.toml")


class SettingsTest(unittest.TestCase):
    def test_a_product_declares_its_environments_instances_and_places(self):
        d = parse(FO)
        [inst] = d.instances()
        self.assertEqual((d.record, inst.key, inst.record_name, inst.places[0].machine, d.services),
                         ("github-deployments", "production/default", "production", "home-mbp",
                          {"api": False, "db": True}))
        self.assertFalse(parse("").declared)

    def test_waves_and_a_gate_that_asks_need_a_deployer_that_acts_on_requests(self):
        two = FO + '''
[deploy.environments.production.instances.eu]
places = [{ kind = "cloud", provider = "fly", service = "app", region = "fra" }]
'''
        with self.assertRaises(settings.DeploySettingsError) as caught:
            parse(two)
        self.assertIn('deployer = "requests"', str(caught.exception))
        waves = parse(two.replace('order = ["production"]', 'deployer = "requests"\norder = ["production"]') +
                      '[deploy.environments.production]\nwaves = [["default"], ["*"]]\n')
        self.assertEqual(waves.environments[0].waves, (("default",), ("eu",)))

    def test_every_name_is_checked(self):
        for broken, words in ((FO.replace('order = ["production"]', 'order = ["staging"]'), "order"),
                              (FO.replace('kind = "machine", machine = "home-mbp"', 'kind = "vm"'), "kind"),
                              (FO.replace('kind = "machine", machine', 'kind = "kubernetes", machine'), "names"),
                              (FO.replace('record = "github-deployments"', 'record = "s3"'), "record"),
                              (FO + "[deploy.environments.production]\nwaves = [[\"nope\"]]\n", "waves"),
                              (FO + "[deploy.environments.production]\nwaves = [[\"default\"], [\"default\"]]\n",
                               "more than one wave"),
                              (FO + "[deploy.environments.production]\nsoak_minutes = true\n", "soak_minutes"),
                              (FO.replace('parts = "services"', 'expect = "abc"'), "HTTP status"),
                              (FO.replace('parts = "services"', 'timeout_seconds = 0'), "timeout_seconds"),
                              (FO.replace('record_name = "production"', 'record_name = "prod uction"'), "record_name")):
            with self.assertRaises(settings.DeploySettingsError) as caught:
                parse(broken)
            self.assertIn(words, str(caught.exception), broken)


def status(state: str, at: str, says: str = "") -> dict:
    return {"state": state, "created_at": at, "description": says, "log_url": ""}


class RecordTest(unittest.TestCase):
    DEPLOYMENT = {"id": 1, "sha": "0fbb863247605e2e050c7a930b71d68791fc8200", "created_at": "2026-12-05T11:40:58Z"}

    def test_a_deployment_and_its_statuses_are_a_rollout(self):
        r = records.rollout_of(self.DEPLOYMENT, [status("success", "2026-12-05T11:51:45Z", "verified by smoke")],
                               (206, "chore: the project is its repository"))
        self.assertEqual((r.release, r.outcome, r.took(), r.says), ("#206", "deployed", 647.0, "verified by smoke"))
        self.assertEqual(model.running([r]), r)

    def test_steps_the_deployer_reports_become_progress(self):
        newest_first = [status("failure", "2026-12-05T11:50:00Z", "replay check failed"),
                        status("in_progress", "2026-12-05T11:45:00Z", "Replay check"),
                        status("in_progress", "2026-12-05T11:41:00Z", "Build")]
        r = records.rollout_of(self.DEPLOYMENT, newest_first, None)
        self.assertEqual([(s.name, s.state, s.seconds) for s in r.steps],
                         [("Build", "passed", 240.0), ("Replay check", "failed", 300.0)])
        self.assertEqual((r.outcome, r.release), ("failed", "0fbb863"))
        running = records.rollout_of(self.DEPLOYMENT, newest_first[1:], None)
        self.assertEqual((running.outcome, running.steps[-1].state), ("running", "running"))

    def test_a_replaced_release_keeps_when_it_was_deployed(self):
        r = records.rollout_of(self.DEPLOYMENT, [status("inactive", "2026-12-06T09:00:00Z"),
                                                 status("success", "2026-12-05T11:51:45Z")], None)
        self.assertEqual((r.outcome, r.took()), ("superseded", 647.0))


class HealthTest(unittest.TestCase):
    def serve(self, code: int, body: dict) -> str:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *a):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/health"

    def test_an_untrusted_certificate_is_down_saying_so_and_https_uses_the_shared_trust(self):
        import ssl
        import urllib.error
        from unittest import mock

        from sfactory import tls
        from sfactory.deploy import health

        seen = {}

        def refuse(req, timeout, context):
            seen["context"] = context
            raise urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))

        with mock.patch.object(health.urllib.request, "urlopen", side_effect=refuse):
            got = health.probe(settings.HealthProbe("https://app.example/health"))
        self.assertEqual(got.state, "down")
        self.assertIn("certificate isn't trusted", got.says)
        self.assertIs(seen["context"], tls.context())
        self.assertTrue(tls.context().get_ca_certs())  # some authority is trusted, even on a Python shipped with none

    def test_health_is_read_from_the_products_own_words(self):
        ok = health.probe(settings.HealthProbe(self.serve(200, {"status": "healthy", "services": {
            "database": {"status": "connected"}, "worker": {"status": "connected"}}}), parts="services"))
        self.assertEqual((ok.state, ok.parts), ("healthy", {"database": "healthy", "worker": "healthy"}))
        soso = health.probe(settings.HealthProbe(self.serve(200, {"status": "healthy", "services": {
            "worker": {"status": "disconnected"}}}), parts="services"))
        self.assertEqual((soso.state, soso.says), ("degraded", "worker: disconnected"))  # its own word
        down = health.probe(settings.HealthProbe(self.serve(503, {"status": "unhealthy"})))
        self.assertEqual((down.state, down.says), ("down", "answered 503 (expected 200)"))
        odd = health.probe(settings.HealthProbe(self.serve(200, {"status": "starting"})))
        self.assertEqual((odd.state, odd.says), ("unknown", "it says 'starting'"))  # never guessed as down
        missing = health.probe(settings.HealthProbe(self.serve(200, {"status": "healthy"}), parts="services"))
        self.assertEqual(missing.state, "unknown")  # it describes services and has none: not healthy
        gone = health.probe(settings.HealthProbe("http://127.0.0.1:9/health", timeout_seconds=1))
        self.assertEqual(gone.state, "down")
        self.assertIn("not answering", gone.says)


if __name__ == "__main__":
    unittest.main()

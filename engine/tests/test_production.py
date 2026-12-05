"""The Production pages and reads: every product's instances, releases and health, from its record (engine/production.py)."""

from __future__ import annotations

import os
import unittest

from engine import api, production, registry
from engine import settings as settings_mod
from engine.factory import install
from engine.readings import Readings
from tests.repo_fixture import make_repo
from tests.test_desk import Isolated, Served

DEPLOY = '''
[deploy]
record = "factory-engine"
order = ["production"]
[deploy.environments.production.instances.default]
places = [{ kind = "machine", machine = "home-mbp" }]
record_name = "engine"
'''


class ProductionTest(unittest.TestCase, Isolated, Served):
    def setUp(self):
        self.isolate(self)
        self.repo, _, tmp = make_repo("true", DEPLOY)
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.environ.pop, "FACTORY_ENGINE_STATE", None)
        install.SETTINGS.write_text(f'repos = ["{self.repo}"]\ntime_zone = "UTC"\nserver_port = 1\nmachine = "home-mbp"\n')
        self.settings = settings_mod.load()
        for build, commit in (("b-old", "1111111aaaaa"), ("b-new", "2222222bbbbb")):
            (install.BUILDS / build).mkdir(parents=True)
            (install.BUILDS / build / install.COMMIT).write_text(commit + "\n")
        install.CURRENT.write_text("b-new")
        registry.machines(self.settings)
        registry.set_machine(self.settings, "home-mbp", label="Home MacBook Pro")
        self.serve(self)
        self.sign_in()

    def test_a_product_shows_where_it_runs_what_it_runs_and_its_rollouts(self):
        prod = production.read(self.settings, Readings(background=False))
        [p] = prod.products
        [v] = p.instances
        self.assertEqual((p.project, v.running.version, v.running.outcome), ("local/demo", "2222222bbbbb", "deployed"))
        status, _, page = self.get("/production")
        self.assertEqual(status, 200)
        self.assertIn("Home MacBook Pro", page)  # the fleet's name for the machine, never its id or "this machine"
        self.assertIn("2222222", page)
        self.assertIn("no health check in [deploy]", page)
        self.assertIn('data-live', page)
        status, _, page = self.get("/production/project?project=local/demo")
        self.assertEqual(status, 200)
        self.assertIn("Production runs 2222222 on Home MacBook Pro, its health isn&#x27;t checked.", page)
        self.assertIn("Replaced since", page)  # the older build, superseded
        self.assertNotIn("shares its machine with the factory", page)  # the engine IS the control plane's
        self.assertEqual(self.get("/production/project?project=nobody/else")[0], 404)

    def test_the_api_reads_production_with_each_readings_age(self):
        ctx = api.Ctx(self.settings, "cli", lambda op: None)
        data = api.run(api.READS["production"], ctx, {})
        rollouts = data["products"][0]["instances"][0]["rollouts"]
        self.assertEqual((rollouts["reading"]["source"], rollouts["value"][0]["outcome"]),
                         ("the deploy record", "deployed"))


if __name__ == "__main__":
    unittest.main()

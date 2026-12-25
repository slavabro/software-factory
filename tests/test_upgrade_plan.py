"""The upgrade's plan, made by code before the agent reads a single note (engineering rules §7): what can move, less
what an open PR already moves; each package's class from the facts (an advisory, a major bump or a runtime image,
the `[upgrade] risky` glob); and which of them this run's one PR takes. The agent reads the notes against our code.
Run: python3 -m unittest discover -s tests"""

import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

from sfactory import gh, upgrade  # noqa: E402
from sfactory.upgrade import Candidate, ScanResult  # noqa: E402


def cand(name, current, latest, bump, eco="pip", risky=False, required_by=()):
    return Candidate(eco, name, current, latest, bump, risky, 1, [f"requirements.txt:{name}"], [f"https://n/{name}"],
                     list(required_by))


ADVISORY = {"ghsa_id": "GHSA-1", "severity": "high", "summary": "a hole",
            "vulnerabilities": [{"package": {"ecosystem": "pip", "name": "jinja2"}, "first_patched_version": "3.1.5"}]}


class Plan(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.asked = []

    def advisories(self, root, ecosystem, pins):
        self.asked.append((ecosystem, sorted(pins)))
        return [ADVISORY] if ecosystem == "pip" else []

    def plan(self, scan, prs=()):
        return upgrade.plan(self.root, scan, open_prs=lambda root: list(prs), advisories=self.advisories)

    def test_security_and_safe_moves_go_together_and_a_breaking_one_waits(self):
        scan = ScanResult([cand("jinja2", "3.1.4", "3.1.5", "patch"), cand("requests", "2.31.0", "2.32.3", "minor"),
                           cand("django", "4.2.0", "5.1.0", "major"), cand("postgres", "16", "17", "major", "docker"),
                           cand("redis", "7.2", "7.4", "minor", "docker", risky=True)], 4, [])
        made = self.plan(scan)
        classes = {p["name"]: p["class"] for part in ("this_run", "waits", "tasks") for p in made[part]}
        self.assertEqual(classes, {"jinja2": "security", "requests": "safe", "django": "breaking",
                                   "postgres": "breaking", "redis": "risky"})
        self.assertEqual([p["name"] for p in made["this_run"]], ["jinja2", "requests"])
        self.assertEqual(made["this_run"][0]["advisories"], [{"id": "GHSA-1", "severity": "high",
                                                             "summary": "a hole", "fixed_in": "3.1.5"}])
        self.assertEqual([p["name"] for p in made["waits"]], ["django", "postgres"])
        self.assertEqual(self.asked, [("pip", ["django@4.2.0", "jinja2@3.1.4", "requests@2.31.0"])])  # one call
        self.assertEqual(made["outcome"], "planned")

    def test_with_nothing_safe_one_breaking_move_goes_alone(self):
        made = self.plan(ScanResult([cand("django", "4.2.0", "5.1.0", "major"),
                                     cand("celery", "5.0", "6.0", "major")], 0, []))
        self.assertEqual(([p["name"] for p in made["this_run"]], [p["name"] for p in made["waits"]]),
                         (["celery"], ["django"]))

    def test_a_package_an_open_pr_moves_is_left_to_it(self):
        made = self.plan(ScanResult([cand("requests", "2.31.0", "2.32.3", "minor")], 0, []),
                         prs=[{"number": 41, "title": "Upgrade dependencies", "body": "- requests 2.31.0 → 2.32.3"}])
        self.assertEqual((made["this_run"], made["in_flight"]), ([], [{"name": "requests", "pr": 41}]))
        self.assertEqual(made["outcome"], "nothing")  # nothing for an agent to do: the flow ends without one

    def test_a_lookup_that_fails_is_said_and_the_rest_is_planned(self):
        def broken(root, ecosystem, pins):
            raise gh.GhError("GitHub said: rate limited")
        made = upgrade.plan(self.root, ScanResult([cand("requests", "2.31.0", "2.32.3", "minor")], 0, ["pip:x: 500"]),
                            open_prs=lambda root: [], advisories=broken)
        self.assertEqual([p["name"] for p in made["this_run"]], ["requests"])
        self.assertIn("pip:x: 500", made["errors"])
        self.assertTrue(any("advisories (pip)" in e and "rate limited" in e for e in made["errors"]), made["errors"])

    def test_the_step_writes_the_plan_and_says_what_the_run_takes(self):
        out = self.root / "out"
        out.mkdir()
        made = self.plan(ScanResult([cand("jinja2", "3.1.4", "3.1.5", "patch")], 2, []))
        summary = upgrade.write_plan(made, out)
        self.assertEqual(json.loads((out / "plan.json").read_text())["this_run"][0]["name"], "jinja2")
        text = (out / "plan.md").read_text()
        for said in ("# Upgrade plan", "| jinja2 | pip | 3.1.4 | 3.1.5 | security |", "GHSA-1"):
            self.assertIn(said, text)
        self.assertIn("1 in this run", summary)


class Lookups(unittest.TestCase):
    """Neither lookup cuts what GitHub has: each reads every page, so 10x the open PRs or advisories are all seen."""

    def test_every_page_of_open_prs_and_of_advisories_is_read(self):
        asked = []

        def api(root, *args):
            asked.append(args)
            return [[{"n": 1}, {"n": 2}], [{"n": 3}]]

        with unittest.mock.patch.object(gh, "api", api):
            self.assertEqual(len(upgrade.open_prs(Path("."))), 3)
            self.assertEqual(len(upgrade.advisories(Path("."), "pip", ["a@1", "b@2"])), 3)
        self.assertTrue(all(a[:2] == ("--paginate", "--slurp") for a in asked), asked)
        self.assertIn("affects=a@1,b@2", asked[1][2])


class TheFlow(unittest.TestCase):
    def test_the_plan_comes_first_and_a_run_with_nothing_to_move_ends_before_the_agent(self):
        from sfactory import sdlc
        steps = sdlc.shipped("upgrade")["steps"]
        self.assertEqual([(s["id"], s["block"]) for s in steps[:2]],
                         [("plan", "factory:upgrade-plan"), ("upgrade", "factory:upgrade")])
        self.assertEqual(steps[0]["exits"], {"nothing": "end"})
        self.assertEqual(steps[1]["inputs"]["plan"], {"from": "plan", "file": "plan.md"})
        self.assertEqual(sdlc.factory_blocks()["factory:upgrade-plan"].outcomes, ["planned", "nothing"])


if __name__ == "__main__":
    unittest.main()

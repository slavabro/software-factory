"""Support in the factory's own code (docs/factory-toml.md, `[support]`): the settings, and the block and flow keys its
flows use. The department's rules are the runtime module's (runtime/tests/test_support_module.py); the flows end to end
are the engine's (engine/tests/test_support.py)."""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, flow, runlog, runner, sdlc, supportsettings  # noqa: E402
from test_flow import SHOP, Base, git, make_project  # noqa: E402

FEED = """
[support]
enabled = true
max_handling = 2
operations = { sync-branch = "ask", rerun-ci = "off" }

[support.flows]
feed = "mend-feed"

[[support.signal]]
kind = "feed"
raise = "feed.stale"
clear = "feed.fresh"
key = ["feed"]
says = "Feed {feed} is stale"

[[support.operation]]
id = "refetch-feed"
says = "fetch the feed again"
kinds = ["feed"]
run = ["make", "refetch", "FEED={feed}"]
"""


class Settings(unittest.TestCase):
    def config(self, text: str) -> config.Config:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".factory.toml").write_text(text)
            return config.load(Path(tmp))

    def test_support_is_off_until_a_project_turns_it_on(self):
        found = self.config("").support
        self.assertEqual(found, supportsettings.SupportSettings())
        self.assertFalse(found.enabled)

    def test_a_projects_numbers_modes_signals_and_operations_are_read(self):
        found = self.config(FEED).support
        self.assertEqual((found.enabled, found.max_handling, found.verify_minutes), (True, 2, 30))
        self.assertEqual(found.modes, {"sync-branch": "ask", "rerun-ci": "off"})
        self.assertEqual(found.signals, (supportsettings.Extra("feed", "Feed {feed} is stale", "feed.stale",
                                                               "feed.fresh", ("feed",)),))
        self.assertEqual(found.commands, (supportsettings.Command(
            "refetch-feed", "fetch the feed again", ("feed",), ("make", "refetch", "FEED={feed}")),))

    def test_a_kinds_own_flow_is_used_at_every_rung(self):
        found = self.config(FEED).support
        self.assertEqual([found.flow("feed", t) for t in (False, True)], ["mend-feed", "mend-feed"])
        self.assertEqual([found.flow("ci", t) for t in (False, True)], ["support", "support-diagnose"])

    def test_supports_own_flows_are_what_its_config_and_the_catalog_name_and_it_takes_none_of_them(self):
        """Its triage flows (support.toml), every flow an operation starts, every `support.*` action's flow (the
        catalog), and a project's own [support.flows]: the one list, read from where each is named."""
        catalog = sdlc.load_catalog()
        named = {supportsettings.OWN["flows"]["light"], supportsettings.OWN["flows"]["agent"],
                 *(op["flow"] for op in supportsettings.OWN["operation"] if op.get("flow")),
                 *(a["flow"] for n, a in catalog.actions.items() if n.startswith("support.") and a.get("flow"))}
        self.assertEqual(supportsettings.OWN_FLOWS, named)
        self.assertTrue(named >= {"support", "support-diagnose", "support-sync", "support-close"})
        found = self.config(FEED).support
        for flow_id in (*named, "mend-feed"):
            self.assertFalse(found.takes(flow_id), flow_id)
        self.assertTrue(found.takes("feature-delivery"))
        self.assertEqual(found.flow("ci", False), supportsettings.OWN["flows"]["light"])

    def test_the_factorys_own_kinds_and_operations_are_one_list_that_holds_together(self):
        own = supportsettings.OWN
        raises = {k["name"]: set(k["raises"]) for k in own["kind"]}
        # each named once, and the names are the list's own: whatever it grows to
        self.assertEqual(sorted(supportsettings.OWN_KINDS), sorted(set(raises)))
        self.assertEqual(sorted(supportsettings.OWN_OPERATIONS), sorted({op["id"] for op in own["operation"]}))
        self.assertEqual(len(raises), len(own["kind"]))
        self.assertEqual(len(supportsettings.OWN_OPERATIONS), len(own["operation"]))
        for op in own["operation"]:
            with self.subTest(op["id"]):
                self.assertLessEqual(set(op) - {"id", "says", "kinds", "known", "needs", "events", "when", "mode", "flow"},
                                     set())
                self.assertIn(op["known"], ("world", "always", "triage"))
                self.assertIn(op.get("mode", "auto"), supportsettings.MODES)
                self.assertLessEqual(set(op["kinds"]), set(raises))
                self.assertLessEqual(set(op.get("events", ())), set().union(*(raises[k] for k in op["kinds"])))

    def test_a_signal_on_an_event_a_factory_kind_reads_is_a_problem(self):
        event = supportsettings.OWN["kind"][0]["raises"][0]
        shadowed = FEED.replace('raise = "feed.stale"', f'raise = "{event}"')
        self.assertIn(f"support.signal feed: {event} is read by the factory's own kinds first, so it would never "
                      "reach it", supportsettings.problems(self.config(shadowed).support))
        self.assertEqual(supportsettings.problems(self.config(FEED).support), [])

    def test_a_name_nothing_has_is_a_problem_the_config_check_reports(self):
        self.assertEqual(supportsettings.problems(self.config(FEED).support), [])
        typo = FEED.replace('rerun-ci = "off"', 'rerunci = "off"').replace('feed = "mend-feed"', 'fead = "mend-feed"')
        said = ["support.operations: there is no operation rerunci", "support.flows: there is no signal kind fead"]
        self.assertEqual(supportsettings.problems(self.config(typo).support), said)
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".factory.toml").write_text(typo)
            errors = sdlc.check(config.load(Path(tmp))).errors
        for line in (*said, "support.flows: fead names mend-feed, which is not a flow of this project"):
            self.assertTrue(any(e.endswith(line) for e in errors), (line, errors))

    def test_a_bad_value_is_refused_in_words_that_name_it(self):
        signal = '[[support.signal]]\nkind = "feed"\nsays = "x"\nraise = "feed.stale"\n'
        operation = '[[support.operation]]\nid = "a"\nsays = "x"\nkinds = ["feed"]\nrun = ["true"]\n'
        for text, word in (
            ('support = 1', "[support] must be a table"),
            ('[support]\nenabeld = true', "unknown key support.enabeld"),
            ('[support]\nenabled = "yes"', "support.enabled must be true or false"),
            ('[support]\nmax_handling = 0', "support.max_handling must be a whole number above 0"),
            ('[support]\nmax_handling = true', "support.max_handling must be a whole number above 0"),
            ('[support]\nmax_handling = "many"', "support.max_handling must be a whole number above 0"),
            ('[support]\noperations = { rerun-ci = "maybe" }', "support.operations is"),
            ('[support]\noperations = "auto"', "support.operations is"),
            ('[support]\nflows = { ci = 1 }', "[support.flows] is"),
            (signal + 'colour = "x"', "[[support.signal]] takes"),
            (signal.replace('"feed.stale"', '""'), "[[support.signal]] takes"),
            (signal + 'key = "feed"', "[[support.signal]] takes"),
            (operation.replace('["true"]', '"true"'), "[[support.operation]] takes"),
            (operation.replace('["true"]', "[]"), "[[support.operation]] takes"),
            (operation + 'when = "never"', "[[support.operation]] takes"),
            (operation + 'mode = "on"', "[[support.operation]] takes"),
        ):
            with self.subTest(text), self.assertRaises(config.ConfigError) as raised:
                self.config(text)
            self.assertIn(word, str(raised.exception))


LOOK = '''kind = "agent"
name = "Look"
does = "Reads and reports."
skill = "design-task"
runs_in = ["session", "engine"]
read_only = true
'''
MERGE = LOOK.replace("read_only", "merges_main").replace("Look", "Settle")
FLOW = {"name": "On a branch", "description": "Works on a branch that is there.", "runs_in": ["engine"],
        "starts_at": "branch", "triggers": [{"manual": True}],
        "steps": [{"id": "look", "block": "repo:look"}, {"id": "settle", "block": "repo:settle"}]}


class Keys(Base):
    """`read_only` and `merges_main` on an agent block, `starts_at` on a flow."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, {"on-branch": FLOW})
        for name, text in (("look", LOOK), ("settle", MERGE)):
            (self.repo / f".factory/blocks/{name}.toml").write_text(text)
        self.cfg = config.load(self.repo)

    def errors(self) -> str:
        return "\n".join(sdlc.check(self.cfg).errors)

    def test_the_plan_carries_each_key_only_where_its_block_says_so(self):
        self.assertEqual(self.errors(), "")
        found = {e["id"]: (e["read_only"], e["merges_main"]) for e in flow.plan(sdlc.load(self.cfg), "on-branch")}
        self.assertEqual(found, {"look": (True, False), "settle": (False, True)})

    def test_a_bad_key_is_a_problem_that_names_it(self):
        path = self.repo / ".factory/blocks/look.toml"
        script = 'kind = "script"\nname = "S"\ndoes = "x"\nrun = ["true"]\nruns_in = ["engine"]\n'
        for text, key in ((LOOK.replace("= true", '= "yes"'), "read_only"), (script + "read_only = true", "read_only"),
                          (script + "merges_main = true", "merges_main")):
            with self.subTest(text):
                path.write_text(text)
                self.assertIn(f"`{key}` is true or false, and only an agent block has it", self.errors())
        path.write_text(LOOK)
        for value in (True, "", "The branch"):
            with self.subTest(value):
                said = sdlc.process_problems({**FLOW, "starts_at": value}, sdlc.load(self.cfg), set())
                self.assertIn("`starts_at` names the run data", "\n".join(said))

    def test_a_read_only_agent_gets_the_short_list_of_reads_and_nothing_else(self):
        bin_ = self.base / "bin"
        bin_.mkdir()
        (bin_ / "claude").write_text("#!/bin/sh\n")
        (bin_ / "claude").chmod(0o755)
        env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}
        argv, _ = runner.agent_invocation(self.cfg, "look", self.repo, env, read_only=True)
        allowed = argv[argv.index("--allowedTools") + 1].split(",")
        self.assertEqual(tuple(allowed), runner.READ_ONLY_TOOLS)
        for out in ("Edit", "Bash", "Bash(gh*)", "Bash(gh api*)", "Bash(gh workflow*)", "Bash(gh pr close*)"):
            self.assertNotIn(out, allowed)
        free, _ = runner.agent_invocation(self.cfg, "work", self.repo, env)
        self.assertIn("Edit", free[free.index("--allowedTools") + 1].split(","))

    def test_no_agent_may_use_the_support_verbs(self):
        argv = runner.agent_argv(self.cfg, "x")
        denied = argv[argv.index("--disallowedTools") + 1].split(",")
        self.assertIn("Bash(factory engine*support*)", denied)
        self.assertNotIn("Bash(factory support close*)", denied)
        pattern = re.compile("^" + ".*".join(map(re.escape, "factory engine*support*".split("*"))) + "$")
        for route in ("factory engine support close --project o/r --case c1 --reason r",
                      "factory engine do support-close project=o/r case=c1 reason=r",
                      "factory engine act --project o/r --action support.close --input case=c1",
                      "factory engine do act project=o/r act=support.close"):
            self.assertRegex(route, pattern)

    def test_a_step_that_merges_main_finds_the_conflict_open_the_first_time(self):
        for tree, text in ((self.base / "seed", "theirs"), (self.repo, "ours")):
            (tree / "words.txt").write_text(text)
            git("add", "words.txt", cwd=tree)
            git("commit", "-qm", text, cwd=tree)
        git("push", "-q", "origin", "main", cwd=self.base / "seed")
        project = sdlc.load(self.cfg)
        run = runlog.start(SHOP, str(self.repo), "on-branch", executor="engine")
        runlog.begin(run.id, "look")
        runlog.end(run.id, "ok")
        self.assertTrue(flow.begin(project, run.id, "settle", own_session=True)["ok"])
        unmerged = subprocess.run(["git", "diff", "--name-only", "--diff-filter=U"], cwd=self.repo,
                                  capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(unmerged, ["words.txt"])

    def test_a_worktree_starts_at_the_branch_its_ref_names_as_it_is_now(self):
        seed = self.base / "seed"
        git("checkout", "-qb", "factory/work", cwd=seed)
        (seed / "work.txt").write_text("x")
        git("add", "work.txt", cwd=seed)
        git("commit", "-qm", "work", cwd=seed)
        git("push", "-q", "origin", "factory/work", cwd=seed)  # the served checkout has not fetched it
        tree, log = self.base / "tree", io.StringIO()
        with mock.patch.object(runner, "_sh", side_effect=lambda cmd, cwd, env, log, timeout=None: subprocess.run(
                cmd, cwd=cwd, shell=isinstance(cmd, str), capture_output=True).returncode):
            code, _ = runner.prepare_worktree(self.cfg, tree, "factory/run-1", dict(os.environ), log,
                                              ref="origin/factory/work")
            self.assertEqual(code, 0, log.getvalue())
            gone, _ = runner.prepare_worktree(self.cfg, self.base / "other", "factory/run-2", dict(os.environ), log,
                                              ref="origin/factory/gone")
        self.assertTrue((tree / "work.txt").is_file())
        self.assertNotEqual(gone, 0)
        self.assertFalse((self.base / "other").exists())


if __name__ == "__main__":
    unittest.main()

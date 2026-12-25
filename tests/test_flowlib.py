"""Flows across projects (sfactory/flowlib.py, the model; sfactory/flowsteps.py, its reads and changes): the catalogue,
the attach and detach rules, the branch format, departments, what a picker's answer asks for, the settings a flow
needs, publishing once, and the board through a call. Every repo and `gh` here is local and synthetic.
Run: python3 -m unittest discover -s tests"""

import contextlib
import dataclasses
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_flow's fixtures

from sfactory import (board, cli, config, engine, flow, flowlib, flowsteps, org, runlog, sdlc,  # noqa: E402
                      settingskinds, tomledit)
from sfactory.ci import write as ci_write  # noqa: E402
from sfactory.ci.settings import CiSettingsError  # noqa: E402
from test_flow import SHOP, git, make_project  # noqa: E402

KNOWN = frozenset(d.id for d in org.load().departments)
MAKE = 'kind = "script"\nname = "Make"\ndoes = "Makes."\nrun = ["true"]\nruns_in = ["session", "engine"]\n'
DEPLOY = ('kind = "script"\nname = "Ship"\ndoes = "Ships."\nrun = ["true"]\nruns_in = ["session", "engine"]\n'
          'touches = "deploy"\n')
SETUP = ('kind = "script"\nname = "Set up"\ndoes = "Sets up."\nrun = ["true"]\nruns_in = ["session", "engine"]\n'
         'needs = ["worktree_setup"]\n')


def own(name, *steps, **more):
    return {"name": name, "runs_in": ["session", "engine"], "triggers": [{"manual": True}], "steps": list(steps), **more}


MINE = own("Mine", {"id": "a", "block": "repo:make"})
CALLER = own("Caller", {"id": "a", "block": "repo:make"}, {"id": "call", "block": "factory:flow", "flow": "mine"})

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
path = os.environ["FAKE_GH_STATE"]
state = json.load(open(path)) if os.path.exists(path) else {"prs": [], "fail": ""}
args = sys.argv[1:]
with open(path + ".calls", "a") as f:
    f.write(json.dumps(args) + "\n")
if state.get("fail") and state["fail"] in " ".join(args):
    print("gh: could not reach GitHub", file=sys.stderr)
    sys.exit(1)
def opt(name, default=""):
    return args[args.index(name) + 1] if name in args else default
if args[:2] == ["pr", "list"]:
    head, st = opt("--head"), opt("--state", "open")
    print(json.dumps([p for p in state["prs"] if (not head or p["headRefName"] == head)
                      and (st == "all" or p["state"] == "OPEN")]))
elif args[:2] == ["pr", "create"]:
    n = len(state["prs"]) + 1
    pr = {"number": n, "url": f"https://example.test/pr/{n}", "headRefName": opt("--head"), "state": "OPEN",
          "title": opt("--title"), "mergedAt": None}
    state["prs"].append(pr)
    json.dump(state, open(path, "w"))
    print(pr["url"])
'''


def folder(base: Path, name: str, files: dict[str, str]) -> sdlc.Project:
    """A project folder (no git) with the `make`, `deploy` and `setup` blocks and the files given."""
    root = base / name
    every = {".factory.toml": '[verify]\ncommands = ["true"]\n', ".factory/blocks/make.toml": MAKE,
             ".factory/blocks/deploy.toml": DEPLOY, ".factory/blocks/setup.toml": SETUP, **files}
    for rel, text in every.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return sdlc.load(config.load(root))


def flows(**given) -> dict[str, str]:
    return {f".factory/processes/{k}.json": json.dumps(v) for k, v in given.items()}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(self.base / "state"),
                                           "FAKE_GH_STATE": str(self.base / "gh.json")})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(self.tmp.cleanup)
        self.lib = flowsteps.library()

    def gh(self, prs=(), fail="") -> str:
        (self.base / "gh.json").write_text(json.dumps({"prs": list(prs), "fail": fail}))
        path = self.base / "gh"
        path.write_text(FAKE_GH)
        path.chmod(0o755)
        return str(path)

    def calls(self) -> list[list[str]]:
        path = self.base / "gh.json.calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def creates(self) -> int:
        return sum(c[:2] == ["pr", "create"] for c in self.calls())


class LibraryTests(Base):
    def test_library_flows_declare_an_org_department(self):
        for fid, data in self.lib.flows.items():
            self.assertIn(data.get("department"), KNOWN, fid)

    def test_one_department_per_flow_whatever_a_copy_says(self):
        copy = {**sdlc.shipped("upgrade"), "department": "quality"}
        project = folder(self.base, "p", flows(upgrade=copy))
        self.assertEqual(flowlib.department("upgrade", copy, KNOWN), "upkeep")
        entry = next(x for x in flowlib.catalogue({"o/p": flowsteps.project_flows(project, self.lib)}, KNOWN, self.lib)
                     if x.id == "upgrade")
        self.assertEqual(entry.department, "upkeep")
        self.assertEqual(board.flows_of(project, KNOWN)["upgrade"].department, "upkeep")
        stray = own("Stray", {"id": "a", "block": "repo:make"}, department="nowhere")
        self.assertEqual(flowlib.department("stray", stray, KNOWN), "")  # an id the org doesn't have: No department

    def test_a_patch_that_sets_a_department_is_warned_once_naming_the_librarys(self):
        project = folder(self.base, "p", flows(upgrade={"extends": "factory:upgrade", "department": "cos"}))
        said = [w for w in sdlc.check(project.cfg).warnings if "`department` is ignored" in w]
        self.assertEqual(len(said), 1, said)
        self.assertIn("`upkeep`", said[0])


class CatalogueTests(Base):
    def test_every_flow_once_with_the_projects_that_have_it(self):
        a = folder(self.base, "a", {**flows(mine=MINE, **{"release-notes": sdlc.shipped("release-notes")}),
                                    ".factory/processes/upgrade.json": json.dumps({"extends": "factory:upgrade"})})
        b = folder(self.base, "b", {**flows(mine=MINE, caller=CALLER),
                                    ".factory/processes/upgrade.json": json.dumps(
                                        {"extends": "factory:upgrade", "patch": {"set": {"upgrade": {"model": "opus"}}}})})
        found = {"o/a": flowsteps.project_flows(a, self.lib), "o/b": flowsteps.project_flows(b, self.lib)}
        entries = flowlib.catalogue(found, KNOWN, self.lib)
        by = {(x.home, x.id): x for x in entries}
        self.assertEqual(len(entries), len(by))  # each once
        self.assertEqual([(u.project, u.how) for u in by[("", "upgrade")].uses],
                         [("o/a", flowlib.AS_IS), ("o/b", flowlib.CHANGED)])
        self.assertEqual([(u.project, u.how) for u in by[("", "release-notes")].uses], [("o/a", flowlib.COPY)])
        self.assertEqual([u.project for u in by[("", "doctor")].uses], ["o/a", "o/b"])
        self.assertTrue(by[("", "doctor")].everywhere)
        self.assertEqual(by[("", "efficiency")].uses, ())  # a starter nobody attached
        self.assertEqual(by[("o/b", "mine")].called_by, ("Caller",))
        self.assertEqual(by[("o/a", "mine")].called_by, ())  # two own flows of one id: two entries, their own callers
        self.assertEqual(by[("o/b", "caller")].calls, (("o/b", "mine"),))
        self.assertEqual(by[("o/b", "caller")].shape, ("script", "flow"))
        self.assertEqual(set(self.lib.flows) | {"mine", "caller"}, {x.id for x in entries})

    def test_read_opens_no_project_file(self):
        project = folder(self.base, "a", flows(mine=MINE))
        raws = {pid: json.loads(path.read_text()) for pid, path in project.paths.items()}
        toml = (project.cfg.root / ".factory.toml").read_text()
        first = flowlib.read(project, flowsteps.bindings_mod.Bindings(), raws, toml, self.lib)
        shutil.rmtree(project.cfg.root)
        self.assertEqual(flowlib.read(project, flowsteps.bindings_mod.Bindings(), raws, toml, self.lib), first)


class RuleTests(Base):
    def test_each_refusal_in_words_a_person_reads(self):
        actions = '[task.start]\n"*" = "bound"\n'
        project = folder(self.base, "p", {
            **flows(upgrade=own("Upgrade", {"id": "a", "block": "repo:make"}), mine=MINE,
                    mine2={"extends": "mine"}, bound=MINE, doctor=sdlc.shipped("doctor")),
            ".factory/actions.toml": actions})
        bound = flowsteps.bindings_mod.load(project.cfg)
        said = {
            "unknown": flowlib.attach_problem(project, "nope"),
            "everywhere": flowlib.attach_problem(project, "doctor"),
            "there": flowlib.attach_problem(project, "upgrade"),
            "extended": flowlib.detach_problem(project, bound, "mine"),
            "bound": flowlib.detach_problem(project, bound, "bound"),
            "every": flowlib.detach_problem(project, bound, "incident"),
        }
        self.assertEqual(said, {
            "unknown": "not in the factory's library", "everywhere": "every project has Health check already",
            "there": "has its own flow called Upgrade", "extended": "Mine is built on it: detach that one first",
            "bound": "Start (*) starts it: choose another flow for that first", "every": flowlib.EVERYWHERE})
        for words in said.values():
            self.assertNotIn("`", words)
        self.assertEqual(flowlib.detach_problem(project, bound, "doctor"), "")  # an override of an action flow
        self.assertEqual(flowlib.detach_words(flowlib.OWN, False)[0], "Delete…")
        self.assertEqual(flowlib.detach_words(flowlib.CHANGED, True)[0], "Drop changes…")
        self.assertEqual(flowlib.detach_words(flowlib.AS_IS, False)[0], "Detach…")

    def test_the_option_lists(self):
        project = folder(self.base, "p", {**flows(mine=MINE, setup=own("Setup", {"id": "s", "block": "repo:setup"})),
                                          ".factory.toml": ""})
        detachable = dict(flowsteps.detachable(project.cfg))
        self.assertEqual(detachable["mine"], "Mine: the flow is removed from the project")
        attachable = dict(flowsteps.attachable(project.cfg))
        self.assertEqual(attachable["upgrade"], "Upgrade (needs a setting first)")  # no [verify] commands
        self.assertEqual(attachable["efficiency"], "Efficiency")
        self.assertNotIn("doctor", attachable)
        configurable = dict(flowsteps.configurable(project.cfg))
        self.assertIn("upgrade", configurable)
        self.assertNotIn("setup", configurable)  # its only need, [worktree] setup, a form can't write


class ChangeTests(Base):
    def test_attach_writes_one_reference_and_detach_removes_only_that_file(self):
        project = folder(self.base, "p", flows(mine=MINE))
        tree = project.cfg.root
        paths, title, _ = flowsteps.attach_change("upgrade")(tree)
        self.assertEqual(paths, [".factory/processes/upgrade.json"])
        self.assertEqual(json.loads((tree / paths[0]).read_text()), {"extends": "factory:upgrade"})
        self.assertEqual(sdlc.load(config.load(tree)).processes["upgrade"], sdlc.shipped("upgrade"))
        before = sorted(p.name for p in (tree / ".factory/processes").iterdir())
        paths, _, body = flowsteps.detach_change("mine")(tree)
        self.assertEqual(paths, [".factory/processes/mine.json"])
        self.assertEqual(sorted(p.name for p in (tree / ".factory/processes").iterdir()),
                         [n for n in before if n != "mine.json"])
        self.assertIn("the flow is removed from the project", body)

    def test_a_broken_library_flow_or_a_new_binding_refuses_and_leaves_no_branch(self):
        repo = make_project(self.base)
        broken = {**sdlc.shipped("upgrade"), "steps": [{"id": "x", "block": "factory:gone"}]}
        real = sdlc.shipped
        with mock.patch.object(sdlc, "shipped", lambda fid, stack=(): broken if fid == "upgrade" else real(fid, stack)):
            with self.assertRaisesRegex(flow.FlowError, "factory:gone"):
                flow.publish_once(config.load(repo), "factory/flows/attach/upgrade/r1",
                                  flowsteps.attach_change("upgrade"), gh=self.gh())
        self.assertEqual(git("branch", "--list", "factory/*", cwd=repo), "")
        self.assertEqual(git("ls-remote", "--heads", "origin", "factory/*", cwd=repo), "")
        tree = folder(self.base, "p", {**flows(mine=MINE), ".factory/actions.toml": '[task.start]\n"*" = "mine"\n'})
        with self.assertRaisesRegex(flow.FlowError, r"Start \(\*\) starts it"):
            flowsteps.detach_change("mine")(tree.cfg.root)


class BranchTests(unittest.TestCase):
    def test_the_branch_format(self):
        self.assertEqual(flowlib.pending(flowlib.branch("attach", "upgrade", "r1")), ("attach", "upgrade"))
        for other in ("main", "factory/flows/move/upgrade/r1", "factory/flows/attach/Up_grade/r1",
                      "factory/flows/attach/upgrade", "factory/sdlc-x"):
            self.assertIsNone(flowlib.pending(other), other)
        heads = [("factory/flows/configure/upgrade/r0", 4), ("factory/flows/attach/doctor/r1", 5),
                 ("factory/flows/detach/upgrade/r2", 7), ("main", 1)]
        found = flowlib.open_change(heads, "upgrade")
        self.assertEqual(found, ("detach", "factory/flows/detach/upgrade/r2", 7))
        self.assertEqual(flowlib.open_words(found), "PR #7 to detach it is still open")
        self.assertIsNone(flowlib.open_change(heads[:1], "upgrade"))  # a configure doesn't hold the flow


class WantedTests(unittest.TestCase):
    def test_what_the_ticks_ask_for(self):
        has = frozenset({"a", "b"})
        self.assertEqual(flowlib.wanted_changes(has, frozenset({"a", "c"}), frozenset({"a", "b"}), {}, {}),
                         (flowlib.Change("b", "detach"), flowlib.Change("c", "attach")))
        self.assertEqual(flowlib.wanted_changes(has, has, has, {}, {}), ())
        stale = frozenset({"a"})  # b was detached since the page was read, and is still ticked there
        self.assertEqual(flowlib.wanted_changes(stale, frozenset({"a", "b"}), frozenset({"a", "b"}), {}, {}), ())
        one = flowlib.wanted_changes(has, frozenset({"a", "b", "c"}), has, {("c", "verify"): "make test"}, {})
        self.assertEqual(one, (flowlib.Change("c", "attach", "verify", "make test"),))
        two = flowlib.wanted_changes(has, frozenset({"a", "b", "c"}), has,
                                     {("c", "verify"): "make test", ("c", "ci.gate"): "Tests"}, {})
        self.assertEqual(two, (flowlib.Change("c", "attach", "ci.gate", "Tests"),
                               flowlib.Change("c", "configure", "verify", "make test")))
        nothing = flowlib.wanted_changes(has, frozenset({"a"}), has,
                                         {("a", "verify"): "same", ("a", "ci.gate"): " ", ("b", "verify"): "x"},
                                         {("a", "verify"): "same"})
        self.assertEqual(nothing, (flowlib.Change("b", "detach"),))
        kept = flowlib.wanted_changes(has, has, has, {("a", "verify"): "new"}, {("a", "verify"): "old"})
        self.assertEqual(kept, (flowlib.Change("a", "configure", "verify", "new"),))


class SettingTests(Base):
    def test_needs_and_writing_a_setting(self):
        shipped_needs = {n for b in self.lib.blocks.values() for n in b.needs}
        self.assertLessEqual(shipped_needs, set(flowlib.SETTINGS))
        data = sdlc.shipped("upgrade")
        set_ = folder(self.base, "set", {})
        [need] = flowlib.needs(set_, "upgrade", data, '[verify]\ncommands = ["true"]\n')
        self.assertEqual((need.name, need.value, need.settable, need.many), ("verify", "true", True, True))
        unset = folder(self.base, "unset", {".factory.toml": ""})
        self.assertEqual(flowlib.needs(unset, "upgrade", data, "")[0].value, "")
        spread = '[verify]\ncommands = [\n  "a",\n  "b",\n]\n'
        many = folder(self.base, "many", {".factory.toml": spread})
        self.assertFalse(flowlib.needs(many, "upgrade", data, spread)[0].settable)
        odd = folder(self.base, "odd", {".factory/blocks/odd.toml": MAKE + 'needs = ["no_such"]\n',
                                        **flows(oddly=own("Odd", {"id": "a", "block": "repo:odd"}))})
        self.assertEqual(flowlib.needs(odd, "oddly", odd.processes["oddly"], ""), ())
        self.assertTrue(any("`no_such` is not a .factory.toml setting" in p for p in sdlc.check(odd.cfg).errors))

    def test_configure_change_writes_one_line_and_refuses_what_cant_hold(self):
        tree = self.base / "t"
        tree.mkdir()
        cfg = config.load(tree)
        paths, title, _ = flowsteps.configure_change(cfg, "verify", "make test\n\n  make lint ")(tree)
        self.assertEqual((paths, title), ([".factory.toml"], "config: set verify"))
        self.assertEqual((tree / ".factory.toml").read_text(), '[verify]\ncommands = ["make test", "make lint"]\n')
        (tree / ".factory.toml").write_text('# mine\n[verify]\ncommands = ["a"]  # the gate\n')
        flowsteps.configure_change(cfg, "verify", "b")(tree)
        self.assertEqual((tree / ".factory.toml").read_text(), '# mine\n[verify]\ncommands = ["b"]  # the gate\n')
        self.assertEqual(config.load(tree).verify, ["b"])
        for name, said, words in (("ci.gate", "a\nb", "give one line"), ("verify", "  ", "give at least one line"),
                                  ("nope", "x", "can't be set here"), ("verify", "b", "already says that")):
            with self.assertRaisesRegex(flow.FlowError, words):
                flowsteps.configure_change(cfg, name, said)(tree)

    def test_the_writable_settings_are_where_config_says(self):
        cfg = config.load(folder(self.base, "p", {".factory.toml": '[verify]\ncommands = ["x"]\n[ci]\ngate = "T"\n'}
                                 ).cfg.root)
        for name, setting in config.WRITABLE_FACTS.items():
            where = config.fact(cfg, name)[1]
            self.assertEqual(where, f"[{'.'.join(setting.table)}] {setting.key}", name)
            self.assertIn(setting.kind, settingskinds.KINDS, name)  # written by the settings kind that owns it
        tree = self.base / "ci"
        tree.mkdir()
        text = '[verify]\ncommands = ["true"]\n'
        (tree / ".factory.toml").write_text(text)
        flowsteps.configure_change(cfg, "ci.gate", "Tests")(tree)  # through the `ci` kind, as the CI form writes it
        self.assertEqual((tree / ".factory.toml").read_text(), ci_write.apply(text, cfg.project, {"gate": "Tests"})[0])
        bad = '[ci]\nprovider = "nowhere"\n'  # a [ci] its reader refuses: the run fails with its words
        (tree / ".factory.toml").write_text(bad)
        with self.assertRaises(flow.FlowError) as caught:
            flowsteps.configure_change(cfg, "ci.gate", "Tests")(tree)
        with self.assertRaises(CiSettingsError) as e:
            ci_write.apply(bad, cfg.project, {"gate": "Tests"})
        self.assertEqual(str(caught.exception), str(e.exception))


class TomlTests(unittest.TestCase):
    def test_lists_and_tables(self):
        self.assertEqual(tomledit.set_key("[verify]\n", ("verify",), "commands", ["a", 'b "c"']),
                         '[verify]\ncommands = ["a", "b \\"c\\""]\n')
        self.assertEqual(tomledit.set_key("x = 1\n", ("ci",), "gate", "T", create=True), 'x = 1\n\n[ci]\ngate = "T"\n')
        self.assertEqual(tomledit.set_key("", ("ci",), "gate", "T", create=True), '[ci]\ngate = "T"\n')
        with self.assertRaisesRegex(tomledit.TomlEditError, r"no \[ci\] table"):
            tomledit.set_key("x = 1\n", ("ci",), "gate", "T")


class StepTests(Base):
    def run_for(self, repo: Path) -> runlog.Run:
        return runlog.start(SHOP, str(repo), "flow-apply", parallel=True)

    def env(self, run: runlog.Run, action: str = "flow.attach", flow_id: str = "upgrade") -> dict[str, str]:
        return {"FACTORY_RUN": run.id, "FACTORY_DATA_ACTION": action, "FACTORY_DATA_FLOW_ID": flow_id}

    def test_publish_once(self):
        repo = make_project(self.base)
        cfg, gh = config.load(repo), self.gh()
        name = "factory/flows/attach/upgrade/r9"
        # what a killed try left: its local branch and its worktree, and a push with another commit and no PR
        git("worktree", "add", "-q", "-b", name, str(self.base / "left"), "origin/main", cwd=repo)
        (self.base / "left" / "stray.txt").write_text("x")
        git("add", "stray.txt", cwd=self.base / "left")
        git("commit", "-qm", "stray", cwd=self.base / "left")
        git("push", "-q", "origin", name, cwd=self.base / "left")
        first = flow.publish_once(cfg, name, flowsteps.attach_change("upgrade"), gh=gh)
        again = flow.publish_once(cfg, name, flowsteps.attach_change("upgrade"), gh=gh)
        self.assertEqual((first["url"], self.creates()), (again["url"], 1))
        git("fetch", "-q", "origin", cwd=repo)
        self.assertEqual(git("diff", "--name-only", "origin/main", f"origin/{name}", cwd=repo),
                         ".factory/processes/upgrade.json")
        self.assertEqual(flow.publish_once(cfg, name, flowsteps.attach_change("upgrade"), gh=gh)["url"], first["url"])
        down = self.gh(fail="pr list")
        with self.assertRaisesRegex(flow.FlowError, "GitHub could not be read"):
            flow.publish_once(cfg, "factory/flows/attach/efficiency/r9", flowsteps.attach_change("efficiency"), gh=down)
        self.assertEqual(git("ls-remote", "--heads", "origin", "factory/flows/attach/efficiency/*", cwd=repo), "")

    def test_the_step_twice_opens_one_pr(self):
        repo = make_project(self.base)
        run, gh = self.run_for(repo), self.gh()
        said = [flowsteps.apply_step(self.env(run), repo, gh=gh) for _ in range(2)]
        self.assertEqual(said[0].splitlines()[-1], said[1].splitlines()[-1])
        self.assertEqual(self.creates(), 1)
        branch = json.loads((self.base / "gh.json").read_text())["prs"][0]["headRefName"]
        self.assertEqual(branch, f"factory/flows/attach/upgrade/{run.id}")

    def test_one_change_of_a_flow_open_at_a_time(self):
        repo = make_project(self.base)
        held = {"number": 3, "url": "https://example.test/pr/3", "headRefName": "factory/flows/attach/upgrade/r1",
                "state": "OPEN", "title": "attach", "mergedAt": None}
        gh = self.gh([held])
        said = flowsteps.apply_step(self.env(self.run_for(repo)), repo, gh=gh)
        self.assertEqual(said, "Already open: the PR to attach upgrade\nhttps://example.test/pr/3")
        with self.assertRaisesRegex(flow.FlowError, "PR #3 to attach it is still open"):
            flowsteps.apply_step(self.env(self.run_for(repo), "flow.detach"), repo, gh=gh)
        self.assertEqual(self.creates(), 0)
        down = self.gh(fail="pr list --state open")
        with self.assertRaisesRegex(flow.FlowError, "GitHub could not be read"):
            flowsteps.apply_step(self.env(self.run_for(repo)), repo, gh=down)
        self.assertEqual(git("ls-remote", "--heads", "origin", "factory/*", cwd=repo), "")

    def test_the_cli_step_refuses_in_words(self):
        result = self.base / "result.json"
        run = self.run_for(make_project(self.base))
        for env in ({}, {"FACTORY_RUN": run.id, "FACTORY_DATA_ACTION": "flow.move", "FACTORY_DATA_FLOW_ID": "upgrade"},
                    {"FACTORY_RUN": run.id, "FACTORY_DATA_ACTION": "flow.attach", "FACTORY_DATA_FLOW_ID": "Not An Id"}):
            result.unlink(missing_ok=True)
            with mock.patch.dict(os.environ, {"FACTORY_RESULT": str(result), **env}), \
                    contextlib.redirect_stderr(io.StringIO()) as err:
                if "FACTORY_RUN" not in env:
                    os.environ.pop("FACTORY_RUN", None)
                self.assertEqual(cli.main(["flows", "step"]), 1)
            self.assertTrue(json.loads(result.read_text())["summary"].startswith("Not done: "), env)
            self.assertIn("factory flows step:", err.getvalue())

    def test_the_checkout_finder(self):
        repo = make_project(self.base)
        self.assertEqual(engine.checkout_of("any/one", repo), repo)
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        toml = self.base / "engine.toml"
        toml.write_text(f'repos = ["{repo}"]\n')
        with mock.patch.object(engine, "SETTINGS", toml):
            self.assertEqual(engine.checkout_of(SHOP, elsewhere), repo)
            with self.assertRaisesRegex(LookupError, "no checkout of other/one"):
                engine.checkout_of("other/one", elsewhere)
            toml.write_text("repos = [")
            with self.assertRaisesRegex(LookupError, SHOP):
                engine.checkout_of(SHOP, elsewhere)


class BoardTests(Base):
    def test_a_called_decision_is_in_its_callers_stage_and_waits_for_you(self):
        signoff = own("Sign-off", {"id": "approve", "block": "factory:approve"})
        task = own("Task", {"id": "build", "block": "repo:make", "stage": "Build"},
                   {"id": "call", "block": "factory:flow", "flow": "signoff"})
        project = folder(self.base, "p", flows(signoff=signoff, task=task))
        info = board.flow_info("task", task, project, KNOWN)
        self.assertEqual(info.stages, (("Build", ("build", "call.approve")),))
        self.assertEqual(info.kinds["call.approve"], "human")
        self.assertEqual(info.stage_of("call.approve"), 0)


class FaceTests(Base):
    def test_one_face_per_step_on_the_card_and_the_flow_page(self):
        ship = own("Ship", {"id": "prod", "block": "repo:deploy", "env": "production"},
                   {"id": "stage", "block": "repo:deploy", "env": "staging"})
        project = folder(self.base, "p", flows(ship=ship))
        self.assertEqual(flowlib.shape(ship, project.blocks, project.catalog), ("production", "script"))
        self.assertEqual([e["face"] for e in flow.plan(project, "ship")], ["production", "script"])


if __name__ == "__main__":
    unittest.main()

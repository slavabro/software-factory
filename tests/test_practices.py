"""Practices (docs/designs/practice-rules.md): the folder format and its limits, markers read from the repository, the
addendum and its waivers, the lenses derived from them, and the command. The machinery is tested on fixture practices, so it does
not depend on what the factory ships; `ShippedPractices` checks what it ships.
Run: python3 -m unittest discover -s tests"""

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, lenses, manifests, practices  # noqa: E402

DIGEST = ("- widgets.bounded: every widget call has a timeout.\n"
          "- widgets.named: a widget is created by name, never by id.\n")


def folder(name="widgets", digest=DIGEST, toml=None, description="Widget rules. Use when changing widgets.", extra=""):
    """A practice's files as `read(relative path)` finds them."""
    toml = toml if toml is not None else ('markers = ["dep:pip:widgetlib"]\nmode = "both"\nwhen = ["**/widgets/**"]\n'
                                          'when_text = ["widget", "gadget"]\nversion = "1.0"\nreviewed = "2026-12-15"\nfixed = ["widgets.bounded"]\n')
    files = {"SKILL.md": f"---\nname: practice-{name}\ndescription: {description}\n---\n# Widgets\n\n## Digest\n{digest}\n## Why and how\nBecause.\n{extra}",
             "references/checks.md": "## Design checks\n- a design names the timeout\n\n## Signs in a diff\n- `create(id=`\n",
             "practice.toml": toml}
    return files.get


def shipped_widgets(**kw):
    practice, problems = practices.load_dir(folder(**kw), "practice-widgets", "factory", "skills/practice-widgets")
    assert practice, problems
    return {"widgets": practice}, problems


def repo_with(test, text="", files=None, shipped=True):
    root = Path(test.enterContext(tempfile.TemporaryDirectory())).resolve()
    (root / ".factory.toml").write_text(text)
    for rel, body in (files or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(body)
    if shipped:
        test.enterContext(mock.patch.object(practices, "shipped", lambda: shipped_widgets()[0]))
    return config.load(root)


class ThePracticeFormat(unittest.TestCase):
    def check(self, **kw):
        return practices.load_dir(folder(**kw), "practice-widgets", "factory", "w")[1]

    def test_a_sound_practice_loads_with_its_digest_and_sections(self):
        practice, problems = practices.load_dir(folder(), "practice-widgets", "factory", "w")
        self.assertEqual(problems, [])
        self.assertEqual([r for r, _ in practice.digest], ["widgets.bounded", "widgets.named"])
        self.assertEqual(practice.fixed, ["widgets.bounded"])
        self.assertIn("Signs in a diff", practice.sections)

    def test_what_is_wrong_is_said(self):
        self.assertTrue(any("`description`" in p for p in self.check(description='""')))
        self.assertTrue(any("`description`" in p for p in self.check(description="x" * 1100)))
        self.assertTrue(any("should start with `widgets.`" in p for p in self.check(digest="- other.rule: x.\n")))
        self.assertTrue(any("used twice" in p for p in self.check(digest="- widgets.a: x.\n- widgets.a: y.\n")))
        self.assertTrue(any("over the 15" in p for p in self.check(digest="".join(f"- widgets.r{i}: x.\n" for i in range(16)))))
        self.assertTrue(any("unknown key `colour`" in p for p in self.check(toml='colour = "red"\nversion = "1"\nreviewed = "x"\n')))
        self.assertTrue(any("`fixed` names `widgets.nope`" in p for p in self.check(
            toml='version = "1"\nreviewed = "x"\nfixed = ["widgets.nope"]\n')))
        self.assertTrue(any("marker" in p for p in self.check(toml='markers = ["dep:rust:x"]\nversion = "1"\nreviewed = "x"\n')))
        self.assertTrue(any("over the 160" in p for p in self.check(extra="line\n" * 170)))

    def test_a_folder_without_its_files_is_refused(self):
        self.assertIsNone(practices.load_dir(lambda rel: None, "practice-widgets", "factory", "w")[0])
        files = dict(folder().__self__)
        files.pop("practice.toml")
        self.assertTrue(any("no practice.toml" in p for p in practices.load_dir(files.get, "practice-widgets", "factory", "w")[1]))

    def test_a_skill_named_otherwise_than_its_folder_is_refused(self):
        files = dict(folder().__self__)
        files["SKILL.md"] = files["SKILL.md"].replace("practice-widgets", "widgets")
        self.assertTrue(any("`name` is `widgets`" in p for p in practices.load_dir(files.get, "practice-widgets", "factory", "w")[1]))


class Markers(unittest.TestCase):
    def applies(self, files, markers):
        cfg = repo_with(self, files=files, shipped=False)
        repo = practices.Repo(cfg)
        return [practices.marker_hit(repo, m) for m in markers]

    def test_each_ecosystem_reads_its_manifest(self):
        cases = [
            ({"requirements.txt": "WidgetLib[extra]>=1 ; python_version>'3'\n# c\n-r other.txt\n"}, "dep:pip:widgetlib"),
            ({"sub/requirements-dev.txt": "widget_lib==2\n"}, "dep:pip:widget-lib"),
            ({"engine/requirements.lock": "widgetlib==1\n"}, "dep:pip:widgetlib"),
            ({"requirements/dev.in": "widgetlib\n"}, "dep:pip:widgetlib"),
            ({"pyproject.toml": '[project]\ndependencies = ["widgetlib>=1"]\n'}, "dep:pip:widgetlib"),
            ({"pyproject.toml": '[project.optional-dependencies]\nx = ["widgetlib"]\n'}, "dep:pip:widgetlib"),
            ({"pyproject.toml": '[dependency-groups]\ndev = ["widgetlib"]\n'}, "dep:pip:widgetlib"),
            ({"pyproject.toml": '[tool.poetry.dependencies]\nwidgetlib = "^1"\n'}, "dep:pip:widgetlib"),
            ({"web/package.json": '{"devDependencies": {"@scope/widget": "1"}}'}, "dep:npm:@scope/widget"),
            ({"go.mod": "module x\nrequire (\n\texample.com/widget/v2 v2.1.0\n)\n"}, "dep:go:example.com/widget"),
            ({"go.mod": "module x\nrequire example.com/widget v1.0.0\n"}, "dep:go:example.com/widget"),
            ({"Cargo.toml": '[dependencies]\nwidget = "1"\n'}, "dep:cargo:widget"),
            ({"Gemfile": "gem 'widget', '~> 1'\n"}, "dep:gem:widget"),
            ({"a/b.conf": "use widget here"}, "content:**/*.conf:use widget"),
            ({"docker/compose.yml": "x"}, "file:docker/*.yml"),
        ]
        for files, marker in cases:
            with self.subTest(marker=marker, files=list(files)):
                self.assertEqual(self.applies(files, [marker]), [True])

    def test_a_marker_that_is_not_in_the_repository_misses(self):
        self.assertEqual(self.applies({"requirements.txt": "other\n"}, ["dep:pip:widgetlib", "file:nope", "content:**/*.py:zzz"]),
                         [False, False, False])

    def test_a_marker_is_checked_for_its_shape(self):
        for bad in ("dep:pip", "dep:rust:x", "what:x", "content:*.py:(", "content:*.py", "file:"):
            with self.subTest(bad=bad):
                self.assertTrue(practices.marker_problem(bad), bad)
        for good in ("dep:npm:react", "file:Makefile", "content:**/*.py:^import x"):
            self.assertEqual(practices.marker_problem(good), "")


class WhichApply(unittest.TestCase):
    def test_a_marker_hit_applies_a_miss_does_not_and_the_reason_is_said(self):
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n"})
        [(practice, applies, why)] = practices.applicability(cfg)
        self.assertTrue(applies)
        self.assertIn("dep:pip:widgetlib", why)
        cfg = repo_with(self, files={"requirements.txt": "other\n"})
        [(_, applies, why)] = practices.applicability(cfg)
        self.assertFalse(applies)
        self.assertIn("none of its markers", why)

    def test_a_project_adopts_or_drops_one_by_a_lens_entry(self):
        adopted = repo_with(self, '[[lens]]\nname = "widgets"\nenabled = true\n', files={"requirements.txt": "other\n"})
        self.assertTrue(practices.applicability(adopted)[0][1])
        dropped = repo_with(self, '[[lens]]\nname = "widgets"\nenabled = false\n', files={"requirements.txt": "widgetlib\n"})
        [(_, applies, why)] = practices.applicability(dropped)
        self.assertFalse(applies)
        self.assertIn("do not reach this project", why)

    def test_a_practice_without_markers_applies_everywhere(self):
        cfg = repo_with(self, shipped=False)
        files = dict(folder(toml='version = "1"\nreviewed = "x"\n').__self__)
        practice, _ = practices.load_dir(files.get, "practice-widgets", "factory", "w")
        self.assertEqual(practices.applicability(cfg, {"widgets": practice})[0][1:], (True, "applies to every project"))


class TheDerivedLenses(unittest.TestCase):
    def names(self, cfg):
        return [(l.name, l.skill, l.practice, l.enabled) for l in lenses.effective(cfg)]

    def test_an_applicable_practice_is_a_lens_after_the_factorys_and_before_the_projects(self):
        cfg = repo_with(self, '[[lens]]\nname = "own"\nskill = "own-skill"\n', files={"requirements.txt": "widgetlib\n"})
        got = self.names(cfg)
        self.assertEqual([n for n, *_ in got][-2:], ["widgets", "own"])
        self.assertIn(("widgets", "factory:lens-practice", "widgets", True), got)

    def test_one_that_does_not_apply_is_absent_and_its_entry_is_inert(self):
        cfg = repo_with(self, '[[lens]]\nname = "widgets"\nwhen = ["x/**"]\n', files={"requirements.txt": "other\n"})
        self.assertNotIn("widgets", [n for n, *_ in self.names(cfg)])
        self.assertEqual(lenses.problems(cfg, lambda s: True), [])

    def test_one_the_project_switched_off_is_still_listed_as_skipped(self):
        cfg = repo_with(self, '[[lens]]\nname = "widgets"\nenabled = false\n', files={"requirements.txt": "widgetlib\n"})
        self.assertIn(("widgets", "factory:lens-practice", "widgets", False), self.names(cfg))
        got = lenses.calls_for(cfg, "design", paths=["x.py"], text="widget gadget")
        self.assertIn("widgets", [s["name"] for s in got["skipped"]])

    def test_a_review_runs_as_many_lenses_at_once_as_the_project_says_else_every_one_it_chose(self):
        for given, wanted in (("", None), ("[review]\nlenses_at_once = 2\n", 2)):
            with self.subTest(given=given):
                cfg = repo_with(self, given)
                got = lenses.calls_for(cfg, "code", paths=["x.py"], added=[])
                self.assertEqual(got["at_once"], len(got["lenses"]) if wanted is None else wanted)

    def test_an_entry_rescopes_a_practice(self):
        cfg = repo_with(self, '[[lens]]\nname = "widgets"\nwhen = ["only/**"]\n', files={"requirements.txt": "widgetlib\n"})
        lens = next(l for l in lenses.effective(cfg) if l.name == "widgets")
        self.assertEqual((lens.skill, lens.when, lens.practice), ("factory:lens-practice", ["only/**"], "widgets"))
        self.assertEqual(lenses.problems(cfg, lambda s: True), [])

    def test_when_also_adds_paths_without_restating_the_practices_own(self):
        cfg = repo_with(self, '[[lens]]\nname = "widgets"\nwhen_also = ["lib/**", "**/widgets/**"]\n', files={"requirements.txt": "widgetlib\n"})
        lens = next(l for l in lenses.effective(cfg) if l.name == "widgets")
        self.assertEqual(lens.when, ["**/widgets/**", "lib/**"])  # the practice's own first, the project's added, no duplicate
        self.assertEqual(lenses.problems(cfg, lambda s: True), [])
        # it works on a factory lens too, and a bad glob is refused
        also = repo_with(self, '[[lens]]\nname = "designer"\nwhen_also = ["web/**"]\n')
        self.assertIn("web/**", next(l for l in lenses.effective(also) if l.name == "designer").when)
        with self.assertRaises(config.ConfigError):
            repo_with(self, '[[lens]]\nname = "designer"\nwhen_also = ["/abs/**"]\n')

    def test_a_projects_own_reviewer_of_the_same_name_shadows_the_practice_and_nothing_breaks(self):
        cfg = repo_with(self, '[[lens]]\nname = "widgets"\nskill = "mine"\nwhen = ["only/**"]\n', files={"requirements.txt": "widgetlib\n"})
        [lens] = [l for l in lenses.effective(cfg) if l.name == "widgets"]
        self.assertEqual((lens.skill, lens.practice), ("mine", ""))
        self.assertEqual(lenses.problems(cfg, lambda s: True), [])
        [(_, applies, why)] = practices.applicability(cfg)
        self.assertFalse(applies)
        self.assertIn("shadowed by this project's own", why)

    def test_a_design_calls_a_practice_by_a_path_or_by_two_of_its_words(self):
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n"})
        def called(text, paths):
            got = lenses.calls_for(cfg, "design", paths=paths, text=text)
            return [l.get("practice") for l in got["lenses"] if l.get("practice")]
        self.assertEqual(called("nothing here", ["x.py"]), [])
        self.assertEqual(called("one widget only", ["x.py"]), [])
        self.assertEqual(called("a widget and a gadget", ["x.py"]), ["widgets"])
        self.assertEqual(called("nothing", ["src/widgets/a.py"]), ["widgets"])


class TheAddendum(unittest.TestCase):
    def cfg(self, addendum, **kw):
        return repo_with(self, files={"requirements.txt": "widgetlib\n", ".factory/practices/widgets.md": addendum, **kw})

    def test_an_addendum_is_shown_under_the_practice_with_its_waivers(self):
        cfg = self.cfg("Rule owners: `widgets/CLAUDE.md`.\n\nwaive: widgets.named — ids are all we have here\n")
        found, problems = practices.all_practices(cfg)
        self.assertEqual(problems, [])
        text = practices.text_of(found["widgets"])
        self.assertIn("## In this project", text)
        self.assertIn("Rule owners", text)
        self.assertEqual([(w.rule, w.reason) for w in found["widgets"].waivers], [("widgets.named", "ids are all we have here")])

    def test_what_an_addendum_may_not_do(self):
        cases = {
            "waive: widgets.gone — x\n": "no longer has",
            "waive: widgets.bounded — we like it slow\n": "does not let a project waive",
            "waive: widgets.named\n": "gives no reason",
            "```py\ncode\n```\n": "no ``` fence",
            "\n".join(f"line {i}" for i in range(50)): "over the 40",
            "every widget call has a timeout set on it and a named widget is created by name never by id for sure.\n": "",
        }
        for text, said in cases.items():
            with self.subTest(said=said):
                problems = practices.all_practices(self.cfg(text))[1]
                self.assertTrue(any(said in p for p in problems) if said else problems == [], problems)

    def test_a_paragraph_copied_from_the_practice_is_called_out(self):
        copied = "Because. " * 0 + "Because."
        extra = "This long paragraph restates the shipped rule about every widget call having a timeout set on it for sure."
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n", ".factory/practices/widgets.md": extra + "\n"})
        with mock.patch.object(practices, "shipped", lambda: shipped_widgets(extra="\n" + extra + "\n")[0]):
            cfg = config.load(cfg.root)
            self.assertTrue(any("word for word" in p for p in practices.all_practices(cfg)[1]))
        self.assertEqual(copied, "Because.")

    def test_an_addendum_to_nothing_is_a_problem(self):
        cfg = repo_with(self, files={".factory/practices/ghost.md": "x\n"})
        self.assertTrue(any("is no practice" in p for p in practices.all_practices(cfg)[1]))

    def test_the_default_branch_is_what_gates_read(self):
        import subprocess
        cfg = self.cfg("Rule owners: `a`.\n")
        git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "init", "-q", "-b", "main"], cwd=cfg.root, check=True)
        subprocess.run([*git, "add", "-A"], cwd=cfg.root, check=True)
        subprocess.run([*git, "commit", "-qm", "base"], cwd=cfg.root, check=True)
        subprocess.run([*git, "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=cfg.root, check=True)
        (cfg.root / ".factory/practices/widgets.md").write_text("waive: widgets.named — a branch weakened it\n")
        found, _ = practices.all_practices(config.load(cfg.root))
        self.assertEqual(found["widgets"].waivers, [])


class InEveryFace(unittest.TestCase):
    """What the faces read and change (CLAUDE.md rule 12): each practice with whether it applies and why, its rules
    with the waived and the fixed marked, the project's addendum and where it lives; each lens and where it comes
    from; an addendum's change checked as the reader checks it, before a PR is opened."""

    def test_each_practice_is_shown_with_its_rules_its_addendum_and_whether_it_applies(self):
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n",
                                     ".factory/practices/widgets.md": "waive: widgets.named — ids only here\n"})
        got = {p["name"]: p for p in practices.shown(cfg)["practices"]}
        w = got["widgets"]
        self.assertEqual((w["source"], w["applies"], w["why"], w["file"]),
                         ("factory", True, "the repository has `dep:pip:widgetlib`", ".factory/practices/widgets.md"))
        self.assertEqual(w["rules"], [
            {"id": "widgets.bounded", "rule": "every widget call has a timeout.", "fixed": True, "waived": ""},
            {"id": "widgets.named", "rule": "a widget is created by name, never by id.", "fixed": False,
             "waived": "ids only here"}])
        self.assertEqual(w["addendum"], "waive: widgets.named — ids only here")
        self.assertTrue(w["changeable"])

    def test_an_addendum_change_is_checked_before_it_is_written(self):
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n"})
        rel, text = practices.addendum_change(cfg, "widgets", "Owners: `w/`.\nwaive: widgets.named — ids here\n")
        self.assertEqual((rel, text), (".factory/practices/widgets.md", "Owners: `w/`.\nwaive: widgets.named — ids here\n"))
        self.assertEqual(practices.addendum_change(cfg, "widgets", "  \n"), (".factory/practices/widgets.md", ""))
        for name, given, said in (("widgets", "waive: widgets.bounded — slow\n", "does not let a project waive"),
                                  ("ghost", "x\n", "no practice `ghost`"),
                                  ("widgets", "```\ncode\n```\n", "no ``` fence")):
            with self.subTest(said), self.assertRaisesRegex(practices.PracticeError, said):
                practices.addendum_change(cfg, name, given)

    def test_the_factorys_rules_are_shown_each_by_its_number_and_change_only_in_the_factory(self):
        got = practices.factory_rules()
        files = sorted(p.stem for p in practices.RULES_DIR.glob("*.md"))
        self.assertEqual([f["name"] for f in got["files"]], files)
        engineering = next(f for f in got["files"] if f["name"] == "engineering")
        self.assertEqual(engineering["rules"][0]["number"], "1")
        self.assertEqual(engineering["rules"][0]["title"], "Foundation first, no technical debt")
        self.assertIn("no stopgap", engineering["rules"][0]["text"])
        self.assertIn("a PR to the factory", got["changes"])

    def test_each_lens_says_where_it_comes_from(self):
        cfg = repo_with(self, '[[lens]]\nname = "own"\nskill = "own-skill"\n', files={"requirements.txt": "widgetlib\n"})
        got = {x["name"]: x for x in lenses.shown(cfg)}
        self.assertEqual(got["widgets"]["from"], "practice widgets")
        self.assertEqual(got["own"]["from"], "the project ([[lens]])")
        self.assertEqual(got["code"]["from"], "the factory")
        self.assertEqual(set(got["own"]), {"name", "skill", "mode", "when", "when_text", "when_added", "enabled",
                                           "practice", "from"})


class WhatTheReviewerIsTold(unittest.TestCase):
    def shown(self, addendum):
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n", ".factory/practices/widgets.md": addendum})
        return practices.text_of(practices.all_practices(cfg)[0]["widgets"])

    def test_only_a_valid_waiver_is_a_standing_waiver(self):
        text = self.shown("waive: widgets.named \u2014 ids are all we have\nwaive: widgets.bounded \u2014 slow is fine\nwaive: widgets.gone \u2014 x\n")
        self.assertIn("- widgets.named: waived, because ids are all we have", text)
        self.assertNotIn("widgets.bounded: waived", text)  # fixed: cannot be waived
        self.assertNotIn("widgets.gone: waived", text)
        self.assertNotIn("slow is fine", text)  # the raw line is not shown either

    def test_a_waiver_that_does_not_parse_is_a_problem_not_silence(self):
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n", ".factory/practices/widgets.md": "waive: widgets.named, widgets.bounded \u2014 x\n"})
        self.assertTrue(any("is not a waiver" in p for p in practices.all_practices(cfg)[1]))
        cfg = repo_with(self, files={".factory/practices/widgets.md": "- waive: widgets.named \u2014 a bullet is fine\n"})
        self.assertEqual(practices.all_practices(cfg)[0]["widgets"].waivers[0].rule, "widgets.named")

    def test_a_copied_line_of_the_digest_is_called_out(self):
        cfg = repo_with(self, files={".factory/practices/widgets.md": "- widgets.named: a widget is created by name, never by id.\n"})
        self.assertTrue(any("word for word" in p for p in practices.all_practices(cfg)[1]))


class HostileManifests(unittest.TestCase):
    def test_a_broken_manifest_gives_nothing_and_never_raises(self):
        files = {"package.json": "[]", "a/package.json": "null", "Cargo.toml": "dependencies = 1\n",
                 "pyproject.toml": '[project]\ndependencies = "x"\n', "Pipfile": "[[[", "go.mod": "\x00\xff", "Gemfile": "gem",
                 "requirements.txt": "httpx\nhttpcore>=1\n"}
        cfg = repo_with(self, files=files, shipped=False)
        deps = practices.Repo(cfg).deps()
        self.assertEqual(deps["npm"], set())
        self.assertIn("httpx", deps["pip"])
        self.assertNotIn("x", deps["pip"])

    def test_more_manifests_are_read(self):
        for files, marker in (({"requirements/base.txt": "widgetlib\n"}, "dep:pip:widgetlib"),
                              ({"requirements.in": "widgetlib\n"}, "dep:pip:widgetlib"),
                              ({"Pipfile": "[packages]\nwidgetlib = \"*\"\n"}, "dep:pip:widgetlib"),
                              ({"pyproject.toml": "[tool.poetry.dev-dependencies]\nwidgetlib = \"1\"\n"}, "dep:pip:widgetlib"),
                              ({"Cargo.toml": "[target.'cfg(unix)'.dependencies]\nwidget = \"1\"\n"}, "dep:cargo:widget")):
            with self.subTest(marker=marker, files=list(files)):
                cfg = repo_with(self, files=files, shipped=False)
                self.assertTrue(practices.marker_hit(practices.Repo(cfg), marker))

    def test_requirements_file_names_match_one_segment_at_a_time(self):
        for hit in ("requirements.txt", "a/requirements-dev.in", "requirements/base.txt", "requirements/dev.in",
                    "engine/requirements.lock"):
            with self.subTest(hit=hit):
                self.assertTrue(manifests.is_requirements_file(hit))
        for miss in ("requirements/sub/x.in", "requirements-tools/x/y.in", "requirements/sub/x.txt", "docs/requirements.md",
                     "requirements.lock.bak", "notrequirements/x.txt"):
            with self.subTest(miss=miss):
                self.assertFalse(manifests.is_requirements_file(miss))

    def test_a_content_marker_reads_the_files_it_names_not_the_first_five_thousand(self):
        files = {f"a{i:05d}.txt": "x" for i in range(40)}
        files["z/target.conf"] = "use widget"
        cfg = repo_with(self, files=files, shipped=False)
        self.assertTrue(practices.marker_hit(practices.Repo(cfg), "content:**/*.conf:use widget"))

    def test_a_content_marker_reads_every_matching_file_whatever_its_size(self):
        """A marker answers for the repo: no count of files and no size of a file leaves one unread."""
        files = {f"c/{i:04d}.conf": "x" for i in range(400)}
        files["c/zz-last.conf"] = "x" * 1_200_000 + "\nuse widget\n"
        cfg = repo_with(self, files=files, shipped=False)
        self.assertTrue(practices.marker_hit(practices.Repo(cfg), "content:**/*.conf:use widget"))


class TheWorkInHand(unittest.TestCase):
    def test_changed_sees_what_is_not_committed_yet(self):
        import subprocess
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n", "README": "x\n"})
        git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "init", "-q", "-b", "main"], cwd=cfg.root, check=True)
        subprocess.run([*git, "add", "-A"], cwd=cfg.root, check=True)
        subprocess.run([*git, "commit", "-qm", "base"], cwd=cfg.root, check=True)
        (cfg.root / "src/widgets").mkdir(parents=True)
        (cfg.root / "src/widgets/new.py").write_text("create(id=1)\n")
        paths, added = lenses.diff(cfg.root, "main", work_tree=True)
        self.assertIn("src/widgets/new.py", paths)
        self.assertIn("create(id=1)", added)
        (cfg.root / "src/widgets/long.py").write_text("pass\n" * 6000 + "create(id=2)\n")  # however long a new file
        self.assertIn("create(id=2)", lenses.diff(cfg.root, "main", work_tree=True)[1])
        out = io.StringIO()
        with redirect_stdout(out):
            practices.main(["--applicable", "--changed", "--base", "main", "--digest"], cfg)
        self.assertIn("widgets.bounded", out.getvalue())


class TheProjectsOwnPractice(unittest.TestCase):
    def test_a_folder_is_a_practice_of_its_own(self):
        files = {rel: body for rel, body in dict(folder("wealth", digest="- wealth.sum: totals add up.\n", toml='version = "1"\nreviewed = "x"\n').__self__).items()}
        files["SKILL.md"] = files["SKILL.md"].replace("practice-wealth", "wealth")
        cfg = repo_with(self, files={f".factory/practices/wealth/{rel}": body for rel, body in files.items()})
        found, problems = practices.all_practices(cfg)
        self.assertEqual(problems, [])
        self.assertEqual(found["wealth"].source, "project")
        self.assertIn("wealth", [l.name for l in lenses.effective(cfg)])

    def test_a_folder_named_like_a_factory_practice_is_refused(self):
        files = dict(folder().__self__)
        files["SKILL.md"] = files["SKILL.md"].replace("practice-widgets", "widgets")
        cfg = repo_with(self, files={f".factory/practices/widgets/{rel}": body for rel, body in files.items()})
        self.assertTrue(any("is a factory practice" in p for p in practices.all_practices(cfg)[1]))


class TheCommand(unittest.TestCase):
    def run_cmd(self, cfg, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = practices.main(list(argv), cfg)
        return code, out.getvalue()

    def test_list_show_digest_and_applicable(self):
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n"})
        code, text = self.run_cmd(cfg)
        self.assertEqual(code, 0)
        self.assertIn("applies   widgets v1.0 (factory)", text)
        self.assertIn("## Design checks", self.run_cmd(cfg, "show", "widgets")[1])
        digest = self.run_cmd(cfg, "show", "widgets", "--digest")[1]
        self.assertIn("- widgets.bounded: every widget call has a timeout.", digest)
        self.assertNotIn("Design checks", digest)
        self.assertIn("widgets.named", self.run_cmd(cfg, "--applicable", "--digest")[1])
        self.assertEqual(self.run_cmd(cfg, "show", "nope")[0], 1)
        self.assertEqual(self.run_cmd(cfg, "show", "--digest", "widgets")[0], 0)  # options may come anywhere
        self.assertEqual(self.run_cmd(cfg, "foo")[0], 1)
        self.assertEqual(self.run_cmd(cfg, "--applicable", "--design", "/no/such.md")[0], 1)

    def test_applicable_to_a_design_follows_the_lens_triggers(self):
        cfg = repo_with(self, files={"requirements.txt": "widgetlib\n"})
        design = cfg.root / "d.md"
        design.write_text("nothing relevant, in `x.py`\n")
        self.assertIn("no practice applies", self.run_cmd(cfg, "--applicable", "--design", str(design))[1])
        design.write_text("a widget and a gadget, in `x.py`\n")
        self.assertIn("widgets.bounded", self.run_cmd(cfg, "--applicable", "--design", str(design), "--digest")[1])


class ShippedPractices(unittest.TestCase):
    def test_every_shipped_practice_is_sound(self):
        found = practices.shipped()  # raises on any problem
        self.assertTrue(found)
        for name, practice in found.items():
            with self.subTest(practice=name):
                self.assertLessEqual(practice.lines, practices.MAX_LINES)
                self.assertLessEqual(len(practice.digest), practices.MAX_DIGEST)

    def test_every_rule_has_a_check_that_names_it(self):
        for name, practice in practices.shipped().items():
            checks = (practices.SKILLS_DIR / f"{practices.PREFIX}{name}" / "references" / "checks.md").read_text()
            for rule, _ in practice.digest:
                with self.subTest(rule=rule):
                    short = rule.split(".", 1)[1]
                    self.assertTrue(rule in checks or f"`{short}`" in checks or f"`{short}" in checks or f"{name}.{short}" in checks,
                                    f"{rule} has no design check or sign in a diff that names it")

    def test_a_listed_description_says_when_and_is_third_person_and_short(self):
        for name, practice in practices.shipped().items():
            with self.subTest(practice=name):
                self.assertLessEqual(len(practice.description), practices.MAX_LISTED)
                self.assertIn("Use ", practice.description)

    def test_the_description_rules_are_enforced(self):
        for desc, said in (("Rules for widgets.", "Use when"), ("You should use widgets. Use when changing them.", "third person"),
                           ("Use when " + "x" * 300, "at most 300")):
            problems = practices.load_dir(folder(description=desc), "practice-widgets", "factory", "w")[1]
            self.assertTrue(any(said in p for p in problems), (desc[:30], problems))

    def test_the_practice_that_says_a_project_has_a_ui_ships(self):
        from sfactory.look import ready  # `factory look --ready` reads it as "this project has a UI"; renamed away, the check passes silently
        self.assertIn(ready.UI_PRACTICE, practices.shipped())

    def test_every_fixture_names_a_rule_the_practice_has(self):
        for name, practice in practices.shipped().items():
            with self.subTest(practice=name):
                fixture = practices.SKILLS_DIR / f"{practices.PREFIX}{name}" / "references" / "fixture.md"
                self.assertTrue(fixture.is_file(), f"{name} has no references/fixture.md")
                ids = {r for r, _ in practice.digest}
                self.assertTrue(any(i in fixture.read_text() for i in ids), f"{fixture} names none of the practice's rule ids")


class ThePrinciples(unittest.TestCase):
    """The principal's standing principles are one shipped practice every design answers and a fresh reviewer checks."""

    def test_every_design_in_every_project_is_reviewed_against_them(self):
        principles = practices.shipped()["principles"]
        self.assertEqual((principles.markers, principles.when, principles.when_text), ([], [], []))  # nothing to match: always
        cfg = repo_with(self, shipped=False)  # a bare project: no manifest, no config
        called = lenses.calls_for(cfg, "design", paths=[], text="a design that names nothing")
        self.assertIn(("principles", "factory:lens-practice"), [(l["name"], l["skill"]) for l in called["lenses"]])
        self.assertNotIn("principles", [l["name"] for l in lenses.calls_for(cfg, "code", paths=["x.py"], added=[])["lenses"]])

    def test_a_project_adds_to_them_and_relaxes_none(self):
        principles = practices.shipped()["principles"]
        self.assertTrue(principles.digest)
        self.assertEqual(sorted(principles.fixed), sorted(r for r, _ in principles.digest))

    def test_no_magic_values_is_a_fixed_principle_the_reviewers_hold(self):
        """A number that decides behaviour is a bound, a setting or a domain fact: a rule no project waives, checked by the
        lenses that read code and design, and by the testing practice for time in tests."""
        principles = practices.shipped()["principles"]
        self.assertIn("principles.no-magic-values", principles.fixed)
        checks = (practices.SKILLS_DIR / "practice-principles" / "references" / "checks.md").read_text()
        self.assertIn("principles.no-magic-values", checks)
        for lens in ("lens-code", "lens-architect"):
            with self.subTest(lens=lens):
                self.assertIn("principles.no-magic-values", (practices.SKILLS_DIR / lens / "SKILL.md").read_text())
        rules = (practices.SKILLS_DIR.parent / "rules" / "engineering.md").read_text()
        self.assertIn("No magic values", rules)  # the one text; the principle and the repo's CLAUDE.md point at it
        self.assertIn("engineering rules §6", dict(principles.digest)["principles.no-magic-values"])
        testing = dict(practices.shipped()["testing"].digest)
        self.assertIn("controlled clock", testing["testing.deterministic"])

    def test_code_over_agent_is_a_fixed_principle_the_reviewers_hold(self):
        """What code can decide or do from state and typed outputs is code, in skills and in flows alike: a rule no
        project waives, answered by every design and checked by the lenses that read code and design."""
        principles = practices.shipped()["principles"]
        self.assertIn("principles.code-over-agent", principles.fixed)
        checks = (practices.SKILLS_DIR / "practice-principles" / "references" / "checks.md").read_text()
        self.assertIn("principles.code-over-agent", checks)
        fixture = (practices.SKILLS_DIR / "practice-principles" / "references" / "fixture.md").read_text()
        self.assertIn("principles.code-over-agent", fixture.split("## Fine")[1])  # the fine design answers it too
        for lens in ("lens-code", "lens-architect"):
            with self.subTest(lens=lens):
                self.assertIn("principles.code-over-agent", (practices.SKILLS_DIR / lens / "SKILL.md").read_text())
        rules = (practices.SKILLS_DIR.parent / "rules" / "engineering.md").read_text()
        self.assertIn("## 7. Code over agent", rules)  # the one text; the principle and the repo's CLAUDE.md point at it
        self.assertIn("script step", rules.split("## 7. Code over agent")[1])  # it holds for a flow's steps too
        self.assertIn("engineering rules §7", dict(principles.digest)["principles.code-over-agent"])

    def test_the_habit_is_written_where_a_send_back_is_handled(self):
        said = " ".join((practices.SKILLS_DIR / "practice-principles" / "SKILL.md").read_text().split())
        self.assertIn("gives twice", said)
        for skill in ("review-code", "review-design"):  # both reviews' habit is code's (tests/test_bar_habit.py)
            with self.subTest(skill=skill):
                text = " ".join((practices.SKILLS_DIR / skill / "SKILL.md").read_text().split())
                self.assertIn("Nothing of the habit is yours.", text)

    def test_a_design_is_asked_to_answer_them(self):
        text = (practices.SKILLS_DIR / "design-task" / "SKILL.md").read_text()
        self.assertIn("factory practices show principles", text)
        self.assertIn("## Principles", text)

if __name__ == "__main__":
    unittest.main()

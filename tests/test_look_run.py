"""sfactory/look/run.py and cli.py: the project's app served on a spare port, every look taken through a `Driver`
(`MemoryDriver` here), the evidence written (`looks.json`, `looks.md`, the images), and the step's outcomes and exit
codes: 0 every look ok, none declared or none can be taken, 1 a look failed or the block is wrong, causes.TEMPFAIL not
looked."""

from __future__ import annotations

import contextlib
import io
import itertools
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory import causes, config, runner  # noqa: E402
from sfactory.look import run, spec  # noqa: E402
from sfactory.look.port import MAX_HEIGHT  # noqa: E402
from sfactory.look.providers import memory  # noqa: E402

PYTHON = sys.executable
SERVE = f'echo "$$ $PORT $FACTORY_LOOK" > app.pid; exec "{PYTHON}" -m http.server "$PORT" --bind 127.0.0.1'
PANEL = frozenset({".panel"})
LOAD_SECONDS = 7  # the memory driver's bound on a page's load (no test here lets a load run out)


def browser(pages: dict[str, memory.Page], broken: bool = False) -> memory.MemoryDriver:
    return memory.MemoryDriver(pages, load_seconds=LOAD_SECONDS, broken=broken)


def cfg_for(root: Path, look: str) -> config.Config:
    return config.parse(root, f"[look]\n{look}\n", root / ".factory.toml", "p")


def record(ident: str, ok: bool = True, wide: bool = False, height: int = 900, why: str = "") -> dict:
    return {"id": ident, "page": f"/{ident}", "width": 390, "scheme": "dark", "file": f"{ident}-390-dark.png", "ok": ok,
            "why": why, "status": 200 if ok else 404, "scheme_applied": True if ok else None,
            "overflow_x": wide if ok else None, "errors": 0, "height": height if ok else None,
            "cut_at": MAX_HEIGHT if ok and height > MAX_HEIGHT else None}


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.out = self.root / "out"
        self.out.mkdir()


class ServingTest(Base):
    def test_the_app_is_served_on_its_port_until_the_block_ends(self):
        cfg = cfg_for(self.root, f"serve = '{SERVE}'\nready = \"/\"")
        with run.serving(cfg, self.out / "serve.log") as base:
            pid, port, flag = (self.root / "app.pid").read_text().split()
            self.assertEqual(base, f"http://127.0.0.1:{port}")
            self.assertEqual(flag, "1")
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid), 0)
        self.assertTrue((self.out / "serve.log").exists())

    def test_a_ready_path_that_answers_below_500_is_ready(self):
        cfg = cfg_for(self.root, f"serve = '{SERVE}'\nready = \"/no-such-page\"")
        with run.serving(cfg, self.out / "serve.log") as base:
            self.assertTrue(base.startswith("http://127.0.0.1:"))

    def test_an_app_that_exits_before_it_answers_is_not_looked(self):
        cfg = cfg_for(self.root, "serve = 'echo broken; exit 4'")
        with self.assertRaises(run.NotLooked) as caught, run.serving(cfg, self.out / "serve.log", sleep=lambda s: None):
            self.fail("it yielded")
        self.assertIn("exited (4)", str(caught.exception))
        self.assertIn("serve.log", str(caught.exception))

    def test_an_app_silent_for_the_liveness_bound_is_stuck_one_that_keeps_saying_something_is_waited_for(self):
        cfg = cfg_for(self.root, "serve = 'exec sleep 30'")
        ticks = itertools.count(0, 100)
        with self.assertRaises(run.NotLooked) as caught, \
                mock.patch.object(run, "request", side_effect=OSError("refused")), \
                run.serving(cfg, self.out / "serve.log", clock=lambda: next(ticks), sleep=lambda s: None):
            self.fail("it yielded")
        bound = run.runner.liveness_bound()
        self.assertIn(f"nor wrote anything for {bound:g} s (the liveness bound)", str(caught.exception))
        self.assertIn("serve.log", str(caught.exception))
        talking = cfg_for(self.root, "serve = 'while true; do echo starting; sleep 0.05; done'")
        asked = itertools.count()
        answers = lambda url, timeout: (run.Reply(200, url) if next(asked) > 40 else (_ for _ in ()).throw(OSError()))  # noqa: E731
        with mock.patch.object(run, "request", side_effect=answers), \
                run.serving(talking, self.out / "talk.log", sleep=lambda s: time.sleep(0.01)) as base:
            self.assertTrue(base.startswith("http://127.0.0.1:"))  # past no clock of its own: it kept saying something

    def test_no_serve_command_is_not_looked_naming_look(self):
        with self.assertRaises(run.NotLooked) as caught, run.serving(cfg_for(self.root, ""), self.out / "serve.log"):
            self.fail("it yielded")
        self.assertIn("[look]", str(caught.exception))


class EvidenceTest(Base):
    def looks(self) -> list[spec.Look]:
        return [spec.Look("home", "/", (1280, 390), ("light", "dark"), ".panel", 0),
                spec.Look("gone", "/gone", (390,), ("dark",), "", 0)]

    def test_take_then_write_keeps_the_images_the_facts_and_the_commit(self):
        cfg = cfg_for(self.root, f"serve = '{SERVE}'")
        driver = browser({"/": memory.Page(selectors=PANEL, min_width=1000, height=9000)})
        records = run.take(cfg, self.looks(), self.out, lambda c: driver)
        self.assertTrue(driver.closed)
        self.assertEqual(len(records), 5)
        said = run.write(records, self.out, "0123456789abcdef")
        self.assertEqual(said, "4 of 5 looks taken; failed: gone; 2 wider than the screen")
        images = sorted(p.name for p in (self.out / "looks").iterdir())
        self.assertEqual(images, ["home-1280-dark.png", "home-1280-light.png", "home-390-dark.png", "home-390-light.png"])
        facts = json.loads((self.out / "looks.json").read_text())
        self.assertEqual(facts["commit"], "0123456789abcdef")
        self.assertEqual(len(facts["looks"]), 5)
        md = (self.out / "looks.md").read_text().splitlines()
        self.assertEqual(md[0], "# Looks")
        self.assertEqual(md[2], f"{said}, at commit `0123456789ab`.")
        shots = [line for line in md if line.startswith("- look:")]
        self.assertEqual(len(shots), 5)
        self.assertIn("- look:home at 390 px, dark (/): taken; status 200; page wider than the screen: yes", shots[3])
        self.assertIn("image cut at 8000 of 9000 px; [image](looks/home-390-dark.png)", shots[3])
        self.assertIn("page wider than the screen: no", shots[0])
        self.assertEqual(shots[4], "- look:gone at 390 px, dark (/gone): FAILED: the page answered 404; no image")

    def test_the_driver_is_closed_when_a_shot_raises(self):
        cfg = cfg_for(self.root, f"serve = '{SERVE}'")
        driver = browser({}, broken=True)
        with self.assertRaises(Exception):
            run.take(cfg, self.looks(), self.out, lambda c: driver)
        self.assertTrue(driver.closed)

    def test_no_looks_says_so(self):
        self.assertEqual(run.write([], self.out, ""), "No looks declared")
        md = (self.out / "looks.md").read_text()
        self.assertIn("No looks declared, at commit `unknown`.", md)
        self.assertIn("The design has no `## Looks` section.", md)

    def test_the_verdict_and_lines_over_hand_built_records(self):
        records = [record("a", ok=False, why="the page answered 404"), record("b", wide=True), record("c", height=9000)]
        self.assertEqual(run.summary(records), "2 of 3 looks taken; failed: a; 1 wider than the screen")
        self.assertIn("image cut at 8000 of 9000 px", run.line(records[2]))
        self.assertNotIn("cut", run.line(records[1]))
        self.assertEqual(run.summary([record("b")]), "1 of 1 looks taken")


class CliTest(Base):
    BLOCK = ('# d\n\n## Acceptance Criteria\n\n- [ ] reads (look:home)\n\n## Looks\n\n```toml\n[[look]]\nid = "home"\npage = "/"\n'
             'widths = [390]\nschemes = ["light", "dark"]\n```\n')

    def design(self, text: str) -> str:
        path = self.root / "design.md"
        path.write_text(text)
        return str(path)

    def main(self, argv: list[str], look: str = "", driver: memory.MemoryDriver | None = None,
             browser: str | None = "/bin/browser") -> tuple[int, str, str]:
        from sfactory.look import cli
        cfg = cfg_for(self.root, look or f"serve = '{SERVE}'")
        out, err = io.StringIO(), io.StringIO()
        result = self.root / "result.json"
        with mock.patch.object(run.hostos, "find_browser", lambda override="": browser), \
                mock.patch.dict(os.environ, {"FACTORY_RESULT": str(result)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([*argv, "--out", str(self.out)] if "--check" not in argv else argv, cfg,
                            (lambda c: driver) if driver else None)
        self.result = json.loads(result.read_text()) if result.exists() else None
        return code, out.getvalue(), err.getvalue()

    def test_the_design_check_fails_a_cited_look_with_no_section_in_look_plans_own_words(self):
        design = self.design("# d\n\n## Acceptance Criteria\n\n- [ ] the home page reads (look:home)\n")
        checked = self.main(["--check", design])
        planned = self.main(["--plan", design])
        self.assertEqual(checked[0], 1)
        self.assertEqual(checked[2], "factory look: `look:home` is cited but the design has no `## Looks` section\n")
        self.assertEqual((planned[0], planned[2]), (checked[0], checked[2]))

    def test_no_looks_section_passes_and_writes_looks_md(self):
        code, said, _ = self.main([self.design("# d\n\nNothing to see.\n")], look="")
        self.assertEqual(code, 0)
        self.assertIn("No looks declared", said)
        self.assertTrue((self.out / "looks.md").is_file())
        self.assertEqual(self.result, {"summary": "No looks declared"})

    def test_every_look_ok_passes(self):
        code, said, _ = self.main([self.design(self.BLOCK)], driver=browser({"/": memory.Page()}))
        self.assertEqual(code, 0, said)
        self.assertIn("2 of 2 looks taken", said)

    def test_a_page_that_draws_passes_whatever_it_looks_like(self):
        page = memory.Page(emulates=False, min_width=2000, errors=("TypeError: x is undefined", "404 /favicon.ico"))
        code, said, _ = self.main([self.design(self.BLOCK)], driver=browser({"/": page}))
        self.assertEqual(code, 0, said)
        text = (self.out / "looks.md").read_text()
        self.assertIn("colour scheme applied: no", text)
        self.assertIn("page wider than the screen: yes", text)
        self.assertIn('console errors: 2 ("TypeError: x is undefined"; "404 /favicon.ico")', text)
        facts = json.loads((self.out / "looks.json").read_text())["looks"][0]
        self.assertEqual(facts["messages"], ["TypeError: x is undefined", "404 /favicon.ico"])

    def test_a_page_that_does_not_draw_is_exit_1_with_looks_md(self):
        code, said, _ = self.main([self.design(self.BLOCK)], driver=browser({"/": memory.Page(status=500)}))
        self.assertEqual(code, 1)
        self.assertIn("failed: home", said)
        self.assertIn("FAILED: the page answered 500", (self.out / "looks.md").read_text())
        self.assertFalse(list((self.out / "looks").iterdir()))
        self.assertIn("failed: home", self.result["summary"])

    def unopened(self, cfg: config.Config) -> memory.MemoryDriver:
        self.fail("a driver was opened")

    def test_no_serve_is_not_taken_and_lists_the_unverified_criteria(self):
        with mock.patch.object(run.chrome, "open", self.unopened):
            code, said, err = self.main([self.design(self.BLOCK)], look='ready = "/"')
        self.assertEqual((code, err), (0, ""))
        verdict = "Not taken: no [look] serve (looks declared: 1; criteria unverified: 1)"
        self.assertIn(verdict, said)
        self.assertEqual(self.result, {"summary": verdict})
        md = (self.out / "looks.md").read_text()
        self.assertEqual(md.splitlines()[2], f"{verdict}.")
        self.assertIn("- look:home (/): not taken; unverified: reads (look:home)", md)
        facts = json.loads((self.out / "looks.json").read_text())
        self.assertEqual((facts["looks"], facts["not_taken"]), ([], "no [look] serve"))
        self.assertEqual(facts["unverified"], [{"id": "home", "page": "/", "criteria": ["reads (look:home)"]}])

    def test_a_criterion_citing_two_looks_is_counted_once_and_an_uncited_look_is_said(self):
        looks = [spec.Look(i, f"/{i}", (390,), ("dark",), "", 0) for i in "abc"]
        said = run.write_not_taken([(looks[0], ["both"]), (looks[1], ["both"]), (looks[2], [])], self.out, "")
        self.assertEqual(said, "Not taken: no [look] serve (looks declared: 3; criteria unverified: 1)")
        self.assertIn("- look:c (/c): not taken; no criterion cites it", (self.out / "looks.md").read_text())

    def test_plan_says_what_will_be_looked_at_and_takes_nothing(self):
        with mock.patch.object(run.chrome, "open", self.unopened):
            code, said, _ = self.main(["--plan", self.design(self.BLOCK)], browser=None)
            self.assertEqual(code, 0)
            self.assertIn("Looks declared: 1; taken after the build", said)
            self.assertIn("- look:home (/): planned", (self.out / "looks.md").read_text())
            code, said, _ = self.main(["--plan", self.design(self.BLOCK)], look='ready = "/"')
            self.assertEqual(code, 0)
            self.assertIn("Not taken: no [look] serve", said)
            self.assertIn("unverified: reads (look:home)", (self.out / "looks.md").read_text())
            code, said, _ = self.main(["--plan", self.design("# d\n")])
            self.assertEqual(code, 0)
            self.assertIn("No looks declared", said)
            self.assertIn("No looks declared", (self.out / "looks.md").read_text())

    def test_plan_fails_naming_look_page_and_status_when_the_server_does_not_serve_the_page(self):
        block = self.BLOCK.replace('page = "/"', 'page = "/no-such-page"')
        code, _, err = self.main(["--plan", self.design(block)])
        self.assertEqual(code, 1)
        self.assertIn("look:home page /no-such-page answered 404", err)
        self.assertIn("`factory doc show factory-toml`, its [look] section", err)
        self.assertFalse((self.out / "looks.md").exists())

    def test_plan_fails_when_the_page_redirects(self):
        (self.root / "sub").mkdir()  # http.server answers /sub with a 301 to /sub/: the request ends on another path
        code, _, err = self.main(["--plan", self.design(self.BLOCK.replace('page = "/"', 'page = "/sub"'))])
        self.assertEqual(code, 1)
        self.assertIn("look:home page /sub: the page ended on '/sub/'", err)
        self.assertIn("`factory doc show factory-toml`, its [look] section", err)
        self.assertFalse((self.out / "looks.md").exists())

    def test_plan_fails_when_the_page_times_out(self):
        def slow(url: str, timeout: float) -> run.Reply:
            if url.endswith("/slow"):
                raise TimeoutError("timed out")
            return run.Reply(200, url)
        cfg = cfg_for(self.root, f"serve = '{SERVE}'")
        looks, _ = spec.read(self.BLOCK.replace('page = "/"', 'page = "/slow"'), cfg.look)
        found = run.unservable(cfg, looks, self.out / "serve.log", fetch=slow)
        self.assertEqual(len(found), 1)
        self.assertIn(f"look:home page /slow did not answer in {runner.liveness_bound():g} s (heartbeat_timeout_seconds)",
                      found[0])

    def test_plan_and_take_share_the_request_function(self):
        calls = []
        with mock.patch.object(run, "request", lambda url, timeout: calls.append(url) or run.Reply(200, url)):
            cfg = cfg_for(self.root, f"serve = '{SERVE}'")
            looks, _ = spec.read(self.BLOCK, cfg.look)
            self.assertEqual(run.unservable(cfg, looks, self.out / "serve.log", fetch=run.request), [])
        self.assertEqual(len(calls), 2)  # the ready path, then the page

    def test_no_browser_is_not_looked_naming_machine_setup(self):
        code, _, err = self.main([self.design(self.BLOCK)], browser=None)
        self.assertEqual(code, causes.TEMPFAIL)
        self.assertIn("factory machine setup", err)
        self.assertFalse((self.out / "looks.md").exists())

    def test_a_browser_failing_midway_is_not_looked(self):
        code, _, err = self.main([self.design(self.BLOCK)], driver=browser({}, broken=True))
        self.assertEqual(code, causes.TEMPFAIL)
        self.assertIn("stopped answering", err)
        self.assertFalse((self.out / "looks.md").exists())

    def test_a_wrong_block_is_exit_1_naming_each_problem(self):
        code, _, err = self.main([self.design("# d\n\n## Acceptance Criteria\n\n- [ ] x (look:nope)\n")])
        self.assertEqual(code, 1)
        self.assertIn("`look:nope` is cited", err)

    def test_check_judges_the_declaration_not_the_project_or_the_machine(self):
        code, said, err = self.main(["--check", self.design(self.BLOCK)], look='ready = "/"', browser=None)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("1 look declared", said)
        self.assertEqual(self.main(["--check", self.design("# d\n")], look='ready = "/"', browser=None)[0], 0)

    def test_a_malformed_block_is_exit_1_with_the_checkers_message_in_check_and_plan(self):
        for flag in ("--check", "--plan"):
            with self.subTest(flag):
                code, _, err = self.main([flag, self.design("# d\n\n## Looks\n\nNone.\n")], look='ready = "/"')
                self.assertEqual(code, 1)
                self.assertIn("exactly one ```toml block", err)
                self.assertFalse((self.out / "looks.md").exists())

    def test_browser_prints_the_one_this_machine_drives(self):
        code, said, _ = self.main(["--browser"])
        self.assertEqual((code, said.strip()), (0, "/bin/browser"))
        code, said, _ = self.main(["--browser"], browser=None)
        self.assertEqual((code, said.strip()), (1, "no browser"))

    def test_no_design_file_is_exit_1(self):
        self.assertEqual(self.main([str(self.root / "missing.md")])[0], 1)


if __name__ == "__main__":
    unittest.main()

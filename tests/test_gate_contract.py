"""The review gate's contract is data: its report (`review.json`, sfactory/lenses.py `REPORT`) has an entry that reported for
every lens the factory chose for the branch (`factory lenses --changed`), and every fix at the bar was read again by a lens
that raised it. The step's `after` check (`factory lenses --check-report`, the block's default) holds it, so a gate that
falls short goes back to its own session as any failing check does, by any executor. No markdown the agent wrote is
parsed. Seen live (24 Dec): the gate said done 146 s in, "before any lens reported"; the same day a blocking finding's
fix went to main unread.
Run: python3 -m unittest discover -s tests -p 'test_gate_contract.py'"""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import brief, flow, lenses, runlog  # noqa: E402
from test_reentry import Session  # noqa: E402

FINDING = {"lenses": ["code"], "severity": "major", "place": "engine/flows.py", "finding": "a hang could end interrupted",
           "fix": "count only a sleep after the last beat"}
REPORTED = {
    "lenses": [{"name": "code", "reported": True, "attempt": 1}, {"name": "architect", "reported": True, "carried": True},
               {"name": "designer", "reported": True}, {"name": "testing", "reported": True}],
    "findings": [{**FINDING, "outcome": "fixed", "note": "fixed in f107beb", "reread": "resolved"},
                 {**FINDING, "lenses": ["testing"], "severity": "minor", "place": "tests/x.py", "finding": "a nit"}],
}
EARLY = {"lenses": [{"name": "code", "reported": False, "why": "launched, no answer yet"},
                    {"name": "architect", "reported": False}], "findings": []}
UNREAD = {**REPORTED, "findings": [{**FINDING, "outcome": "fixed", "note": "fixed in 044b7f7"}]}  # no lens read the fix


class Contract(unittest.TestCase):
    def test_a_report_whose_every_chosen_lens_reported_keeps_it(self):
        self.assertEqual(lenses.report_problems(REPORTED, ["code", "architect"]), [])

    def test_a_lens_that_did_not_report_or_is_not_listed_is_named(self):
        self.assertEqual(lenses.report_problems(EARLY, ["code", "architect"]),
                         ["no report from code, architect: run each in the foreground, wait for its report and record "
                          "it (`reported`: true)"])
        said = lenses.report_problems(REPORTED, ["code", "workflows"])  # chosen, never listed
        self.assertEqual(len(said), 1)
        self.assertIn("no report from workflows", said[0])

    def test_a_lens_a_finding_names_must_have_reported(self):
        said = lenses.report_problems({**REPORTED, "findings": [{**FINDING, "lenses": ["security"]}]}, ["code"])
        self.assertIn("no report from security", said[0])

    def test_a_fix_no_lens_read_again_does_not_keep_it(self):
        said = lenses.report_problems(UNREAD, ["code"])
        self.assertEqual(len(said), 1)
        self.assertIn("engine/flows.py", said[0])
        self.assertIn("read the fix again", said[0])

    def test_a_fix_its_lens_found_wrong_is_unresolved_not_a_contract_failure(self):
        wrong = {**REPORTED, "findings": [{**FINDING, "outcome": "unresolved", "note": "re-read: a first beat counts"}]}
        self.assertEqual(lenses.report_problems(wrong, ["code"]), [])

    def test_each_finding_has_its_fields(self):
        bad = {**REPORTED, "findings": [{"lenses": ["code"], "severity": "high", "place": "", "outcome": "done"}]}
        said = lenses.report_problems(bad, [])
        for part in ("`severity` is one of", "`place` says it", "`finding` says it", "`outcome` is one of"):
            self.assertTrue(any(part in line for line in said), (part, said))
        self.assertIn("`lenses` is a list", lenses.report_problems({"lenses": "code"}, [])[0])

    def test_what_is_left_is_every_finding_neither_fixed_nor_rebutted(self):
        report = {**REPORTED, "findings": [*REPORTED["findings"], {**FINDING, "outcome": "rebutted", "note": "no"},
                                           {**FINDING, "outcome": "unresolved", "note": "needs a decision"}]}
        self.assertEqual(lenses.left(report), [
            "- [testing, minor] `tests/x.py`: a nit. Fix: count only a sleep after the last beat.",
            "- [code, major] `engine/flows.py`: a hang could end interrupted. Fix: count only a sleep after the last "
            "beat. Unresolved: needs a decision"])


class GateStep(Session):
    """Through the real flow: the shipped gate step (`factory:review-code`) checks its report after the agent says it is
    done, with the generic `after` check: failing, it goes back to the agent with what to do; the block it wrote for
    people is never read."""

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"PATH": f"{ROOT / 'home' / 'bin'}{os.pathsep}{os.environ['PATH']}"})
        env.start()  # the check is `factory lenses`, from this checkout
        self.addCleanup(env.stop)

    def gate(self, report: dict | None, block: str = "## Review gate\n\nAll four lenses reported.\n") -> tuple[str, dict]:
        run_id = self.start("gate")
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        began = flow.begin(self.p, run_id, "gate")
        self.assertTrue(began["ok"], began)
        (Path(began["out"]) / "review-gate.md").write_text(block)
        if report is not None:
            (Path(began["out"]) / lenses.REPORT).write_text(json.dumps(report))
        return run_id, flow.check(self.p, run_id, "gate")

    def test_the_gate_has_the_check_by_its_block_whatever_flow_runs_it(self):
        entry = {e["id"]: e for e in flow.plan(self.p, "gate")}["gate"]
        self.assertEqual([a["run"] for a in entry["after"]], ['factory lenses --check-report "$FACTORY_OUT/review.json"'])
        self.assertIn(lenses.REPORT, entry["makes"])

    def test_a_gate_whose_lenses_did_not_report_goes_back_to_its_session_naming_them(self):
        _, checked = self.gate(EARLY)
        self.assertFalse(checked["ok"])
        self.assertIn("no report from code, architect", checked["feedback"])
        self.assertIn("foreground", checked["feedback"])

    def test_a_block_that_says_every_lens_reported_is_not_a_report(self):
        _, checked = self.gate(None)  # the prose says all is well; there is no data
        self.assertFalse(checked["ok"])
        self.assertIn(f"there is no {lenses.REPORT}", checked["feedback"])

    def test_a_gate_with_fewer_reports_than_the_factory_chose_goes_back_naming_them(self):
        self.assertIn("code", lenses.chosen(self.p.cfg, self.repo))  # the factory's own choice for this change
        _, checked = self.gate({**REPORTED, "lenses": REPORTED["lenses"][1:], "findings": []})
        self.assertFalse(checked["ok"])
        self.assertIn("no report from code", checked["feedback"])

    def test_a_gate_that_lands_a_fix_no_lens_read_again_goes_back(self):
        _, checked = self.gate(UNREAD)
        self.assertFalse(checked["ok"])
        self.assertIn("read the fix again", checked["feedback"])

    def test_a_gate_whose_report_keeps_the_contract_ends_ok(self):
        run_id, checked = self.gate(REPORTED)
        self.assertTrue(checked["ok"], checked)
        self.assertTrue(flow.end(self.p, run_id, "gate", "ok", checked=True)["ok"])
        self.assertEqual(runlog.get(run_id).steps[-1].result, "ok")


class MergeBrief(Session):
    """The merge question says how many of the gate's lenses reported, from the report the gate kept."""

    def test_the_gate_line_counts_the_lenses_that_reported(self):
        run_id = self.start("gate")
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        began = flow.begin(self.p, run_id, "gate")
        (Path(began["out"]) / lenses.REPORT).write_text(json.dumps(REPORTED))
        flow.end(self.p, run_id, "gate", "ok", checked=True)
        run = runlog.get(run_id)
        view = brief.FACTS["tests_ci"](rec=brief.record(run), run=run, plan=flow.plan(self.p, "gate"),
                                       kept=brief._kept(self.p, run))  # the Tests and CI view of the merge's brief
        self.assertIn("- Review gate: 4 of 4 lenses reported (code, architect, designer, testing); 1 fix at the bar, "
                      "re-read by its lens", view["text"])

    def test_the_gate_line_says_which_fixes_were_not_read_again_and_which_lenses_did_not_report(self):
        self.assertIn("; 1 of 1 fixes at the bar not re-read (engine/flows.py)", brief.gate_line(UNREAD))
        self.assertEqual(brief.gate_line(EARLY), "Review gate: 0 of 2 lenses reported; no report from code, architect")
        self.assertNotIn("fix", brief.gate_line({**REPORTED, "findings": []}))


class NoProseIsParsed(unittest.TestCase):
    """The principle: the factory reads the gate's typed report, and nothing parses the markdown an agent wrote."""

    def test_the_markdown_readers_and_the_gate_special_cases_are_gone(self):
        for module, names in ((lenses, ("reports", "unreported", "bar_fixes", "unread", "gate_problem", "GATE_BLOCK")),
                              (flow, ("gate_contract", "gate_again"))):
            for name in names:
                self.assertFalse(hasattr(module, name), f"{module.__name__}.{name}")
        agent = (ROOT / "engine" / "engine" / "activities" / "agent.py").read_text()
        self.assertNotIn("_gate_broken", agent)


if __name__ == "__main__":
    unittest.main()

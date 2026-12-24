"""The review gate's contract: its block names each lens it chose with that lens's verdict, and a gate with no lens
report, or fewer reports than the lenses it chose, has not kept the step's contract (sfactory/lenses.py `reports`,
`gate_problem`; sfactory/flow.py `gate_contract`). Seen live (24 Dec): the gate said done 146 s in, "before any lens
reported", and six major findings went to the merge question unfixed. And every fix of a finding at the bar is read
again by the lens that raised it (`bar_fixes`): seen live the same day, a gate passed with a blocking finding "fixed in
044b7f7, which no lens read again".
Run: python3 -m unittest discover -s tests -p 'test_gate_contract.py'"""

import sys
import unittest
from pathlib import Path

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import brief, flow, lenses, runlog  # noqa: E402
from test_reentry import Session  # noqa: E402

REPORTED = """## Review gate

Reviewed `abc1234` against `main` at `def5678`: 2 files. Full, because this is the first attempt.

**Lenses:**
- code: ran at attempt 1: 2 findings (0 blocking, 1 major, 1 minor)
- architect: carried forward from attempt 1: no findings
- designer: ran at attempt 1: no findings
- testing (practice): ran at attempt 1: 1 finding (0 blocking, 0 major, 1 minor)
**Lenses skipped:** none

### Verdict
"""
# what the live gate kept when it ended before its lenses reported
EARLY = """## Review gate

**Lenses:**
- code: launched at attempt 1, **returned no usable answer**
- architect: launched at attempt 1, **returned no usable answer** (same)
**Lenses skipped:** workflows: nothing it covers is in this change
"""

# the live gate's Must change (24 Dec): round 2's fix was made after the last lens read
UNREAD = REPORTED + """
### Must change

**Blocking:** 2: 2 fixed, 0 rebutted, 0 unresolved

- **[code, blocking]** `engine/flows.py` (`_slept_through`): a hang could end interrupted.
  fixed in `f107beb`: only a sleep after the last beat counts; re-read: resolved.
- **[code, blocking]** (round 2) `engine/agent.py` (`slept_after_beat`): an earlier marker still counted.
  fixed in `044b7f7`: with no beat, no marker is evidence.
- **[workflows, major]** `engine/flows.py` (`flow_end`): interrupted came from a fresh clock.
  rebutted: the recorded result is read, `flows.py:212`.

### Left, filed

- [code, minor] `tests/x.py`: a nit. Fix: it, fixed in `aaa1111` by the way.
"""
REREAD = UNREAD.replace("no marker is evidence.", "no marker is evidence; re-read: resolved.")


class Reports(unittest.TestCase):
    def test_each_listed_lens_has_its_verdict(self):
        self.assertEqual(lenses.reports(REPORTED), {
            "code": "2 findings (0 blocking, 1 major, 1 minor)", "architect": "no findings",
            "designer": "no findings", "testing": "1 finding (0 blocking, 0 major, 1 minor)"})

    def test_a_lens_that_did_not_report_has_no_verdict(self):
        self.assertEqual(lenses.reports(EARLY), {"code": "", "architect": ""})
        said = REPORTED.replace("- designer: ran at attempt 1: no findings", "- designer: ran at attempt 1: no report")
        self.assertEqual(lenses.reports(said)["designer"], "")

    def test_a_block_with_no_lens_list_lists_none(self):
        self.assertEqual(lenses.reports("## Review gate\n\nNothing at the bar.\n"), {})

    def test_the_lenses_it_chose_without_a_report_are_named(self):
        self.assertEqual(lenses.unreported(REPORTED, ["code", "architect"]), [])
        self.assertEqual(lenses.unreported(EARLY, ["code", "architect"]), ["code", "architect"])
        self.assertEqual(lenses.unreported(REPORTED, ["code", "workflows"]), ["workflows"])  # chosen, never listed


class BarFixes(unittest.TestCase):
    def test_each_fix_at_the_bar_says_whether_its_lens_read_it_again(self):
        self.assertEqual(lenses.bar_fixes(UNREAD), {"[code, blocking] `engine/flows.py`": True,
                                                    "[code, blocking] `engine/agent.py`": False})
        self.assertEqual(set(lenses.bar_fixes(REREAD).values()), {True})

    def test_only_must_change_counts_and_a_block_without_it_has_none(self):
        self.assertEqual(lenses.bar_fixes(REPORTED), {})  # nothing at the bar; Left's "fixed in" is no bar fix

    def test_a_fix_no_lens_read_again_does_not_keep_the_contract(self):
        problem = lenses.gate_problem(UNREAD, ["code", "architect"])
        self.assertIn("1 of 2 fixes at the bar", problem)
        self.assertIn("[code, blocking] `engine/agent.py`", problem)
        self.assertEqual(lenses.gate_problem(REREAD, ["code", "architect"]), "")

    def test_a_fix_its_lens_found_wrong_is_unresolved_not_a_contract_failure(self):
        wrong = UNREAD.replace("fixed in `044b7f7`: with no beat, no marker is evidence.",
                               "unresolved: the fix in `044b7f7` did not resolve it (re-read: a first beat still "
                               "counts an old marker)")
        self.assertEqual(lenses.gate_problem(wrong, ["code"]), "")
        self.assertNotIn("[code, blocking] `engine/agent.py`", lenses.bar_fixes(wrong))


class GateStep(Session):
    """Through the real flow: the shipped gate step (`factory:review-code`) ends ok only when its block keeps the
    contract; otherwise it fails with the contract's class, which has its own route."""

    def gate(self, block: str) -> tuple[str, dict]:
        run_id = self.start("gate")
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        began = flow.begin(self.p, run_id, "gate")
        self.assertTrue(began["ok"], began)
        (Path(began["out"]) / lenses.GATE_BLOCK).write_text(block)
        return run_id, flow.end(self.p, run_id, "gate", "ok")

    def test_a_gate_whose_lenses_did_not_report_fails_with_the_contracts_class(self):
        run_id, ended = self.gate(EARLY)
        self.assertFalse(ended["ok"])
        row = runlog.get(run_id).steps[-1]
        self.assertEqual((row.step, row.result, row.cause), ("gate", "failed", runlog.CONTRACT))
        self.assertIn("no lens reported", ended["outputs"]["note"])

    def test_a_gate_that_lists_no_lens_fails_the_same_way(self):
        run_id, ended = self.gate("## Review gate\n\nNothing at the bar: no blocking or major finding.\n")
        self.assertEqual(runlog.get(run_id).steps[-1].cause, runlog.CONTRACT)
        self.assertIn("no lens reported", ended["outputs"]["note"])

    def test_a_gate_with_fewer_reports_than_the_lenses_it_chose_fails_naming_them(self):
        chosen = lenses.chosen(self.p.cfg, self.repo)
        self.assertIn("code", chosen)  # the factory's own choice for this change, as `factory lenses --changed` gives it
        run_id, ended = self.gate(REPORTED.replace("- code: ran at attempt 1: 2 findings (0 blocking, 1 major, 1 minor)\n", ""))
        self.assertEqual(runlog.get(run_id).steps[-1].cause, runlog.CONTRACT)
        self.assertIn("no report from code", ended["outputs"]["note"])

    def test_a_gate_whose_every_chosen_lens_reported_ends_ok(self):
        run_id, ended = self.gate(REPORTED)
        self.assertTrue(ended["ok"], ended)
        self.assertEqual(runlog.get(run_id).steps[-1].result, "ok")

    def test_a_gate_that_lands_a_fix_no_lens_read_again_fails_with_the_contracts_class(self):
        run_id, ended = self.gate(UNREAD)
        self.assertFalse(ended["ok"])
        self.assertEqual(runlog.get(run_id).steps[-1].cause, runlog.CONTRACT)
        self.assertIn("not re-read", ended["outputs"]["note"])

    def test_a_gate_whose_fixes_were_all_read_again_ends_ok(self):
        run_id, ended = self.gate(REREAD)
        self.assertTrue(ended["ok"], ended)

    def test_the_prompt_that_asks_again_names_what_is_missing_and_how_to_keep_it(self):
        said = flow.gate_again("no lens reported (code, architect have no report)")
        for part in ("no lens reported", lenses.GATE_BLOCK, "foreground", "**Lenses:**"):
            self.assertIn(part, said)
        said = flow.gate_again("1 of 2 fixes at the bar not re-read: [code, blocking] `x.py`")
        for part in ("re-read", "check", "resolved"):
            self.assertIn(part, said)


class MergeBrief(Session):
    """The merge question says how many of the gate's lenses reported, from the block the gate kept."""

    def test_the_gate_line_counts_the_lenses_that_reported(self):
        run_id = self.start("gate")
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        began = flow.begin(self.p, run_id, "gate")
        (Path(began["out"]) / lenses.GATE_BLOCK).write_text(REPORTED)
        flow.end(self.p, run_id, "gate", "ok")
        run = runlog.get(run_id)
        view = brief.FACTS["tests_ci"](rec=brief.record(run), run=run, plan=flow.plan(self.p, "gate"),
                                       kept=brief._kept(self.p, run))  # the Tests and CI view of the merge's brief
        self.assertIn("- Review gate: 4 of 4 lenses reported (code, architect, designer, testing)", view["text"])

    def test_the_gate_line_says_the_fixes_at_the_bar_were_read_again(self):
        self.assertEqual(brief.gate_line(REREAD), "Review gate: 4 of 4 lenses reported (code, architect, designer, "
                                                  "testing); 2 fixes at the bar, each re-read by its lens")
        self.assertIn("; 1 of 2 fixes at the bar not re-read ([code, blocking] `engine/agent.py`)",
                      brief.gate_line(UNREAD))
        self.assertNotIn("fixes", brief.gate_line(REPORTED))

    def test_a_gate_line_says_which_lenses_did_not_report(self):
        self.assertEqual(brief.gate_line(EARLY), "Review gate: 0 of 2 lenses reported; no report from code, architect")


if __name__ == "__main__":
    unittest.main()

"""A step that runs again is given three files (sfactory/flow.py `reentry_files`, `_write_reentry`): the person's
feedback, its previous attempt and what changed in the work since, in a `reentry/` folder of its inputs folder, named
in its prompt beside the paragraph that says why it runs again. Through the real layers: a temp run log, a real git
repo (and, for the engine, a worktree, its origin and the real catch-up merge); no model is called.
Run: python3 -m unittest discover -s tests"""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins" / "factory"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from sfactory import config, flow, lenses, outputs, runlog, runner  # noqa: E402
from test_flow import FEATURE, SHOP, Base, git, make_project  # noqa: E402

# design → review (an agent that edits the design) → approve, whose `changes` goes back to design
LOOP = {
    "name": "Design loop", "description": "Design, review, approve.", "runs_in": ["session"],
    "triggers": [{"manual": True}],
    "steps": [
        {"id": "design", "block": "repo:design", "stage": "Design"},
        {"id": "review", "block": "repo:build", "description": "Review", "stage": "Design"},
        {"id": "approve", "block": "factory:approve", "exits": {"changes": "design", "rejected": "end"}},
    ],
}
# a run that comes round to the agent step with nothing sending it back: `approved` leads to design again
ROUND = {
    "name": "Round", "description": "Design, then round again.", "runs_in": ["session"],
    "triggers": [{"manual": True}],
    "steps": [
        {"id": "design", "block": "repo:design", "stage": "Design"},
        {"id": "approve", "block": "factory:approve", "exits": {"approved": "design", "rejected": "end"}},
    ],
}
# the shipped design review's plan, of the fixture's design: these projects keep their tasks in no tracker, so the
# block's own `--design` (the task's design path) is given as the file
DESIGN_PLAN = [{"name": "plan the review", "run": 'factory lenses --plan "$FACTORY_OUT" --design design.md'}]
# design → the shipped design review (`factory:review-design`) → approve, whose `changes` goes back to design
REVIEWED = {
    "name": "Reviewed", "description": "Design, the shipped review, approve.", "runs_in": ["session"],
    "triggers": [{"manual": True}],
    "steps": [
        {"id": "design", "block": "repo:design", "stage": "Design"},
        {"id": "review", "block": "factory:review-design", "description": "Design review", "stage": "Design",
         "before": DESIGN_PLAN},
        {"id": "approve", "block": "factory:approve", "exits": {"changes": "design", "rejected": "end"}},
    ],
}
# build → the shipped review gate (`factory:review-code`) and its bar → the merge approval, whose `changes` goes back to build
GATE = {
    "name": "Gate", "description": "Build, the shipped review gate, the merge approval.", "runs_in": ["session"],
    "triggers": [{"manual": True}],
    "steps": [
        {"id": "build", "block": "repo:build", "stage": "Build"},
        {"id": "gate", "block": "factory:review-code", "description": "Review gate"},
        {"id": "bar", "block": "factory:review-bar", "on_fail": {"back_to": "build"}},
        {"id": "approve-merge", "block": "factory:approve", "exits": {"changes": "build", "rejected": "end"}},
    ],
}
# LOOP, whose decision may also ask the design's author to revise it (#456): `revise-design` is design again
REVISED = {**LOOP, "name": "Revised loop", "steps": [
    *LOOP["steps"][:2],
    {"id": "approve", "block": "factory:approve",
     "exits": {"revise": "revise-design", "changes": "design", "rejected": "end"}},
    {"id": "revise-design", "block": "repo:design", "side": True, "resume": "design",
     "instructions": flow.REVISE_ONLY, "exits": {"ok": "approve"}},
]}
FLOWS = {"feature": FEATURE, "loop": LOOP, "round": ROUND, "reviewed": REVIEWED, "revised": REVISED, "gate": GATE}
REVIEW_CODE = ROOT / "plugins" / "factory" / "skills" / "review-code" / "SKILL.md"
DONE_ON_PAPER = "\nThe work may be done on paper (a ticked checklist): check it against this before you report it done."
GATED = ("\nThe work may be done on paper (a ticked checklist): check it against this, and run the tests you name "
         "for what you change (the full suite is CI's), before you report it done.")
MERGED = ("\nThe factory merges origin/main into the branch before this step. Resolve any conflict it leaves "
          "(`git status`) and do not merge or commit it yourself: the factory commits.")


def expected(*why: str, merged: bool = False, gated: bool = False) -> str:
    """The paragraph a step that runs again is told: the contract the prompt and feedback.md keep, word for word."""
    return "This step runs again. What sent it back:\n" + "\n".join(why) + (MERGED if merged else "") + (GATED if gated else DONE_ON_PAPER)


def asked(step: str, words: str) -> str:
    return f"- {step}: the person asked for changes, in these words: {words}"


def files_of(run_id: str, step: str, attempt: int) -> dict[str, str]:
    folder = flow.inputs_folder(run_id, step, attempt) / "reentry"
    return {p.name: p.read_text() for p in sorted(folder.iterdir())} if folder.is_dir() else {}


def paragraph(context: str) -> str:
    """The re-entry paragraph inside a prompt: from its first line to the "done on paper" line."""
    start = context.index("This step runs again.")
    end = context.index(DONE_ON_PAPER) + len(DONE_ON_PAPER)
    return context[start:end]


class Session(Base):
    """The session executor: the test does what the conversation does for an agent step (edits the work, then
    `flow.end`)."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, FLOWS)
        at = flow.at_ref(self.repo, "origin/main")
        self.p = at.__enter__()
        self.addCleanup(at.__exit__, None, None, None)

    def start(self, process: str = "loop", subject: str = "T-1") -> str:
        return runlog.start(SHOP, str(self.repo), process, target="task", subject=subject).id

    def agent(self, run_id: str, step: str, **files: str) -> dict:
        began = flow.begin(self.p, run_id, step)
        self.assertTrue(began["ok"], began)
        for name, text in files.items():
            path = self.repo / name.replace("__", "/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return flow.end(self.p, run_id, step, "ok")

    def sent_back(self, note: str = "Name the table orders", review: str = "the design\nthe review's line\n") -> str:
        """design 1 writes the design and keeps a file; the review adds one line; the person asks for changes."""
        run_id = self.start()
        flow.begin(self.p, run_id, "design")
        out = outputs.folder(run_id, "design", 1)
        (out / "notes.md").write_text("what I weighed\n")
        outputs.result_path(out).write_text('{"summary": "Wrote the design."}')
        (self.repo / "design.md").write_text("the design\n")
        flow.end(self.p, run_id, "design", "ok")
        self.agent(run_id, "review", **({"design.md": review} if review else {}))
        flow.answer(self.p, run_id, "approve", "changes", who="p", person=True, note=note)
        return run_id


class FirstAttempt(Session):
    def test_a1_the_first_attempt_gets_none(self):
        run_id = self.start()
        began = flow.begin(self.p, run_id, "design")
        self.assertNotIn("This step runs again", began["context"])
        self.assertNotIn("reentry", began["context"])
        self.assertFalse((flow.inputs_folder(run_id, "design", 1) / "reentry").exists())


class SentBackWithWords(Session):
    def test_a2_the_words_the_previous_attempt_and_what_changed(self):
        run_id = self.sent_back()
        nxt = flow.advance(self.p, runlog.get(run_id))
        self.assertEqual((nxt["step"]["id"], nxt["attempt"]), ("design", 2))
        began = flow.begin(self.p, run_id, "design")
        folder = flow.inputs_folder(run_id, "design", 2) / "reentry"
        want = expected(asked("Approve", "Name the table orders"))
        self.assertEqual(paragraph(began["context"]), want)
        self.assertIn(f"Read also, in {folder}: previous.md", began["context"])
        files = files_of(run_id, "design", 2)
        self.assertEqual(sorted(files), sorted(flow.REENTRY_FILES))
        self.assertEqual(files["feedback.md"], want + "\n")
        first = next(o for o in runlog.outputs(run_id) if o["step"] == "design" and o["attempt"] == 1)
        previous = files["previous.md"]
        self.assertIn("Attempt 1 ended ok.", previous)
        self.assertIn(f"in {outputs.folder(run_id, 'design', 1)}: notes.md.", previous)
        self.assertIn(f"(commit {first['commit_sha'][:10]}): design.md.", previous)
        self.assertIn("It said: Wrote the design.", previous)
        changes = files["changes.md"]
        self.assertIn("- design.md: changed (+1 -0)", changes)
        command = changes.split("`")[1]  # git diff <base> -- <path>
        self.assertTrue(command.startswith(f"git diff {first['head']} -- "), command)
        patch = subprocess.run([*command.replace("<path>", "design.md").split()], cwd=self.repo, check=True,
                               capture_output=True, text=True).stdout
        self.assertIn("+the review's line", patch)


class Revised(Session):
    def test_a_revision_is_told_the_words_the_designs_last_attempt_and_what_changed_since(self):
        run_id = self.start("revised")
        flow.begin(self.p, run_id, "design")
        out = outputs.folder(run_id, "design", 1)
        outputs.result_path(out).write_text('{"summary": "Wrote the design."}')
        (self.repo / "design.md").write_text("the design\n")
        flow.end(self.p, run_id, "design", "ok")
        self.agent(run_id, "review", **{"design.md": "the design\nthe review's line\n"})
        flow.answer(self.p, run_id, "approve", "revise", who="p", person=True, note="Name the table orders")
        nxt = flow.advance(self.p, runlog.get(run_id))
        self.assertEqual((nxt["step"]["id"], nxt["attempt"]), ("revise-design", 1))
        began = flow.begin(self.p, run_id, "revise-design")
        want = expected(asked("Approve", "Name the table orders"))  # worded as a change: skills match these words
        self.assertEqual(paragraph(began["context"]), want)
        folder = flow.inputs_folder(run_id, "revise-design", 1) / "reentry"
        self.assertIn(f"Read also, in {folder}: previous.md", began["context"])
        files = files_of(run_id, "revise-design", 1)
        self.assertEqual(files["feedback.md"], want + "\n")
        self.assertIn("Attempt 1 ended ok.", files["previous.md"])  # the design step's: its own first attempt
        self.assertIn("It said: Wrote the design.", files["previous.md"])
        self.assertIn("- design.md: changed (+1 -0)", files["changes.md"])  # what the review changed since


class WrittenOnce(Session):
    def test_a3_a_begin_tried_again_changes_nothing_and_one_cut_off_writes_the_rest(self):
        run_id = self.sent_back()
        flow.begin(self.p, run_id, "design")
        folder = flow.inputs_folder(run_id, "design", 2) / "reentry"
        first = {p.name: p.read_bytes() for p in folder.iterdir()}
        flow.begin(self.p, run_id, "design")  # the open attempt, begun again
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, first)
        (folder / "feedback.md").write_text("left as it was\n")  # a file already written is never written again
        (folder / "changes.md").unlink()
        flow.begin(self.p, run_id, "design")
        self.assertEqual((folder / "changes.md").read_bytes(), first["changes.md"])
        self.assertEqual((folder / "feedback.md").read_text(), "left as it was\n")
        self.assertEqual((folder / "previous.md").read_bytes(), first["previous.md"])
        (folder / "changes.md").unlink()
        (folder / "changes.md.part").write_text("garbage garbage")  # a write cut off midway
        flow.begin(self.p, run_id, "design")
        self.assertEqual((folder / "changes.md").read_bytes(), first["changes.md"])
        self.assertEqual(sorted(p.name for p in folder.iterdir()), sorted(flow.REENTRY_FILES))

    def test_a3_a_file_filled_in_late_describes_the_work_as_the_attempt_began(self):
        run_id = self.sent_back()
        flow.begin(self.p, run_id, "design")
        folder = flow.inputs_folder(run_id, "design", 2) / "reentry"
        first = (folder / "changes.md").read_bytes()
        (self.repo / "late.md").write_text("the agent's own work\n")  # the agent works, then begin runs again
        (folder / "changes.md").unlink()
        flow.begin(self.p, run_id, "design")
        self.assertEqual((folder / "changes.md").read_bytes(), first)  # the tree the attempt began from, not now

    def test_a3_files_that_cannot_be_written_never_stop_the_step(self):
        run_id = self.start("feature")
        self.agent(run_id, "design")
        flow.answer(self.p, run_id, "approve", "changes", who="p", person=True, note="again")
        blocked = flow.inputs_folder(run_id, "design", 2)
        blocked.mkdir(parents=True)
        (blocked / "reentry").write_text("a file where the folder goes\n")  # mkdir fails: an OSError
        began = flow.begin(self.p, run_id, "design")
        self.assertTrue(began["ok"], began)
        self.assertEqual([h["name"] for h in began["hooks"]], ["task is ready"])  # its before actions ran
        self.assertIn("ready " + run_id + " design", (self.repo / "hooks.log").read_text().splitlines()[-1])
        self.assertIn("This step runs again", began["context"])


    def test_a3_a_folder_that_cannot_be_read_never_stops_the_step(self):
        run_id = self.start("feature")
        self.agent(run_id, "design")
        flow.answer(self.p, run_id, "approve", "changes", who="p", person=True, note="again")
        real = Path.exists

        def exists(path, *args, **kwargs):  # a reentry/ folder the step may not look in
            if path.parent.name == "reentry":
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)

        with mock.patch.object(Path, "exists", exists):
            began = flow.begin(self.p, run_id, "design")
        self.assertTrue(began["ok"], began)
        self.assertEqual([h["name"] for h in began["hooks"]], ["task is ready"])
        self.assertIn("A file missing there could not be written.", began["context"])
        self.assertEqual(files_of(run_id, "design", 2), {})  # nothing was written into the folder it could not read


class UnknownOrNothing(Session):
    def last_design(self, run_id: str) -> dict:
        return next(o for o in runlog.outputs(run_id) if o["step"] == "design" and o["attempt"] == 1)

    def test_a4_nothing_changed(self):
        run_id = self.sent_back(review="")
        flow.begin(self.p, run_id, "design")
        self.assertEqual(files_of(run_id, "design", 2)["changes.md"],
                         "# What changed since your last attempt\n\nNothing in the work changed.\n")

    def test_a4_no_base_or_a_base_git_does_not_have_could_not_be_told(self):
        for head, after in (("", ""), ("0123456789" * 4, "")):
            with self.subTest(head=head):
                run_id = self.sent_back()
                runlog.output_end(run_id, self.last_design(run_id)["seq"], head=head, after=after)
                began = flow.begin(self.p, run_id, "design")
                self.assertTrue(began["ok"], began)
                self.assertIn("It could not be told: read the work as it is.",
                              files_of(run_id, "design", 2)["changes.md"])
                flow.end(self.p, run_id, "design", "ok")
                runlog.finish(run_id, "stopped")

    def test_a4_the_after_snapshot_when_there_is_no_head(self):
        run_id = self.sent_back()
        last = self.last_design(run_id)
        self.assertTrue(last["after"])
        runlog.output_end(run_id, last["seq"], head="")
        flow.begin(self.p, run_id, "design")
        changes = files_of(run_id, "design", 2)["changes.md"]
        self.assertIn("- design.md: changed (+1 -0)", changes)
        command = changes.split("`")[1]
        self.assertTrue(command.startswith(f"git diff {last['after']} -- "), command)
        patch = subprocess.run([*command.replace("<path>", "design.md").split()], cwd=self.repo, check=True,
                               capture_output=True, text=True).stdout
        self.assertIn("+the review's line", patch)

    def test_a4_a_git_that_hangs_could_not_be_told(self):
        # changes.md reads git twice (names, then line counts): each read must be capped, so each hangs in turn
        for case, hangs in (("every diff", '[ "$1" = diff ]'), ("the line counts", 'case "$*" in *--numstat*) true;; *) false;; esac')):
            with self.subTest(hangs=case):
                run_id = self.sent_back()
                flow.begin(self.p, run_id, "design")
                folder = flow.inputs_folder(run_id, "design", 2) / "reentry"
                (folder / "changes.md").unlink()
                bin_ = self.base / f"bin-{len(case)}"  # a git whose diff hangs; every other command is the real git
                bin_.mkdir()
                (bin_ / "git").write_text(f'#!/bin/sh\n{hangs} && exec sleep 10\nexec "{shutil.which("git")}" "$@"\n')
                (bin_ / "git").chmod(0o755)
                with mock.patch.dict(os.environ, {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}), \
                        mock.patch.object(runner, "liveness_bound", lambda: 1):
                    began = flow.begin(self.p, run_id, "design")
                self.assertTrue(began["ok"], began)
                self.assertIn("It could not be told: read the work as it is.", (folder / "changes.md").read_text())
                flow.end(self.p, run_id, "design", "ok")
                runlog.finish(run_id, "stopped")

    def test_a4_changes_lists_every_path(self):
        run_id = self.start()
        self.agent(run_id, "design", **{"design.md": "x\n"})
        self.agent(run_id, "review", **{f"r__f{i:02}.md": "x\n" for i in range(21)})
        flow.answer(self.p, run_id, "approve", "changes", note="more")
        flow.begin(self.p, run_id, "design")
        changes = files_of(run_id, "design", 2)["changes.md"]
        self.assertIn("21 path(s) changed.", changes)  # the agent reads the file: every path is in it
        self.assertIn("- r/f20.md: added", changes)
        self.assertNotIn("more", changes)
        self.assertIn("not committed shows no patch", changes)  # an untracked path: read the file itself

    def test_a4_no_record_of_the_last_attempt(self):
        run_id = self.sent_back()
        con = runlog.connect()  # a step begun before outputs were recorded has no row
        con.execute("DELETE FROM outputs WHERE run=? AND seq=?", (run_id, self.last_design(run_id)["seq"]))
        con.commit()
        con.close()
        began = flow.begin(self.p, run_id, "design")
        self.assertTrue(began["ok"], began)
        previous = files_of(run_id, "design", 2)["previous.md"]
        self.assertIn(": none.", previous)
        self.assertIn("It changed in the repo: nothing.", previous)
        self.assertIn("It said: nothing", previous)
        self.assertIn("could not be told", files_of(run_id, "design", 2)["changes.md"])

    def test_a4_previous_lists_every_path(self):
        run_id = self.start()
        self.agent(run_id, "design", **{f"d__f{i:02}.md": "x\n" for i in range(21)})
        self.agent(run_id, "review")
        flow.answer(self.p, run_id, "approve", "changes", note="more")
        flow.begin(self.p, run_id, "design")
        previous = files_of(run_id, "design", 2)["previous.md"]
        self.assertIn("d/f19.md, d/f20.md.", previous)
        self.assertNotIn("…", previous)


class FailedOrInterrupted(Session):
    def test_a5_a_failed_steps_note(self):
        run_id = self.start("feature")
        self.agent(run_id, "design")
        flow.answer(self.p, run_id, "approve", "approved")
        self.agent(run_id, "build")
        self.assertFalse(flow.execute(self.p, run_id, "verify")["ok"])  # nothing built
        note = next(o["note"] for o in runlog.outputs(run_id) if o["step"] == "verify")
        self.assertTrue(note)
        began = flow.begin(self.p, run_id, "build")
        want = expected(f"- Verify failed: {note}.")
        self.assertEqual(paragraph(began["context"]), want)
        self.assertEqual(files_of(run_id, "build", 2)["feedback.md"], want + "\n")

    def test_a5_an_interrupted_attempt_is_told_so(self):
        run_id = self.start()
        flow.begin(self.p, run_id, "design")
        flow.end(self.p, run_id, "design", "interrupted")
        began = flow.begin(self.p, run_id, "design")
        want = expected("- Your last attempt was interrupted (the machine slept): carry on from what it left.")
        self.assertEqual(paragraph(began["context"]), want)
        self.assertEqual(files_of(run_id, "design", 2)["feedback.md"], want + "\n")
        run = runlog.get(run_id)
        entry = {e["id"]: e for e in flow.plan(self.p, "loop")}["design"]
        self.assertFalse(flow.sent_back(self.p, run, entry))


class CameRound(Session):
    def test_a7_nothing_sent_it_back(self):
        run_id = self.start("round")
        self.agent(run_id, "design", **{"design.md": "x\n"})
        flow.answer(self.p, run_id, "approve", "approved")
        nxt = flow.advance(self.p, runlog.get(run_id))
        self.assertEqual((nxt["step"]["id"], nxt["attempt"]), ("design", 2))
        self.assertFalse(flow.sent_back(self.p, runlog.get(run_id), nxt["step"]))
        began = flow.begin(self.p, run_id, "design")
        self.assertEqual(paragraph(began["context"]),
                         expected("- Nothing sent it back: the run came round to it again."))


class Shipped(Session):
    """Runs shipped blocks, whose checks are `factory` commands: from this checkout (the gate's `factory lenses`,
    the design's `factory task step scope`)."""

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"PATH": f"{ROOT / 'home' / 'bin'}{os.pathsep}{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)


class DesignReview(Shipped):
    """B1: the shipped design review is planned by the same code as the review gate: sent back by the person, it runs
    again in full when they ask, and otherwise reviews only what moved since the commit its last attempt left (the
    findings it applied to the design are not a move). The wiring, not what a model chooses."""

    def review(self, run_id: str, applied: str = "") -> dict:
        """The review step as its skill does it: each planned lens answers, the agent applies (writes `applied` into
        the design), marks the report and keeps the flags; the step's after builds the report again."""
        began = flow.begin(self.p, run_id, "review")
        self.assertTrue(began["ok"], began)
        out = Path(began["out"])
        plan = json.loads((out / lenses.PLAN).read_text())
        for e in plan["lenses"]:
            if e["rerun"] and not e.get("answered_before"):
                Path(e["answer"]).write_text(json.dumps({"findings": [], "looked_at": "the design"}))
        lenses.build_report(config.load(self.repo), out)  # the agent's one run of `factory lenses --report`
        if applied:
            (self.repo / "design.md").write_text(applied)
        (out / "flags.json").write_text('{"flags": []}')
        ended = flow.end(self.p, run_id, "review", "ok")
        self.assertTrue(ended["ok"], ended)
        return plan

    def test_b1_the_review_is_planned_by_code_full_when_asked_and_incremental_on_what_moved(self):
        run_id = self.start("reviewed")
        entry = {e["id"]: e for e in flow.plan(self.p, "reviewed")}["review"]
        self.assertEqual(entry["skill"].split(":")[-1], "review-design")  # the shipped skill runs this step
        self.agent(run_id, "design", **{"design.md": "the design\n"})
        first = self.review(run_id, applied="the design\nas the lenses asked\n")
        self.assertEqual((first["mode"], first["review"]), ("design", "full"))
        flow.answer(self.p, run_id, "approve", "changes", who="p", person=True, note="Name the table")
        self.agent(run_id, "design")  # the design step left the design as the review did
        again = self.review(run_id)
        self.assertEqual((again["review"], again["why"]), ("incremental", "nothing moved since the last review"))
        # its own applied findings are not a move: only the lens that owns the bar habit runs, for the person's words
        self.assertEqual([e["name"] for e in again["lenses"] if e["rerun"]], [again["habit"]] if again["habit"] else [])
        flow.answer(self.p, run_id, "approve", "changes", who="p", person=True,
                    note="Name the table; please do a full review")
        self.agent(run_id, "design", **{"design.md": "the design\nthe table is orders\n"})
        full = self.review(run_id)
        self.assertEqual((full["review"], full["why"]), ("full", "the person asked for a full review"))
        files = files_of(run_id, "review", 3)
        self.assertIn("review.json", files["previous.md"])


class GateReview(Shipped):
    """#372: the shipped review gate, sent back from the merge approval with "changes", is handed what its skill's
    re-entry section reads, and the bar it fixes to. The wiring and the skill's text, not what a model chooses."""

    def gate(self, run_id: str) -> dict:
        began = flow.begin(self.p, run_id, "gate")
        self.assertTrue(began["ok"], began)
        for e in json.loads((Path(began["out"]) / lenses.PLAN).read_text())["lenses"]:  # each lens answers, as told
            if e["rerun"]:
                Path(e["answer"]).write_text(json.dumps({"findings": [], "looked_at": "the diff"}))
        self.assertTrue(flow.end(self.p, run_id, "gate", "ok")["ok"])  # its check, then the report code builds
        self.assertTrue(flow.execute(self.p, run_id, "bar")["ok"])  # nothing at the bar: on to the merge question
        return began

    def test_the_gate_is_handed_its_last_report_the_words_and_the_change_and_never_the_bar(self):
        run_id = self.start("gate")
        plan = {e["id"]: e for e in flow.plan(self.p, "gate")}
        entry = plan["gate"]
        self.assertEqual(entry["skill"].split(":")[-1], "review-code")  # the shipped skill runs this step
        self.assertNotIn("fix", entry.get("inputs", {}))  # the bar is the bar step's: the review reports every finding
        self.assertIn("blocking", plan["bar"]["inputs"]["fix"])  # the block's default; a step may set its own
        self.agent(run_id, "build", **{"code.py": "x = 1\n"})
        first = self.gate(run_id)
        self.assertNotIn("- fix:", first["context"])
        self.assertNotIn("This step runs again", first["context"])
        flow.answer(self.p, run_id, "approve-merge", "changes", who="p", person=True, note="Name the constant")
        self.agent(run_id, "build", **{"code.py": "LIMIT = 1\n"})
        began = flow.begin(self.p, run_id, "gate")
        self.assertTrue(began["ok"], began)
        self.assertIn(f"Read also, in {flow.inputs_folder(run_id, 'gate', 2) / 'reentry'}: previous.md", began["context"])
        files = files_of(run_id, "gate", 2)
        self.assertEqual(sorted(files), sorted(flow.REENTRY_FILES))
        self.assertIn(f"in {outputs.folder(run_id, 'gate', 1)}: ", files["previous.md"])
        self.assertIn("review.json", files["previous.md"])
        self.assertIn("in these words: Name the constant", files["feedback.md"])
        self.assertIn("- code.py: changed", files["changes.md"])
        skill = REVIEW_CODE.read_text()  # the plan reads the run; the skill launches what it says
        for name in ("lens-plan.json", "review.json", "full review", "carried forward", "changes nothing"):
            self.assertIn(name, skill)


class TheGateIsForCode(Session):
    """Only a step whose block `changes_code` is told to run the tests it names when it runs again."""

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"PATH": f"{ROOT / 'home' / 'bin'}{os.pathsep}{os.environ['PATH']}"})
        env.start()  # the review gate's block plans its review with `factory lenses`, from this checkout
        self.addCleanup(env.stop)

    def told(self, block: str, replace: str = "") -> str:
        toml = f'[verify]\ncommands = ["true"]\n[sdlc]\nreplace = {{ {replace} }}\n' if replace else ""
        step = {"id": "design", "block": block, "stage": "Design",
                **({"before": DESIGN_PLAN} if block == "factory:review-design" else {})}
        flows = {"one": {**ROUND, "steps": [step, ROUND["steps"][1],
                                        {"id": "open-pr", "block": "factory:open-pr"},
                                        {"id": "file-tasks", "block": "factory:task-file"}]}}  # an upgrade needs both after
        base = self.base / f"p{len(list(self.base.iterdir()))}"
        base.mkdir()
        repo = make_project(base, flows, toml)
        (repo / "design.md").write_text("the design\n")  # what the design review's plan reads
        with flow.at_ref(repo, "origin/main") as p:
            entry = flow.plan(p, "one")[0]
            run_id = runlog.start(SHOP, str(repo), "one", target="task", subject=base.name).id
            flow.begin(p, run_id, "design")
            flow.end(p, run_id, "design", "interrupted")
            return flow.feedback(p, runlog.get(run_id), entry)

    def test_a_step_that_changes_code_is_told_to_run_the_tests_it_names(self):
        for block in ("factory:implement-feature", "factory:quick-change", "factory:upgrade"):
            with self.subTest(block=block):
                self.assertTrue(self.told(block).endswith(GATED))

    def test_report_review_and_design_steps_are_not(self):
        for block in ("factory:report", "factory:review-design", "factory:review-code", "factory:design-task", "repo:design"):
            with self.subTest(block=block):
                said = self.told(block)
                self.assertTrue(said.endswith(DONE_ON_PAPER), said)
                self.assertNotIn("tests you name", said)

    def test_a_repo_block_in_a_factory_blocks_place_keeps_its_declaration(self):
        said = self.told("factory:implement-feature", '"factory:implement-feature" = "repo:build"')
        self.assertTrue(said.endswith(GATED), said)


class SkillsAgree(Session):
    """B2: the skills that quote the re-entry paragraph quote what the prompt holds."""

    def test_b2_the_phrases_each_reader_quotes_are_in_the_prompt(self):
        run_id = self.sent_back()
        context = flow.begin(self.p, run_id, "design")["context"]
        skills = ROOT / "plugins" / "factory" / "skills"
        for skill, phrase in (("implement-feature", "This step runs again. What sent it back:"),
                              ("quick-change", "This step runs again. What sent it back:"),
                              ("design-task", "This step runs again")):
            with self.subTest(skill=skill):
                self.assertIn(f'"{phrase}', (skills / skill / "SKILL.md").read_text())
                self.assertIn(phrase, context)

    def test_b2_design_task_resets_a_reviewed_design_only_when_something_sent_it_back(self):
        skill = " ".join((ROOT / "plugins" / "factory" / "skills" / "design-task" / "SKILL.md").read_text().split())
        resets, keeps = ("the person asked for changes", "failed", "rejected"), ("Nothing sent it back", "interrupted")
        for phrase in resets + keeps:  # the phrases the skill quotes, as the paragraph has them
            with self.subTest(quoted=phrase):
                self.assertIn(f'"{phrase}"', skill)
        sent = paragraph(flow.begin(self.p, self.sent_back(), "design")["context"])
        self.assertIn(resets[0], sent)
        came = self.start("round", subject="T-2")
        self.agent(came, "design", **{"design.md": "x\n"})
        flow.answer(self.p, came, "approve", "approved")
        cut = self.start(subject="T-3")
        flow.begin(self.p, cut, "design")
        flow.end(self.p, cut, "design", "interrupted")
        for run_id, keep in ((came, keeps[0]), (cut, keeps[1])):
            with self.subTest(keep=keep):
                text = paragraph(flow.begin(self.p, run_id, "design")["context"])
                self.assertIn(keep, text)
                self.assertFalse([p for p in resets if p in text], text)


class Engine(Base):
    """The engine executor: a worktree on its own branch, an origin whose main moves while the run waits, and the
    prompt built as `flow_next` builds it (`flow.advance`, then `flow.context`) before `flow_begin` (`flow.begin`)."""

    def setUp(self):
        super().setUp()
        self.repo = make_project(self.base, FLOWS)
        self.seed = self.base / "seed"
        self.tree = self.base / "worktree"
        git("worktree", "add", "-q", "-b", "work", str(self.tree), "origin/main", cwd=self.repo)
        at = flow.at_ref(self.repo, "origin/main")
        self.p = at.__enter__()
        self.addCleanup(at.__exit__, None, None, None)

    def start(self, process: str) -> str:
        return runlog.start(SHOP, str(self.tree), process, target="task", subject="T-7", executor="engine").id

    def main_moves(self, name: str, text: str) -> None:
        (self.seed / name).write_text(text)
        git("add", "-A", cwd=self.seed)
        git("commit", "-qm", "main moves", cwd=self.seed)
        git("push", "-q", "origin", "main", cwd=self.seed)

    def design(self, run_id: str, attempt: int, result: str = "ok") -> None:
        flow.begin(self.p, run_id, "design", attempt=attempt)
        (self.tree / "design.md").write_text(f"attempt {attempt}\n")
        flow.end(self.p, run_id, "design", result, attempt=attempt)

    def prompt(self, run_id: str) -> tuple[dict, str]:
        nxt = flow.advance(self.p, runlog.get(run_id))
        return nxt, flow.context(self.p, nxt["step"], runlog.get(run_id), int(nxt["attempt"]))

    def test_a6_the_prompt_names_the_folder_begin_writes_after_the_merge(self):
        run_id = self.start("loop")
        self.design(run_id, 1)
        flow.begin(self.p, run_id, "review", attempt=1)
        flow.end(self.p, run_id, "review", "ok", attempt=1)
        flow.answer(self.p, run_id, "approve", "changes", who="p", person=True, note="again")
        self.main_moves("moved.md", "main's\n")
        nxt, context = self.prompt(run_id)
        self.assertEqual((nxt["step"]["id"], nxt["attempt"]), ("design", 2))
        want = expected(asked("Approve", "again"), merged=True)
        self.assertEqual(paragraph(context), want)
        folder = flow.inputs_folder(run_id, "design", 2) / "reentry"
        self.assertIn(f"Read also, in {folder}: ", context)
        self.assertFalse(folder.exists())  # named before the step begins, written when it does
        began = flow.begin(self.p, run_id, "design", attempt=2)
        self.assertTrue(began["ok"], began)
        self.assertEqual(began["context"], context)
        files = files_of(run_id, "design", 2)
        self.assertEqual(files["feedback.md"], want + "\n")
        self.assertIn("brought in 1 path(s) besides: not this branch's change.", files["changes.md"])  # the merge's
        self.assertNotIn("moved.md", files["changes.md"])  # counted, never listed as the branch's own
        self.assertTrue((self.tree / "moved.md").exists())

    def test_a6_a_session_run_is_not_told_of_a_merge(self):
        run_id = runlog.start(SHOP, str(self.repo), "loop", target="task", subject="T-8").id
        for step in ("design", "review"):
            flow.begin(self.p, run_id, step)
            flow.end(self.p, run_id, step, "ok")
        flow.answer(self.p, run_id, "approve", "changes", note="again")
        context = flow.begin(self.p, run_id, "design")["context"]
        self.assertEqual(paragraph(context), expected(asked("Approve", "again")))

    def test_a5_an_interrupted_attempt_does_not_merge_main(self):
        run_id = self.start("loop")
        self.design(run_id, 1, "interrupted")
        self.main_moves("moved.md", "main's\n")
        flow.begin(self.p, run_id, "design", attempt=2)
        self.assertFalse((self.tree / "moved.md").exists())

    def test_a7_coming_round_does_not_merge_main(self):
        run_id = self.start("round")
        self.design(run_id, 1)
        flow.answer(self.p, run_id, "approve", "approved", who="p", person=True)
        self.main_moves("moved.md", "main's\n")
        nxt, context = self.prompt(run_id)
        self.assertEqual(paragraph(context), expected("- Nothing sent it back: the run came round to it again."))
        flow.begin(self.p, run_id, "design", attempt=int(nxt["attempt"]))
        self.assertFalse((self.tree / "moved.md").exists())


if __name__ == "__main__":
    unittest.main()

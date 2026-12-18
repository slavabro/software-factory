# Review: #363 — A re-entered step gets the person's feedback, its previous output and what changed; reviews re-check incrementally

**Design:** [design.md](design.md)

## What This Does

When you answer "changes", every step that runs again is told your words, what it made last time and what changed since, and the design review re-checks only what changed instead of running every reviewer again.

- Every agent step that runs again gets three files: `feedback.md` (why, in your words), `previous.md` (its last attempt) and `changes.md` (the files changed since, with the git command to see each patch). Its prompt names them in one line. Today's paragraph in the prompt moves into `feedback.md`.
- The design review keeps its findings in a file. On the next round it re-runs only the reviewers whose area the change or your words touch, re-checks their earlier findings, and carries the rest forward, as CodeRabbit and Devin do on a new push.
- It reviews in full when you write "full review" in your note, when there are no earlier findings, when the change cannot be told, or when more than half the design changed.
- Nothing changes in the engine, the Desk or the run store: run history, usual step times and approval trust streaks are untouched.
- Honest expectation: the design step still runs every round, and so does the report; the saving is the reviewers carried forward. The pull request records the cost per step of two design loops before, and two after once merged: that measure decides whether #366 (keeping whole steps) is ever built.

## New Files

- `tests/test_reentry.py`
  The three files tested end to end on a real run log and git repo, in a session and on the engine (after the factory merges main in); the design review through a changes answer; the skills' wording and skillcheck.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Names the three files in the prompt and writes them once per attempt when the step begins, after the catch-up merge. Today's `reentry` text becomes `feedback.md`.
- `plugins/factory/skills/review-design/SKILL.md`
  Keeps `review-findings.md`; reviews incrementally on a re-run; full on "full review", no earlier findings, an unknown change or a rewrite.
- `plugins/factory/skills/implement-feature/SKILL.md`, `plugins/factory/skills/design-task/SKILL.md`, `plugins/factory/skills/draft-task/SKILL.md`
  One sentence each: read `feedback.md`.
- `docs/factory-sdlc.md`
  The three files and "full review" in your note.

Totals: 1 new, 6 modified. No mockup: nothing you see on the Desk changes (the earlier mockup is removed).

## Key Decisions

- Why not let the engine keep a step whose inputs did not change? Because the design step edits the design almost every round, so almost nothing would be kept, and the first version needed a run-store bump that wipes history. That part is #366, built only if the measure shows a need.
- Why "full review" in the note instead of a box on the Desk? A box needs engine and Desk changes; the words reach the reviewer verbatim through the note that exists today.
- Why not the merge loop's review gate too? Its block is what the merge bar reads, so carrying a reviewer forward there needs its own design: a follow-up after the measure. The merge-conflict loop is #365, built first.

## Open Questions

- Is "more than half the design changed" the right point for a full review? Recommended: yes for now; tune it from the measured rounds.
- Only the phrase "full review" asks for a full pass. Recommended: yes, one phrase, named in the docs.
- "Spend after" can only be measured once merged. Recommended: add it to the merged pull request and to #366, without holding the merge.
- Incremental review in the merge gate. Recommended: a follow-up task after the measure.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested

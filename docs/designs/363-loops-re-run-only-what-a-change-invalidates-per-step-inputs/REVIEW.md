# Review: #363 — A re-entered step gets the person's feedback, its previous output and what changed; reviews re-check incrementally

**Design:** [design.md](design.md)

## What This Does

When you answer "changes", every step that runs again still gets your words in its prompt, and now also what it made last time and what changed since. The design review uses these to re-check only what changed instead of running every reviewer again.

- Every agent step that runs again keeps today's paragraph in its prompt, word for word, so no skill that reads it breaks, in the factory or in any project. It also gets three files in a folder of their own: `feedback.md` (the same paragraph), `previous.md` (its last attempt) and `changes.md` (the files changed since, with the git command to see each patch).
- A step whose last attempt was cut short by the machine's sleep is now told so.
- The design review keeps its findings in a file. On the next round it re-runs only the reviewers whose area the change or your words touch, or whose ground moved (code the design names, a CLAUDE.md or a rules file changed by the merge with main). It re-checks their earlier findings and carries the rest forward, as CodeRabbit and Devin do on a new push. When it is unsure, it runs the reviewer.
- It reviews in full when you write "full review" in your note, when there are no earlier findings or the last review did not finish, when the change cannot be told, or when more than half the design changed.
- Nothing changes in the engine, the Desk or the run store: run history, usual step times and approval trust streaks are untouched.
- Honest expectation: the design step still runs every round, and so does the report; the saving is the reviewers carried forward. The pull request records the cost per step of two design loops before, and two after once merged. That measure, and a check that each review chose full or incremental by the rule, decides whether #366 (keeping whole steps) is ever built.

## New Files

- `tests/test_reentry.py`
  Tests the three files end to end on a real run log and git repo, in a session and on the engine: the prompt built the way the engine builds it, then the factory merging main in. Also the exact paragraph, a retried start, an unknown change, a cut-short attempt, the design review through a changes answer, and skillcheck.

## Modified Files

- `plugins/factory/sfactory/flow.py`
  Keeps today's paragraph in the prompt and writes it to `feedback.md`. Writes the three files once per attempt when the step begins, after the merge with main, comparing against the work as the attempt began. `changes.md` names at most 20 files and gives the command that lists the rest. A git that fails or takes more than 30 s makes `changes.md` say "could not be told", and a file that cannot be written is left out; the step never fails because of either.
- `plugins/factory/sfactory/outputs.py`
  Its existing diff reader takes a time limit, so `changes.md` can cap git at 30 s without a second copy of that code. Other callers keep today's limit. (Added during the build.)
- `plugins/factory/skills/review-design/SKILL.md`
  Keeps `review-findings.md`, written last so that a review cut off midway leaves none. Reviews incrementally on a re-run, with the full-review cases above.
- `docs/factory-sdlc.md`
  Describes the three files and "full review" in your note.

Totals: 1 new, 4 modified. `implement-feature`, `design-task` and `draft-task` are unchanged, because the paragraph they read stays in the prompt. No mockup: nothing you see on the Desk changes.

## Key Decisions

- Why keep the paragraph in the prompt as well as in a file? Moving your words out of the prompt would break every skill, in the factory or a project, that reads them there today.
- Why not let the engine keep a step whose inputs did not change? The design step edits the design almost every round, so almost nothing would be kept, and the first version needed a run-store bump that wipes history. That part is #366, built only if the measure shows a need.
- Why "full review" in the note instead of a box on the Desk? A box needs engine and Desk changes. Your words already reach the reviewer verbatim through the note that exists today.

## Open Questions

- Is "more than half the design changed" the right point for a full review? Recommended: yes for now; tune it from the measured rounds.
- Should "full review" be the only phrase that asks for a full pass? Recommended: yes, one phrase, named in the docs.
- "Spend after" can only be measured once merged. Recommended: add it to the merged pull request and to #366, without holding the merge.
- Incremental review in the merge gate. Recommended: a follow-up task after the measure.

## Approval

- [ ] Approved: proceed to implementation
- [ ] Changes requested

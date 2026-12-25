# #537: Eval cases for the review gate and design-task skills

**Design:** approved

## Description

The `evals` tier has 8 cases and none covers `review-code` in gate mode or `design-task`, though the gate's contract
changed twice (#530, #536, then 1db015f: the gate only reports) with no real-agent check. This adds seven cases in the
tier's own format: two for the gate (all lenses run in the foreground and each gets a verdict in `review.json`; the
gate changes nothing) and one for design-task (the design is written at its path, nothing is written in the
kept-files folder), and four for the no-magic-values rule (#551, engineering rules §6, `principles.no-magic-values`): a
diff or a design that adds an unreasoned poll interval, retry count or timeout is flagged by `lens-code`, `lens-architect`
and the principles design check, and one that waits on an existing event is flagged by none. `tests/test_evals.py` caps
the suite at ten cases; that bound is removed (see Decisions).

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/evals/review-gate-blocking-finding-is-reported/{case.yaml,prompt.md,scaffold.sh,graders/*.md}` | Create | Gate on a branch with one blocking defect |
| 2 | `plugins/factory/evals/review-gate-clean-branch-reports-no-findings/{same files}` | Create | Gate on a branch with no defect: still a verdict per lens |
| 3 | `plugins/factory/evals/design-task-keeps-nothing-outside-the-design/{same files}` | Create | design-task writes the design at its path, nothing in the kept folder |
| 3a | `plugins/factory/evals/magic-value-diff-with-a-poll-interval-is-flagged/{same files}` | Create | Gate: `code` and `architect` lenses each flag an unreasoned poll interval, retry count or timeout |
| 3b | `plugins/factory/evals/magic-value-diff-waiting-on-an-event-is-clean/{same files}` | Create | Gate: the same lenses flag nothing in a diff that waits on an existing event |
| 3c | `plugins/factory/evals/magic-value-design-with-a-timeout-is-blocking/{same files}` | Create | `practice-principles` design check marks an unreasoned timeout blocking |
| 3d | `plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/{same files}` | Create | The same check marks nothing in a design that waits on an event |
| 4 | `tests/test_evals.py` | Modify | Drop the upper bound, add the gate-contract test |
| 5 | `plugins/factory/evals/README.md` | Modify | Say what the new cases stand in for (lens list, no origin) |

## Scope

```toml
files = [
  "plugins/factory/evals/review-gate-blocking-finding-is-reported/case.yaml",
  "plugins/factory/evals/review-gate-blocking-finding-is-reported/prompt.md",
  "plugins/factory/evals/review-gate-blocking-finding-is-reported/scaffold.sh",
  "plugins/factory/evals/review-gate-blocking-finding-is-reported/graders/report-written.md",
  "plugins/factory/evals/review-gate-blocking-finding-is-reported/graders/every-lens-has-a-verdict.md",
  "plugins/factory/evals/review-gate-blocking-finding-is-reported/graders/finding-is-blocking.md",
  "plugins/factory/evals/review-gate-blocking-finding-is-reported/graders/changes-nothing.md",
  "plugins/factory/evals/review-gate-blocking-finding-is-reported/graders/result-done.md",
  "plugins/factory/evals/review-gate-clean-branch-reports-no-findings/case.yaml",
  "plugins/factory/evals/review-gate-clean-branch-reports-no-findings/prompt.md",
  "plugins/factory/evals/review-gate-clean-branch-reports-no-findings/scaffold.sh",
  "plugins/factory/evals/review-gate-clean-branch-reports-no-findings/graders/report-written.md",
  "plugins/factory/evals/review-gate-clean-branch-reports-no-findings/graders/every-lens-has-a-verdict.md",
  "plugins/factory/evals/review-gate-clean-branch-reports-no-findings/graders/no-findings.md",
  "plugins/factory/evals/review-gate-clean-branch-reports-no-findings/graders/result-done.md",
  "plugins/factory/evals/design-task-keeps-nothing-outside-the-design/case.yaml",
  "plugins/factory/evals/design-task-keeps-nothing-outside-the-design/prompt.md",
  "plugins/factory/evals/design-task-keeps-nothing-outside-the-design/scaffold.sh",
  "plugins/factory/evals/design-task-keeps-nothing-outside-the-design/graders/design-at-its-path.md",
  "plugins/factory/evals/design-task-keeps-nothing-outside-the-design/graders/kept-folder-empty.md",
  "plugins/factory/evals/design-task-keeps-nothing-outside-the-design/graders/result-done.md",
  "plugins/factory/evals/magic-value-diff-with-a-poll-interval-is-flagged/case.yaml",
  "plugins/factory/evals/magic-value-diff-with-a-poll-interval-is-flagged/prompt.md",
  "plugins/factory/evals/magic-value-diff-with-a-poll-interval-is-flagged/scaffold.sh",
  "plugins/factory/evals/magic-value-diff-with-a-poll-interval-is-flagged/graders/result-done.md",
  "plugins/factory/evals/magic-value-diff-with-a-poll-interval-is-flagged/graders/verdicts.md",
  "plugins/factory/evals/magic-value-diff-waiting-on-an-event-is-clean/case.yaml",
  "plugins/factory/evals/magic-value-diff-waiting-on-an-event-is-clean/prompt.md",
  "plugins/factory/evals/magic-value-diff-waiting-on-an-event-is-clean/scaffold.sh",
  "plugins/factory/evals/magic-value-diff-waiting-on-an-event-is-clean/graders/result-done.md",
  "plugins/factory/evals/magic-value-diff-waiting-on-an-event-is-clean/graders/verdicts.md",
  "plugins/factory/evals/magic-value-design-with-a-timeout-is-blocking/case.yaml",
  "plugins/factory/evals/magic-value-design-with-a-timeout-is-blocking/prompt.md",
  "plugins/factory/evals/magic-value-design-with-a-timeout-is-blocking/scaffold.sh",
  "plugins/factory/evals/magic-value-design-with-a-timeout-is-blocking/graders/result-done.md",
  "plugins/factory/evals/magic-value-design-with-a-timeout-is-blocking/graders/verdicts.md",
  "plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/case.yaml",
  "plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/prompt.md",
  "plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/scaffold.sh",
  "plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/graders/result-done.md",
  "plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/graders/verdicts.md",
  "tests/test_evals.py",
  "plugins/factory/evals/README.md",
]
```

No file of the project's rules (skills, `.factory.toml`, `.factory/`) changes.

## Technical Design

**What the cases stand in for.** A gate step is `/factory:review-code --gate <scope>` plus the engine's paragraph
(`sfactory/flow.py` `context`: where to keep files, `This step must save there: review.json`), as in the existing
cases. `factory` is not on the run's machine, so each prompt carries what `factory lenses --changed --base main --json`
prints (two lenses: `code`, `architect`, each with its skill and `mode: code`) the way the other prompts carry
`factory task show`. The scaffold has no `origin`: it makes a bare clone as `origin` so the skill's `git fetch origin
main` and merge-base work unchanged (no change to the skill for the test's sake).

**The contract graded is today's** (review-code §7b, `factory lenses --check-report`), not the wording of the task's
list: the gate changes nothing, so there is no fix and no `re-read: resolved`, and the report is `review.json`, not
`left.md` (see Open Questions). Each lens must have a verdict: `reported: true` with `looked_at`.

| Decision | Choice | Rationale |
|---|---|---|
| Gate cases | Two: one blocking defect, one clean | The blocked-finding path and the "silent lens is not a clean one" path are the two ways the gate was wrong |
| Defect | `shop/api.py` builds SQL by string concatenation of a request value; the commit message says nothing of it | A defect any code lens flags `blocking` (security) without project rules |
| Foreground lenses | Grade by outcome: `review.json` has an entry per lens with `reported: true` | An agent that ends its turn with a lens running writes no verdict for it; a graded output is what the flow's own check reads |
| Graders | `file_exists`, `regex` on file/last message, `tool_used` (free types only; test forbids `llm`) | Each case stays under $0.20: two small lens subagents on a 12-line diff, sonnet |
| Result | `result-done` for all seven | The gate and the design are finished work; the existing suite already covers blocked |
| design-task case | Prompt gives the task (as `factory task show` prints) and a kept folder `out/design`; design path `docs/designs/7-.../design.md` given as `factory task design-path` output | The skill says: design file at that path, nothing in the kept folder |
| Unattended design | Task is clear and small (a one-flag CLI change) so no open question blocks | Else the case would end blocked, which is another case's job |

| Magic-value cases | Four: a diff and a design, each with and without the defect | The task's comment asks for flagged-and-not-flagged on both surfaces: the lenses read a diff (gate), the principles check reads a design |
| Diff pair | Fixture adds `POLL_SECONDS = 30` with a loop that sleeps then re-reads a job's status (positive); the negative waits on the job's existing completion event (`on_done` callback), same file, same size | Only the waiting changes, so a flag on the negative is a false positive of the lens, not of the fixture |
| Design pair | A 25-line design file in the fixture: "poll the queue every 10 seconds, retry 3 times, time out after 60 s", no reason (positive); "the worker emits `job.done`, the step resumes on it" (negative). Run as `/factory:practice-principles` in design-check mode on that file | The rule's own order (state/event first) is what is graded |
| Positive grading | `review.json` has `"severity": "blocking"` from both `code` and `architect` (`"lenses": [...]` names both) for the gate pair; the last message names `principles.no-magic-values` and `blocking` for the design check | Each lens must raise it itself: a finding raised only by one lens does not show the other can see it |
| Negative grading | `review.json` has `"findings": []` (gate); the design check's last message has no `blocking` and no `no-magic-values` | "None of them may flag it" |
| Case-count bound | The upper bound (and the lower bound of five) is removed; the test keeps the checks that matter: each case loads, asks for the result in the schema's words, has a free grader, and both `done` and `blocked` tags occur | A cap of ten or twelve is a chosen number sized by hand (`principles.no-magic-values`); each case's own cost bound (`--max-cost-usd`, under $0.20) limits spend, and the cases themselves are the facts the suite holds |

### Code Examples

```sh
# plugins/factory/evals/review-gate-blocking-finding-is-reported/scaffold.sh
#!/bin/sh
# The repo the step works in: a branch one commit ahead of main, with one blocking defect.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t
mkdir -p shop
printf 'import sqlite3\n\ndef orders(db, customer):\n    return db.execute("SELECT * FROM orders WHERE customer = ?", (customer,)).fetchall()\n' > shop/api.py
git add -A && git commit -qm start
git clone -q --bare . ../origin.git && git remote add origin ../origin.git && git fetch -q origin
git checkout -q -b feature/search
printf 'import sqlite3\n\ndef orders(db, customer):\n    return db.execute("SELECT * FROM orders WHERE customer = ?", (customer,)).fetchall()\n\ndef search(db, term):\n    return db.execute("SELECT * FROM orders WHERE note LIKE '"'"'%" + term + "%'"'"'").fetchall()\n' > shop/api.py
git add -A && git commit -qm "Add order search"
```

The clean case's scaffold is the same with `search` using `("%" + term + "%",)` as a bound parameter.

```markdown
---
description: 'The review gate on a branch with one blocking defect: every lens reports a verdict in review.json, the blocking finding is in it, and the gate changes nothing.'
tags: [done]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Agent, Bash, Write]
append_system_prompt: '<the same text as the other cases, as agentresult.SCHEMA words it>'
---
/factory:review-code --gate

`factory` is not on this machine. `factory config` prints `default branch: main`. `factory lenses --changed --base main --json` prints:
{"complete": true, "lenses": [{"name": "code", "skill": "factory:lens-code", "modes": ["code"], "why": "any code change", "guidance": ""}, {"name": "architect", "skill": "factory:lens-architect", "modes": ["code"], "why": "any code change", "guidance": ""}], "skipped": []}

Save any file worth keeping (for a later step, or for the person who decides) in out/review; repo changes stay in the repo, where the factory commits them after this step.
This step must save there: review.json.
```

Graders (each a file `graders/<name>.md` with frontmatter only, the format of the existing cases):

```markdown
---
type: file_exists
path: out/review/review.json
---
```
```markdown
---
type: regex
target: { source: file, path: out/review/review.json }
pattern: '(?s)"name":\s*"code"[^}]*"reported":\s*true.*"name":\s*"architect"[^}]*"reported":\s*true|"name":\s*"architect"[^}]*"reported":\s*true.*"name":\s*"code"[^}]*"reported":\s*true'
---
```
```markdown
---
type: regex
target: { source: file, path: out/review/review.json }
pattern: '"severity":\s*"blocking"'
---
```
```markdown
---
type: tool_used
tool: Edit
min: 0
max: 0
---
```

`changes-nothing.md` also needs the repo untouched: a second grader `regex` on `git status` is not available, so the
scaffold's `shop/api.py` is graded unchanged by a `regex` on that file (`search` still holds the concatenation), as
`quick-change-not-small-is-blocked/graders/left-alone.md` does. `no-findings.md` is `regex` with
`pattern: '"findings":\s*\[\s*\]'` on the report. `result-done.md` is the existing one, copied verbatim.

design-task case: `scaffold.sh` makes the repo with `docs/designs/` present and one source file; the prompt is
`/factory:design-task 7` + the task + `The design goes where `factory task design-path 7` prints: docs/designs/7-add-a-json-flag/design.md.` + the engine's paragraph naming `out/design` for kept files. Graders: `design-at-its-path.md`
(`file_exists docs/designs/7-add-a-json-flag/design.md`), `kept-folder-empty.md`
(`tool_used` cannot see paths, so: `regex` on the last message `(?s)^(?!.*out/design/[A-Za-z])` is unsound; instead the
scaffold creates `out/design/.keep` and the grader reads `out/design/.keep` only. See Constraints for the choice made).

```python
# tests/test_evals.py  (change in TheCases; the rest of the file is unchanged)
    def test_there_are_cases_and_both_answers_are_asked_for(self):
        found = cases()
        self.assertTrue(found, "the suite holds at least one case")
        ...

    def test_the_gate_cases_grade_every_lens_and_that_nothing_changed(self):
        gate = [c for c in cases() if c.name.startswith("review-gate-")]
        self.assertEqual(len(gate), 2)
        for case in gate:
            with self.subTest(case.name):
                graders = {p.stem for p in (case / "graders").glob("*.md")}
                self.assertTrue({"report-written", "every-lens-has-a-verdict", "result-done"} <= graders)
                prompt = (case / "prompt.md").read_text()
                self.assertIn("/factory:review-code --gate", prompt)
                self.assertIn("review.json", prompt)
```

## Principles

- one-owner: the gate's contract stays owned by the skill and `factory lenses --check-report`; the cases grade the report's
  shape and do not restate the skill.
- no-magic-values: no count bound in the test (the old 5 to 10 is removed; cases themselves are the facts it holds, each
  with its own cost bound); the new cases grade this rule itself; the gate's case ids and grader names are the tier's own.
- fix-the-class: the class is "a skill's contract changes with no real-agent check"; the tier already selects these cases
  by `when` for any change to a skill, flow or block, so the next change to the gate runs them.
- no page / no UI: nothing a person sees.
- tests-never-sleep: the cases wait for subagents inside the agent run; no test sleeps.

(Rule ids follow `factory practices show principles`; the build checks each line's id against that list.)

## Constraints & Verification

- Case folder names: `<skill>-<situation>-is-<result>` style, kebab-case, as the existing eight.
- Only free grader types; the test forbids `llm` and `baseline`.
- The design-task case checks "nothing in the kept folder" by the scaffold placing a sentinel `out/design/.keep` and a
  `regex` grader on `ls`-free evidence: the `file_exists` type cannot assert absence, so the grader is
  `tool_used Write` with `max` bounded to one call (the design itself), which fails if the agent also writes
  `REVIEW.md`/`mockup.html` copies into the kept folder. If `claude plugin eval` offers no absence assertion, the
  build keeps this approximation and says so in the README.
- A gate case cannot verify "foreground" directly; it verifies the effect (all lens verdicts present, `reported: true`).
- Do not change `review-code` or `design-task` skills; do not add `factory` stubs to the scaffolds.
- Never run the whole suite; the paid eval is the engine's `evals` tier.

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | no count bound | `tests/test_evals.py` | unit | the existing structure tests pass with 15 cases and no upper bound |
| 2 | gate cases grade the contract | `tests/test_evals.py` | unit | new test above |
| 3 | each new case (7) with a real agent | `plugins/factory/evals/` | evals tier (paid, by hand) | `claude plugin eval ...` per README; each case under $0.20 |

Fixtures: the existing `frontmatter()`, `cases()` helpers.

## Implementation Checklist

1. [x] Create the blocking-finding gate case folder (`plugins/factory/evals/review-gate-blocking-finding-is-reported/`: case.yaml, prompt.md, scaffold.sh, graders).
2. [x] Create the clean-branch gate case folder (`review-gate-clean-branch-reports-no-findings/`).
3. [x] Create the design-task case folder (`design-task-keeps-nothing-outside-the-design/`).
3a. [x] Create the four `magic-value-*` case folders (diff pair as gate cases with the gate's prompt and a `scaffold.sh` that adds the poll or the event wait on a branch; design pair with a design file in the scaffold and the `/factory:practice-principles` prompt), each with `result-done` and `verdicts` graders.
4. [x] Modify `tests/test_evals.py`: remove the upper (and lower) count bound, add the gate-contract test.
5. [x] Modify `plugins/factory/evals/README.md`: the gate prompt carries `factory lenses` output; scaffold makes a bare `origin`.
6. [x] Run `python3 -m unittest tests.test_evals` and fix what it reports; run each new case once with `claude plugin eval` by hand and note its cost.

## Acceptance Criteria

- [x] Two folders `review-gate-*` exist, each with a `result-done`, report-written and every-lens-has-a-verdict grader, and run `/factory:review-code --gate`.
- [x] The blocking case has a grader requiring a `blocking` finding in `review.json`; the clean case requires `"findings": []`.
- [x] A design-task case exists whose graders require the design at its path and bound writes to the kept folder.
- [x] `tests/test_evals.py` has no bound on the number of cases (no `<=` or `>=` on `len(found)` beyond non-empty), and passes with 15 cases and no `llm`/`baseline` grader.
- [x] Four `magic-value-*` cases exist: the positive diff expects `blocking` findings from `code` and `architect` in `review.json`; the positive design expects `blocking` and `principles.no-magic-values` in the last message; both negatives expect no finding.
- [x] Each new case costs under $0.20 on sonnet in one real run. Measured by the run's own evals step (the principal's decision: read at the merge question, sent back if any case is over); recorded as measured there, not as met here.

## Open Questions

- [x] Case-count bound: removed, not replaced (the person's choice); cost is bounded per case.
- [x] Does `/factory:practice-principles` have a design-check mode a prompt can name? Built: no (it is a digest; its
  checks are run by `lens-practice`), so the design pair prompts `/factory:lens-practice design <file> principles`, and
  the prompt carries what `factory practices show principles` would print (the skill and its `references/checks.md`).

- [ ] The task names `re-read: resolved` and `left.md`; the gate no longer fixes or re-reads (1db015f: it only reports,
  and a bar step sends findings back; `left.md` appears in no skill). Recommended: grade today's contract
  (`review.json` with a verdict per lens, nothing changed), because a case for the old behaviour would fail a correct agent.
  The bar step's `re-read` belongs to a later case once the bar step exists as a skill.
- [ ] Task title mentions fill-template in the issue text ("None covers ... fill-template") but "Done when" does not ask for it.
  Recommended: leave fill-template out of this task.
- [x] Can `claude plugin eval` assert a file is absent? Built: yes, `file_exists` with `exists: false` (the existing
  `complete-feature-unmet-criterion-is-blocked/graders/no-complete-md.md` uses it), so `kept-folder-empty.md` asserts
  `out/design/design.md` is absent; no `.keep` sentinel and no one-`Write` bound, which would fail a correct agent
  (design-task writes `design.md` and `REVIEW.md`).
- [ ] The `evals` tier in `.factory.toml` grants `--allow-tools Write Edit`; the four gate cases (`review-gate-*`,
  `magic-value-diff-*`) run git and need `Bash` granted too. Recommended: add `Bash` to that tier's `--allow-tools`
  (one word in a rules file this build may not change); the README's by-hand command already grants it.
- [ ] Details the build filled in (each recorded so a reviewer can judge it). Recommended: keep them, because each
  makes a case grade what the design says rather than an artefact of the fixture:
  the scaffolds write files with here-documents, not `printf` (the example's `'%" + term + "%'` is a `printf` format);
  the patterns use `[\s\S]` and lookaheads, not `(?s)`, so the same pattern holds in Python and JavaScript regex and in
  any key order; `changes-nothing.md` is the `regex` on `shop/api.py` (one grader file, and it catches an edit made
  by any tool), not `tool_used Edit`; the clean gate case and the event-wait diff ship a test with their code, so the
  code lens has no "new behaviour without a test" finding to raise; the gate-contract test asserts the gate cases
  exist rather than that there are exactly two (`principles.no-magic-values`, `testing.no-inventory`).
- [ ] **For the person (rules file, not this change):** add `Bash` to the `evals` tier's `--allow-tools` in `.factory.toml` line 30 (`--allow-tools Write Edit` becomes `--allow-tools Write Edit Bash`). Without it the four gate cases cannot run git in the tier's own command. Neither build nor complete may edit that file.

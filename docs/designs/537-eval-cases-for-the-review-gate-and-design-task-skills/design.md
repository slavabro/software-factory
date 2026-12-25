# #537: Eval cases for the review gate and design-task skills

**Design:** awaiting review

## Description

The `evals` tier has 8 cases and none covers `review-code` in gate mode or `design-task`, though the gate's contract
changed twice (#530, #536, then 1db015f: the gate only reports) with no real-agent check. This adds three cases in the
tier's own format: two for the gate (all lenses run in the foreground and each gets a verdict in `review.json`; the
gate changes nothing) and one for design-task (the design is written at its path, nothing is written in the
kept-files folder). `tests/test_evals.py` caps the suite at ten cases; the cap moves to what the suite now holds.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/evals/review-gate-blocking-finding-is-reported/{case.yaml,prompt.md,scaffold.sh,graders/*.md}` | Create | Gate on a branch with one blocking defect |
| 2 | `plugins/factory/evals/review-gate-clean-branch-reports-no-findings/{same files}` | Create | Gate on a branch with no defect: still a verdict per lens |
| 3 | `plugins/factory/evals/design-task-keeps-nothing-outside-the-design/{same files}` | Create | design-task writes the design at its path, nothing in the kept folder |
| 4 | `tests/test_evals.py` | Modify | Cap, and a test that the gate cases grade the report's contract |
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
| Result | `result-done` for all three | The gate and the design are finished work; the existing suite already covers blocked |
| design-task case | Prompt gives the task (as `factory task show` prints) and a kept folder `out/design`; design path `docs/designs/7-.../design.md` given as `factory task design-path` output | The skill says: design file at that path, nothing in the kept folder |
| Unattended design | Task is clear and small (a one-flag CLI change) so no open question blocks | Else the case would end blocked, which is another case's job |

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
    def test_there_are_five_to_twelve_cases_and_both_answers_are_asked_for(self):
        found = cases()
        self.assertTrue(5 <= len(found) <= 12, [c.name for c in found])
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
- no-magic-values: the cap in the test follows the case count the suite holds (12 = 8 + 3 + one spare is a chosen
  value; reason: the test only guards against a runaway suite, and the three new cases are all it must hold).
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
| 1 | cap and tags | `tests/test_evals.py` | unit | the existing structure tests pass with 11 cases |
| 2 | gate cases grade the contract | `tests/test_evals.py` | unit | new test above |
| 3 | each new case with a real agent | `plugins/factory/evals/` | evals tier (paid, by hand) | `claude plugin eval ...` per README; each case under $0.20 |

Fixtures: the existing `frontmatter()`, `cases()` helpers.

## Implementation Checklist

1. Create the blocking-finding gate case folder (`plugins/factory/evals/review-gate-blocking-finding-is-reported/`: case.yaml, prompt.md, scaffold.sh, graders).
2. Create the clean-branch gate case folder (`review-gate-clean-branch-reports-no-findings/`).
3. Create the design-task case folder (`design-task-keeps-nothing-outside-the-design/`).
4. Modify `tests/test_evals.py`: cap 12, add the gate-contract test.
5. Modify `plugins/factory/evals/README.md`: the gate prompt carries `factory lenses` output; scaffold makes a bare `origin`.
6. Run `python3 -m unittest tests.test_evals` and fix what it reports; run each new case once with `claude plugin eval` by hand and note its cost.

## Acceptance Criteria

- [ ] Two folders `review-gate-*` exist, each with a `result-done`, report-written and every-lens-has-a-verdict grader, and run `/factory:review-code --gate`.
- [ ] The blocking case has a grader requiring a `blocking` finding in `review.json`; the clean case requires `"findings": []`.
- [ ] A design-task case exists whose graders require the design at its path and bound writes to the kept folder.
- [ ] `tests/test_evals.py` passes with 11 cases and no `llm`/`baseline` grader.
- [ ] Each new case costs under $0.20 on sonnet in one real run (the build records the figure in its report).

## Open Questions

- [ ] The task names `re-read: resolved` and `left.md`; the gate no longer fixes or re-reads (1db015f: it only reports,
  and a bar step sends findings back; `left.md` appears in no skill). Recommended: grade today's contract
  (`review.json` with a verdict per lens, nothing changed), because a case for the old behaviour would fail a correct agent.
  The bar step's `re-read` belongs to a later case once the bar step exists as a skill.
- [ ] Task title mentions fill-template in the issue text ("None covers ... fill-template") but "Done when" does not ask for it.
  Recommended: leave fill-template out of this task.
- [ ] Can `claude plugin eval` assert a file is absent? Recommended: build checks `claude plugin eval --help`; if not, use the write-count bound above.

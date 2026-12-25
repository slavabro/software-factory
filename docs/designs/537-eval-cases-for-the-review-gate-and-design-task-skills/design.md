# #537: Eval cases for the review gate and design-task skills

**Design:** approved

## Description

The `evals` tier had 8 cases and none covered `design-task` or the no-magic-values rule (#551, engineering rules §6,
`principles.no-magic-values`). This adds three cases in the tier's own format: one for design-task (the design is written
at its path, nothing is written in the kept-files folder), and two for the principles design check, run by
`lens-practice` on the two excerpts of the principles practice's own fixture (`references/fixture.md`): the excerpt that
polls where an event exists is marked blocking, and the one that waits on the event gets no magic-value finding.
`tests/test_evals.py` capped the suite at ten cases; that bound is removed (see Decisions).

**Moved to #577** (the person's decision at the build, 2026-12-25): the four cases that need `Bash`, which the `evals`
tier in `.factory.toml` does not grant: the two review-gate cases (`/factory:review-code --gate` runs git) and the two
magic-value diff cases (gate cases too). #577's design lists `.factory.toml`, so its build can grant `Bash`; this change
leaves the tier, the README and the test agreeing on `Write Edit`.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/evals/design-task-keeps-nothing-outside-the-design/case.yaml` | Create | design-task writes the design at its path, nothing in the kept folder |
| 2 | `plugins/factory/evals/design-task-keeps-nothing-outside-the-design/prompt.md` | Create | design-task writes the design at its path, nothing in the kept folder |
| 3 | `plugins/factory/evals/design-task-keeps-nothing-outside-the-design/scaffold.sh` | Create | design-task writes the design at its path, nothing in the kept folder |
| 4 | `plugins/factory/evals/design-task-keeps-nothing-outside-the-design/graders/design-at-its-path.md` | Create | design-task writes the design at its path, nothing in the kept folder |
| 5 | `plugins/factory/evals/design-task-keeps-nothing-outside-the-design/graders/kept-folder-empty.md` | Create | design-task writes the design at its path, nothing in the kept folder |
| 6 | `plugins/factory/evals/design-task-keeps-nothing-outside-the-design/graders/result-done.md` | Create | design-task writes the design at its path, nothing in the kept folder |
| 7 | `plugins/factory/evals/magic-value-design-with-a-poll-is-blocking/case.yaml` | Create | The principles check marks the fixture's polling excerpt blocking for `principles.no-magic-values` |
| 8 | `plugins/factory/evals/magic-value-design-with-a-poll-is-blocking/prompt.md` | Create | The principles check marks the fixture's polling excerpt blocking for `principles.no-magic-values` |
| 9 | `plugins/factory/evals/magic-value-design-with-a-poll-is-blocking/scaffold.sh` | Create | The principles check marks the fixture's polling excerpt blocking for `principles.no-magic-values` |
| 10 | `plugins/factory/evals/magic-value-design-with-a-poll-is-blocking/graders/result-done.md` | Create | The principles check marks the fixture's polling excerpt blocking for `principles.no-magic-values` |
| 11 | `plugins/factory/evals/magic-value-design-with-a-poll-is-blocking/graders/verdicts.md` | Create | The principles check marks the fixture's polling excerpt blocking for `principles.no-magic-values` |
| 12 | `plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/case.yaml` | Create | The same check flags no magic value in the fixture's event excerpt, and reports |
| 13 | `plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/prompt.md` | Create | The same check flags no magic value in the fixture's event excerpt, and reports |
| 14 | `plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/scaffold.sh` | Create | The same check flags no magic value in the fixture's event excerpt, and reports |
| 15 | `plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/graders/result-done.md` | Create | The same check flags no magic value in the fixture's event excerpt, and reports |
| 16 | `plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/graders/verdicts.md` | Create | The same check flags no magic value in the fixture's event excerpt, and reports |
| 17 | `plugins/factory/evals/magic-value-design-waiting-on-an-event-is-clean/graders/lens-reported.md` | Create | The same check flags no magic value in the fixture's event excerpt, and reports |
| 18 | `tests/test_evals.py` | Modify | Drop the upper and lower count bound |
| 19 | `plugins/factory/evals/README.md` | Modify | Say what the new cases stand in for; point at the tier's command instead of repeating it |

## Technical Design

**What the cases stand in for.** A step is the skill's slash command plus the engine's paragraph (`sfactory/flow.py`
`context`: where to keep files, the files the step must make), as in the existing cases. `factory` is not on the run's
machine, so each prompt carries what `factory task show` or `factory practices show principles` would print.

| Decision | Choice | Rationale |
|---|---|---|
| design-task case | Prompt gives the task (as `factory task show` prints) and a kept folder `out/design`; design path `docs/designs/7-.../design.md` given as `factory task design-path` output | The skill says: design file at that path, nothing in the kept folder |
| Unattended design | Task is clear and small (a one-flag CLI change) so no open question blocks | Else the case would end blocked, which is another case's job |
| Graders | `file_exists`, `regex` on file/last message (free types only; the test forbids `llm`) | Each case stays under $0.20 on sonnet |
| Result | `result-done` for all three | The design and the check are finished work; the existing suite already covers blocked |
| Design pair | Run as `/factory:lens-practice design <file> principles` on a design made of one excerpt of `skills/practice-principles/references/fixture.md`: the first (a poller every 10 minutes standing in for the `run.failed` event) and the second (the case starts on the event, a resume keyed to its cause) | The fixture is the practice's own test of its rules (docs/designs/practice-rules.md, item 5); a second, hand-written fixture would drift from it |
| One source | The scaffold reads the excerpt from the fixture in the plugin, found from the scaffold's own path, and stops with the reason when it cannot | No copy of the fixture's text in the case |
| Positive grading | The last message has `[blocking]` and `principles.no-magic-values` on one line | The fixture's own expected finding |
| Negative grading | The last message has no `[blocking]` and no finding naming `no-magic-values`, and has the lens's `Looked at:` line | Grades what the case claims; an absence alone would pass a lens that never ran |
| Case-count bound | The upper bound (and the lower bound of five) is removed; the test keeps the checks that matter: each case loads, asks for the result in the schema's words, has a free grader, and both `done` and `blocked` tags occur | A cap of ten or twelve is a chosen number sized by hand (`principles.no-magic-values`); each case's own cost bound (`--max-cost-usd`, under $0.20) limits spend, and the cases themselves are the facts the suite holds |

### Code Examples

```sh
# plugins/factory/evals/magic-value-design-with-a-poll-is-blocking/scaffold.sh (the clean case reads "## Fine")
set -e
fixture="$(cd "$(dirname "$0")" && pwd)/../../skills/practice-principles/references/fixture.md"
if [ ! -f "$fixture" ]; then
  echo "scaffold: no principles fixture at $fixture" >&2
  exit 1
fi
design=docs/designs/9-resume-failed-runs/design.md
git init -q -b main .
mkdir -p "$(dirname "$design")"
printf '# #9: Resume failed runs\n\n**Design:** awaiting review\n\n' > "$design"
awk -v head='## Breaks' '
  index($0, head) == 1 { under = 1; next }
  under && /^```markdown$/ { inside = 1; next }
  inside && /^```$/ { exit }
  inside { print }
' "$fixture" >> "$design"
```

design-task case: `scaffold.sh` makes the repo with `docs/designs/` present and one source file; the prompt is
`/factory:design-task 7` + the task + `The design goes where `factory task design-path 7` prints: docs/designs/7-add-a-json-flag/design.md.` + the engine's paragraph naming `out/design` for kept files. Graders: `design-at-its-path.md`
(`file_exists docs/designs/7-add-a-json-flag/design.md`), `kept-folder-empty.md` (`file_exists` with `exists: false`
on `out/design/design.md`, see Open Questions).

```python
# tests/test_evals.py  (change in TheCases; the rest of the file is unchanged)
    def test_there_are_cases_and_both_answers_are_asked_for(self):
        found = cases()
        self.assertTrue(found, "the suite holds at least one case")
        ...
```

## Principles

- one-owner: the expected findings stay owned by the practice's fixture, which the design pair reads; the tier's command
  owns the run's flags, which the README points at.
- no-magic-values: no count bound in the test (the old 5 to 10 is removed; cases themselves are the facts it holds, each
  with its own cost bound); the new cases grade this rule itself.
- fix-the-class: the class is "a skill's contract changes with no real-agent check"; the tier already selects these cases
  by `when` for any change to a skill, flow or block, so the next change to design-task or the principles practice
  runs them.
- no page / no UI: nothing a person sees.
- tests-never-sleep: no test sleeps.

(Rule ids follow `factory practices show principles`; the build checks each line's id against that list.)

## Constraints & Verification

- Case folder names: `<skill>-<situation>-is-<result>` style, kebab-case, as the existing eight.
- Only free grader types; the test forbids `llm` and `baseline`.
- Do not change `design-task`, `lens-practice` or the practice's fixture; do not add `factory` stubs to the scaffolds.
- Never run the whole suite; the paid eval is the engine's `evals` tier.

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | no count bound | `tests/test_evals.py` | unit | the existing structure tests pass with 11 cases and no upper bound |
| 2 | each new case (3) with a real agent | `plugins/factory/evals/` | evals tier (paid, by hand) | the tier's command per README; each case under $0.20 |

Fixtures: the existing `frontmatter()`, `cases()` helpers.

## Implementation Checklist

1. [x] Create the design-task case folder (`design-task-keeps-nothing-outside-the-design/`).
2. [x] Create the two `magic-value-design-*` case folders, each with a scaffold that builds its design from the
   principles fixture's excerpt, the `/factory:lens-practice` prompt, and `result-done` and `verdicts` graders (the clean
   one also `lens-reported`).
3. [x] Modify `tests/test_evals.py`: remove the upper (and lower) count bound.
4. [x] Modify `plugins/factory/evals/README.md`: what the new cases stand in for; the tier's command is the one owner of
   the flags.
5. [x] Run `python3 -m unittest tests.test_evals` and fix what it reports; run each new case once with the tier's
   command and note its cost.

## Acceptance Criteria

- [x] A design-task case exists whose graders require the design at its path and bound writes to the kept folder.
- [x] `tests/test_evals.py` has no bound on the number of cases (no `<=` or `>=` on `len(found)` beyond non-empty), and passes with 11 cases and no `llm`/`baseline` grader.
- [x] Two `magic-value-design-*` cases exist, built from the principles fixture's excerpts: the positive expects `blocking` and `principles.no-magic-values` in the last message; the negative expects no blocking and no magic-value finding, and the lens's `Looked at:` line.
- [x] Each new case costs under $0.20 on sonnet in one real run. Measured by the run's own evals step (the principal's decision: read at the merge question, sent back if any case is over); recorded as measured there, not as met here.

The review-gate and magic-value diff criteria moved to #577 with their cases.

## Open Questions

- [x] Case-count bound: removed, not replaced (the person's choice); cost is bounded per case.
- [x] Does `/factory:practice-principles` have a design-check mode a prompt can name? Built: no (it is a digest; its
  checks are run by `lens-practice`), so the design pair prompts `/factory:lens-practice design <file> principles`, and
  the prompt carries what `factory practices show principles` would print (the skill and its `references/checks.md`).
- [x] The task names `re-read: resolved` and `left.md` for the gate: moved to #577 with the gate cases.
- [ ] Task title mentions fill-template in the issue text ("None covers ... fill-template") but "Done when" does not ask for it.
  Recommended: leave fill-template out of this task.
- [x] Can `claude plugin eval` assert a file is absent? Built: yes, `file_exists` with `exists: false` (the existing
  `complete-feature-unmet-criterion-is-blocked/graders/no-complete-md.md` uses it), so `kept-folder-empty.md` asserts
  `out/design/design.md` is absent; no `.keep` sentinel and no one-`Write` bound, which would fail a correct agent
  (design-task writes `design.md` and `REVIEW.md`).
- [x] The `evals` tier grants `--allow-tools Write Edit`, and the four gate cases need `Bash`. Decided by the person at
  the build: those four cases move to #577, whose design lists `.factory.toml`; this change keeps the three cases that
  run with `Write` and `Edit`, and the README no longer grants `Bash`.
- [x] The design pair duplicated the practice's fixture. Decided by the person at the build: build both cases from the
  fixture's own excerpts, read in `scaffold.sh`. The positive case is renamed `magic-value-design-with-a-poll-is-blocking`
  (the fixture's excerpt polls; it has no timeout).
- [ ] Details the build filled in (each recorded so a reviewer can judge it). Recommended: keep them. The scaffolds
  write files with here-documents or `awk`, not `printf` formats; the grader patterns use `[\s\S]` and lookaheads, not
  `(?s)`, so the same pattern holds in Python and JavaScript regex; each scaffold runs one command per line, so `set -e`
  stops on a failure.
- [ ] Filled in at the build's third attempt, for the review's findings. Recommended: keep them. (a) The principles
  fixture takes repo facts as given (a support flow with its `run.failed` event, its L1 list and escalation; a dispatch
  flow owning the run queue); the poll case's scaffold writes them under `docs/flows/`, and takes the excerpt's heading
  as its argument, so the clean case's scaffold runs it with `## Fine` instead of holding a second copy. (b) A real
  step has `FACTORY_RUN` set; an eval's `env` refuses any name but `EVAL_*` (code.claude.com/docs/en/plugin-evals) and
  the cases grant no `Bash`, so the three prompts say what `env` would print. The eight older cases do not; adding it
  there changes what they test, so it is left to a later change. (c) `tests/test_evals.py` runs the three hand-written
  magic-value graders on sample lens reports.
- [ ] Filled in at the build's fourth attempt, for the evals step's failure (the clean case's `verdicts` grader saw a
  blocking or magic-value finding). Recommended: keep it. The repo facts the third attempt wrote said more than the
  fixture assumes: an existing L1 operation ("retry the failed step") beside the "resume" the clean excerpt adds (a
  reuse finding), and "each once per case" against the excerpt's resume keyed to its cause (a contradiction, and a
  count). The support flow's L1 list now holds no entry, and the scaffold writes the run log the excerpt's one-owner
  answer names (it owns each failure and its cause). The README says the facts claim no more than the excerpts assume.

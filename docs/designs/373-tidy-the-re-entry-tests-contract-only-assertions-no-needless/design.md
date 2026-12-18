# #373: Tidy the re-entry tests: contract-only assertions, no needless git repo, no repeated skillcheck

**Design:** approved

## Description

`tests/test_reentry.py` (merged in #363) pins a dozen prose phrases of `review-design/SKILL.md`, so a harmless
rewording breaks the suite; it repeats the gate's own skillcheck; and one class builds a git repo for a test that
only reads a file. The fix keeps only assertions that fail when the behaviour is wrong, and deletes the rest.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | tests/test_reentry.py | Modify | Delete the prose test and the skillcheck test; B1 already asserts the contract names |

## Technical Design

What is wrong, per finding, and the smallest fix:

| Finding | Where | Fix |
|---|---|---|
| Prose pinned | `SkillsAgree.test_b2_review_design_names_the_files_and_the_safe_defaults` | Delete the test. Its contract names (`feedback.md`, `previous.md`, `changes.md`, `review-findings.md`, `full review`, `This step runs again`) are already asserted against the skill at the end of `DesignReview.test_b1_...`, which is the merged home. The rest (`Write it last`, section headings, `carried forward from attempt`, `did not end ok`, the "when they gave no words" and "includes your own edits" sentences, the report line) is how the skill explains itself to a model; no code reads it and rewording it changes no behaviour. |
| Git repo for a file read | the same test (the only one in `SkillsAgree` that reads only a file) | Goes with the deletion; no plain `TestCase` is left to write. The other two `SkillsAgree` tests drive `flow.begin` and need the `Session` repo. Its docstring is trimmed to what they prove. |
| Repeated skillcheck | `Skillcheck.test_b3_review_design_passes_skillcheck` | Delete the class and the `check_root` import. `skillcheck . --strict` is a gate step (`factory verify --list`) and covers every skill. |

Real contract, kept (each fails if the behaviour is wrong):
- B1: the four file names, `full review` and `This step runs again` must be in the skill (the flow hands these files over and the person's
  words; a renamed file the skill no longer reads breaks the loop), plus `This step runs again`.
- B2 phrase test: `implement-feature` and `design-task` quote the prompt's paragraph; the flow must still emit it.
- B2 reset test: the reset-rule phrases `design-task` quotes (`the person asked for changes`, `failed`, `rejected`,
  `Nothing sent it back`, `interrupted`) match the paragraph the flow writes.

Decision: no new test and no code change; this is deletion only, so no contract-first layer is needed.

## Constraints & Verification

- Do not touch the skills, `flow.py` or other tests. Delete only what the table says.
- The gate: `factory verify` (runs the unit suite and `skillcheck --strict`).
- Mutation check, run by hand and reverted: (a) rename `changes.md` to `diff.md` in `review-design/SKILL.md`, B1 must fail;
  (b) change `"This step runs again"` in `sfactory/flow.py`'s paragraph, the B2 phrase test and A tests must fail;
  (c) change the `design-task` skill's quoted `"rejected"`, the reset test must fail. Rewording a prose line of the
  skill (for example "Write it last") must now leave the suite green.

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | B1 (existing, kept) | tests/test_reentry.py | integration, real git | Contract names in the skill |
| 2 | B2 phrase and reset tests (kept) | tests/test_reentry.py | integration, real git | Skills quote what the flow emits |

## Implementation Checklist

1. [x] Delete `test_b2_review_design_names_the_files_and_the_safe_defaults` from `tests/test_reentry.py` and trim the `SkillsAgree` docstring.
2. [x] Delete the `Skillcheck` class and the `check_root` import from `tests/test_reentry.py`.
3. [x] Run the mutation checks of Constraints, reverting each.
4. [x] Run the project's gate and fix what it reports.

## Acceptance Criteria

- [x] `tests/test_reentry.py` has no assertion on a prose phrase of `review-design/SKILL.md` beyond the file names, `full review` and `This step runs again`.
- [x] `tests/test_reentry.py` has no `Skillcheck` class and no `check_root` import.
- [x] No test in `SkillsAgree` builds a repo it does not use.
- [x] `python3 -m unittest discover -s tests` and `skillcheck . --strict` pass; mutations (a) to (c) fail the kept tests.

## Open Questions

- [x] Merge B2 into B1? Yes: B1 already asserts the same names, so the B2 test is deleted, not merged line by line.

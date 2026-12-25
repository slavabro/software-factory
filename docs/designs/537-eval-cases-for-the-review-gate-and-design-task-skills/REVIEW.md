# Review: #537 Eval cases for the review gate and design-task skills

**What changes:** three new paid eval cases: one for design-task, and two for the no-magic-values rule, built from the principles practice's own fixture. The cap on the number of cases in `tests/test_evals.py` is removed, and the README is updated. No skill changes.

**Moved to #577 (your decision at the build):** the four cases that need `Bash`. These are the two review-gate cases and the two no-magic-values cases on a diff. The `evals` tier in `.factory.toml` grants only `Write` and `Edit`, so they could not run git there. #577's design lists `.factory.toml`, so its build can grant `Bash`. Here, the tier, the README and the test agree.

**Decide:** nothing open. The review-gate question (grade what the gate does now, not `re-read: resolved` and `left.md`) moved to #577 with its cases.

**Limits:** cost under $0.20 per case is measured by the run's evals step, not guaranteed here. The two design cases read their design from `skills/practice-principles/references/fixture.md` in the plugin. If the run cannot find that file, the case stops and names the path it looked for.

**Changed after your review:** (1) Two cases for the no-magic-values rule. They run the principles check on the fixture's two excerpts: the one that polls for failed runs must be marked blocking, and the one that waits on the `run.failed` event must get no magic-value finding. (2) The case-count bound is removed, not raised: the test now only needs the suite to be non-empty. Total new cases: three.

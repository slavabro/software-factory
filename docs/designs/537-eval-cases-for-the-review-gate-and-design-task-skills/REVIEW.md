# Review: #537 Eval cases for the review gate and design-task skills

**What changes:** three new paid eval cases (two for the review gate, one for design-task), a higher case cap in `tests/test_evals.py`, and a README note. No skill changes.

**Decide:** the task asks to check `re-read: resolved` and `left.md`, but the gate no longer fixes anything (it only reports). The design grades what the gate does now: every lens has a verdict in `review.json`, the blocking finding is in it, nothing is edited. Agree?

**Limits:** "nothing written in the kept folder" can only be approximated if the eval tool cannot assert absence. Cost under $0.20 per case is measured in the build, not guaranteed here.

**Changed after your review:** (1) four cases for the no-magic-values rule: a diff and a design that add an unreasoned poll interval, retry count or timeout (the code and architect lenses must each flag it, the principles design check must mark it blocking), and a diff and a design that wait on an existing event (nothing may flag it). (2) The case-count bound is removed, not raised; the test now only needs the suite to be non-empty. Total new cases: seven.

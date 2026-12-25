# Review: #537 Eval cases for the review gate and design-task skills

**What changes:** three new paid eval cases (two for the review gate, one for design-task), a higher case cap in `tests/test_evals.py`, and a README note. No skill changes.

**Decide:** the task asks to check `re-read: resolved` and `left.md`, but the gate no longer fixes anything (it only reports). The design grades what the gate does now: every lens has a verdict in `review.json`, the blocking finding is in it, nothing is edited. Agree?

**Limits:** "nothing written in the kept folder" can only be approximated if the eval tool cannot assert absence. Cost under $0.20 per case is measured in the build, not guaranteed here.

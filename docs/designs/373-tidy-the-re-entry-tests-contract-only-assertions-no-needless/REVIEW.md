# Review: tidy the re-entry tests (#373)

**What is wrong.** Three tests in `tests/test_reentry.py` break for no behavioural reason: one pins a dozen sentences of a skill, one repeats a check the gate already runs, and one builds a git repo it does not need.

**The fix.** Delete the sentence-pinning test (the file names it needs are already checked in B1) and the repeated skillcheck test. Nothing is added.

**Proof.** The unit suite and skillcheck stay green; a deliberately broken skill file name or flow paragraph still fails the kept tests; rewording a prose line no longer does.

**Decisions.** None needed.

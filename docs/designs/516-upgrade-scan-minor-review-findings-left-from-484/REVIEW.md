# Review: #516 Upgrade scan minor findings from #484

**What is wrong.** Two small leftovers in the requirements-file matcher: its patterns match across folders (so `requirements/sub/x.txt` counts as a requirements file and can add false dependency markers), and the upgrade scan never reads `requirements/base.txt`, where pins usually live.

**The fix.** Match one folder level at a time with the repo's own glob rule, and treat `requirements/*.txt` as pinned files the scan reads. `.in` files stay name-only. No other behaviour changes; the scan may list more dependencies in repos with a `requirements/` folder.

**Decision for you.** Read `requirements/*.txt` in the scan (recommended, closes the gap), or only fix the comment and file the gap.

**Proof.** Two unit tests (test_practices, test_sfactory). 4 files, no UI.

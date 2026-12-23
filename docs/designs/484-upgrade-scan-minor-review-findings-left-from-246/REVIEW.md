# Review: #484 Upgrade scan minor findings from #246

**What is wrong.** Four small leftovers: the rule for moving version ranges is stated for one manifest only; a second, narrower list of requirements-file names in `practices.py` ignores `requirements*.lock`; the scan lists a floor line under every pin group of a package without saying so; and the inline-pins follow-up is filed (#483) but not linked.

**The fix.** One owner for file names (`manifests.py`), one place for the range rule (playbook note, SKILL.md points to it), a comment and a test for the bounds behaviour, and the #483 link. No change to what the scan reports.

**Decision for you.** Floors stay attached to every pin group (recommended): which group a range serves cannot be known, and the rule makes the extra entry harmless. The alternative is to attach to one group, which risks missing a range that must move.

**Proof.** Two unit tests (test_practices, test_sfactory). 9 files, no UI.

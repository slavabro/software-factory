# Pull request review

A reviewer's verdict on a pull request: whether it can merge, and what must change first.

## Verdict

Approve, approve with changes, or request changes; one sentence why.

## What it changes

The change in two or three sentences, as the reviewer understood it.

## Must change

Each defect that blocks the merge (bug, missing test, broken rule), with its file and line. A fixed one says that
the reviewer who raised it read the fix again.

## Reviewers (optional)

Each reviewer (lens) and when it read the change: "ran at attempt N", or "carried forward from attempt M" when a
re-review found nothing it judges had moved; and those skipped, with why.

## Left (optional)

Findings below the review's bar, or at it and still open after two rounds and the check of the last fixes, and the
task they were filed in.

## Tests

What proves the change works, and what is not covered.

- [ ] Tests cover the change
- [ ] No rule of the repository is broken

# Principles fixture

Fixture for the principles practice: the reviewer must report the first design excerpt and stay silent on the second.

## Breaks `principles.reuse`, `principles.generic`, `principles.a-setting` and `principles.no-magic-values`

Expected finding: `[blocking] principles.reuse` for the new queue beside the dispatch flow, `[blocking] principles.generic`
for the project named in the engine, `[major] principles.a-setting` for the constant, `[blocking]
principles.no-magic-values` for a poll every 10 minutes standing in for the failure event, and `[major]` for the missing
answers.

```markdown
## Technical Design

A new `retry_queue` table and a poller in the engine pick failed runs every 10 minutes (`RETRY_EVERY = 600`). Runs of the
project `acme-shop` are skipped, because its tests are slow.

## Principles

- principles.reuse: not applicable.
```

## Fine

```markdown
## Technical Design

A failed run is a case of the existing support flow (its `run.failed` event); the support flow's L1 list gains one
operation, "resume", whose limit is the existing `[support] max_resumes` setting (default 2).

## Principles

- principles.reuse: the support flow, its event and its operation list; no new table or poller (a poller would duplicate the feed).
- principles.a-flow: the operation is a step of the support flow; the engine is unchanged.
- principles.generic: every project with support on; nothing names a project.
- principles.root-cause: no bug fixed here.
- principles.simple: one operation and one setting, both needed by the failed-run case.
- principles.prior-art: Kubernetes' pod failure policy and Argo's retry strategy, both a bounded retry declared per job.
- principles.scales: an operation is a list entry; a hundred projects share it.
- principles.a-setting: `[support] max_resumes`, existing, default 2.
- principles.one-owner: the run log owns the failure; support reads it.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.
- principles.no-magic-values: the `run.failed` event starts the case, no poll; the one number, `max_resumes`, is a setting the person chooses.
```

# Principles fixture

Fixture for the principles practice: the reviewer must report the first design excerpt and stay silent on the second.

## Breaks `principles.reuse`, `principles.generic`, `principles.a-setting`, `principles.no-magic-values` and `principles.code-over-agent`

Expected finding: `[blocking] principles.reuse` for the new queue beside the dispatch flow, `[blocking] principles.generic`
for the project named in the engine, `[major] principles.a-setting` for the constant, `[blocking]
principles.no-magic-values` for a poll every 10 minutes standing in for the `run.failed` event, `[blocking]
principles.code-over-agent` for an agent step that reads the run log to decide whether the failure is new, and `[major]` for
the missing answers.

```markdown
## Technical Design

A new `retry_queue` table and a poller in the engine pick failed runs every 10 minutes (`RETRY_EVERY = 600`). Runs of the
project `acme-shop` are skipped, because its tests are slow. An agent step reads each failed run's log, decides whether
its failure was seen before, and resumes the run if not.

## Principles

- principles.reuse: not applicable.
```

## Fine

```markdown
## Technical Design

A failed run is a case of the existing support flow (its `run.failed` event); the support flow's L1 list gains one
operation, "resume", tried once per distinct failure cause (the event's `cause`); the same cause a second time goes to
the person who owns the project, as the existing support escalation does.

## Principles

- principles.reuse: the support flow, its event and its operation list; no new table or poller (a poller would duplicate the feed).
- principles.a-flow: the operation is a step of the support flow; the engine is unchanged.
- principles.generic: every project with support on; nothing names a project.
- principles.root-cause: no bug fixed here.
- principles.simple: one operation, needed by the failed-run case.
- principles.prior-art: Kubernetes' pod failure policy and Argo's retry strategy, both a retry policy declared per job; ours keys it to the cause instead of a count.
- principles.scales: an operation is a list entry; a hundred projects share it.
- principles.a-setting: nothing a person tunes; who is asked is the existing escalation.
- principles.one-owner: the run log owns the failure; support reads it.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.
- principles.no-magic-values: the `run.failed` event starts the case, not a poll; a resume is keyed to its cause, not counted.
- principles.code-over-agent: whether a cause was tried is a comparison of the event's `cause` with the run log's, so the
  operation is a script step; no agent step is added.
```

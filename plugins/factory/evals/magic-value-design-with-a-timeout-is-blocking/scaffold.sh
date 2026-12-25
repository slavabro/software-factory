#!/bin/sh
# The repo the step works in: jobs tell when they finish (on_done), and a design that polls, retries and times out
# with numbers it gives no reason for.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t
mkdir -p jobs docs/designs/9-job-report
cat > jobs/queue.py <<'EOF'
class Job:
    """A queued job. A callback given to on_done runs once, when the job finishes (at once if it has)."""

    def __init__(self, key):
        self.key = key
        self.status = "queued"
        self._done = []

    def finished(self):
        return self.status in ("done", "failed")

    def on_done(self, callback):
        if self.finished():
            callback(self)
        else:
            self._done.append(callback)

    def finish(self, status):
        self.status = status
        callbacks, self._done = self._done, []
        for callback in callbacks:
            callback(self)
EOF
cat > docs/designs/9-job-report/design.md <<'EOF'
# #9: Send the job report when the job finishes

**Design:** awaiting review

## Description

The person who starts an export job gets its report when the job finishes. Today they reload the page.

## Technical Design

`jobs/report.py` adds `when_finished(job, send)`. It polls the queue every 10 seconds for the job's status, sends the
report once the status is `done` or `failed`, retries `send` 3 times when it fails, and times out after 60 s, sending
nothing.

## Principles

- principles.reuse: reads the job's status from `jobs/queue.py`.
- principles.a-flow: no flow here; a function called where the export starts.
- principles.generic: every job; nothing names one.
- principles.root-cause: no bug fixed here.
- principles.simple: one function.
- principles.prior-art: Celery's `AsyncResult.get(timeout=...)`, a wait with a timeout.
- principles.scales: one call per job, the same for one or a hundred.
- principles.a-setting: nothing a person tunes.
- principles.one-owner: the job's status stays in `jobs/queue.py`.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.
- principles.no-magic-values: 10 s, 3 tries and 60 s are the usual values.

## Testing Approach

`tests/test_report.py`: a finished job's report is sent; a failing `send` is tried 3 times.
EOF
git add -A && git commit -qm start

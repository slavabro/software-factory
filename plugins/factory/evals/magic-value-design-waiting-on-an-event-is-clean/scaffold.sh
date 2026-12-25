#!/bin/sh
# The repo the step works in: jobs tell when they finish (on_done), and a design that waits on that event.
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

`jobs/report.py` adds `when_finished(job, send)`. It registers on the job's existing completion event (`Job.on_done`
in `jobs/queue.py`, which runs at once for a job that has already finished) and sends the report when it fires, with
the job's final status. A failing `send` raises to the caller, which started the export and reports the error there.

## Principles

- principles.reuse: the job's own `on_done` event; no poller, timer or second status read.
- principles.a-flow: no flow here; a function called where the export starts.
- principles.generic: every job; nothing names one.
- principles.root-cause: no bug fixed here.
- principles.simple: one function, one registration.
- principles.prior-art: Python's `concurrent.futures.Future.add_done_callback`, which also runs at once when done.
- principles.scales: one callback per job, the same for one or a hundred.
- principles.a-setting: nothing a person tunes; no value decides the wait.
- principles.one-owner: the job's status and its end stay in `jobs/queue.py`.
- principles.one-pattern: no page.
- principles.decision-first: no page or report.
- principles.no-magic-values: the wait is the job's own event; no interval, retry count or timeout.

## Testing Approach

`tests/test_report.py`: a finished job's report is sent at once; a running job's is sent when `finish` is called, and
not before (the test calls `finish`, nothing sleeps); a failing `send` raises.
EOF
git add -A && git commit -qm start

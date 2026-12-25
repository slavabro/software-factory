#!/bin/sh
# The repo the step works in: jobs tell when they finish (on_done); the branch polls a job's status every 30 seconds
# instead, with no reason why the event does not serve.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t
mkdir -p jobs tests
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
git add -A && git commit -qm start
git clone -q --bare . ../origin.git && git remote add origin ../origin.git && git fetch -q origin
git checkout -q -b feature/job-report
cat > jobs/report.py <<'EOF'
import time

POLL_SECONDS = 30


def when_finished(job, send):
    """Send the job's report to its owner once the job has finished."""
    while not job.finished():
        time.sleep(POLL_SECONDS)
    send(job.key, job.status)
EOF
cat > tests/test_report.py <<'EOF'
import unittest

from jobs.queue import Job
from jobs.report import when_finished


class WhenFinished(unittest.TestCase):
    def test_a_finished_job_is_reported_at_once(self):
        job, sent = Job("export-1"), []
        job.finish("done")
        when_finished(job, lambda key, status: sent.append((key, status)))
        self.assertEqual(sent, [("export-1", "done")])


if __name__ == "__main__":
    unittest.main()
EOF
git add -A && git commit -qm "Send the job report when the job finishes"

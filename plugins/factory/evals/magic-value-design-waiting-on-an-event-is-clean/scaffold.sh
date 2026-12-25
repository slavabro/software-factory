#!/bin/sh
# The repo the step works in: the same repo as the poll case's, with the design made of the principles fixture's
# second excerpt (a failed run starts on its run.failed event, resumed once per cause). That scaffold owns the repo
# the fixture assumes and how an excerpt is read; this runs it with the excerpt's heading.
set -e
exec sh "$(cd "$(dirname "$0")" && pwd)/../magic-value-design-with-a-poll-is-blocking/scaffold.sh" '## Fine'

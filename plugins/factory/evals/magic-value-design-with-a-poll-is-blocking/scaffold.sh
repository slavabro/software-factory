#!/bin/sh
# The repo the step works in: the repo the principles practice's own fixture assumes
# (skills/practice-principles/references/fixture.md), and one design made of one of its excerpts. The excerpt is the
# block under the fixture heading that starts with $1: "## Breaks" by default (a poller every 10 minutes standing in
# for the run.failed event); the clean case passes "## Fine" (a failed run starts on its run.failed event).
# The fixture is the one source of the excerpts: this reads it from the plugin, found from this script's own path,
# and stops when it cannot.
# The repo facts both excerpts take as given, and which a reviewer checks them against, are written here, worded as
# the fixture words them: the support flow with its run.failed event (its cause), its L1 operation list and its
# escalation to the project's owner; the run log, which owns each failure and its cause; and the dispatch flow, which
# owns the queue of runs to start. They say no more than the excerpts assume: an existing operation like the one the
# clean excerpt adds, or a count on L1, would be a finding against it.
set -e
head="${1:-## Breaks}"
fixture="$(cd "$(dirname "$0")" && pwd)/../../skills/practice-principles/references/fixture.md"
if [ ! -f "$fixture" ]; then
  echo "scaffold: no principles fixture at $fixture" >&2
  exit 1
fi
design=docs/designs/9-resume-failed-runs/design.md
git init -q -b main .
git config user.email t@example.com
git config user.name t
mkdir -p docs/flows "$(dirname "$design")"
cat > docs/flows/support.md <<'EOF'
# The support flow

Every project with support on runs it. It starts on the `run.failed` event: one case per failed run, and the event
carries the failure's `cause`.

L1 operations: a list, one entry per operation, tried in order on a case. It holds none yet.

Escalation: a case L1 does not resolve goes to the person who owns the project.
EOF
cat > docs/flows/run-log.md <<'EOF'
# The run log

It owns every run's record: its steps and, for a failed run, the failure and its `cause`. Every flow reads a run's
failures from it.
EOF
cat > docs/flows/dispatch.md <<'EOF'
# The dispatch flow

It owns the queue of runs waiting to start, for every project, and starts each in turn. Every run starts through it.
EOF
printf '# #9: Resume failed runs\n\n**Design:** awaiting review\n\n' > "$design"
# the lines of the first ```markdown block under the fixture's heading that starts with $head
awk -v head="$head" '
  index($0, head) == 1 { under = 1; next }
  under && /^```markdown$/ { inside = 1; next }
  inside && /^```$/ { exit }
  inside { print }
' "$fixture" >> "$design"
if ! grep -q '^## Technical Design' "$design"; then
  echo "scaffold: no excerpt under $head in $fixture" >&2
  exit 1
fi
git add -A
git commit -qm start

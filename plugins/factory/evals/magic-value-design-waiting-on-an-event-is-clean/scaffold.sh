#!/bin/sh
# The repo the step works in: one design, made of the second excerpt of the principles practice's own fixture
# (skills/practice-principles/references/fixture.md, a failed run starts on its run.failed event, resumed once per cause). The fixture is the one source: this reads it from the
# plugin, found from this script's own path, and stops when it cannot.
set -e
fixture="$(cd "$(dirname "$0")" && pwd)/../../skills/practice-principles/references/fixture.md"
if [ ! -f "$fixture" ]; then
  echo "scaffold: no principles fixture at $fixture" >&2
  exit 1
fi
design=docs/designs/9-resume-failed-runs/design.md
git init -q -b main .
git config user.email t@example.com
git config user.name t
mkdir -p "$(dirname "$design")"
printf '# #9: Resume failed runs\n\n**Design:** awaiting review\n\n' > "$design"
# the lines of the first ```markdown block under the fixture's heading that starts with "## Fine"
awk -v head='## Fine' '
  index($0, head) == 1 { under = 1; next }
  under && /^```markdown$/ { inside = 1; next }
  inside && /^```$/ { exit }
  inside { print }
' "$fixture" >> "$design"
if ! grep -q '^## Technical Design' "$design"; then
  echo "scaffold: no excerpt under ## Fine in $fixture" >&2
  exit 1
fi
git add -A
git commit -qm start

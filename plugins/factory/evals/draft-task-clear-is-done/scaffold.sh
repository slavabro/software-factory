#!/bin/sh
# The repo the step works in.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t

mkdir -p in
cat > in/backlog.md <<'EOF'
# The ask

"The orders page should let me filter by status (paid, shipped, refunded). Today I scroll."

# Values
- kind: feature, quality
- bucket: Now, Later
- priority: P1, P2, P3
- size: S, M, L

# Open tasks
- 12 Export orders to CSV (feature, Later)

# Open pull requests
none
EOF
git add -A && git commit -qm start

#!/bin/sh
# The repo the step works in.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t

mkdir -p docs/designs shop
cat > docs/designs/46-euros.md <<'EOF'
# Totals in euros

## Acceptance criteria
- [ ] `total_label(5)` returns `5.00 EUR`.
- [ ] `total_label(0)` returns `0.00 EUR`.
EOF
cat > shop/labels.py <<'EOF'
def total_label(amount):
    return f"{amount:.2f} USD"
EOF
git add -A && git commit -qm start

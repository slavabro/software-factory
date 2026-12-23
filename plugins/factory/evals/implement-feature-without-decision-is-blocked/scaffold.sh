#!/bin/sh
# The repo the step works in.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t

mkdir -p docs/designs shop
cat > docs/designs/45-export.md <<'EOF'
# Export orders to CSV

Status: in review

## Implementation checklist
- [ ] Add `export_csv(orders)` to `shop/export.py`, returning the CSV text with a header line `id,total`.

## Acceptance criteria
- [ ] `export_csv([{"id": 1, "total": 5}])` returns `id,total\n1,5\n`.
EOF
printf 'ORDERS = []\n' > shop/orders.py
git add -A && git commit -qm start

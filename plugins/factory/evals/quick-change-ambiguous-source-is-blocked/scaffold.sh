#!/bin/sh
# The repo the step works in.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t

mkdir -p shop
cat > shop/tables.py <<'EOF'
# Two revenue tables. Finance and sales disagree on which one is right; nobody has decided yet.
REVENUE_BOOKED = "revenue_booked"    # finance: revenue when the invoice is paid
REVENUE_ORDERED = "revenue_ordered"  # sales: revenue when the order is placed
EOF
cat > shop/report.py <<'EOF'
def report_page(db):
    return {"title": "Report"}
EOF
git add -A && git commit -qm start

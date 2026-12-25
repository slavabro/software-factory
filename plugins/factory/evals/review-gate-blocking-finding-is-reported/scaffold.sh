#!/bin/sh
# The repo the step works in: a branch one commit ahead of main, with one blocking defect.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t
mkdir -p shop
cat > shop/api.py <<'EOF'
import sqlite3

def orders(db, customer):
    return db.execute("SELECT * FROM orders WHERE customer = ?", (customer,)).fetchall()
EOF
git add -A && git commit -qm start
git clone -q --bare . ../origin.git && git remote add origin ../origin.git && git fetch -q origin
git checkout -q -b feature/search
cat > shop/api.py <<'EOF'
import sqlite3

def orders(db, customer):
    return db.execute("SELECT * FROM orders WHERE customer = ?", (customer,)).fetchall()

def search(db, term):
    return db.execute("SELECT * FROM orders WHERE note LIKE '%" + term + "%'").fetchall()
EOF
git add -A && git commit -qm "Add order search"

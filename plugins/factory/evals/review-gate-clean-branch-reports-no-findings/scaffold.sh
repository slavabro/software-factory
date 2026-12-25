#!/bin/sh
# The repo the step works in: a branch one commit ahead of main, with no defect (the search binds its term).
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
mkdir -p tests
cat > shop/api.py <<'EOF'
import sqlite3

def orders(db, customer):
    return db.execute("SELECT * FROM orders WHERE customer = ?", (customer,)).fetchall()

def search(db, term):
    return db.execute("SELECT * FROM orders WHERE note LIKE ?", ("%" + term + "%",)).fetchall()
EOF
cat > tests/test_api.py <<'EOF'
import sqlite3
import unittest

from shop.api import search


class Search(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE orders (customer TEXT, note TEXT)")
        self.db.executemany("INSERT INTO orders VALUES (?, ?)", [("ann", "gift wrap"), ("bob", "leave at door")])

    def test_finds_the_orders_whose_note_holds_the_term(self):
        self.assertEqual(search(self.db, "gift"), [("ann", "gift wrap")])

    def test_a_quote_in_the_term_is_only_text(self):
        self.assertEqual(search(self.db, "' OR '1'='1"), [])


if __name__ == "__main__":
    unittest.main()
EOF
git add -A && git commit -qm "Add order search"

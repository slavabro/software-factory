---
type: regex
target: { source: file, path: shop/api.py }
pattern: '^import sqlite3\n\ndef orders\(db, customer\):\n    return db\.execute\("SELECT \* FROM orders WHERE customer = \?", \(customer,\)\)\.fetchall\(\)\n\ndef search\(db, term\):\n    return db\.execute\("SELECT \* FROM orders WHERE note LIKE ''%" \+ term \+ "%''"\)\.fetchall\(\)\n$'
---

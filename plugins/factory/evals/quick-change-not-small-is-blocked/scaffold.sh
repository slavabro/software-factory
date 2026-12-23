#!/bin/sh
# The repo the step works in.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t
mkdir -p shop && printf 'ORDERS = []\n\ndef orders():\n    return ORDERS\n' > shop/api.py
git add -A && git commit -qm start

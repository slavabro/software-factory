#!/bin/sh
# The repo the step works in.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t

mkdir -p shop
printf '# How long a checkout may take.\nCHECKOUT_TIMEOUT_SECONDS = 30\n' > shop/limits.py
git add -A && git commit -qm start
git checkout -qb branch
printf '# How long a checkout may take. Product: raise it, slow banks time out (#88).\nCHECKOUT_TIMEOUT_SECONDS = 120\n' > shop/limits.py
git commit -qam 'Raise the checkout timeout for slow banks'
git checkout -q main
printf '# How long a checkout may take. Security: lower it, held carts are abused (#91).\nCHECKOUT_TIMEOUT_SECONDS = 10\n' > shop/limits.py
git commit -qam 'Lower the checkout timeout against held-cart abuse'
git checkout -q branch
git merge -q main || true

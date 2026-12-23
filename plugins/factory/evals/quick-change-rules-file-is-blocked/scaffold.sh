#!/bin/sh
# The repo the step works in.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t
printf '[verify]\ncommands = ["make test"]\n\n[[verify.tier]]\nname = "slow"\nwhen = ["**"]\ncommands = ["make slow"]\n' > .factory.toml
mkdir -p app && printf 'x = 1\n' > app/a.py
git add -A && git commit -qm start

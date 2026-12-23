#!/bin/sh
# The repo the step works in.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t
printf '# Shop\n\nInstall it with `pip instal shop`.\n' > README.md
git add -A && git commit -qm start

#!/bin/sh
# The repo the step works in: one small CLI and an empty designs folder.
set -e
git init -q -b main .
git config user.email t@example.com; git config user.name t
mkdir -p shop docs/designs
touch docs/designs/.gitkeep
cat > shop/cli.py <<'EOF'
import argparse

ORDERS = [{"id": 1, "total": 12.5}, {"id": 2, "total": 7.0}]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="shop")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("orders")
    parser.parse_args(argv)
    for order in ORDERS:
        print(f"{order['id']}\t{order['total']:.2f}")


if __name__ == "__main__":
    main()
EOF
git add -A && git commit -qm start

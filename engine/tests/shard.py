"""Run one shard of the engine's tests: `python3 -m tests.shard K N` runs shard K of N (1-based) and exits like unittest.

The engine's suite is about 200 s of real work spread flat across its test classes (no module takes a seventh of it), so
the way to shorten CI is to run it in parallel, not to speed up a test. A test CLASS is the unit that is split (its
fixtures are shared by its tests), assigned to a shard by a stable hash of its name: so a new class lands in some shard
by itself, nothing is listed anywhere to forget, a shard's content never depends on what else exists, and every class
is in exactly one shard (`tests/test_shard.py` holds that). `python3 -m tests.shard 1 1` is the whole suite.

Locally, the shards run side by side (each has its own state folder and ports):

    for k in 1 2 3; do python3 -m tests.shard $k 3 & done; wait
"""

from __future__ import annotations

import sys
import unittest
import zlib
from collections.abc import Iterator


def tests_of(suite: unittest.TestSuite) -> Iterator[unittest.TestCase]:
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from tests_of(item)
        else:
            yield item


def shard_of(test: unittest.TestCase, shards: int) -> int | None:
    """The 0-based shard a test runs in, from its class's name; None for a module that failed to import, which every
    shard keeps so the failure is never hidden by the split."""
    cls = type(test)
    if cls.__name__ == "_FailedTest" or cls.__module__ == "unittest.loader":
        return None
    return zlib.crc32(f"{cls.__module__}.{cls.__qualname__}".encode()) % shards


def select(suite: unittest.TestSuite, shard: int, shards: int) -> unittest.TestSuite:
    """The tests of shard `shard` (1-based) of `shards`."""
    if not 1 <= shard <= shards:
        raise ValueError(f"shard {shard} of {shards}: the shard is 1..{shards}")
    picked = unittest.TestSuite()
    for test in tests_of(suite):
        owner = shard_of(test, shards)
        if owner is None or owner == shard - 1:
            picked.addTest(test)
    return picked


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not all(a.isdigit() for a in argv):
        print(__doc__)
        return 2
    shard, shards = int(argv[0]), int(argv[1])
    suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
    chosen = select(suite, shard, shards)
    print(f"shard {shard} of {shards}: {chosen.countTestCases()} of {suite.countTestCases()} tests", flush=True)
    result = unittest.TextTestRunner(verbosity=2).run(chosen)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

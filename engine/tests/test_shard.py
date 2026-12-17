"""The shards (tests/shard.py) together are the whole suite, each test class in exactly one, whatever the number of shards."""

from __future__ import annotations

import unittest

from tests import shard


def every_test() -> list[unittest.TestCase]:
    return list(shard.tests_of(unittest.defaultTestLoader.discover("tests", top_level_dir=".")))


class ShardTest(unittest.TestCase):
    def test_every_test_runs_in_exactly_one_shard_for_any_number_of_shards(self):
        suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
        everything = sorted(t.id() for t in shard.tests_of(suite))
        self.assertGreater(len(everything), 100)
        for shards in (1, 2, 3, 5):
            ran = [t.id() for k in range(1, shards + 1) for t in shard.tests_of(shard.select(suite, k, shards))]
            self.assertEqual(sorted(ran), everything, f"{shards} shards must run each test once")

    def test_a_class_is_never_split_so_its_fixtures_are_shared_by_its_tests(self):
        suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
        where: dict[str, set[int]] = {}
        for k in (1, 2, 3):
            for t in shard.tests_of(shard.select(suite, k, 3)):
                where.setdefault(f"{type(t).__module__}.{type(t).__qualname__}", set()).add(k)
        self.assertEqual({c for c, ks in where.items() if len(ks) > 1}, set())

    def test_the_split_is_stable_and_leaves_no_shard_empty_or_far_ahead_of_the_others(self):
        suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
        sizes = [shard.select(suite, k, 3).countTestCases() for k in (1, 2, 3)]
        self.assertEqual(sizes, [shard.select(suite, k, 3).countTestCases() for k in (1, 2, 3)])  # same each time
        self.assertGreater(min(sizes), sum(sizes) / 3 / 2)  # none under half its fair share: the split is worth having

    def test_a_shard_that_does_not_exist_is_refused(self):
        suite = unittest.TestSuite()
        for k, n in ((0, 3), (4, 3)):
            with self.assertRaises(ValueError):
                shard.select(suite, k, n)

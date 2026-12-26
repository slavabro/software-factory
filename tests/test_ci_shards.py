"""The planner (sfactory/ci/shards.py): the properties every split must have, over generated suites, not hand-picked ones."""

import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))

from sfactory.ci import shards  # noqa: E402


def suites(cases: int = 300):
    """Suites of 0..120 units with timings that are flat, skewed (a few heavy units) or partly missing: from a fixed seed."""
    rng = random.Random(20261217)
    for _ in range(cases):
        n = rng.randint(0, 120)
        units = [f"mod{rng.randint(0, 30)}.Class{i}" for i in range(n)]
        shape = rng.choice(("flat", "skewed", "partial"))
        timings = {}
        for u in units:
            if shape == "partial" and rng.random() < 0.3:
                continue  # a new unit: no timing yet
            timings[u] = rng.uniform(0.5, 2.0) if shape == "flat" else rng.paretovariate(1.5) * 0.3
        yield units, timings, rng.randint(1, 9)


class AssignTest(unittest.TestCase):
    def test_every_unit_is_in_exactly_one_shard_for_any_suite_and_count(self):
        for units, timings, count in suites():
            plan = shards.assign(shards.estimate(units, timings), count)
            ran = [u for s in plan.shards for u in s]
            self.assertEqual(sorted(ran), sorted(set(units)))  # none dropped, none twice
            self.assertEqual(plan.count, count)

    def test_the_slowest_shard_takes_at_most_the_fair_share_plus_the_largest_unit(self):
        for units, timings, count in suites():
            est = shards.estimate(units, timings)
            plan = shards.assign(est, count)
            bound = sum(est.values()) / count + max(est.values(), default=0.0)
            self.assertLessEqual(plan.makespan, bound + 1e-9)  # the bound of any list schedule

    def test_the_same_inputs_give_the_same_plan_whatever_order_the_units_come_in(self):
        rng = random.Random(7)
        for units, timings, count in suites(60):
            a = shards.assign(shards.estimate(units, timings), count)
            shuffled = list(units)
            rng.shuffle(shuffled)
            self.assertEqual(shards.assign(shards.estimate(shuffled, timings), count), a)  # every shard sees one plan

    def test_a_shard_computes_its_own_share_and_the_shares_are_the_plan(self):
        for units, timings, count in suites(60):
            mine = [shards.share(units, timings, k, count) for k in range(1, count + 1)]
            self.assertEqual(tuple(mine), shards.assign(shards.estimate(units, timings), count).shards)

    def test_a_suite_that_splits_perfectly_is_split_within_the_guaranteed_four_thirds(self):
        # Planted optimum: `count` bins each of exactly T seconds, cut into random units. The best possible slowest shard is T,
        # and longest-first guarantees (4/3 - 1/(3 count)) * T: a split by count, by hash or round robin has no such bound.
        rng = random.Random(99)
        for _ in range(300):
            count, total = rng.randint(2, 8), 100.0
            seconds: dict[str, float] = {}
            for shard in range(count):
                left = total
                for part in range(rng.randint(2, 14)):
                    take = left if part == 13 else rng.uniform(0.02, 0.6) * left
                    seconds[f"s{shard}.u{part}"] = take
                    left -= take
                seconds[f"s{shard}.rest"] = left
            plan = shards.assign(seconds, count)
            self.assertLessEqual(plan.makespan, (4 / 3 - 1 / (3 * count)) * total + 1e-6, (count, plan.seconds))

    def test_a_known_hard_case_is_balanced_to_the_best_possible(self):
        # 6+3+3 and 5+4+3: two shards of 12. Round robin in size order gives 13.
        plan = shards.assign({"a": 6, "b": 5, "c": 4, "d": 3, "e": 3, "f": 3}, 2)
        self.assertEqual(sorted(plan.seconds), [12.0, 12.0])

    def test_heavy_units_are_spread_not_piled_up(self):
        seconds = {f"heavy{i}": 100.0 for i in range(4)} | {f"light{i}": 1.0 for i in range(40)}
        plan = shards.assign(seconds, 4)
        self.assertEqual([sum(1 for u in s if u.startswith("heavy")) for s in plan.shards], [1, 1, 1, 1])
        self.assertLess(plan.makespan - min(plan.seconds), 2.0)  # and the lights even them out

    def test_a_shard_that_does_not_exist_is_refused(self):
        for shard, count in ((0, 3), (4, 3), (1, 0)):
            with self.assertRaises(ValueError):
                shards.share(["a"], {}, shard, count)


class EstimateTest(unittest.TestCase):
    def test_a_new_unit_is_a_median_unit_and_a_removed_one_is_forgotten(self):
        got = shards.estimate(["a", "b", "c", "new"], {"a": 1.0, "b": 3.0, "c": 5.0, "gone": 99.0})
        self.assertEqual(got, {"a": 1.0, "b": 3.0, "c": 5.0, "new": 3.0})

    def test_with_nothing_known_every_unit_counts_the_same(self):
        got = shards.estimate(["a", "b", "c", "d"], {})
        self.assertEqual(len(set(got.values())), 1)  # one weight each, whatever it is
        self.assertEqual(shards.assign(got, 2).shards, (("a", "c"), ("b", "d")))  # so they are dealt evenly

    def test_a_unit_is_only_in_the_answer_once(self):
        self.assertEqual(sorted(shards.estimate(["a", "a", "b"], {})), ["a", "b"])


class CountTest(unittest.TestCase):
    def test_the_count_follows_the_budget_and_stays_inside_one_and_the_ceiling(self):
        self.assertEqual(shards.count_for(200, 90, 6), 3)  # ceil(200 / 90)
        self.assertEqual(shards.count_for(90, 90, 6), 1)
        self.assertEqual(shards.count_for(0.5, 90, 6), 1)  # never none
        self.assertEqual(shards.count_for(10_000, 90, 6), 6)  # never past what a shard's setup makes worth it
        for total in (1, 90, 91, 500, 5000):
            n = shards.count_for(total, 90, 6)
            self.assertTrue(1 <= n <= 6)
            if n < 6:
                self.assertLessEqual(total / n, 90)  # under the ceiling, each shard is within the budget

    def test_the_first_run_of_a_suite_has_no_timings_and_takes_the_ceiling(self):
        self.assertEqual(shards.shard_count({}, 90, 4), 4)
        self.assertEqual(shards.shard_count({"a": 0.0}, 90, 4), 4)  # nothing measured is nothing known
        self.assertEqual(shards.shard_count({"a": 100.0, "b": 100.0}, 90, 4), 3)

    def test_a_budget_or_ceiling_that_makes_no_sense_is_refused(self):
        for budget, ceiling in ((0, 3), (-1, 3), (90, 0)):
            with self.assertRaises(ValueError):
                shards.count_for(100, budget, ceiling)

    def test_a_suite_with_timings_for_some_units_only_counts_what_is_known(self):
        self.assertIsNone(shards.known_total(["a", "b"], {}))
        self.assertEqual(shards.known_total(["a", "b"], {"a": 2.0, "z": 9.0}), 2.0)


if __name__ == "__main__":
    unittest.main()

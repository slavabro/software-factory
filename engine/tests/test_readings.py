"""Readings: every live value with its source and its age, shown the one way (engine/readings.py, ui.reading)."""

from __future__ import annotations

import re
import threading
import time
import unittest
from dataclasses import replace
from typing import Any
from unittest import mock

from engine.desk import pages
from engine import readings as readings_mod
from engine.readings import READERS, Kept, Reader, Reading, Readings, Stamped, Unanswered, every
from engine.factory import atonce, ui


class ReadingsTest(unittest.TestCase):
    def test_every_reader_says_its_source_and_how_fresh_it_is_and_stale_is_past_that_and_the_bound(self):
        """Stale is no number of its own: a reading whose refresh has not come back within the liveness bound after
        its fresh window is failing or slow (engine.toml `heartbeat_timeout_seconds`)."""
        for kind, r in READERS.items():
            self.assertTrue(r.source, kind)
            self.assertEqual(r.stale, r.fresh + r.bound, kind)
        readings = Readings(readers={"t": Reader("t", "a source", fresh=60)})
        readings.tune({"t": {"fresh_seconds": 5}}, bound=7)
        [row] = readings.overview()
        self.assertEqual((row["fresh_seconds"], row["stale_seconds"]), (5, 12))  # what every face shows

    def test_a_local_reading_is_read_again_after_the_factorys_own_write_and_after_its_window(self):
        readings, n = Readings(readers={"t": Reader("t", "the run log", fresh=60, local=True)}, background=False), {"v": 1}
        self.assertEqual(readings.get("t", "k", lambda: n["v"]).value, 1)
        n["v"] = 2
        self.assertEqual(readings.get("t", "k", lambda: n["v"]).value, 1)  # within its window, nothing said: kept
        readings.changed()  # the factory's own write (a person's action, an agent's call)
        self.assertEqual(readings.get("t", "k", lambda: n["v"]).value, 2)
        n["v"] = 3  # a write the Desk is not told of (the worker's): read again once its window is over
        later = time.time() + 61
        with mock.patch.object(readings_mod.time, "time", lambda: later):
            readings.get("t", "k", lambda: n["v"])
            self.assertEqual(readings.get("t", "k", lambda: n["v"]).value, 3)

    def test_a_remote_reading_past_its_window_is_read_again_and_past_the_bound_too_is_stale(self):
        readings = Readings(readers={"t": Reader("t", "GitHub", fresh=60)}, background=False)
        readings.tune({}, bound=7)
        calls = []

        def fetch() -> int:
            calls.append(1)
            if len(calls) > 1:
                raise OSError("GitHub went unanswered")
            return 1
        first = readings.get("t", "k", fetch)
        later = first.read_at + 61
        with mock.patch.object(readings_mod.time, "time", lambda: later):
            again = readings.get("t", "k", fetch)  # past its window: read again; the failure keeps the value
            self.assertEqual((len(calls), again.value, again.error), (2, 1, "GitHub went unanswered"))
            self.assertFalse(again.stale(later))  # 61 s: past fresh, within fresh + bound
        self.assertTrue(again.stale(first.read_at + 68))  # past fresh + bound with no good read: the page says stale

    def test_an_event_makes_the_readings_it_names_stale_and_no_other(self):
        """A pushed event names what it changed (a reading's kind and subject): those keys are read again before
        they are next used; a key of another subject, or of another kind, keeps its value."""
        readings, n = Readings(background=False), {"v": 1}
        for key in (("acme/app", "production/eu"), ("other/app", "production/eu")):
            readings.get("deploy.record", key, lambda: n["v"])
        readings.get("deploy.paused", ("acme/app", "production/eu"), lambda: n["v"])
        n["v"] = 2
        readings.stale("deploy.record", "acme/app")
        self.assertEqual(readings.get("deploy.record", ("acme/app", "production/eu"), lambda: n["v"]).value, 2)
        self.assertEqual(readings.get("deploy.record", ("other/app", "production/eu"), lambda: n["v"]).value, 1)
        self.assertEqual(readings.get("deploy.paused", ("acme/app", "production/eu"), lambda: n["v"]).value, 1)
        readings.stale()  # a full read: everything kept is read again
        self.assertEqual(readings.get("deploy.paused", ("acme/app", "production/eu"), lambda: n["v"]).value, 2)

    def test_a_reading_past_its_readers_limit_is_stale(self):
        r = Reader("t", "a test", fresh=10, bound=50)
        self.assertFalse(Reading(1, time.time() - 30, reader=r).stale())
        self.assertTrue(Reading(1, time.time() - 61, reader=r).stale())
        self.assertFalse(Reading(1, None, reader=r).stale())  # never read is not stale: it is unknown

    def test_a_store_fed_elsewhere_keeps_its_own_time(self):
        kept: Kept[str] = Kept(Reader("feed", "the tracker", fresh=60, bound=540), background=False)
        got = kept.get("k", lambda: Stamped("tasks", 1000.0, "the tracker answered 502"))
        self.assertEqual((got.value, got.read_at, got.error, got.source), ("tasks", 1000.0, "the tracker answered 502",
                                                                          "the tracker"))

    def test_a_fetch_may_return_a_stamped_value(self):
        kept: Kept[str] = Kept(Reader("t", "a source", fresh=60, bound=540))
        kept.get("k", lambda: Stamped("value", 1000.0, "upstream said 502"))  # through `get`, as a page asks
        self.settle(kept, "k")
        got = kept.get("k", lambda: Stamped("again", 2000.0))
        self.assertEqual((got.value, got.read_at, got.error), ("value", 1000.0, "upstream said 502"))
        self.assertEqual(kept.peek("k"), got)  # kept as stamped

    def test_an_unanswered_read_keeps_nothing_and_leaves_what_was_kept(self):
        def unanswered() -> str:
            raise Unanswered

        kept: Kept[str] = Kept(Reader("t", "a source", fresh=60, bound=540), background=False)
        got = kept.get("k", unanswered)
        self.assertEqual((got.value, got.read_at, got.error, got.tried_at), (None, None, "", 0.0))
        self.assertNotIn("k", kept.keys())  # nothing stored: the next look asks again
        good = kept.get("k", lambda: "value")
        kept.fresh = 0  # old: the next look reads again
        again = kept.get("k", unanswered)
        self.assertEqual((again.value, again.read_at, again.error, again.tried_at),
                         ("value", good.read_at, "", good.tried_at))  # what was kept stays, untouched
        self.assertEqual(kept.peek("k"), good)

    def test_asking_never_waits_the_first_read_goes_on_behind_the_page(self):
        go = threading.Event()
        kept: Kept[str] = Kept(Reader("slow", "a slow source", fresh=60, bound=540))
        first = kept.ask("k", lambda: (go.wait(5), "value")[1])
        self.assertEqual((first.value, first.read_at, first.error), (None, None, ""))  # being read
        self.assertIn("Reading…", ui.reading(first.value, first.age(), first.error, first.stale(), "a slow source"))
        go.set()
        deadline = time.time() + 5
        while kept.peek("k").read_at is None and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(kept.ask("k", lambda: "again").value, "value")  # kept, fresh: no read again

    def test_asking_after_a_failed_first_read_does_not_wait(self):
        def broken() -> str:
            raise OSError("the store is locked")

        kept: Kept[str] = Kept(Reader("slow", "a slow source", fresh=60, bound=540))
        kept.get("k", broken)
        soon = kept.ask("k", lambda: self.fail("read again before `fresh`, with nobody asking to try again"))
        self.assertEqual((soon.value, soon.error), (None, "the store is locked"))
        kept.fresh = 0  # `fresh` is over
        started, go = threading.Event(), threading.Event()

        def slow() -> str:
            started.set()
            go.wait(5)
            return "value"

        later = kept.ask("k", slow)  # returns while the read is held
        self.assertEqual((later.value, later.error), (None, "the store is locked"))
        self.assertTrue(started.wait(5))
        go.set()
        for t in threading.enumerate():
            if t.name == "desk-refresh":
                t.join(5)
        self.assertEqual(kept.peek("k").value, "value")
        changed: Kept[str] = Kept(Reader("slow", "a slow source", fresh=60, bound=540))
        changed.get("k", broken)
        changed.expire()  # a change was made: the person sees what it did, so this one is waited for
        self.assertEqual(changed.ask("k", lambda: "new").value, "new")

    @staticmethod
    def settle(kept: Kept[Any], key: str) -> None:
        """Wait for the read of `key` under way behind the page."""
        kept._wait(key, 5)

    def test_nothing_waits_a_set_time_for_a_read(self):
        """A page waits for a read's end or not at all: no reader says how long, and no page asks again on a timer
        while a read is under way (the read's end tells it: Readings.settle)."""
        self.assertNotIn("first", Reader.__dataclass_fields__)
        self.assertFalse(hasattr(readings_mod, "FIRST_READ_SECONDS"))

    def test_a_cold_key_of_an_outside_source_is_read_behind_the_page(self):
        go = threading.Event()
        self.addCleanup(go.set)
        kept: Kept[str] = Kept(Reader("slow", "a slow source", fresh=60, bound=540))
        got = kept.get("k", lambda: (go.wait(5), "value")[1])  # returns while the read is held
        self.assertEqual((got.value, got.read_at, got.error), (None, None, ""))  # being read
        go.set()
        self.settle(kept, "k")
        self.assertEqual(kept.get("k", lambda: "again").value, "value")

    def test_a_cold_key_of_the_factorys_own_record_is_read_behind_the_page_too(self):
        go = threading.Event()
        self.addCleanup(go.set)
        kept: Kept[str] = Kept(Reader("t", "the run log", fresh=60, bound=540, local=True))
        got = kept.get("k", lambda: (go.wait(5), "value")[1])
        self.assertEqual((got.value, got.under_way, every(got)), (None, True, 0))  # being read; asked again at its end
        go.set()
        self.settle(kept, "k")
        old = replace(kept.peek("k"), tried_at=0.0)
        kept._reads["k"] = old  # old: the next look shows it and reads again behind the page
        again = kept.get("k", lambda: "newer")
        self.assertEqual((again.value, again.rereading, every(again)), ("value", True, 0))

    def test_a_face_that_ends_with_its_answer_reads_each_key_to_its_end_from_the_same_kept_reads(self):
        readings = Readings(readers={"t": Reader("t", "a source", fresh=60, bound=540)})
        answering = readings.answering()  # an API call through the Desk
        for how in (answering.get, answering.ask):
            started, go = threading.Event(), threading.Event()
            self.addCleanup(go.set)

            def read() -> str:
                started.set()
                go.wait(5)
                return "value"
            got: list[Reading[str]] = []
            key = how.__name__
            call = threading.Thread(target=lambda: got.append(how("t", key, read)))
            call.start()
            self.assertTrue(started.wait(5))
            go.set()
            call.join(5)
            self.assertEqual(got[0].value, "value", key)
            self.assertEqual(readings.of("t").peek(key).value, "value")  # kept for the pages too

    def test_no_reader_keeps_a_retry_of_its_own_a_person_asks_to_try_again(self):
        """A failed read is tried again at its `fresh`, as any read, or at once when a person asks (`again`, the
        reading-again action), never on a retry window of its own."""
        self.assertNotIn("retry", Reader.__dataclass_fields__)
        reads: list[int] = []

        def broken() -> str:
            reads.append(1)
            raise OSError("offline")
        readings = Readings(readers={"t": Reader("t", "a source", fresh=60, bound=540),
                                     "u": Reader("u", "a source", fresh=60, bound=540)})
        readings.of("t").reread("bad", broken)
        readings.of("t").reread("good", lambda: "v")
        readings.of("u").reread("bad", broken)
        self.assertEqual(readings.get("t", "bad", broken).error, "offline")
        self.assertEqual(len(reads), 2)  # inside `fresh`: not read again
        self.assertEqual(readings.again("t"), 1)  # only the failed key, only its kind
        self.assertEqual(readings.get("t", "bad", lambda: "back").value, "back")  # read before it is shown
        self.assertEqual(readings.get("u", "bad", broken).error, "offline")
        self.assertEqual(readings.again(), 1)  # every kind: what is still failed
        self.assertEqual(readings.get("u", "bad", lambda: "back").value, "back")

    def test_how_fresh_a_reading_is_kept_is_the_engines_setting_when_given(self):
        readings = Readings(readers={"t": Reader("t", "a source", fresh=60, bound=540)})
        readings.tune({"t": {"fresh_seconds": 5}})
        self.assertEqual((readings.of("t").reader.fresh, readings.of("t").fresh), (5, 5))
        self.assertEqual(every(readings.of("t").reread("k", lambda: "v")), 5)  # a page asks again at it
        [row] = readings.overview()
        self.assertEqual((row["kind"], row["fresh_seconds"], row["declared_fresh_seconds"], row["stale_seconds"],
                          row["kept"], row["failed"]), ("t", 5, 60, 545, 1, 0))
        readings.tune({})  # the setting removed: the reader's own
        self.assertEqual(readings.of("t").reader.fresh, 60)

    def test_engine_toml_sets_a_readers_fresh_in_whole_seconds_and_refuses_anything_else(self):
        import tempfile
        from pathlib import Path

        from engine import settings as settings_mod
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "engine.toml"
            path.write_text('[readings."github.ci"]\nfresh_seconds = 120\n')
            self.assertEqual(settings_mod.load(path).readings, {"github.ci": {"fresh_seconds": 120}})
            for bad in ('[readings."nothing"]\nfresh_seconds = 30\n', '[readings."github.ci"]\nfresh_seconds = 0\n',
                        '[readings."github.ci"]\nfresh_seconds = 1.5\n', '[readings."github.ci"]\nretry = 5\n'):
                path.write_text(bad)
                with self.assertRaises(ValueError, msg=bad):
                    settings_mod.load(path)

    def test_settle_returns_when_a_read_ends_and_at_once_when_none_is_under_way(self):
        readings = Readings(readers={"t": Reader("t", "a source", fresh=60, bound=540)})
        readings.settle()  # nothing under way: at once
        go = threading.Event()
        self.addCleanup(go.set)
        readings.of("t").refresh("k", lambda: (go.wait(5), "value")[1])
        seen: list[Any] = []
        waiter = threading.Thread(target=lambda: (readings.settle(), seen.append(readings.of("t").peek("k").value)))
        waiter.start()
        go.set()
        waiter.join(5)
        self.assertEqual(seen, ["value"])  # it returned once the read was kept

    def test_a_failed_cold_read_is_not_tried_again_inside_its_window(self):
        reads: list[int] = []

        def broken() -> str:
            reads.append(1)
            raise OSError("the store is locked")

        kept: Kept[str] = Kept(Reader("t", "a source", fresh=60, bound=540), background=False)
        for _ in range(5):
            got = kept.get("k", broken)
        self.assertEqual((got.value, got.error, len(reads)), (None, "the store is locked", 1))

    def test_a_key_a_person_changed_is_read_before_it_is_shown(self):
        kept: Kept[str] = Kept(Reader("t", "a source", fresh=60, bound=540, local=True))
        self.assertEqual(kept.get("k", lambda: "old").value, "old")
        kept.expire()
        started, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def read() -> str:
            started.set()
            go.wait(5)
            return "new"
        got: list[Reading[str]] = []
        page = threading.Thread(target=lambda: got.append(kept.get("k", read)))
        page.start()
        self.assertTrue(started.wait(5))
        go.set()
        page.join(5)
        self.assertEqual(got[0].value, "new")  # a person sees what they did, however long the read took

    def test_a_change_without_waiting_refreshes_behind_the_next_look(self):
        readings = Readings(readers={"t": Reader("t", "a source", fresh=60, bound=540, local=True)})
        reads: list[str] = []

        def read() -> str:
            reads.append("read")
            return f"value {len(reads)}"

        self.assertEqual(readings.get("t", "k", read).value, "value 1")
        readings.changed(wait=False)
        self.assertEqual(readings.get("t", "k", read).value, "value 1")  # the old value, at once
        self.settle(readings.of("t"), "k")
        self.assertEqual((len(reads), readings.of("t").peek("k").value), (2, "value 2"))

    @staticmethod
    def until(test: Any, seconds: float = 5.0) -> bool:
        """Poll `test` until it holds, at most `seconds`."""
        deadline = time.monotonic() + seconds
        while not test():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.01)
        return True

    def test_heavy_readers_share_their_slots(self):
        readers = {k: Reader(k, "the session transcripts", fresh=60, bound=540, heavy=True) for k in ("a", "b")}
        HEAVY_WORKERS = 2  # the machine's `[at_once] local`, as the person set it
        with mock.patch.object(atonce, "machine", return_value=atonce.AtOnce(local=HEAVY_WORKERS)):
            readings = Readings(readers=readers)
        lock, running, peak, go = threading.Lock(), [0], [0], threading.Event()
        self.addCleanup(go.set)

        def parse() -> str:
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            go.wait()  # held until the test has seen who got in
            with lock:
                running[0] -= 1
            return "parsed"

        for i in range(5):
            readings.of("ab"[i % 2]).refresh(i, parse)
        self.assertTrue(self.until(lambda: running[0] == HEAVY_WORKERS))  # the slots fill
        time.sleep(0.2)  # time enough for a third to get in, were it let
        self.assertEqual(running[0], HEAVY_WORKERS)  # the rest are held back across both readers
        go.set()
        for i in range(5):
            self.settle(readings.of("ab"[i % 2]), i)
        self.assertEqual(peak[0], HEAVY_WORKERS)
        self.assertEqual({readings.of("ab"[i % 2]).peek(i).value for i in range(5)}, {"parsed"})

    def test_a_change_during_a_read_is_read_again_not_lost(self):
        for wait in (True, False):
            with self.subTest(wait=wait):
                kept: Kept[str] = Kept(Reader("t", "a source", fresh=60, bound=540))
                self.assertEqual(kept.get("k", lambda: "before").value, "before")
                kept.expire(wait=False)  # old: the next look refreshes behind the page
                begun, go, said = threading.Event(), threading.Event(), ["read before the change"]
                self.addCleanup(go.set)

                def read() -> str:
                    value = said[0]
                    begun.set()
                    go.wait(5)  # the source answered with what was there when the read began
                    return value
                kept.get("k", read)
                self.assertTrue(begun.wait(5))
                said[0] = "after"  # a change lands while that read runs
                kept.expire(wait=wait)
                go.set()
                self.settle(kept, "k")
                got = kept.peek("k")
                self.assertEqual(got.value, "after")  # read again: what the change did is kept, not the read before it
                if not wait:
                    self.assertEqual(kept.get("k", lambda: "again").value, "after")  # fresh again, and kept

    def test_readings_by_kind_share_one_table(self):
        readings = Readings(background=False)
        self.assertEqual(readings.get("costs", "costs", lambda: 3).reader, READERS["costs"])


class ShownTest(unittest.TestCase):
    def reading(self, age: float | None, error: str = "", stale_after: float = 600) -> Reading[str]:
        r = Reader("t", "GitHub", fresh=60, bound=stale_after - 60)
        return Reading("v", None if age is None else time.time() - age, error, time.time(), r)

    def test_a_value_says_how_current_it_is_in_words_and_a_shape(self):
        self.assertIn("read 2 min ago from GitHub", pages.shown(self.reading(150), "<b>v</b>"))
        stale = pages.shown(self.reading(900), "<b>v</b>")
        self.assertIn("Stale", stale)
        self.assertIn('data-state="degraded"', stale)  # a shape with the word, never colour alone
        failed = pages.shown(self.reading(150, "gh: offline"), "<b>v</b>")
        self.assertIn("Not current", failed)
        self.assertIn("the last try failed: gh: offline", failed)
        self.assertIn("<b>v</b>", failed)  # the last good value still shown
        self.assertIn("Couldn’t read", pages.shown(self.reading(None, "gh: offline"), ""))

    def test_in_a_table_only_what_is_wrong_speaks_and_the_section_says_when_once(self):
        self.assertEqual(pages.shown(self.reading(150), "<b>v</b>", quiet=True), "<b>v</b>")
        self.assertIn("Stale", pages.shown(self.reading(900), "<b>v</b>", quiet=True))
        quiet_failed = pages.shown(self.reading(150, "gh: offline"), "<b>v</b>", quiet=True)
        self.assertIn("Not current", quiet_failed)
        self.assertNotIn("gh: offline", quiet_failed)  # the reason, once, in the section's as-of line
        said = pages.as_of(self.reading(30), self.reading(150))
        self.assertIn("Read from GitHub 2 min ago.", said)  # the oldest of them
        self.assertIn("Not current", pages.as_of(self.reading(30), self.reading(20, "gh: offline")))

    def test_a_first_read_is_asked_for_again_soon_and_said_in_a_line(self):
        reader = Reader("t", "GitHub", fresh=60, bound=540)
        never, read = Reading(reader=reader), self.reading(150)
        # 0: the page asks again when a read ends (the Desk's /settled), not on a timer
        self.assertEqual([every(never), every(read), every(self.reading(None, "offline")), every(read, never)], [0, 60, 60, 0])
        said = pages.read_note(read, "Spend")
        self.assertIn("Spend, read 2 min ago", said)
        self.assertIn('title="From GitHub"', said)
        self.assertNotIn("data-state", said)  # current: nothing to point at
        for shown, words in ((None, "Spend is being read"), (never, "Spend is being read"),
                             (self.reading(None, "gh: <offline>"), "Spend could not be read: gh: &lt;offline&gt;"),
                             (self.reading(900), "Spend is stale: read 15 min ago"),
                             (self.reading(150, "offline"), "Spend is not current: read 2 min ago; the last try failed: offline")):
            said = pages.read_note(shown, "Spend")
            self.assertIn(words, re.sub(r"<[^>]+>", "", said))
            self.assertIn("data-state", said)  # a shape with the words

    def test_a_failed_reading_is_asked_again_at_its_fresh_like_any_other(self):
        reader = Reader("t", "a source", fresh=60, bound=540)
        under_way, failed = Reading(reader=reader), Reading(error="offline", tried_at=1.0, reader=reader)
        good, failed_since = Reading("v", 1.0, reader=reader), Reading("v", 1.0, "offline", 2.0, reader)
        self.assertEqual([x.under_way for x in (under_way, failed, good, failed_since)], [True, False, False, False])
        self.assertEqual([every(failed), every(failed_since), every(good), every(under_way)], [60, 60, 60, 0])

    def test_a_live_region_says_how_often_it_is_read_again(self):
        html = str(ui.live("ci", 30, "<p>x</p>"))
        self.assertIn('id="live-ci" data-live data-every="30"', html)
        self.assertIn("[data-live]", pages.SCRIPT)  # one script keeps every region current, no page writes its own
        self.assertIn('fetch("/settled"', pages.SCRIPT)  # a region being read asks again when a read ends


if __name__ == "__main__":
    unittest.main()

"""Readings: every live value with its source and its age, shown the one way (engine/readings.py, ui.reading)."""

from __future__ import annotations

import re
import threading
import time
import unittest

from engine.desk import pages
from engine.readings import READERS, Kept, Reader, Reading, Readings, Stamped, every
from engine.factory import ui


class ReadingsTest(unittest.TestCase):
    def test_every_reader_says_its_source_and_how_fresh_and_stale_it_is(self):
        for kind, r in READERS.items():
            self.assertTrue(r.source, kind)
            self.assertLess(r.fresh, r.stale, kind)  # a value is read again well before a page must call it stale

    def test_a_reading_past_its_readers_limit_is_stale(self):
        r = Reader("t", "a test", fresh=10, stale=60)
        self.assertFalse(Reading(1, time.time() - 30, reader=r).stale())
        self.assertTrue(Reading(1, time.time() - 61, reader=r).stale())
        self.assertFalse(Reading(1, None, reader=r).stale())  # never read is not stale: it is unknown

    def test_a_store_fed_elsewhere_keeps_its_own_time(self):
        kept: Kept[str] = Kept(Reader("feed", "the tracker", fresh=60, stale=600), background=False)
        got = kept.get("k", lambda: Stamped("tasks", 1000.0, "the tracker answered 502"))
        self.assertEqual((got.value, got.read_at, got.error, got.source), ("tasks", 1000.0, "the tracker answered 502",
                                                                          "the tracker"))

    def test_asking_never_waits_the_first_read_goes_on_behind_the_page(self):
        go = threading.Event()
        kept: Kept[str] = Kept(Reader("slow", "a slow source", fresh=60, stale=600))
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

        kept: Kept[str] = Kept(Reader("slow", "a slow source", fresh=60, stale=600))
        kept.get("k", broken)
        soon = kept.ask("k", lambda: self.fail("read again inside its retry window"))
        self.assertEqual((soon.value, soon.error), (None, "the store is locked"))
        kept.fresh = kept.retry = 0  # the window is over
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
        changed: Kept[str] = Kept(Reader("slow", "a slow source", fresh=60, stale=600))
        changed.get("k", broken)
        changed.expire()  # a change was made: the person sees what it did, so this one is waited for
        self.assertEqual(changed.ask("k", lambda: "new").value, "new")

    def test_readings_by_kind_share_one_table(self):
        readings = Readings(background=False)
        self.assertEqual(readings.get("costs", "costs", lambda: 3).reader, READERS["costs"])


class ShownTest(unittest.TestCase):
    def reading(self, age: float | None, error: str = "", stale_after: float = 600) -> Reading[str]:
        r = Reader("t", "GitHub", fresh=60, stale=stale_after)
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
        reader = Reader("t", "GitHub", fresh=60, stale=600)
        never, read = Reading(reader=reader), self.reading(150)
        self.assertEqual([every(never), every(read), every(self.reading(None, "offline")), every(read, never)], [5, 60, 60, 5])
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

    def test_a_live_region_says_how_often_it_is_read_again(self):
        html = str(ui.live("ci", 30, "<p>x</p>"))
        self.assertIn('id="live-ci" data-live data-every="30"', html)
        self.assertIn("[data-live]", pages.SCRIPT)  # one script keeps every region current, no page writes its own


if __name__ == "__main__":
    unittest.main()

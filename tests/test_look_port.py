"""sfactory/look/port.py: the rules every `Driver` keeps, one conformance suite run against each adapter: the
reference `MemoryDriver` always, and `ChromeDriver` over a recorded DevTools exchange (tests/fixtures/look/session.json).
A page's own fault is a Shot that is not ok, with a `why` and no image; a browser that fails is a `DriverError`."""

from __future__ import annotations

import base64
import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory.look import port, spec  # noqa: E402
from sfactory.look.providers import cdp, chrome, memory  # noqa: E402
from sfactory.look.settings import LookSettings  # noqa: E402
from sfactory.look.spec import Look  # noqa: E402

BASE = "http://127.0.0.1:8000"
LOOK = Look("home", "/", (390,), ("dark",), ".panel", 0)
MEMORY_LOAD_SECONDS = 7  # the memory driver's bound: not Chrome's, so a sentence that borrows Chrome's fails
SCENARIOS = ("ok", "status_404", "no_response", "no_load", "selector_missing", "scheme_not_applied", "unmeasurable",
             "overflow_and_errors", "tall", "browser_closes", "elsewhere", "query_kept", "no_address")


class Conformance:
    """The suite. A subclass gives `make(scenario)`: a Driver for that scenario, or None where the adapter cannot
    express it (the memory driver always has a response)."""

    def make(self, scenario: str) -> port.Driver | None:
        raise NotImplementedError

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def shoot(self, scenario: str) -> tuple[port.Shot, Path]:
        self.driver = driver = self.make(scenario)
        if driver is None:
            self.skipTest(f"{type(self).__name__} cannot express {scenario}")
        dest = self.tmp / "home-390-dark.png"
        try:
            return driver.shoot(BASE, LOOK, 390, "dark", dest), dest
        finally:
            driver.close()

    def assert_failed(self, scenario: str, said: str):
        """`said` is the port's sentence: a driver that words the failure itself fails here."""
        shot, dest = self.shoot(scenario)
        self.assertFalse(shot.ok)
        self.assertEqual(shot.why, said)
        self.assertNotIn("None", shot.why)
        self.assertFalse(dest.exists())
        self.assertEqual(shot.file, dest.name)
        return shot

    def test_an_ok_page_keeps_its_image_and_the_scheme_applied(self):
        shot, dest = self.shoot("ok")
        self.assertTrue(shot.ok, shot.why)
        self.assertEqual(shot.why, "")
        self.assertTrue(dest.is_file() and dest.read_bytes())
        self.assertTrue(shot.scheme_applied)
        self.assertLess(shot.status, 400)
        self.assertEqual((shot.id, shot.page, shot.width, shot.scheme, shot.file), ("home", "/", 390, "dark", dest.name))
        self.assertFalse(shot.overflow_x)
        self.assertIsNone(shot.cut_at)
        self.assertGreater(shot.height, 0)

    def test_a_status_of_400_or_above_fails(self):
        self.assertEqual(self.assert_failed("status_404", port.answered(404)).status, 404)

    def test_no_response_fails(self):
        self.assertIsNone(self.assert_failed("no_response", port.NO_RESPONSE).status)

    def test_a_load_that_never_finishes_fails_within_the_drivers_own_bound(self):
        shot, dest = self.shoot("no_load")
        self.assertFalse(shot.ok)
        self.assertEqual(shot.why, port.not_loaded(self.driver.load_seconds))
        self.assertFalse(dest.exists())

    def test_a_page_that_lands_on_another_path_fails(self):
        shot = self.assert_failed("elsewhere", port.landing_fault("/login", LOOK))  # a redirect: not the look's page
        self.assertIn("ended on '/login'", shot.why)
        self.assertIn("not on '/', the page the look names", shot.why)
        self.assertEqual(shot.status, 200)

    def test_a_page_with_no_address_fails_and_leaves_no_file(self):
        shot = self.assert_failed("no_address", port.landing_fault(None, LOOK))
        self.assertIn("ended on no address, not on '/'", shot.why)

    def test_a_landing_that_differs_only_in_query_or_fragment_is_the_same_page(self):
        shot, dest = self.shoot("query_kept")
        self.assertTrue(shot.ok, shot.why)
        self.assertTrue(dest.is_file())

    def test_a_wait_selector_that_never_appears_fails(self):
        self.assert_failed("selector_missing", port.never_appeared(".panel"))

    def test_a_scheme_the_browser_did_not_apply_is_a_fact_not_a_failure(self):
        shot, dest = self.shoot("scheme_not_applied")  # the page drew: how it looks is the principal's to judge
        self.assertTrue(shot.ok, shot.why)
        self.assertFalse(shot.scheme_applied)
        self.assertTrue(dest.is_file())

    def test_a_page_that_cannot_be_measured_fails_with_no_made_up_facts(self):
        shot = self.assert_failed("unmeasurable", port.UNMEASURED)
        self.assertIsNone(shot.overflow_x)
        self.assertIsNone(shot.height)

    def test_overflow_and_console_errors_are_facts_not_failures(self):
        shot, dest = self.shoot("overflow_and_errors")
        self.assertTrue(shot.ok, shot.why)
        self.assertTrue(shot.overflow_x)
        self.assertEqual(shot.errors, 2)
        self.assertEqual(shot.messages, ["TypeError: boom", "404 favicon"])  # what each said, for the person to judge
        self.assertTrue(dest.is_file())

    def test_a_page_taller_than_the_image_is_cut_and_says_so(self):
        shot, dest = self.shoot("tall")
        self.assertTrue(shot.ok, shot.why)
        self.assertEqual((shot.height, shot.cut_at), (9000, port.MAX_HEIGHT))

    def test_a_browser_that_fails_is_a_driver_error(self):
        with self.assertRaises(port.DriverError):
            self.shoot("browser_closes")

    def test_a_shot_is_a_plain_record(self):
        shot, _ = self.shoot("ok")
        record = shot.record()
        self.assertEqual(set(record), {"id", "page", "width", "scheme", "file", "ok", "why", "status", "scheme_applied",
                                       "overflow_x", "errors", "messages", "height", "cut_at"})


PANEL = frozenset({".panel"})
MEMORY_PAGES = {
    "ok": memory.Page(selectors=PANEL),
    "status_404": memory.Page(status=404, selectors=PANEL),
    "no_load": memory.Page(loads=False, selectors=PANEL),
    "selector_missing": memory.Page(),
    "scheme_not_applied": memory.Page(selectors=PANEL, emulates=False),
    "unmeasurable": memory.Page(selectors=PANEL, measurable=False),
    "overflow_and_errors": memory.Page(selectors=PANEL, min_width=600,
                                       errors=("TypeError: boom", "404 favicon")),
    "tall": memory.Page(selectors=PANEL, height=9000),
    "elsewhere": memory.Page(selectors=PANEL, lands="/login"),
    "query_kept": memory.Page(selectors=PANEL, lands="/?tab=all#top"),
    "no_address": memory.Page(selectors=PANEL, lands=""),
}


class KeptErrorsTest(unittest.TestCase):
    def test_a_shot_keeps_every_error_whole_each_on_one_line(self):
        """The record keeps what each error said, all of it: the person judges them, and nothing is cut by a count."""
        said = [f"error {i}: " + "x" * 1000 for i in range(30)]
        self.assertEqual(port.kept_errors(said), said)
        self.assertEqual(port.kept_errors(["  one line\n  at stack()  "]), ["one line / at stack()"])
        self.assertFalse(hasattr(port, "ERRORS_KEPT") or hasattr(port, "ERROR_CHARS"))


class MemoryDriverTest(Conformance, unittest.TestCase):
    def make(self, scenario):
        if scenario == "no_response":
            return None
        return memory.MemoryDriver({"/": MEMORY_PAGES.get(scenario, memory.Page())}, load_seconds=MEMORY_LOAD_SECONDS,
                                   broken=scenario == "browser_closes")

    def test_a_page_it_does_not_know_answers_404(self):
        driver = memory.MemoryDriver({}, load_seconds=MEMORY_LOAD_SECONDS)
        shot = driver.shoot(BASE, LOOK, 390, "dark", self.tmp / "x.png")
        self.assertEqual((shot.ok, shot.status), (False, 404))

    def test_a_look_with_the_default_widths_is_shot_at_desk_and_phone_width(self):
        looks, problems = spec.read('## Looks\n\n```toml\n[[look]]\nid = "home"\npage = "/"\n```\n', LookSettings())
        self.assertEqual(problems, [])
        driver = memory.MemoryDriver({"/": memory.Page()}, load_seconds=MEMORY_LOAD_SECONDS)
        shots = [driver.shoot(BASE, look, width, scheme, self.tmp / f"{look.id}-{width}-{scheme}.png")
                 for look in looks for width in look.widths for scheme in look.schemes]
        self.assertTrue(all(s.ok for s in shots), [s.why for s in shots])
        self.assertEqual(sorted({s.width for s in shots}), [390, 1280])


SESSION = json.loads((Path(__file__).resolve().parent / "fixtures" / "look" / "session.json").read_text())


class Replay:
    """A Transport over a recording: each command the driver sends must be the recording's next one (method and
    params); its answer comes back, then the events recorded after it. `closes_at`: the browser goes away there."""

    def __init__(self, test: unittest.TestCase, entries: list[dict], closes_at: str = ""):
        self.test, self.entries, self.closes_at = test, list(entries), closes_at
        self.queue: list[dict] = []
        self.sent: list[dict] = []
        self.closed = False

    def send(self, text: str) -> None:
        message = json.loads(text)
        if message["method"] == self.closes_at:
            raise cdp.CdpError("the browser closed the connection")
        if not self.entries:
            self.test.fail(f"the driver sent {message['method']} past the end of the recording")
        entry = self.entries.pop(0)
        self.test.assertEqual((message["method"], message["params"]), (entry["method"], entry["params"]),
                              "the driver sent a command the recording does not have next")
        self.sent.append(message)
        self.queue.append({"id": message["id"], "result": entry["result"]})
        self.queue += entry["events"]

    def recv(self, timeout: float) -> str | None:
        return json.dumps(self.queue.pop(0)) if self.queue else None

    def close(self) -> None:
        self.closed = True


def entry(session: list[dict], method: str, nth: int = 0) -> dict:
    return [e for e in session if e["method"] == method][nth]


def measured(session: list[dict]) -> dict:
    """The measuring script's answer: the recording's fourth evaluate (after the landing address, the wait and the settling)."""
    return entry(session, "Runtime.evaluate", 3)["result"]["result"]["value"]


def navigate_events(session: list[dict]) -> list[dict]:
    return entry(session, "Page.navigate")["events"]


def edit(scenario: str, session: list[dict]) -> None:
    """The recording with one field edited, for each scenario but `ok`."""
    events = navigate_events(session)
    response = next(e for e in events if e["method"] == "Network.responseReceived")
    if scenario == "status_404":
        response["params"]["response"]["status"] = 404
    elif scenario == "no_response":
        events.remove(response)
    elif scenario == "frame_404":  # an iframe's document, on its own loader, answering after the page's own
        events.insert(events.index(response) + 1, {"method": "Network.responseReceived", "params": {
            "requestId": "L2", "loaderId": "L2", "frameId": "F2", "type": "Document",
            "response": {"url": BASE + "/kept", "status": 404, "headers": {}, "mimeType": "text/plain"}}})
    elif scenario == "no_load":
        events[:] = [e for e in events if e["method"] != "Page.loadEventFired"]
    elif scenario == "selector_missing":
        entry(session, "Runtime.evaluate", 1)["result"]["result"]["value"] = False
    elif scenario == "scheme_not_applied":
        measured(session)["dark"] = False
    elif scenario == "unmeasurable":
        entry(session, "Runtime.evaluate", 3)["result"] = {"result": {"type": "undefined"}}
    elif scenario == "overflow_and_errors":
        measured(session)["w"] = 600
        events += [{"method": "Runtime.exceptionThrown", "params": {"exceptionDetails": {
                       "text": "Uncaught", "exception": {"description": "TypeError: boom"}}}},
                   {"method": "Log.entryAdded", "params": {"entry": {"level": "error", "text": "404 favicon"}}},
                   {"method": "Log.entryAdded", "params": {"entry": {"level": "info", "text": "hello"}}}]
    elif scenario == "elsewhere":  # the server redirected: the browser ended on another page
        entry(session, "Runtime.evaluate", 0)["result"]["result"]["value"] = BASE + "/login"
    elif scenario == "query_kept":
        entry(session, "Runtime.evaluate", 0)["result"]["result"]["value"] = BASE + "/?tab=all#top"
    elif scenario == "no_address":  # location.href read as undefined: the protocol sends no value
        entry(session, "Runtime.evaluate", 0)["result"] = {"result": {"type": "undefined"}}
    elif scenario == "tall":
        measured(session)["h"] = 9000
        entry(session, "Emulation.setDeviceMetricsOverride", 1)["params"]["height"] = port.MAX_HEIGHT


class ChromeDriverTest(Conformance, unittest.TestCase):
    def make(self, scenario):
        session = copy.deepcopy(SESSION)
        edit(scenario, session)
        self.replay = Replay(self, session, closes_at="Page.navigate" if scenario == "browser_closes" else "")
        return chrome.ChromeDriver(cdp.Cdp(self.replay, 0), sleep=lambda s: None)

    def test_shoot_sends_the_recorded_sequence_and_writes_the_recorded_image(self):
        shot, dest = self.shoot("ok")
        self.assertTrue(shot.ok, shot.why)
        self.assertEqual(self.replay.entries, [], "the driver stopped before the end of the recording")
        self.assertEqual([m["method"] for m in self.replay.sent], [e["method"] for e in SESSION])
        self.assertEqual(dest.read_bytes(), base64.b64decode(SESSION[-1]["result"]["data"]))
        self.assertEqual(shot.height, 1200)
        self.assertTrue(self.replay.closed)

    def test_a_wait_selector_the_browser_never_reports_ends_at_the_liveness_bound(self):
        """A look's `wait` is the page's own change that adds it (a promise the browser settles); a browser that never
        settles it, alive, is unheard for the bound and the selector never appeared."""
        session = copy.deepcopy(SESSION)
        replay = Replay(self, session)
        answer = replay.send

        def send(text: str) -> None:
            answer(text)
            if json.loads(text)["params"].get("awaitPromise"):
                replay.queue = [m for m in replay.queue if m.get("id") != json.loads(text)["id"]]
        replay.send = send  # type: ignore[method-assign]
        self.replay = replay
        self.driver = chrome.ChromeDriver(cdp.Cdp(replay, 0), sleep=lambda s: None)
        shot = self.driver.shoot(BASE, Look("home", "/", (390,), ("dark",), ".panel", 0), 390, "dark",
                                 Path(tempfile.mkdtemp()) / "home.png")
        self.assertEqual(shot.why, port.never_appeared(".panel"))

    def test_a_frame_inside_the_page_that_answers_404_does_not_fail_the_page(self):
        shot, _ = self.shoot("frame_404")
        self.assertEqual(shot.status, 200)
        self.assertTrue(shot.ok, shot.why)


if __name__ == "__main__":
    unittest.main()

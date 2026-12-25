"""sfactory/look/providers/browser.py: launching the browser and each way it fails, over fake executables (POSIX sh
scripts) and an in-process `/json/list` server, so no browser is needed; the profile folder is removed every time.
And once with a real browser (RealBrowserTest): four looks of a tiny page, and the session checked against the recording
the conformance suite replays (tests/fixtures/look/session.json), so the recording cannot drift unnoticed."""

from __future__ import annotations

import http.server
import itertools
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation  # noqa: F401,E402 — the user's state is never touched (tests/isolation.py)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "factory"))
from sfactory import config, hostos, runner  # noqa: E402
from sfactory.look import run  # noqa: E402
from sfactory.look.port import DriverError  # noqa: E402
from sfactory.look.providers import browser as browser_mod  # noqa: E402
from sfactory.look.providers import cdp as cdp_mod  # noqa: E402
from sfactory.look.providers import chrome  # noqa: E402
from sfactory.look.spec import Look  # noqa: E402


class Targets(http.server.BaseHTTPRequestHandler):
    pages: list[dict] = []
    asked: list[str] = []
    ready: threading.Event | None = None  # set: the endpoint answers (a browser busy after it said it listens)

    def do_GET(self):  # noqa: N802 — the stdlib's name
        self.asked.append(self.path)
        if self.ready is not None:
            self.ready.wait()
        self.answer(self.pages if self.path == "/json/list" else [])

    def do_PUT(self):  # noqa: N802 — a new page, as Chrome makes one: its target, at once
        self.asked.append(f"PUT {self.path}")
        self.answer({"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1/devtools/page/NEW"})

    def answer(self, data) -> None:
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class LaunchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.profile = self.tmp / "profile"
        made = mock.patch.object(browser_mod.tempfile, "mkdtemp", lambda prefix="": (self.profile.mkdir(), str(self.profile))[1])
        made.start()
        self.addCleanup(made.stop)

    def serve(self, pages: list[dict], ready: threading.Event | None = None) -> int:
        self.asked: list[str] = []
        handler = type("T", (Targets,), {"pages": pages, "asked": self.asked, "ready": ready})
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def fake(self, body: str) -> str:
        exe = self.tmp / "fake-browser"
        exe.write_text(f"#!/bin/sh\n{body}\n")
        exe.chmod(0o755)
        return str(exe)

    def jumping(self):
        ticks = itertools.count(0, 100)
        return lambda: next(ticks)

    def test_the_endpoint_is_read_from_stderr_and_the_page_from_json_list(self):
        port = self.serve([{"type": "service_worker", "webSocketDebuggerUrl": "ws://x/sw"},
                           {"type": "page", "webSocketDebuggerUrl": f"ws://127.0.0.1:{{port}}/devtools/page/A"}])
        exe = self.fake(f"echo 'some noise' >&2\necho 'DevTools listening on ws://127.0.0.1:{port}/devtools/browser/B' >&2\n"
                        "exec sleep 30")
        browser = browser_mod.launch(exe)
        try:
            self.assertEqual(browser.port, port)
            self.assertEqual(browser.page, "ws://127.0.0.1:{port}/devtools/page/A")
            self.assertTrue(self.profile.is_dir())
            self.assertIsNone(browser.process.poll())
            argv = browser.process.args
            self.assertIn("--headless=new", argv)
            self.assertIn("--remote-debugging-port=0", argv)
            self.assertIn(f"--user-data-dir={self.profile}", argv)
        finally:
            browser.stop()
        self.assertIsNotNone(browser.process.poll())
        self.assertFalse(self.profile.exists())

    def test_one_that_exits_at_once_says_so(self):
        with self.assertRaises(browser_mod.BrowserError) as caught:
            browser_mod.launch(self.fake("exit 3"))
        self.assertIn("exited (3) before it opened its debugging port", str(caught.exception))
        self.assertIsInstance(caught.exception, DriverError)
        self.assertFalse(self.profile.exists())

    def test_one_that_dies_before_it_listens_says_its_last_words(self):
        exe = self.fake("echo 'Fontconfig: building the cache' >&2\necho '[12:ERROR:bus.cc] Failed to connect to the bus' >&2\n"
                        "exit 1")
        with self.assertRaises(browser_mod.BrowserError) as caught:
            browser_mod.launch(exe)
        self.assertIn("its last words: [12:ERROR:bus.cc] Failed to connect to the bus", str(caught.exception))
        self.assertFalse(self.profile.exists())

    def test_one_that_answers_slowly_after_it_listens_is_waited_for_not_timed(self):
        # a cold first start: the endpoint is up but busy, and answers after longer than any guessed bound
        ready = threading.Event()
        port = self.serve([{"type": "page", "webSocketDebuggerUrl": "ws://127.0.0.1/devtools/page/A"}], ready)
        exe = self.fake(f"echo 'DevTools listening on ws://127.0.0.1:{port}/devtools/browser/B' >&2\nexec sleep 30")
        threading.Timer(6, ready.set).start()
        browser = browser_mod.launch(exe)
        browser.stop()
        self.assertEqual(browser.page, "ws://127.0.0.1/devtools/page/A")

    def test_one_that_lists_no_page_yet_gets_one_made(self):
        port = self.serve([])
        exe = self.fake(f"echo 'DevTools listening on ws://127.0.0.1:{port}/devtools/browser/B' >&2\nexec sleep 30")
        browser = browser_mod.launch(exe)
        browser.stop()
        self.assertEqual(browser.page, "ws://127.0.0.1/devtools/page/NEW")
        self.assertEqual(self.asked, ["/json/list", "PUT /json/new?about:blank"])


# A page whose background follows prefers-color-scheme, whose width shows in its text, and whose height is fixed, so the
# recorded session's measurements (390 wide, 1200 tall) are this page's too.
PAGE = """<!doctype html><html><head><meta charset="utf-8"><style>
html, body { margin: 0 } body { height: 1200px; background: #ffffff; color: #000000; font: 16px sans-serif }
@media (prefers-color-scheme: dark) { body { background: #111111; color: #eeeeee } }
</style></head><body><div class="panel">width <span id="w"></span></div>
<script>document.getElementById("w").textContent = innerWidth</script></body></html>
"""
SESSION = json.loads((Path(__file__).resolve().parent / "fixtures" / "look" / "session.json").read_text())
BROWSER = hostos.find_browser()
IN_CI = bool(os.environ.get("CI"))


class Recorder:
    """A Transport that keeps what went each way, around the real socket."""

    def __init__(self, inner: cdp_mod.Transport):
        self.inner, self.sent, self.received = inner, [], []

    def send(self, text: str) -> None:
        self.sent.append(json.loads(text))
        self.inner.send(text)

    def recv(self, timeout: float) -> str | None:
        text = self.inner.recv(timeout)
        if text is not None:
            self.received.append(json.loads(text))
        return text

    def close(self) -> None:
        self.inner.close()


def pixels(png: bytes) -> bytes:
    """A PNG's image data, inflated: two images with different pixels differ here."""
    data, at = b"", 8
    while at < len(png):
        size = int.from_bytes(png[at:at + 4], "big")
        if png[at + 4:at + 8] == b"IDAT":
            data += png[at + 8:at + 8 + size]
        at += 12 + size
    return zlib.decompress(data)


@unittest.skipIf(not IN_CI and (BROWSER is None or isolation.IN_A_RUN),
                 "needs a Chrome-family browser outside an agent's box (CI always runs it)")
class RealBrowserTest(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(BROWSER, "CI needs a Chrome-family browser for the look step's real test")
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "index.html").write_text(PAGE)
        serve = f'exec "{sys.executable}" -m http.server "$PORT" --bind 127.0.0.1'
        self.cfg = config.parse(self.root, f"[look]\nserve = '{serve}'\n", self.root / ".factory.toml", "p")
        self.out = self.root / "out"
        self.out.mkdir()
        self.recorders: list[Recorder] = []
        self.ports: list[int] = []

    def open_driver(self, cfg) -> chrome.ChromeDriver:
        process = browser_mod.launch(hostos.find_browser(cfg.look.browser) or "")
        self.ports.append(process.port)
        try:
            unheard = runner.liveness_bound()
            recorder = Recorder(cdp_mod.WebSocket(process.page, unheard))
            self.recorders.append(recorder)
            return chrome.ChromeDriver(cdp_mod.Cdp(recorder, unheard), process)
        except BaseException:
            process.stop()
            raise

    def test_four_looks_of_a_real_page(self):
        look = Look("home", "/", (1280, 390), ("light", "dark"), ".panel", 0)
        records = run.take(self.cfg, [look], self.out, self.open_driver)
        self.assertTrue(self.ports and self.ports[0] > 0, "the endpoint is read from the browser's stderr")
        self.assertEqual(len(records), 4)
        for r in records:
            with self.subTest(f"{r['width']} {r['scheme']}"):
                self.assertTrue(r["ok"], r["why"])
                self.assertTrue(r["scheme_applied"])
                self.assertFalse(r["overflow_x"])
                self.assertEqual(r["height"], 1200)
        shots = {(r["width"], r["scheme"]): (self.out / "looks" / r["file"]).read_bytes() for r in records}
        for width in (1280, 390):
            self.assertNotEqual(pixels(shots[(width, "light")]), pixels(shots[(width, "dark")]))

    def test_the_recorded_session_is_what_a_real_browser_does(self):
        look = Look("home", "/", (390,), ("dark",), ".panel", 0)
        with run.serving(self.cfg, self.out / "serve.log") as base:
            driver = self.open_driver(self.cfg)
            try:
                shot = driver.shoot(base, look, 390, "dark", self.out / "home.png")
            finally:
                driver.close()
        self.assertTrue(shot.ok, shot.why)
        recorder = self.recorders[0]
        recorded_base = "http://127.0.0.1:8000"
        sent = [(m["method"], json.loads(json.dumps(m["params"]).replace(base, recorded_base))) for m in recorder.sent]
        want = [(e["method"], e["params"]) for e in SESSION]
        self.assertEqual(sent, want, "the recording no longer matches a real browser; the real session was:\n"
                         + json.dumps(recorder.sent, indent=1)[:20000])
        answers = {m["id"]: m.get("result", {}) for m in recorder.received if "id" in m}
        by_method = {m["method"]: answers[m["id"]] for m in recorder.sent}
        self.assertIn("data", by_method["Page.captureScreenshot"])
        for m in recorder.sent:
            if m["method"] == "Runtime.evaluate":
                self.assertIn("value", answers[m["id"]].get("result", {}), m["params"]["expression"])
        documents = [e["params"] for e in recorder.received
                     if e.get("method") == "Network.responseReceived" and e["params"].get("type") == "Document"]
        self.assertTrue(documents, "a Document response event, with its `type`")
        self.assertIn("status", documents[-1]["response"])


if __name__ == "__main__":
    unittest.main()

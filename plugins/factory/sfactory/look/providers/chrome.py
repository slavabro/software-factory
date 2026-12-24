"""The first real `Driver`: a Chrome-family browser over the DevTools Protocol. `ChromeDriver(cdp)` is the protocol
part (any `Cdp`, so a recording runs it through the conformance suite); `open(executable)` launches the process."""

from __future__ import annotations

import base64
import json
import time
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..port import MAX_HEIGHT, Shot, kept_errors, shot_for
from ..spec import Look
from . import browser as browser_mod
from . import cdp as cdp_mod

HEIGHT = 900  # the viewport's height while the page loads; the shot is then taken at the page's full height
LOAD_SECONDS = 30
WAIT_SECONDS = 10  # how long a look's `wait` selector may take
MEASURE = ("({w: document.documentElement.scrollWidth, c: document.documentElement.clientWidth, "
           "h: document.documentElement.scrollHeight, dark: matchMedia('(prefers-color-scheme: dark)').matches})")


class ChromeDriver:
    def __init__(self, cdp: cdp_mod.Cdp, process: browser_mod.Browser | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.cdp, self.process, self.sleep, self.clock = cdp, process, sleep, clock
        for domain in ("Page", "Network", "Runtime", "Log"):  # the domains whose events `shoot` reads
            cdp.call(f"{domain}.enable")

    def _value(self, expression: str) -> Any:
        done = self.cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        return done.get("result", {}).get("value")

    def _metrics(self, width: int, height: int) -> None:
        self.cdp.call("Emulation.setDeviceMetricsOverride",
                      {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})

    def shoot(self, base: str, look: Look, width: int, scheme: str, dest: Path) -> Shot:
        shot = shot_for(look, width, scheme, dest)
        cdp = self.cdp
        self._metrics(width, HEIGHT)
        cdp.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": scheme}]})
        cdp.forget()
        loader = cdp.call("Page.navigate", {"url": base + look.page}).get("loaderId")
        if cdp.event("Page.loadEventFired", LOAD_SECONDS) is None:
            shot.why = f"the page did not finish loading in {LOAD_SECONDS} s"
            return shot
        # the page's own response, not a frame's inside it (an iframe's document is a Document too, on its own loader)
        documents = [e for e in cdp.seen("Network.responseReceived")
                     if e.get("type") == "Document" and (loader is None or e.get("loaderId") == loader)]
        shot.status = documents[-1]["response"]["status"] if documents else None
        if shot.status is None:
            shot.why = "the page sent no response"
            return shot
        if shot.status >= 400:
            shot.why = f"the page answered {shot.status}"
            return shot
        landed = urllib.parse.urlsplit(str(self._value("location.href"))).path
        if landed != urllib.parse.urlsplit(look.page).path:
            shot.why = f"the page ended on {landed or 'no address'}, not the {look.page} the look names"
            return shot
        if look.wait:
            deadline = self.clock() + WAIT_SECONDS
            while not self._value(f"!!document.querySelector({json.dumps(look.wait)})"):
                if self.clock() > deadline:
                    shot.why = f"`{look.wait}` never appeared"
                    return shot
                self.sleep(0.2)
        self.sleep(look.settle_ms / 1000)
        measured = self._value(MEASURE)
        if not isinstance(measured, dict) or not {"w", "c", "h", "dark"} <= set(measured):
            shot.why = "the page could not be measured (its width, height and colour-scheme setting)"
            return shot
        shot.scheme_applied = measured["dark"] == (scheme == "dark")
        shot.overflow_x = measured["w"] > measured["c"]
        said = [_thrown(e) for e in cdp.seen("Runtime.exceptionThrown")] + [
            str(e["entry"].get("text") or "") for e in cdp.seen("Log.entryAdded") if e.get("entry", {}).get("level") == "error"]
        shot.errors, shot.messages = len(said), kept_errors(said)
        shot.height = max(int(measured["h"]), 1)
        shot.cut_at = MAX_HEIGHT if shot.height > MAX_HEIGHT else None
        self._metrics(width, min(shot.height, MAX_HEIGHT))
        dest.write_bytes(base64.b64decode(cdp.call("Page.captureScreenshot", {"format": "png"})["data"]))
        shot.ok = True
        return shot

    def close(self) -> None:
        try:
            self.cdp.close()
        finally:
            if self.process is not None:
                self.process.stop()


def _thrown(event: dict[str, Any]) -> str:
    """What an uncaught exception says: its own description (the error and its message), else the protocol's text."""
    details = event.get("exceptionDetails") or {}
    return str((details.get("exception") or {}).get("description") or details.get("text") or "")


def open(executable: str) -> ChromeDriver:  # noqa: A001 — the provider's constructor, as `providers.memory` has none
    process = browser_mod.launch(executable)
    try:
        return ChromeDriver(cdp_mod.Cdp(cdp_mod.WebSocket(process.page)), process)
    except BaseException:
        process.stop()
        raise

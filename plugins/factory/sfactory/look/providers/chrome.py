"""The first real `Driver`: a Chrome-family browser over the DevTools Protocol. `ChromeDriver(cdp)` is the protocol
part (any `Cdp`, so a recording runs it through the conformance suite); `open(executable)` launches the process."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

from ..port import (MAX_HEIGHT, NO_RESPONSE, UNMEASURED, Shot, answered, kept_errors, landing_fault, never_appeared,
                    not_loaded, shot_for)
from ..spec import Look
from ... import runner
from . import browser as browser_mod
from . import cdp as cdp_mod

# A look's `wait` selector, resolved when it is in the document: at once, or on the change that adds it (no polling)
APPEARS = ("new Promise(done => {{ const sel = {}; if (document.querySelector(sel)) return done(true); "
           "new MutationObserver((_, seen) => {{ if (document.querySelector(sel)) {{ seen.disconnect(); done(true); }} }})"
           ".observe(document, {{subtree: true, childList: true, attributes: true}}); }})")
# Settled: its fonts loaded, every animation that ends has ended (a spinner's never does), then two frames drawn.
SETTLED = ("Promise.all([document.fonts.ready, ...document.getAnimations()"
           ".filter(a => a.effect && a.effect.getTiming().iterations !== Infinity).map(a => a.finished.catch(() => null))])"
           ".then(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true)))))")
MEASURE = ("({w: document.documentElement.scrollWidth, c: document.documentElement.clientWidth, "
           "h: document.documentElement.scrollHeight, dark: matchMedia('(prefers-color-scheme: dark)').matches})")


class ChromeDriver:
    def __init__(self, cdp: cdp_mod.Cdp, process: browser_mod.Browser | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.cdp, self.process, self.sleep = cdp, process, sleep
        self.load_seconds = cdp.timeout  # a load waits for its event, the browser unheard for the liveness bound at most
        for domain in ("Page", "Network", "Runtime", "Log"):  # the domains whose events `shoot` reads
            cdp.call(f"{domain}.enable")

    def _value(self, expression: str, settles: bool = False) -> Any:
        """What `expression` gives; `settles`: it gives a promise, waited for to its end."""
        done = self.cdp.call("Runtime.evaluate", {"expression": expression, "returnByValue": True,
                                                  **({"awaitPromise": True} if settles else {})})
        return done.get("result", {}).get("value")

    def _metrics(self, width: int, height: int) -> None:
        self.cdp.call("Emulation.setDeviceMetricsOverride",
                      {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False})

    def shoot(self, base: str, look: Look, width: int, scheme: str, dest: Path) -> Shot:
        shot = shot_for(look, width, scheme, dest)
        cdp = self.cdp
        # the page loads in the browser's own window height (an override of height 0 leaves the window's, the protocol's
        # Emulation.setDeviceMetricsOverride); the shot is then taken at the page's full height
        self._metrics(width, 0)
        cdp.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": scheme}]})
        cdp.forget()
        loader = cdp.call("Page.navigate", {"url": base + look.page}).get("loaderId")
        if cdp.event("Page.loadEventFired") is None:
            shot.why = not_loaded(self.load_seconds)
            return shot
        # the page's own response, not a frame's inside it (an iframe's document is a Document too, on its own loader)
        documents = [e for e in cdp.seen("Network.responseReceived")
                     if e.get("type") == "Document" and (loader is None or e.get("loaderId") == loader)]
        shot.status = documents[-1]["response"]["status"] if documents else None
        if shot.status is None:
            shot.why = NO_RESPONSE
            return shot
        if shot.status >= HTTPStatus.BAD_REQUEST:
            shot.why = answered(shot.status)
            return shot
        href = self._value("location.href")
        if fault := landing_fault(href if isinstance(href, str) else None, look):
            shot.why = fault
            return shot
        if look.wait:
            try:
                appeared = self._value(APPEARS.format(json.dumps(look.wait)), settles=True)
            except cdp_mod.Unheard:  # it never came, and the browser said nothing more for the liveness bound
                appeared = False
            if appeared is not True:
                shot.why = never_appeared(look.wait)
                return shot
        try:
            self._value(SETTLED, settles=True)  # the page's own events, never a guessed pause
        except cdp_mod.Unheard:  # it never settled, and the browser said nothing more for the liveness bound
            pass  # taken as it is: its motion is what the look shows
        if look.settle_ms:
            self.sleep(look.settle_ms / 1000)  # the design's extra pause, for motion no event tells
        measured = self._value(MEASURE)
        if not isinstance(measured, dict) or not {"w", "c", "h", "dark"} <= set(measured):
            shot.why = UNMEASURED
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
        timeout = runner.liveness_bound()
        return ChromeDriver(cdp_mod.Cdp(cdp_mod.WebSocket(process.page, timeout), timeout), process)
    except BaseException:
        process.stop()
        raise

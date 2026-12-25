"""The browser as a process: launched headless with a profile of its own (so no other browser's lock stops it), found
through the `DevTools listening on ws://…` line it writes to stderr (which every packaging writes, where a snap's
private /tmp hides the profile's port file), stopped with its whole group.

Nothing here is timed. The line is the event that the endpoint listens; until it comes the wait ends only when the
browser exits (its stderr closes), saying its last words. Once it listens, its answers are waited for as they come,
however long a cold first start takes; a browser that hangs alive is the step's to bound, by its liveness."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ... import runner
from ..port import DriverError

LISTENING = re.compile(rb"DevTools listening on (ws://\S+)")


class BrowserError(DriverError):
    pass


def _last_words(said: bytes) -> str:
    """The last line a browser printed before it was given up on, where it says what it was doing."""
    lines = [line.strip() for line in said.decode(errors="replace").splitlines() if line.strip()]
    return f"its last words: {lines[-1][:300]}" if lines else "it printed nothing"


@dataclass
class Browser:
    process: subprocess.Popen[bytes]
    profile: Path
    port: int
    page: str  # the WebSocket URL of the one page to drive

    def stop(self) -> None:
        runner.stop_group(self.process, grace=0)  # nothing of it is kept: its profile goes next
        shutil.rmtree(self.profile, ignore_errors=True)


def _ask(port: int, path: str, method: str = "GET") -> object:
    """One answer from the browser's endpoint, waited for as long as it takes (no timeout: it listens, so it answers or
    closes the connection when it exits)."""
    with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method)) as answer:
        return json.load(answer)


def launch(executable: str) -> Browser:
    profile = Path(tempfile.mkdtemp(prefix="factory-look-"))
    argv = [executable, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--disable-gpu", "--hide-scrollbars", "about:blank"]
    if os.geteuid() == 0:  # a container's root: Chrome's own sandbox cannot start there
        argv.insert(1, "--no-sandbox")
    process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    browser = Browser(process, profile, 0, "")
    said = b""
    try:
        assert process.stderr is not None
        while not (found := LISTENING.search(said)):
            more = os.read(process.stderr.fileno(), 4096)  # blocks until it says more, or its stderr closes
            if not more:
                raise BrowserError(f"{executable} exited ({process.wait()}) before it opened its debugging port "
                                   f"({_last_words(said)})")
            said += more
        browser.port = urllib.parse.urlsplit(found.group(1).decode()).port or 0
        process.stderr.close()  # nothing more is read; the browser's later output must not fill a pipe
        listed = _ask(browser.port, "/json/list")
        pages = [t for t in listed if t.get("type") == "page"] if isinstance(listed, list) else []
        # the page it was started with, or, when it has not listed one yet, a page it makes now: no polling
        page = pages[0] if pages else _ask(browser.port, "/json/new?about:blank", method="PUT")
        browser.page = page["webSocketDebuggerUrl"]  # type: ignore[index]
        return browser
    except BaseException:
        browser.stop()
        raise

"""The browser as a process: launched headless with a profile of its own (so no other browser's lock stops it), found
through the `DevTools listening on ws://…` line it writes to stderr (which every packaging writes, where a snap's
private /tmp hides the profile's port file), stopped with its whole group."""

from __future__ import annotations

import json
import os
import re
import select
import shutil
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ... import runner
from ..port import DriverError

LISTENING = re.compile(rb"DevTools listening on (ws://\S+)")
# How long a browser may take to say it listens. A warm start takes 1 to 5 s; the first start on a machine whose disk
# and font cache are cold takes far longer: CI's first launch of a job measured 6 to 21 s (Dec 2026, ubuntu-latest), and
# one in about 300 runs passed 20 s, while every later launch of the same job took about 5 s.
LAUNCH_WAIT = 60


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


def launch(executable: str, wait: float = LAUNCH_WAIT, clock: Callable[[], float] = time.monotonic,
           sleep: Callable[[float], None] = time.sleep) -> Browser:
    profile = Path(tempfile.mkdtemp(prefix="factory-look-"))
    argv = [executable, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--disable-gpu", "--hide-scrollbars", "about:blank"]
    if os.geteuid() == 0:  # a container's root: Chrome's own sandbox cannot start there
        argv.insert(1, "--no-sandbox")
    process = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    browser = Browser(process, profile, 0, "")
    deadline = clock() + wait
    said = b""
    try:
        while not (found := LISTENING.search(said)):
            if process.poll() is not None:
                raise BrowserError(f"{executable} exited at once ({process.returncode}) without opening its debugging port")
            if clock() > deadline:
                raise BrowserError(f"{executable} did not open its debugging port in {wait:g} s ({_last_words(said)})")
            if select.select([process.stderr], [], [], 0.1)[0]:
                said += os.read(process.stderr.fileno(), 4096)
        browser.port = urllib.parse.urlsplit(found.group(1).decode()).port or 0
        process.stderr.close()  # nothing more is read; the browser's later output must not fill a pipe
        while True:
            with urllib.request.urlopen(f"http://127.0.0.1:{browser.port}/json/list", timeout=5) as answer:
                pages = [t for t in json.load(answer) if t.get("type") == "page"]
            if pages:
                browser.page = pages[0]["webSocketDebuggerUrl"]
                return browser
            if clock() > deadline:
                raise BrowserError(f"{executable} opened no page in {wait:g} s")
            sleep(0.1)
    except BaseException:
        browser.stop()
        raise

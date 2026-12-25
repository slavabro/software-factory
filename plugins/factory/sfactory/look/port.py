"""The port a look is taken through, in the factory's words: open a page of the served app at a width in a colour
scheme, and keep the image and the facts. The rules every adapter keeps are proved by one conformance suite
(tests/test_look_port.py), run against `providers.memory.MemoryDriver` always and against every real adapter
(`providers.chrome.ChromeDriver` first):

- `shoot` returns a `Shot`; it never raises for the page's own faults. A look fails only when the page does not draw: a
  load that never finishes, a status of 400 or above, a landing on another path than the look's, a `wait` selector
  that never appears, or a page that cannot be measured are a Shot with `ok` False, a `why`, and no file at `dest`.
- `ok` True means the image is at `dest` and `status` is below 400. How the page looks is evidence for the person, never
  a failure: `scheme_applied` (whether the browser applied the requested `prefers-color-scheme`), sideways overflow and
  console errors are facts on the Shot: `errors` counts them, and `messages` keeps what the first ERRORS_KEPT said,
  each on one line and cut at ERROR_CHARS (`kept_errors`), so the person can judge them.
- An image is at most MAX_HEIGHT tall: a taller page is cut there, and `height` and `cut_at` say so.
- `load_seconds` is the driver's own bound on a page's load: a load that takes longer fails with
  `not_loaded(driver.load_seconds)`.
- `DriverError` is raised only when the browser itself fails, so the look could not be taken at all (the step's
  "not looked")."""

from __future__ import annotations

import itertools
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from .spec import Look

# source: Claude's vision docs, "The maximum dimensions for each image are 8000x8000 px"
MAX_HEIGHT = 8000  # the tallest image a shot keeps, in pixels (one a CSS pixel): what an agent reading it may be sent
ERRORS_KEPT = 5  # console errors whose text a shot keeps (it counts them all)
ERROR_CHARS = 300  # the longest a kept error's text is


class DriverError(RuntimeError):
    """The browser failed (would not start, closed, stopped answering): no verdict on the look."""


@dataclass
class Shot:
    id: str
    page: str
    width: int
    scheme: str
    file: str  # the image's name in looks/
    ok: bool = False
    why: str = ""  # what failed, when not ok
    status: int | None = None  # the page's HTTP status, None when it never answered
    scheme_applied: bool | None = None
    overflow_x: bool | None = None  # the page is wider than the viewport
    errors: int = 0  # uncaught exceptions and console errors while it loaded
    messages: list[str] = field(default_factory=list)  # what the first of them said (kept_errors)
    height: int | None = None  # the page's full height
    cut_at: int | None = None  # the image's height when the page was taller than MAX_HEIGHT

    def record(self) -> dict[str, Any]:
        return asdict(self)


def kept_errors(said: Iterable[str]) -> list[str]:
    """The first ERRORS_KEPT errors' text, each on one line and at most ERROR_CHARS long."""
    kept = []
    for text in itertools.islice(said, ERRORS_KEPT):
        line = " / ".join(part.strip() for part in str(text).splitlines() if part.strip())
        kept.append(line if len(line) <= ERROR_CHARS else line[:ERROR_CHARS - 1].rstrip() + "…")
    return kept


def shot_for(look: Look, width: int, scheme: str, dest: Path) -> Shot:
    return Shot(look.id, look.page, width, scheme, dest.name)


# Why a shot failed, one wording for every driver (the cases the contract above lists)
NO_RESPONSE = "the page sent no response"
UNMEASURED = "the page could not be measured (its width, height and colour-scheme setting)"


def not_loaded(seconds: float) -> str:
    """The page's load event did not fire within `seconds`, the driver's own bound."""
    return f"the page did not finish loading in {seconds} s"


def answered(status: int) -> str:
    return f"the page answered {status}"


def never_appeared(selector: str) -> str:
    return f"`{selector}` never appeared"


def landing_fault(landed: str | None, look: Look) -> str:
    """Why the page did not end on the page the look names, or '' when it did: the paths are compared, never the
    query or fragment. `landed` is the address it ended on (a full URL or a path); None or '' is no address. The one
    rule and wording for the two drivers and for `factory look --plan`."""
    path = urlsplit(landed).path if landed else ""
    if path == urlsplit(look.page).path:
        return ""
    where = repr(path) if path else "no address"  # a path is quoted; the plain words are not one
    return f"the page ended on {where}, not on {look.page!r}, the page the look names"


class Driver(Protocol):
    load_seconds: float  # how long a page may take to fire its load event, the driver's own bound

    def shoot(self, base: str, look: Look, width: int, scheme: str, dest: Path) -> Shot: ...
    def close(self) -> None: ...

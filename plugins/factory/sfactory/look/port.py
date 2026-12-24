"""The port a look is taken through, in the factory's words: open a page of the served app at a width in a colour
scheme, and keep the image and the facts. The rules every adapter keeps are proved by one conformance suite
(tests/test_look_port.py), run against `providers.memory.MemoryDriver` always and against every real adapter
(`providers.chrome.ChromeDriver` first):

- `shoot` returns a `Shot`; it never raises for the page's own faults. A look fails only when the page does not draw: a
  load that never finishes, a status of 400 or above, a landing on another path than the look's, a `wait` selector
  that never appears, or a page that cannot be measured are a Shot with `ok` False, a `why`, and no file at `dest`.
- `ok` True means the image is at `dest` and `status` is below 400. How the page looks is evidence for the person, never
  a failure: `scheme_applied` (whether the browser applied the requested `prefers-color-scheme`), sideways overflow and
  console errors are facts on the Shot.
- An image is at most MAX_HEIGHT tall: a taller page is cut there, and `height` and `cut_at` say so.
- `DriverError` is raised only when the browser itself fails, so the look could not be taken at all (the step's
  "not looked")."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from .spec import Look

MAX_HEIGHT = 6000  # the tallest image a shot keeps, in CSS pixels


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
    height: int | None = None  # the page's full height
    cut_at: int | None = None  # the image's height when the page was taller than MAX_HEIGHT

    def record(self) -> dict[str, Any]:
        return asdict(self)


def shot_for(look: Look, width: int, scheme: str, dest: Path) -> Shot:
    return Shot(look.id, look.page, width, scheme, dest.name)


class Driver(Protocol):
    def shoot(self, base: str, look: Look, width: int, scheme: str, dest: Path) -> Shot: ...
    def close(self) -> None: ...

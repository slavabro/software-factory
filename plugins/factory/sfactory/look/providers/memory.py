"""The in-memory driver: the port's reference adapter. A page is described, not served: the conformance suite always
runs against it, and a test of anything above the port (run.py, cli.py) uses it."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit
from pathlib import Path

from ..port import MAX_HEIGHT, DriverError, Shot, kept_errors, shot_for
from ..spec import Look

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")  # a 1x1 image


@dataclass(frozen=True)
class Page:
    status: int = 200
    loads: bool = True
    selectors: frozenset[str] = frozenset()
    emulates: bool = True  # the browser applies the requested prefers-color-scheme
    min_width: int = 0  # narrower than this, the page overflows sideways
    errors: tuple[str, ...] = ()  # what each console error says
    height: int = 900
    measurable: bool = True  # the page answers the measuring script
    lands: str = ""  # the path the browser ends on (a redirect); "" for the look's own


class MemoryDriver:
    def __init__(self, pages: dict[str, Page], broken: bool = False):
        self.pages, self.broken, self.closed = pages, broken, False

    def shoot(self, base: str, look: Look, width: int, scheme: str, dest: Path) -> Shot:
        if self.broken:
            raise DriverError("the browser stopped answering")
        shot = shot_for(look, width, scheme, dest)
        page = self.pages.get(look.page, Page(status=404))
        if not page.loads:
            shot.why = "the page did not finish loading in 30 s"
            return shot
        shot.status = page.status
        if page.status >= 400:  # (the memory driver always has a response)
            shot.why = f"the page answered {page.status}"
            return shot
        landed = urlsplit(page.lands or look.page).path
        if landed != urlsplit(look.page).path:
            shot.why = f"the page ended on {landed or 'no address'}, not the {look.page} the look names"
            return shot
        if look.wait and look.wait not in page.selectors:
            shot.why = f"`{look.wait}` never appeared"
            return shot
        if not page.measurable:
            shot.why = "the page could not be measured (its width, height and colour-scheme setting)"
            return shot
        shot.scheme_applied = page.emulates
        shot.overflow_x, shot.height = width < page.min_width, page.height
        shot.errors, shot.messages = len(page.errors), kept_errors(page.errors)
        shot.cut_at = MAX_HEIGHT if page.height > MAX_HEIGHT else None
        dest.write_bytes(PNG)
        shot.ok = True
        return shot

    def close(self) -> None:
        self.closed = True

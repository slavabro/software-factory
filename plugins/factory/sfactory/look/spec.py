"""What a design asks to be looked at: the fenced toml block under its `## Looks` heading, and the `look:ID` citations in
its criteria. Pure text in, records and problems out; the values are checked by settings.py, their one owner."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass

from . import settings
from .settings import LookSettings

ID = re.compile(r"[a-z0-9][a-z0-9-]*")
CITE = re.compile(r"\blook:([a-z0-9][a-z0-9-]*)")
HEADING = re.compile(r"^## Looks\s*$", re.M)
CRITERIA = re.compile(r"^## Acceptance Criteria\s*$", re.M)
ITEM = re.compile(r"- \[[ xX]\] +")
NOT_A_WRAP = re.compile(r"[-*+] |\d+\. |#|```")
BLOCK = re.compile(r"```toml\n(.*?)```", re.S)
KEYS = {"id", "page", "widths", "schemes", "wait", "settle_ms"}


@dataclass(frozen=True)
class Look:
    id: str
    page: str  # a path on the served app, starting with "/"
    widths: tuple[int, ...]
    schemes: tuple[str, ...]
    wait: str  # a CSS selector that must be present before the shot; "" for none
    settle_ms: int


def section(text: str, heading: re.Pattern[str] = HEADING) -> str:
    """The body of a `##` section (`## Looks` unless another heading is given), "" when the design has none."""
    found = heading.search(text)
    if not found:
        return ""
    rest = text[found.end():]
    after = re.search(r"^## ", rest, re.M)
    return rest[:after.start()] if after else rest


def criteria(text: str) -> list[str]:
    """The checkbox items under `## Acceptance Criteria`, each as one line: a wrapped line is joined to its item."""
    items: list[str] = []
    inside = False
    for line in section(text, CRITERIA).splitlines():
        stripped = line.strip()
        if found := ITEM.match(stripped):
            items.append(stripped[found.end():])
            inside = True
        elif inside and stripped and not NOT_A_WRAP.match(stripped):
            items[-1] += " " + stripped
        else:
            inside = False
    return items


def cited(text: str) -> set[str]:
    """The look ids the design cites: a `look:ID` in an acceptance criterion, the one place a citation means "this
    criterion holds when that look is taken". Written anywhere else (a test's expected text, the checklist) it cites
    nothing."""
    return {ident for item in criteria(text) for ident in CITE.findall(item)}


def cited_by(text: str, looks: list[Look]) -> list[tuple[Look, list[str]]]:
    """Each declared look with the acceptance criteria that cite it."""
    items = criteria(text)
    return [(look, [item for item in items if look.id in CITE.findall(item)]) for look in looks]


def read(text: str, defaults: LookSettings) -> tuple[list[Look], list[str]]:
    """(the looks, the problems) of a design's text. No `## Looks` heading: no looks and no problems. A design with no
    looks has no such heading; one with a heading must hold looks."""
    problems: list[str] = []
    looks: list[Look] = []
    if not HEADING.search(text):
        return looks, [f"`look:{c}` is cited but the design has no `## Looks` section" for c in sorted(cited(text))]
    body = section(text)
    blocks = BLOCK.findall(body)
    if len(blocks) != 1:
        return looks, ["the `## Looks` section holds exactly one ```toml block of [[look]] tables; a design with no looks omits the section"]
    try:
        raw = tomllib.loads(blocks[0])
    except tomllib.TOMLDecodeError as e:
        return looks, [f"the `## Looks` block is not valid toml: {e}"]
    if not raw.get("look"):
        return looks, ["the `## Looks` block has no [[look]] table; a design with no looks omits the section"]
    for key in raw:
        if key != "look":
            problems.append(f"`## Looks`: unknown key `{key}` (only [[look]] tables)")
    for n, item in enumerate(raw.get("look", []), 1):
        where = f"look {n}"
        before = len(problems)
        unknown = set(item) - KEYS
        if unknown:
            problems.append(f"{where}: unknown keys {', '.join(sorted(unknown))}")
        ident = str(item.get("id", ""))
        if not ID.fullmatch(ident):
            problems.append(f"{where}: `id` is lowercase letters, digits and dashes")
        elif any(ident == other.id for other in looks):
            problems.append(f"{where}: id `{ident}` is used twice")
        page = str(item.get("page", ""))
        if not page.startswith("/") or "://" in page or page.startswith("//"):
            problems.append(f"{ident or where}: `page` is a path on the served app, starting with /")
        widths = item.get("widths", list(defaults.widths))
        schemes = item.get("schemes", list(defaults.schemes))
        settle = item.get("settle_ms", defaults.settle_ms)
        for problem in (settings.widths_problem(widths), settings.schemes_problem(schemes), settings.settle_problem(settle)):
            if problem:
                problems.append(f"{ident or where}: {problem}")
        if len(problems) > before:
            continue
        looks.append(Look(ident, page, tuple(widths), tuple(schemes), str(item.get("wait", "")), settle))
    known = {look.id for look in looks}
    for ident in sorted(cited(text) - known):
        problems.append(f"`look:{ident}` is cited but no [[look]] has that id")
    return looks, problems

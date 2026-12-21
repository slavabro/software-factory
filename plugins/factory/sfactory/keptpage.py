"""A page an agent keeps for a person to read (a report step's `brief.html`): how a face shows it, and whether it draws
there. The one owner of the sandbox it is shown in, of the pictures it names beside itself, and of the check a step runs on
what it made. Standard library only.

    shown(path, limit) -> bytes    the page as a face serves it: the pictures beside it inlined
    problems(path) -> list[str]    what would not draw, or must not be there; [] when it is sound
    factory page check PATH        a page, or a folder's pages: prints the problems, exit 1; silent and 0 when sound (a
                                   folder with no page is sound: what a step must make is its `makes`)
    factory page style             the Desk's colours, type sizes and spacing as CSS, to paste into a page's <style>
"""

from __future__ import annotations

import argparse
import base64
import re
from html.parser import HTMLParser
from pathlib import Path

from .ui import tokens

LIMIT = 8 * 1024 * 1024  # a page as served, its pictures inlined
PAGES = frozenset({".html", ".htm"})
SANDBOX = "allow-popups allow-popups-to-escape-sandbox"  # links open; no script, no form, no same origin
LOADS = "default-src 'none'; img-src data:; font-src data:; style-src 'unsafe-inline'"  # only what the file itself holds
STRICT = {"Content-Security-Policy": f"sandbox; {LOADS}"}  # any other file of a run, served as it is
HEADERS = {  # a kept page
    "Content-Security-Policy": f"sandbox {SANDBOX}; {LOADS}; base-uri 'none'; form-action 'none'; frame-ancestors 'self'",
    "X-DNS-Prefetch-Control": "off",
}
PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
            ".webp": "image/webp", ".svg": "image/svg+xml"}
FORBIDDEN = frozenset({"script", "iframe", "frame", "object", "embed", "form", "base", "link", "video", "audio", "source"})
_SRC = re.compile(r"""(<(?:img|image)\b(?:[^>"']|"[^"]*"|'[^']*')*?\s(?:src|href|xlink:href)\s*=\s*)(["'])(.*?)\2""",
                  re.I | re.S)
_CSS_LOADS = re.compile(r"""@import|url\((?!\s*['"]?(?:data:|#))|image-set\(\s*['"](?!data:)""", re.I)
PAINTS = frozenset({"style", "fill", "stroke", "filter", "mask", "clip-path", "cursor", "marker", "marker-start",
                    "marker-mid", "marker-end"})  # attributes whose value is CSS: a url() there loads


def _beside(folder: Path, ref: str) -> Path | None:
    """The picture `ref` names inside `folder`, or None: never a scheme, never a path that leaves the folder."""
    if not ref or ":" in ref or ref.startswith(("/", "#")):
        return None
    target = (folder / ref).resolve()
    if target.suffix.lower() not in PICTURES or not target.is_relative_to(folder.resolve()) or not target.is_file():
        return None
    return target


def shown(path: Path, limit: int = LIMIT) -> bytes:
    """The page's bytes, each picture beside it turned into a `data:` URL while the whole stays within `limit`; a page
    longer than `limit` is cut there."""
    data = path.read_bytes()
    if len(data) > limit:
        return data[:limit]
    size = len(data)

    def inline(found: re.Match[str]) -> str:
        nonlocal size
        picture = _beside(path.parent, found[3])
        if picture is None:
            return found[0]
        url = f"data:{PICTURES[picture.suffix.lower()]};base64,{base64.b64encode(picture.read_bytes()).decode()}"
        if size + len(url) - len(found[3]) > limit:
            return found[0]
        size += len(url) - len(found[3])
        return f"{found[1]}{found[2]}{url}{found[2]}"

    return _SRC.sub(inline, data.decode("utf-8", "surrogateescape")).encode("utf-8", "surrogateescape")


class _Check(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []
        self.viewport = False
        self._style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        self._style = tag == "style"
        if tag in FORBIDDEN:
            self.found.append(f"<{tag}> does not run or load where the page is shown: use HTML, CSS and inline SVG")
            return
        if tag == "meta":
            self.viewport = self.viewport or values.get("name", "").lower() == "viewport"
            if values.get("http-equiv", "").lower() == "refresh":
                self.found.append("<meta http-equiv=refresh> does nothing there")
        for name, value in values.items():
            if name.startswith("on"):
                self.found.append(f"<{tag} {name}>: no script runs")
            elif name == "srcset":
                self.found.append(f"<{tag} srcset>: name one picture in src")
            elif name == "background":
                self.found.append(f"<{tag} background>: nothing loads from it; use CSS colours or an <img>")
            elif name in PAINTS and _CSS_LOADS.search(value):
                self.found.append(f"<{tag} {name}>: nothing loads from a url(); use inline SVG or an <img>")
        if tag in ("img", "image", "feimage"):  # the parser lowers feImage
            ref = values.get("src") or values.get("href") or values.get("xlink:href") or ""
            if not ref.startswith(("data:", "#")):
                self.found.append(f"picture `{ref[:80]}` is not drawn: save it beside the page and name it in a quoted "
                                  f"src, or use a data: URL ({LIMIT // 1024 // 1024} MB in all)")
        elif tag == "use" and not (values.get("href") or values.get("xlink:href") or "#").startswith("#"):
            self.found.append("<use> can only point inside the page")
        elif tag in ("a", "area"):
            self._link(values)

    def _link(self, values: dict[str, str]) -> None:
        ref = values.get("href", values.get("xlink:href"))
        if ref is None or ref.startswith("#"):
            return
        if not ref.startswith("https://") or values.get("target") != "_blank":
            self.found.append(f'link `{ref[:80]}`: link an https:// address with target="_blank", or #section; name a '
                              "file of the run in words (it is under Everything else)")
        elif "opener" in values.get("rel", "").lower().split():
            self.found.append(f"link `{ref[:80]}`: rel=opener is not allowed")

    def handle_endtag(self, tag: str) -> None:
        self._style = False

    def handle_data(self, data: str) -> None:
        if self._style and _CSS_LOADS.search(data):
            self.found.append("<style>: nothing loads with @import or url(); use inline SVG or an <img>")


def problems(path: Path) -> list[str]:
    """What is wrong with the page as it would be served; [] when it is sound."""
    if not path.is_file():
        return ["no such file"]
    if path.stat().st_size > LIMIT:
        return [f"over {LIMIT // 1024 // 1024} MB"]
    check = _Check()
    check.feed(shown(path).decode("utf-8", "replace"))
    check.close()
    if not check.viewport:
        check.found.append('add <meta name="viewport" content="width=device-width,initial-scale=1">: it is read on a phone')
    return list(dict.fromkeys(check.found))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="factory page", description="A page made for a person: will it draw where it is "
                                 "shown, and the Desk's look for it.")
    ap.add_argument("action", choices=["check", "style"])
    ap.add_argument("path", type=Path, nargs="?", help="for check: a page, or a folder: every page in it")
    args = ap.parse_args(argv)
    if args.action == "style":
        print(tokens.css_vars(), end="")
        return 0
    if args.path is None:
        ap.error("check needs a page or a folder")
    pages = (sorted(p for p in args.path.iterdir() if p.suffix.lower() in PAGES) if args.path.is_dir() else [args.path])
    found = [f"{page.name}: {line}" for page in pages for line in problems(page)]
    for line in found:
        print(line)
    return 1 if found else 0

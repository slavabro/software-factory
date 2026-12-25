"""The merge question's page (`brief.html`) and its one sentence (`finding.txt`), made by code from what the run's
steps recorded: the checks on the commit asked about, the looks at its pages, the evals, the review gate's block
(`factory step merge-brief`). Each is said in the words of the step that recorded it, so the page says nothing a
record does not, and no agent comes after the review and CI to change the head a person approves (engineering
rules §7; `sdlc.unchecked_heads`). What the change is, in prose, is the decision's written summary.
"""

from __future__ import annotations

import html
import json
import re
import shutil
from pathlib import Path
from typing import Callable

from .ui import tokens

SECTIONS = (  # (input, heading): in the order a person reads them before a merge
    ("checks", "Checks on the commit you are asked about"),
    ("looks", "Looks at its pages"),
    ("evals", "Evals"),
    ("review", "Review gate"),
)
MISSING = "Not recorded by this run."
_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


class MergeBriefError(Exception):
    pass


def _text(given: Callable[[str], str], name: str) -> str | None:
    path = given(name)
    if not path or not Path(path).is_file():
        return None
    return Path(path).read_text(errors="replace")


def _inline(line: str) -> str:
    """One line of a step's markdown as HTML: escaped, with its `code`, and a link as its words alone (a picture is
    shown, not linked)."""
    words = _LINK.sub(lambda m: m.group(1), line)
    return _CODE.sub(lambda m: f"<code>{m.group(1)}</code>", html.escape(words, quote=False))


def _body(text: str) -> str:
    """A step's markdown as paragraphs and a list; its own top heading is the section's."""
    out: list[str] = []
    items: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("- "):
            items.append(f"<li>{_inline(line[2:])}</li>")
            continue
        if items:
            out.append("<ul>" + "".join(items) + "</ul>")
            items = []
        if not line or line.startswith("# "):
            continue
        out.append(f"<h3>{_inline(line.lstrip('#').strip())}</h3>" if line.startswith("#") else f"<p>{_inline(line)}</p>")
    if items:
        out.append("<ul>" + "".join(items) + "</ul>")
    return "".join(out)


def _pictures(looks_md: str, out: Path) -> str:
    """The images the look step took, copied beside the page, each with what it shows."""
    folder = Path(looks_md).parent
    record = folder / "looks.json"
    try:
        shots = json.loads(record.read_text()).get("looks", []) if record.is_file() else []
    except ValueError:
        return ""
    figures = []
    for shot in shots:
        src = folder / "looks" / str(shot.get("file", ""))
        if not shot.get("ok") or not shot.get("file") or not src.is_file():
            continue
        (out / "looks").mkdir(exist_ok=True)
        shutil.copyfile(src, out / "looks" / src.name)
        said = html.escape(f"look:{shot['id']} at {shot['width']} px, {shot['scheme']} ({shot.get('page', '')})")
        figures.append(f'<figure><img src="looks/{html.escape(src.name)}" alt="{said}"><figcaption>{said}'
                       "</figcaption></figure>")
    return "".join(figures)


def write(given: Callable[[str], str], out: Path) -> str:
    """Write brief.html and finding.txt into `out` from the step's inputs (`given(name)`: a file's path, or ""). The
    sentence is the checks' own first line: what is asked is the merge of the commit they ran on. Returns the summary."""
    checks = _text(given, "checks")
    if not checks or not checks.strip():
        raise MergeBriefError("give the checks' record (input `checks`): the merge question is asked about the commit "
                              "they ran on")
    finding = checks.strip().splitlines()[0].strip()
    (out / "finding.txt").write_text(finding + "\n")
    parts = []
    for name, heading in SECTIONS:
        text = checks if name == "checks" else _text(given, name)
        body = _body(text) if text else f"<p>{MISSING}</p>"
        if name == "looks" and text:
            body += _pictures(given(name), out)
        parts.append(f"<section><h2>{html.escape(heading)}</h2>{body}</section>")
    page = ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            '<meta name="viewport" content="width=device-width,initial-scale=1"><title>The merge</title>'
            f"<style>{tokens.css_vars()}"
            "body{font-family:var(--sans);background:var(--bg);color:var(--fg);margin:0;padding:var(--space-m);"
            "color-scheme:light dark;max-width:60rem}"
            "h1{font-size:var(--size-finding)}h2{font-size:var(--size-body);margin-top:var(--space-l)}"
            "section{border-top:1px solid var(--border);padding-top:var(--space-s)}"
            "code{font-family:var(--mono)}img{max-width:100%;height:auto;border:1px solid var(--border)}"
            "figcaption{color:var(--muted);font-size:var(--size-note)}</style></head><body>"
            f"<h1>{_inline(finding)}</h1>{''.join(parts)}</body></html>\n")
    (out / "brief.html").write_text(page)
    return f"The merge question's page from the run's records: checks, looks, evals and the review gate ({finding})"

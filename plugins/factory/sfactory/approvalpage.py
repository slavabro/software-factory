"""The pages a person reads before an approval (`brief.html`) and their one sentence (`finding.txt`), made by code
from what the run's steps recorded (engineering rules §7), each in the words of the step that recorded it, so a page
says nothing a record does not:

    merge(given, out)                     the merge question (`factory step merge-brief`): the checks on the commit
                                          asked about, the looks at its pages, the evals, the review gate's block. No
                                          agent comes after the review and CI to change the head a person approves
                                          (`sdlc.unchecked_heads`).
    design(given, design, key, out)       the design approval (`factory step design-brief`): the design's own
                                          plain-language review (REVIEW.md, beside it) and the looks it will get.

What the change is, in prose, is the decision's written summary; the design's files, mockup and scope are the
decision's own views.
"""

from __future__ import annotations

import html
import json
import re
import shutil
from pathlib import Path
from typing import Callable

from .ui import tokens

CHECKS = ("checks", "Checks on the commit you are asked about")  # the merge brief's one input it cannot go without
MISSING = "Not recorded by this run."
_CODE = re.compile(r"`([^`]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


class PageError(Exception):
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


def _pictures(kept: str, out: Path) -> str:
    """The images a look step took, beside the record it kept (its looks.json), copied beside the page, each with what
    it shows; "" for a record with none."""
    folder = Path(kept).parent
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


def _page(title: str, finding: str, sections: list[tuple[str, str]], out: Path) -> None:
    """Write finding.txt and brief.html: the sentence as the page's heading, then each (heading, body HTML)."""
    (out / "finding.txt").write_text(finding + "\n")
    parts = "".join(f"<section><h2>{html.escape(h)}</h2>{body}</section>" for h, body in sections)
    page = ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{html.escape(title)}</title><style>{tokens.css_vars()}"
            "body{font-family:var(--sans);background:var(--bg);color:var(--fg);margin:0;padding:var(--space-m);"
            "color-scheme:light dark;max-width:60rem}"
            "h1{font-size:var(--size-finding)}h2{font-size:var(--size-body);margin-top:var(--space-l)}"
            "section{border-top:1px solid var(--border);padding-top:var(--space-s)}"
            "code{font-family:var(--mono)}img{max-width:100%;height:auto;border:1px solid var(--border)}"
            "figcaption{color:var(--muted);font-size:var(--size-note)}</style></head><body>"
            f"<h1>{_inline(finding)}</h1>{parts}</body></html>\n")
    (out / "brief.html").write_text(page)


def merge(given: Callable[[str], str], out: Path, shown: list[tuple[str, str]]) -> str:
    """The merge question's page from the step's inputs (`given(name)`: a file's path, or ""): the checks, then each
    of `shown` (input, heading: what the step is given, in its order). The sentence is the checks' own first line:
    what is asked is the merge of the commit they ran on. Returns the summary."""
    checks = _text(given, "checks")
    if not checks or not checks.strip():
        raise PageError("give the checks' record (input `checks`): the merge question is asked about the commit "
                        "they ran on")
    finding = checks.strip().splitlines()[0].strip()
    sections = []
    for name, heading in [CHECKS, *((n, h) for n, h in shown if n != CHECKS[0])]:
        text = checks if name == CHECKS[0] else _text(given, name)
        body = _body(text) + _pictures(given(name), out) if text else f"<p>{MISSING}</p>"
        sections.append((heading, body))
    _page("The merge", finding, sections, out)
    return (f"The merge question's page from the run's records: "
            f"{', '.join([CHECKS[0], *(n for n, _ in shown if n != CHECKS[0])])} ({finding})")


ANSWERED_AT_THE_ASK = "Approval"  # REVIEW.md's boxes for a person reading the file; at the ask, its buttons answer
DECIDE_FIRST = ("what this does", "open questions", "key decisions", "promises that change")  # what the person
# decides on leads the page, in this order; the rest (data, files) follows as REVIEW.md has it


def _sections(text: str) -> list[tuple[str, str]]:
    """A markdown file's `## ` sections as (heading, its text), the part before the first left out."""
    found: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("## "):
            found.append((line[3:].strip(), []))
        elif found:
            found[-1][1].append(line)
    return [(h, "\n".join(body)) for h, body in found]


def design(given: Callable[[str], str], design_file: Path, key: str, out: Path) -> str:
    """The design approval's page: the design's REVIEW.md (beside it), section by section as its author wrote it, then
    the looks it will get (input `looks`). The sentence is its "What This Does" sentence. Returns the summary."""
    review = design_file.parent / "REVIEW.md"
    if not review.is_file():
        raise PageError(f"no REVIEW.md beside the design {design_file}: the design step writes it, and the approval "
                        "is asked from it")
    sections = [(h, body) for h, body in _sections(review.read_text()) if h != ANSWERED_AT_THE_ASK]
    rank = {h: i for i, h in enumerate(DECIDE_FIRST)}
    sections.sort(key=lambda s: rank.get(s[0].lower(), len(DECIDE_FIRST)))  # stable: the rest keep their order
    does = next((body for h, body in sections if h.lower() == "what this does"), "")
    first = next((line.strip() for line in does.splitlines() if line.strip() and not line.lstrip().startswith(
        ("-", ">"))), "")
    finding = f"Approve the design of task {key}" + (f": {first}" if first else "")
    looks = _text(given, "looks")
    shown = [(h, _body(body)) for h, body in sections]
    shown.append(("Looks it will get", _body(looks) if looks else f"<p>{MISSING}</p>"))
    _page("The design", finding, shown, out)
    return f"The design approval's page from REVIEW.md and the looks plan ({finding})"

# #433: The approval report is a visual page I can decide from, not a wall of text

**Design:** reviewed

## Description

The card the principal approves from is a long Markdown document among other long text, so they cannot tell what is asked of
them. The report step will make a short visual page (`brief.html`, designed by the agent from brief guidelines): what is
asked, the main considerations and the data behind them. `finding.txt` says the ask in one sentence. The Inbox shows that
sentence, the page, one fold for everything else and small answer buttons; it does not explain what each answer does. This
holds for the design approval, the merge approval, and any flow that adds the `factory:report` step.

The branch `slavabro/brief-page` (commit `0ab448e`, read it with `git show 0ab448e`) is a starting point. It is kept in part and
changed where this design differs: the panel no longer buries the page, screenshots can be shown, a page that would not draw is
sent back to the agent, the sandbox policy has one owner, and pinned or copied flows keep working.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/keptpage.py` | Create | The one owner of a kept page: sandbox flags and headers, images beside the page inlined, the check, `factory page check` and `factory page style` |
| 2 | `plugins/factory/sfactory/cli.py` | Modify | Dispatch `factory page`; docstring line |
| 3 | `plugins/factory/sfactory/brief.py` | Modify | The brief and its case carry `finding`; the terminal prints it; the report page and its pictures are not listed as a mockup |
| 4 | `plugins/factory/skills/report/SKILL.md` | Modify | Rewrite: short guidelines for a visual page |
| 5 | `plugins/factory/sdlc/blocks/report.toml` | Modify | `does` says what the step makes; its `[defaults]` carry `makes` and the page check, so every flow that adds the step has both |
| 6 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | `report`, `report-merge`: short instructions, no `makes` of their own (the block's apply); both approvals show `brief.html` |
| 7 | `plugins/factory/sdlc/flows/design-to-main.json` | Modify | `report-merge` instructions; `approve-merge` shows `brief.html` |
| 8 | `engine/engine/factory.py` | Modify | Export `keptpage` |
| 9 | `engine/engine/desk/server.py` | Modify | A kept HTML page is served through `keptpage` |
| 10 | `engine/engine/desk/inbox_pages.py` | Modify | A decision with a page, in the panel and on `/decide`, shows the ask, the page, one fold and small answers |
| 11 | `engine/engine/desk/pages.py` | Modify | Styles for the frame, the wider panel and the small answers |
| 12 | `plugins/factory/sfactory/reports/__init__.py` | Modify | Docstring: `brief.html` |
| 13 | `plugins/factory/sfactory/reports/cli.py` | Modify | Docstring: `brief.html` |
| 14 | `plugins/factory/sfactory/reports/model.py` | Modify | Docstring: `brief.html` |
| 15 | `docs/factory-sdlc.md` | Modify | The report before an approval; where the brief shows |
| 16 | `docs/BACKLOG.md` | Modify | D-55 records the amendment |
| 17 | `docs/VISION.md` | Modify | What an approval shows |
| 18 | `tests/test_keptpage.py` | Create | The check, the inlining, the command |
| 19 | `tests/test_report_steps.py` | Modify | The block, the flows, the skill, and the step end to end |
| 20 | `tests/test_brief.py` | Modify | The finding and the mockup view |
| 21 | `engine/tests/test_flow_desk.py` | Modify | The panel, the decision page, the served headers |

## Technical Design

### Flow of the page

```
report step (agent)                     check (the block's `after`)          approval (the principal)
  $FACTORY_OUT/brief.html   --------->  factory page check   -------->  Inbox row:   finding.txt
  $FACTORY_OUT/*.png (pictures)         problems go back to the         Inbox panel: finding, the page, "Everything else", answers
  $FACTORY_OUT/finding.txt (the ask)    agent (check_retries)           /decide:     the same, a form in the open
                                                                        terminal:    finding, the page's path
                         served by /kept:  keptpage.shown() inlines the pictures; keptpage.HEADERS sandbox it
```

The page stays a kept file: nothing new is stored, no schema changes, no migration. A decision changes no state outside the
existing approval action.

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| What the agent is held to | Short guidelines; no template, no content check | The principal: "No tight harness or template on the agent's response" |
| How a page looks at home in the Desk | `factory page style` prints the Desk's tokens (`ui/tokens.py`) as CSS; the skill asks the agent to paste them in | The principal: "follows the design of the system". The page loads nothing, so the values must be inside it, and a command works from any project. It gives the look only; the layout stays the agent's |
| What is checked | Only that the page draws as written: nothing blocked by the sandbox, pictures present, links that work, a viewport | A blocked script or picture leaves a silent hole the agent never sees; this is mechanical, not editorial |
| Where the check runs | An `after` action in the block's `[defaults]`, beside `makes` | It gives the agent the problems and a retry; a `makes` failure would only fail the run. On the block, any flow that adds `factory:report` gets both without repeating them |
| What the check is given | The step's output folder: every HTML page in it, and none is fine | A copied or pinned flow whose step sets `makes = ["brief.md"]` inherits the block's check and must pass; a page that should be there and is not is caught by `makes` |
| Scripts in the page | None | CSS, inline SVG and `<details>` give the visuals and folding. Scripts in agent-written HTML, which may quote untrusted PR text, are not worth it |
| Pictures | A relative `<img src>` beside the page, inlined when served | An agent cannot type base64; the file also opens as it is on disk |
| Links | `https://…` with `target="_blank"`, or `#…` | A sandboxed frame cannot reach Desk pages (the cookie is SameSite=Strict) and the panel already lists the run's files |
| Popups from the page | Allowed to leave the sandbox, for kept HTML only | Without it a link to GitHub opens with no scripts and is broken. Files of the change (`/changed`) keep the strict policy |
| The panel and `/decide` around a page | The ask in one sentence, page, one fold "Everything else" (also holds "Open the whole brief" and "Open the run"), answers; a form to tick stays in the open | The principal: the focus is the supporting data and what is asked, not the decision. The case's question, why and "What each answer does" are not drawn beside a page; what a step did write of them (`words.txt`, `decisions.json`) is in the fold. With no `finding.txt`, the ask is the decision's name and its `shows` goes in the fold |
| Answer buttons beside a page | The Desk's small answers, `q-acts`, the style of a queue row: 36px on a desk, 44px on a phone | The principal: "small buttons follows the design of the system" |
| What the page leads with | What is asked, then the main considerations and their data; no account of what approving or rejecting does, no option cards | Same request; approve and reject are common knowledge |
| The frame's height | 70vh, scrolling by itself, with "Open the page full size" above it | With no script and no same origin nothing can size the frame to its content. On a phone the first thing to tap is the full-size page |
| Panel width | 960px on a desk when it holds a page (640px otherwise) | A page in 640px reads as a phone layout |
| Runs in flight and project copies of the flows | The skill says the step's required file wins | A run pins its flow at start but takes the skill from the running build; an old flow still asking for `brief.md` must pass. The Desk still draws a kept `.md` |
| Quick change | No report step added | Its own description promises none; see Open Questions |

### Code

```python
# plugins/factory/sfactory/keptpage.py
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
```

```python
# plugins/factory/sfactory/cli.py  (in main(), beside the `look` dispatch)
    if argv[lead:lead + 1] == ["page"]:  # a page a step made for a person: will it draw where it is shown
        from . import keptpage

        return keptpage.main(argv[lead + 1:])
```

In the module docstring add, after the `factory notify` line, two lines:
`    factory page check PATH                a page made for a person draws as written where it is shown (keptpage.py)`
`    factory page style                     the Desk's look as CSS, to paste into such a page`

```python
# plugins/factory/sfactory/brief.py  (import keptpage; the two constants become)
PAGES = keptpage.PAGES
PICTURES = frozenset(keptpage.PICTURES)

# (replaces _mockup)
def _mockup(kept: list[dict[str, Any]], rec: dict[str, Any], run: runlog.Run,
            listed: frozenset[tuple[str, str]] = frozenset(), **_: Any) -> dict[str, Any] | None:
    """Pages and pictures to look at. A file the review shows itself (`listed`) is not one, nor is what a listed page's
    step kept beside it: those are the report and its illustrations."""
    paged = {step for step, name in listed if _kind(name) == "page"}
    shown = [k for k in kept if k["kind"] in ("page", "picture") and k["from"] not in paged
             and (k["from"], k["name"]) not in listed]
    shown += [{**d, "name": d["title"], "from": "the change"} for d in written_files(run, rec)
              if d["kind"] in ("page", "picture")]
    if not shown:
        return None
    return {"text": "\n".join(f"- {k['name']} from {k['from']}" for k in shown), "items": shown}
```

```python
# plugins/factory/sfactory/brief.py  (in build(): after `root = Path(run.root)` add)
    listed = frozenset((w["from"], w["file"]) for w in review["files"])
# (the FACTS call becomes)
            made = FACTS[vid](rec=rec, root=root, detail=review["detail"], run=run, plan=plan, kept=kept,
                              records=used, listed=listed)
# (the returned dict gains, after "shows")
        "finding": first_sentence(_report_files(run).get("headline", "")),
# (in case(): the returned dict gains, before "headline"; its docstring names it: "finding" is the report's own sentence, or "")
        "finding": first_sentence(said.get("headline", "")),
```

```python
# plugins/factory/sfactory/brief.py  (in text(): after the `lines = [...]` header, before `group = ""`)
    if brief.get("finding"):  # a brief kept before this has none
        lines += [brief["finding"], ""]
```

```python
# engine/engine/factory.py  (the first sfactory import gains keptpage; add "keptpage" to __all__)
from sfactory import agent, agentresult, brief, closed, enginedeploy, enginesource, hostos, config, gh, cost, events, flow, identity, keptpage, outputs, rulesguard, runenv, runlog, runner, sdlc, sdlcdiff, sources, templates, usage  # noqa: E402,E501
```

```python
# engine/engine/desk/server.py  (import beside the other engine.factory imports)
from engine.factory import keptpage

# the constants become (the page and picture types and the limit have one owner)
KEPT_LIMIT = keptpage.LIMIT  # a kept file shows at most this many bytes
KEPT_TYPES = {**dict.fromkeys(keptpage.PAGES, "text/html; charset=utf-8"), **keptpage.PICTURES, ".pdf": "application/pdf"}

# Desk.kept: the last line becomes
        return self.shown_file(settings, run, args.get("name", ""), path.read_bytes(), back, kept=path)

# Desk.shown_file, whole
    @staticmethod
    def shown_file(settings: EngineSettings, run: Any, name: str, whole: bytes, back: str,
                   kept: Path | None = None) -> Response:
        """A file of a run as the Desk shows it: a page or a picture sandboxed (no script, no form, no network); text as
        a page of text with a way back. A page a step kept (`kept`: its file) has the pictures beside it inlined and
        may open its links."""
        suffix = Path(name).suffix.lower()
        kind = KEPT_TYPES.get(suffix)
        if kind and kept is not None and suffix in keptpage.PAGES:
            return Response(200, keptpage.shown(kept), kind, dict(keptpage.HEADERS))
        data = whole[:KEPT_LIMIT]
        if kind:
            return Response(200, data, kind, dict(keptpage.STRICT))
        note = f"The first {KEPT_LIMIT // 1024} KB." if len(whole) > KEPT_LIMIT else ""
        return Response(200, pages.text_page(settings, f"{run.process} · {name}", back, data.decode(errors="replace"),
                                             note, markdown=suffix == ".md"))
```

```python
# engine/engine/desk/inbox_pages.py  (import `from engine.factory import keptpage, ui`; replaces _file_html)
FOLDED = "documents, looks, checks, kept files"  # what "Everything else" holds, read while it is closed


def _drawn(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The files under review that are drawn in place: the report's page."""
    return [f for f in files if f.get("kind") == "page" and not f["missing"]]


def _ask(case: dict[str, Any], step_name: str) -> str:
    """What is asked, in one sentence, above a page: the report's own; else the decision's name ("Approve the design").
    Never the summary's first line, which says what was done."""
    return case.get("finding") or step_name


def _said(case: dict[str, Any], shows: str) -> str:
    """What a step wrote for the decision besides the finding (its words, an open question; with no finding, what the
    decision step says it shows), for the fold: a page takes their place, and nothing a step said is lost."""
    note = f"<p>{e(shows[:1].upper() + shows[1:])}.</p>" if shows and not case.get("finding") else ""
    return note + case_html(case | {"headline": ""}, "")


def _file_html(run: str, f: dict[str, Any]) -> str:
    """A file the decision's review names, in full: it is what is being decided about, so it is never a link only."""
    url = "" if f["missing"] else kept_url(run, f["seq"], f["name"])
    if f["missing"]:
        body = '<p class="note">Not kept in this run.</p>'
    elif _drawn([f]):  # drawn in place; the frame and the file's own policy let it run nothing
        return (f'<section class="part view"><p class="full-page"><a href="{e(url)}" target="_blank" rel="noopener">'
                f'Open the page full size</a></p><iframe class="kept-page" sandbox="{e(keptpage.SANDBOX)}" '
                f'src="{e(url)}" title="Report page: what you are deciding"></iframe></section>')
    elif f["text"] is not None:
        body = _brief_text(f["text"])
    else:
        body = f'<p>{link(url, "Open " + f["name"])}</p>'
    return (f'<section class="part view"><h3>📄 {e(f["name"])} <span class="note">from {e(f["from"])}</span>'
            f'</h3>{body}</section>')
```

```python
# engine/engine/desk/inbox_pages.py  (replaces _answers)
def _answers(item: dict[str, Any], form: str, then: str, drawn: bool = False) -> str:
    """The answers, at the foot of the panel: Approve is one press; a change needs its words; Reject asks again. Beside
    a report page (`drawn`) they are the small ones, and the link to the whole brief is in the fold, unless it is where
    the boxes are ticked."""
    page = "" if drawn and not item.get("boxes") else link(
        decide_url(item["run"], item["step"]), "Review and approve…" if item.get("boxes") else "Open the whole brief")
    if item.get("executor") != "engine":
        return f'<p>This run is in a developer’s session: answer it there.</p>{page}'
    if not form:
        return page
    note = f'<p class="note">{page}</p>' if page else ""
    return f'<div class="answers{" q-acts" if drawn else ""}">{_choices(item, form, then)}</div>{note}'


# engine/engine/desk/inbox_pages.py  (replaces panel)
def panel(item: dict[str, Any], detail: dict[str, Any], items: list[dict[str, Any]], chosen: dict[str, str],
          titles: dict[tuple[str, str], str], form: str) -> str:
    """One decision, ready to answer: the finding first. With a report page: the ask, the page, one fold, the answers.
    Without one, the case, the files under review and the rest folded."""
    case = item.get("case", {})
    at = next(n for n, i in enumerate(items) if key_of(i) == key_of(item))
    around = [inbox_url(chosen, key_of(items[n])) if 0 <= n < len(items) else "" for n in (at - 1, at + 1)]
    then = next((key_of(items[n]) for n in (at + 1, at - 1) if 0 <= n < len(items)), "")
    move = str(ui.pager(*around, at + 1, len(items))) if len(items) > 1 else ""
    on = ""
    if item.get("subject"):
        words = f'#{item["subject"]}' if item["subject"].isdigit() else ""
        on = subject_html(item["project"], item.get("target", ""), item["subject"], words) + " · "
    files = detail.get("files", [])
    drawn = _drawn(files)
    body = move + f'<p class="note">{on}waiting {e(since_words(item.get("since")))}</p>'
    if drawn:  # the ask in one sentence; the page says the rest, and nothing explains the answers
        body += f'<p class="finding">{e(_ask(case, item["step_name"]))}</p>'
    else:
        body += case_html(case, item.get("shows", ""))
    body += "".join(_file_html(item["run"], f) for f in drawn)
    more = _said(case, item.get("shows", "")) if drawn else ""
    more += "".join(_file_html(item["run"], f) for f in files if f not in drawn)
    read, kept = _read(item, detail.get("outputs", {}))
    if read:
        more += f'<h3>Read</h3><ul class="plain reading-list">{read}</ul>'
    if case.get("unknown"):
        more += details("Not known yet", '<ul>' + "".join(f"<li>{e(u)}</li>" for u in case["unknown"]) + "</ul>",
                        str(len(case["unknown"])))
    for v in detail.get("views", []):
        if v["applies"] and not v.get("pending") and not v.get("items") and v["text"].strip():
            more += details(v["name"], str(ui.prose(v["text"])))
    if kept:
        more += details("Files the steps kept", kept, str(len(detail.get("outputs", {}).get("kept", []))))
    run = link(run_url_of(item["project"], item["process"], item["run"]), "Open the run")
    if drawn:  # the links are reference too: the panel shows the ask, the page and the answers
        more += f'<p>{link(decide_url(item["run"], item["step"]), "Open the whole brief")}</p><p>{run}</p>'
        body += details("Everything else", more, FOLDED) + _trust(item, form)
    else:
        body += more + f'<p class="note">{run}</p>{_trust(item, form)}'
    foot = _answers(item, form, then, bool(drawn))
    body += f'<footer class="panel-foot">{foot}</footer>' if foot else ""
    kicker = " · ".join(e(x) for x in (item["step_name"], item["name"], project_label(item["project"])))
    return str(ui.panel("decision", kicker, title_of(item, titles), f'<div class="case">{body}</div>',
                        close=inbox_url(chosen), opened=True, cls="has-page" if drawn else ""))
```

```python
# engine/engine/desk/inbox_pages.py  (in decide_page)
# the line `parts += [_file_html(b["run"], f) for f in b["files"]]` becomes
    drawn, case = _drawn(b["files"]), b.get("case") or {}  # the later `case = ...` line goes
    if drawn:
        parts.insert(0, _said(case, b["shows"]))
    parts += [_file_html(b["run"], f) for f in b["files"] if f not in drawn]
    nothing = f'<p class="note">Nothing to show for: {e(", ".join(skipped))}.</p>' if skipped else ""
    if drawn:  # the page is what is read; a form, what could not be written and the answers stay in the open
        folded = "".join(parts) + nothing
        parts = [details("Everything else", folded, FOLDED)] if folded else []
# the later `if skipped:` becomes
    if nothing and not drawn:
        parts.append(nothing)
# the lines `top = ...` and `body = ...` near the end become
    if drawn:
        top = f'<p class="finding">{e(_ask(case, b["step_name"]))}</p>'
    else:
        top = case_html(case, b["shows"]) if case.get("headline") else lede(head_line)
    page = "".join(_file_html(b["run"], f) for f in drawn)
    body = f'<div class="case">{top}</div>{page}{"".join(parts)}<section class="card confirm">{act}</section>'
# and in the form's markup above, the line that wraps the buttons becomes
               + f'<div class="actions{" q-acts" if _drawn(b["files"]) else ""}">{buttons}</div></form>')
```

```css
/* engine/engine/desk/pages.py  (in the desk's CSS string, after `section.view h3{margin:0 0 6px}`) */
.full-page{margin:0}
.full-page a{display:inline-flex;align-items:center;min-height:var(--tap)}
iframe.kept-page{display:block;width:100%;height:70vh;resize:vertical;border:1px solid var(--border);border-radius:var(--radius)}
.drawer.has-page .drawer-panel{width:min(960px,100vw)}
.panel-foot .q-acts,.decide .q-acts{justify-content:flex-start}
```

```markdown
<!-- plugins/factory/skills/report/SKILL.md -->
---
name: report
description: Makes the page the principal reads before they approve a design or a merge, or when a flow presents data or a report to them — a short visual page showing what is asked, the main considerations and the data behind them. Use when a flow's "Write the report" step runs, or when asked to show the principal where a piece of work stands.
argument-hint: "[task key]"
metadata:
  department: cos
---

# Show the principal

Turn what the earlier steps made (design, review, checks, pull request, data) into **one page a person understands at a
glance**. They remember nothing about the task. The subject is `$FACTORY_SUBJECT`; facts come from `factory task show KEY`
and `gh pr view`. Present it as you would to a colleague at a whiteboard, in two minutes.

In `$FACTORY_OUT` write:

- `brief.html`: the page. Its design is yours: figures, a diagram, a mockup, a small table, whatever explains this best.
- `finding.txt`: what is asked of them, in one plain sentence. The Inbox shows it above the page.

The files the step requires win over these names: write what it asks for, in the format its name says.

## Big picture

- **What is asked, first.** The task in the reader's words: the problem and what is proposed or was built.
- **Then the main considerations**, the few things that could change their answer, each with the data that supports it.
  Say where the architecture changes or new infrastructure appears, and what nobody checked, as considerations.
- **Do not explain the answers.** No account of what approving, rejecting or waiting does, no option cards: the buttons
  are under the page. A real choice between designs is a consideration.
- **Show the data.** Figures, before and after. If the work changes something people see, the main picture is that thing,
  before and after, not how it is built. A wall of text is a failed page.
- **First view.** About one phone screen shows before scrolling: the ask and the strongest piece of data belong there.
  `finding.txt` is shown just above, so open with the problem and the proposal, not the same sentence again.
- **Short and human.** A few lines a section. A heading says its point in a sentence, never a form's label ("Size of the
  change"). File and test counts are not data for the reader. Fold detail in `<details>`.
- **Plain words.** Explain any term they may not know. Name a task or pull request by its title, number last.
- **Honest.** Read, never invent. Never answer for the principal.

Figures and colour: `factory:data-presentation`. Make the page look at home in the Desk: paste what `factory page style`
prints into its `<style>` and use those colours, type sizes and spaces.

## Where the page is shown

Sandboxed inside the Inbox: HTML, CSS and inline SVG; no scripts, forms or anything loaded from elsewhere. A picture is a
file copied into `$FACTORY_OUT` and named in a quoted relative `src`. A link is `https://` with `target="_blank"`, or
`#section`; name a file of the run in words ("the mockup, under Everything else"). It must read on a phone and in light
and dark (`color-scheme: light dark`). A state is always a word or a shape, never red against green alone.

Before you finish, run `factory page check "$FACTORY_OUT"` and fix what it prints.
```

```toml
# plugins/factory/sdlc/blocks/report.toml  (the `does` line, and [defaults] whole)
does = "Makes brief.html, the visual page the principal reads before they approve, from what the earlier steps left, and finding.txt, what is asked, in one sentence. The decision step lists the page in its review files. The engine's own facts (stages, times, proof) are on the Desk's Report page."

[defaults]
model = "sonnet"
budget_minutes = 15
makes = ["brief.html", "finding.txt"]
after = [{ name = "the page draws", run = "factory page check \"$FACTORY_OUT\"" }]
```

```json
// plugins/factory/sdlc/flows/feature-delivery.json  (step `report`; its `makes` goes, the block's applies; model, budget and inputs unchanged)
      "instructions": "Show the principal what they are approving: the design. The subject is task-$FACTORY_SUBJECT. Say briefly what the looks will cover (input `looks`): when they are not taken, say why and what stays unverified, in plain words."
```

```json
// plugins/factory/sdlc/flows/feature-delivery.json  (step `report-merge`; its `makes` goes, the block's applies; model, budget and inputs unchanged)
      "instructions": "Show the principal what they are approving: the merge. The subject is task-$FACTORY_SUBJECT. Say what the looks found (input `looks`): any failed look or page wider than the screen, and show the pictures that matter. When they were not taken, say why and what stays unverified, in plain words."
```

In both approvals of `feature-delivery.json` and in `approve-merge` of `design-to-main.json`, the review file `brief.md` becomes
`brief.html` (the `looks.md` entries stay). In `design-to-main.json` the `report-merge` instructions become:
`"Show the principal what they are approving: the merge. The subject is task-$FACTORY_SUBJECT."`

### Docs text

`docs/factory-sdlc.md`, the paragraph "**The report before an approval**" becomes:

> **The report before an approval** is a page, not a block of that file. Feature delivery's step *Write the report* (block
> `factory:report`, skill `report`; the block carries what it makes and the check) makes `brief.html`, a visual page the
> agent designs for the task from short guidelines and no template, and `finding.txt`, what is asked in one sentence. The approval that follows lists the page in
> `review.files`: the Inbox draws it in place under the ask, folds everything else and shows small answer buttons; the terminal brief prints the finding and the page's
> path. The page is shown sandboxed (no script, nothing loaded from elsewhere; pictures kept beside it are inlined), and
> `factory page check`, run after the step, sends back what would not draw (`sfactory/keptpage.py`). Any flow that wants to
> present something to a person adds the same step. A step that makes none of its files, or an empty one, fails. A project's
> own copy of feature delivery that still asks for `brief.md` keeps working and shows as text; one with the old `after` hook
> (`factory report check --written`) must delete it: the copy's `copied_from` drift mark says it is behind.

In "**The brief** is what a decision shows", add to the Desk bullet: "a page under review is drawn at the top and the rest is folded".

`docs/BACKLOG.md`, at the end of the D-55 row: "Amended 2026-12-20 (#433): the document is a visual page, `brief.html`,
designed by the agent from short guidelines; it shows what is asked, the considerations and their data, not what each answer does (the principal: the card was not usable). Design:
[designs/433-…/design.md](designs/433-the-approval-report-is-a-visual-page-i-can-decide-from-not-a/design.md)".

`docs/VISION.md`: after "Each with options and a recommendation." add "An approval shows what is asked, the main
considerations and the data behind them; options only where there is a real choice." In "Ideas in, decisions out", "a
decision with options" becomes "a decision, with options where there is a real choice".

## Constraints & Verification

- Both sandbox policies, the frame's flags, the page and picture types and the size limit live only in `keptpage.py`;
  `brief.py` imports them, and the Desk does through `engine.factory`.
- Never add `allow-scripts` or `allow-same-origin`. `/changed` keeps the strict `sandbox` policy (`keptpage.STRICT`).
- No content rule in the check (headings, sections, length): it only says what would not draw.
- No template file and no fixed section list in the skill.
- No project's paths or names in code, skill or flows.
- Errors: a picture outside the page's folder, missing, or over the 8 MB total is left as written and reported by the check;
  a page that was never made fails `makes`; problems go back to the agent up to `limits.check_retries`, then the step fails;
  a `brief.html` not kept shows "Not kept in this run."; a missing `finding.txt` in an old brief prints nothing.
- Do not commit `brief.md` handling or any alias for it: the Desk's text path for `.md` already exists.
- Gate: `factory verify`.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | Sound page | `tests/test_keptpage.py` | unit | A page with inline SVG, `<style>`, `url(#g)`, an embedded `@font-face` (`data:`), `details`, a `#` link, an https `_blank` link and a viewport has no problems |
| 2 | What would not draw | `tests/test_keptpage.py` | unit | One case each: `<script>`, `onclick`, `<link>`, `@import`, `url(http…)`, remote picture, unquoted relative `src`, link without `_blank`, `rel=opener`, `http:` and relative links, meta refresh, no viewport, over the limit, `fill` and `filter` with a remote `url()`, `<body background>`, `image-set` with a remote address. A picture that is missing, `../x.png`, a symlink leading out, and one that would pass the limit are each named; with one good and one missing picture, only the missing one is |
| 3 | Pictures beside the page | `tests/test_keptpage.py` | unit | `shown` inlines a kept PNG; leaves `../x.png`, a symlink leading out, and one that would pass the limit |
| 4 | Command | `tests/test_keptpage.py` | unit | Through `sfactory.cli.main`: exit 0 and silent for a sound page, a sound folder and a folder with only `brief.md`; 1 with the lines, each naming its page; `check` with no path is a usage error. `style` prints CSS that, pasted into a minimal page, passes the check and defines `--ink` for light and for dark |
| 5 | Flows | `tests/test_report_steps.py` | contract | A bare `factory:report` step resolves (`sdlc.resolve`) to `makes` `brief.html` and `finding.txt` and the page check; so does each shipped report step, and the next approval lists the page |
| 6 | Skill | `tests/test_report_steps.py` | contract | The skill names both files, the ask and the considerations, holds the instruction "Do not explain the answers" and no longer asks what the decision is or costs; it names the first view, `factory page style`, the rule that the step's files win; no `JSON`; the guard against a fixed heading (`## Verdict`) stays, and no template file is named |
| 7 | Finding and mockup view | `tests/test_brief.py` | integration | `build` and `case` carry the finding, '' when only a summary exists; `text` prints it before the first view, and the page as `== brief.html from <step>: open <path> ==`; a brief with no `finding` key prints as before; a listed page and its step's pictures are not in the mockup view, another step's mockup is |
| 8 | Panel | `engine/tests/test_flow_desk.py` | unit | With a page: finding before the frame; with a case that has `words`, a question, a why and options, "You are deciding", "Why this is asked" and "What each answer does" appear only inside the fold, never before "Everything else" or after it closes; answers in `q-acts`, the whole-brief and run links inside the fold, frame before "Everything else", `looks.md` and views inside it, `has-page`, the full-size link before the frame, the frame's plain title, no `allow-scripts` or `allow-same-origin`. Without one, the existing order test still passes. A `brief.html` that was not kept: "Not kept in this run.", no frame, no `has-page`, nothing folded under "Everything else". With boxes to tick, "Review and approve…" is outside the fold and no Approve button is drawn. A run in a developer's session, and one with no `form`: no answer form, the whole-brief link once (in the fold), the session note still shown, no empty footer. With no `finding`, the ask is the step's name and `shows` is in the fold |
| 9 | Decision page | `engine/tests/test_flow_desk.py` | unit | With a page: the frame, then views, other files and "Nothing to show for" inside "Everything else", then a form's section and the answer card outside it, its buttons in `q-acts`; with a case that has `words`, a question, a why and options, those three headings and the words appear only inside the fold; with no `finding`, the ask is the step's name and `shows` is in the fold; "Some parts could not be written" is outside it. Without one, the order is as today |
| 10 | Served headers | `engine/tests/test_flow_desk.py` | integration | The received policy is parsed, never compared with the constant: `/kept` and `/changed` on HTML both have `sandbox` without `allow-scripts` or `allow-same-origin`, and `default-src 'none'`; `/kept` has `frame-ancestors 'self'` and the inlined picture; `/changed` has no popup flag |
| 11 | The step, end to end | `tests/test_report_steps.py` | integration | A run with a bare `factory:report` step, no agent or model call (as `tests/test_flow.py` tests `flow.check`), with a `factory` first on PATH that runs this checkout's `sfactory`, never the installed one: `<script>` in `brief.html` makes `flow.check` not ok and its feedback names the page and the tag; a sound page ends the step ok with both files kept; with no `brief.html` the step fails on `makes` |

Reuse: `InboxRenderTest.item` and `detail`, the kept-run setup in `FlowDeskTest` (the `mockup.html` case), and `tests/test_brief.py`'s run fixtures.

## Implementation Checklist

1. [ ] Create `plugins/factory/sfactory/keptpage.py` as above.
2. [ ] Add the `page` dispatch and docstring line to `plugins/factory/sfactory/cli.py`.
3. [ ] Take the page and picture types from `keptpage` and change `_mockup`, `build`, `case` and `text` in `plugins/factory/sfactory/brief.py`.
4. [ ] Rewrite `plugins/factory/skills/report/SKILL.md`.
5. [ ] Change `does` and `[defaults]` in `plugins/factory/sdlc/blocks/report.toml`.
6. [ ] Change both report steps and both approvals in `plugins/factory/sdlc/flows/feature-delivery.json`.
7. [ ] Change `report-merge` and `approve-merge` in `plugins/factory/sdlc/flows/design-to-main.json`.
8. [ ] Export `keptpage` from `engine/engine/factory.py`.
9. [ ] Serve kept pages through it, and take the types, limit and strict policy from it, in `engine/engine/desk/server.py`.
10. [ ] Add `_ask`, `_said` and `_drawn`, and change `_file_html`, `_answers`, `panel`, `decide_page` and the module docstring in `engine/engine/desk/inbox_pages.py`.
11. [ ] Add the styles to `engine/engine/desk/pages.py`.
12. [ ] Say `brief.html` in the docstrings of `plugins/factory/sfactory/reports/__init__.py`.
13. [ ] Say `brief.html` in the docstring of `plugins/factory/sfactory/reports/cli.py`.
14. [ ] Say `brief.html` in the docstring of `plugins/factory/sfactory/reports/model.py`.
15. [ ] Update `docs/factory-sdlc.md`.
16. [ ] Update `docs/BACKLOG.md`.
17. [ ] Update `docs/VISION.md`.
18. [ ] Create `tests/test_keptpage.py` (tests 1 to 4).
19. [ ] Update `tests/test_report_steps.py` (tests 5, 6 and 11).
20. [ ] Add test 7 to `tests/test_brief.py`.
21. [ ] Add tests 8 to 10 to `engine/tests/test_flow_desk.py`.
22. [ ] Write `$FACTORY_OUT/sample-report.html` with the new skill for one merged pull request of this repo (a support-flow one if `gh pr list --state merged --search support` finds one) and check it with `plugins/factory/sfactory/keptpage.py` (`PYTHONPATH=plugins/factory python3 -m sfactory page check`). Save it as `keptpage.shown()` returns it, pictures already inlined: the Desk running at that approval is still the old one and inlines nothing.
23. [ ] Run the project's gate (`factory verify`) (it runs `tests/test_keptpage.py` with the rest) and fix what it reports.

## Acceptance Criteria

- [ ] `feature-delivery.json` and `design-to-main.json`: every `factory:report` step, through its block's defaults, makes `brief.html` and `finding.txt` and runs `factory page check`; the approval after it lists `brief.html`.
- [ ] `skills/report/SKILL.md` holds guidelines only: no template, no required section list; it asks for the ask, the considerations and their data, and no account of what each answer does.
- [ ] The Inbox panel and `/decide` of a decision with a page show the finding, the page and one "Everything else" fold before small (`q-acts`) answers; "You are deciding", "Why this is asked" and "What each answer does" never appear outside the fold; a form to tick is not folded.
- [ ] `/kept` serves HTML with `keptpage.HEADERS` and pictures inlined; no response or frame has `allow-scripts` or `allow-same-origin`.
- [ ] `factory page check` exits 1 and names each thing that would not draw.
- [ ] `factory page style` prints the Desk's tokens as CSS, and the skill tells the agent to use them.
- [ ] `factory brief RUN` prints the finding and the page's path.
- [ ] The build step's output folder holds `sample-report.html`, which passes the page check, so the approver can open a real one from the merge decision.
- [ ] `factory verify` passes.

## Open Questions

- [ ] Nothing in a run can screenshot the Desk here (`[look] serve` is empty), so "understandable at a glance, desk and phone, light and dark" has no step that proves it. Recommended: merge without it, judge the mockup now and the sample page at the merge approval; file a task to serve the Desk for looks (the one #382 proposed), because it serves every Desk change and not only this one.
- [ ] Is "no scripts" too limiting? Recommended: keep none, because CSS, SVG and `<details>` cover the visuals, and scripts in agent-written HTML that quotes untrusted text are a larger risk than the gain. Revisit when a real page needs one.
- [ ] Popups that leave the sandbox: an agent-written page could link to a hostile address, and nothing happens without a click. Recommended: accept, because links to the pull request are needed and the check allows only `https` links (it reads the address and the target, not whether the link can be seen; it is not a security boundary).
- [ ] The looser policy covers every kept HTML page (a design's mockup too), and the check runs only on report steps. Recommended: accept, because every such page is written by the factory's own agents, still runs no script and does nothing without a click. The other way is to loosen it only for the pages a decision draws.
- [ ] Quick change's merge approval has no report. Recommended: leave it, because that flow promises none and is meant to be fast; add the step if its card also proves unreadable.
- [ ] Release notes, architecture doc, incident and task intake approvals show their own Markdown document. Recommended: leave them, because the document is the thing approved; a flow that wants a page adds `factory:report`.
- [ ] The terminal shows the finding and the page's path, not the page. Recommended: that is enough, because a terminal cannot draw it.
- [x] Does this drop the earlier rule that a report states the decision with its options and costs? Yes, for report pages (the principal, 2026-12-20: "not need to explain the decision"). A real design choice is shown as a consideration.

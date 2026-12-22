"""Parts a detail page shows beside facts and tables: a callout, an info popover, a code block, tags, a meter, a
timeline. Tokens only (sfactory/ui/tokens.py); a tone always comes with its mark's shape and word (sfactory/status.py)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .. import status
from . import html as ui


def callout(state: str, body: str, title: str, *, live: bool = False) -> str:
    """A sentence the page needs read before anything else: why a run ended, what a change will do. `state` is a status
    key (sfactory/status.py owns its shape, word and tone, so this module keeps no tone list of its own); `title` is
    the word beside the mark, so the tone is never colour alone. `live` for the result of what the person just did
    ("Started", "Sent", "PR open"): a screen reader announces it (role=status), as the notices do today."""
    if state not in status.STATUSES:
        raise ValueError(f"callout state {state!r}: not a status key (sfactory/status.py)")
    tone, role = status.STATUSES[state].tone, "status" if live else "note"
    return f'<div class="callout tone-{tone}" role="{role}"><strong>{ui.mark(state, title)}</strong> {body}</div>'


def info(text_html: str, label: str = "More about this") -> str:
    """The ⓘ beside a title: a popover of explanation (details/summary, no script). Text is HTML the caller escaped."""
    return (f'<details class="info"><summary aria-label="{ui.e(label)}">ⓘ</summary>'
            f'<div class="info-body">{text_html}</div></details>')


def codeblock(text: str, small: bool = False, tall: bool = False) -> str:
    """Preformatted text that wraps: a log, a brief, a diff. `tall` limits the height and scrolls."""
    cls = "code" + (" small" if small else "") + (" tall" if tall else "")
    return f'<pre class="{cls}">{ui.e(text)}</pre>'


def tags(items: Iterable[str]) -> str:
    """A short run of names (tools, labels), each in mono."""
    return '<ul class="tags">' + "".join(f"<li><code>{ui.e(x)}</code></li>" for x in items) + "</ul>"


def kept_page(href: str, title: str, sandbox: str = "", opens: str = "") -> str:
    """A page a step kept (a report), framed at 70% of the screen's height with a link to open it whole in a new tab.
    `sandbox`: what the frame may do (none by default; sfactory/keptpage.py SANDBOX for a kept page that links out);
    `opens`: the link's words."""
    return (f'<p class="full-page"><a href="{ui.e(href)}" target="_blank" rel="noopener">'
            f'{ui.e(opens or f"Open {title} on its own page")}</a></p>'
            f'<iframe class="kept-page" sandbox="{ui.e(sandbox)}" src="{ui.e(href)}" title="{ui.e(title)}"></iframe>')


def artifact(label: str, href: str) -> str:
    """A file a step kept, as a link with a border."""
    return f'<a class="artifact" href="{ui.e(href)}">{ui.e(label)}</a>'


BUDGET_STATES = ("within", "approaching", "near", "over")  # status keys, rising


def plain_list(items: Iterable[str]) -> str:
    """A list with no bullets, one item a line, a rule between them (items are HTML the caller escaped)."""
    return '<ul class="plain">' + "".join(f"<li>{x}</li>" for x in items) + "</ul>"


def meter(part: float, whole: float, label: str, state: str = "", word: str = "") -> str:
    """How much of a whole: a bar with its figure in words (never a colour alone). `state` is a budget's state
    (`within`, `approaching`, `near`, `over`): these are status keys already (sfactory/status.py owns their shape,
    word and tone), so no page keeps a map of its own. An unknown whole draws no bar."""
    if state and state not in BUDGET_STATES:
        raise ValueError(f"meter state {state!r}: one of {', '.join(BUDGET_STATES)}")
    sign = f"{ui.mark(state, word or None)} " if state else ""
    if whole <= 0:
        return f'{sign}<span class="note">{ui.e(label)}</span>'
    share = max(0.0, min(1.0, part / whole))
    return (f'{sign}<span class="meter" role="meter" aria-valuemin="0" aria-valuemax="100" '
            f'aria-valuenow="{share * 100:.0f}" aria-label="{ui.e(label)}">'
            f'<span class="fill" data-pct="{round(share * 20) * 5}"></span></span><span class="note">{ui.e(label)}</span>')


@dataclass(frozen=True)
class Bar:
    name: str
    queued: float  # 0..1 of the whole span: when the job was created
    started: float  # when it began to run (equal to `queued` when it did not wait)
    ended: float
    took: str  # "4 min", read at the precision a decision needs
    waited: str = ""  # "3 min" when it waited before it ran: drawn dashed, and said in words


def _place(start: float, end: float) -> str:
    """A segment's place as classes in steps of five; at least one step wide and never past the right edge."""
    left = min(95, round(start * 20) * 5)
    return f"at-{left} span-{min(max(5, round((end - start) * 20) * 5), 100 - left)}"


def timeline(rows: Sequence[Bar]) -> str:
    """When each job waited and ran within its pipeline: a name, a dashed segment for the wait and a solid one for the
    run on the same track, and the figure in words ("waited 3 min, took 4 min"), which is also the track's name for a
    screen reader. A place is a class (`at-N`, `span-N`), not an inline style: the Desk's CSP allows none."""
    out = []
    for r in rows:
        said = f"waited {r.waited}, took {r.took}" if r.waited else f"took {r.took}"
        wait = f'<span class="seg wait {_place(r.queued, r.started)}"></span>' if r.waited else ""
        out.append(f'<div class="trow"><span class="tname">{ui.e(r.name)}</span>'
                   f'<span class="track" role="img" aria-label="{ui.e(said)}">{wait}'
                   f'<span class="seg run {_place(r.started, r.ended)}"></span></span>'
                   f'<span class="num">{ui.e(said)}</span></div>')
    return '<div class="timeline">' + "".join(out) + "</div>"


def _positions() -> str:
    return "".join(f".at-{n}{{left:{n}%}}.span-{n}{{width:{n}%}}\n" for n in range(0, 105, 5))


DETAIL_CSS = """
.callout{border:1px solid var(--border);border-left:4px solid var(--line);border-radius:var(--radius);
padding:var(--space-s) var(--space-m);background:var(--card);margin:var(--space-s) 0}
.callout.tone-attention{border-left-color:var(--warn)}.callout.tone-negative{border-left-color:var(--danger)}
ul.plain{list-style:none;padding:0;margin:var(--space-xs) 0}
ul.plain li{padding:var(--space-xs) 0;border-bottom:1px solid var(--border)}ul.plain li:last-child{border-bottom:0}
details.info{display:inline-block;position:relative}
details.info>summary{list-style:none;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;
min-width:var(--control);min-height:var(--control);border-radius:var(--radius);color:var(--ink)}
details.info>summary::-webkit-details-marker{display:none}
details.info[open]>.info-body{position:absolute;z-index:5;left:0;top:var(--control);width:min(520px,80vw);
background:var(--card);border:1px solid var(--border);border-radius:var(--radius);padding:var(--space-s) var(--space-m);
font-size:var(--size-note);color:var(--fg);box-shadow:0 6px 24px var(--shadow)}
pre.code{white-space:pre-wrap;overflow-wrap:anywhere;font:var(--size-note)/1.45 var(--mono);background:var(--card);
border:1px solid var(--border);border-radius:var(--radius);padding:var(--space-s) var(--space-m);margin:var(--space-s) 0}
pre.code.small{padding:var(--space-xs) var(--space-s)}
pre.code.tall{max-height:60vh;overflow:auto}
ul.tags{list-style:none;padding:0;margin:var(--space-xs) 0;display:flex;flex-wrap:wrap;gap:var(--space-xs)}
ul.tags li code{border:1px solid var(--border);border-radius:var(--radius);padding:2px 6px;display:inline-block}
.full-page{margin:0}.full-page a{display:inline-flex;align-items:center;min-height:var(--tap)}
iframe.kept-page{display:block;width:100%;height:70vh;resize:vertical;border:1px solid var(--border);
border-radius:var(--radius)}
a.artifact{display:inline-flex;align-items:center;min-height:var(--control);border:1px solid var(--border);
border-radius:var(--radius);padding:0 var(--space-s);margin:0 var(--space-xs) var(--space-xs) 0;text-decoration:none}
.meter{display:inline-block;width:90px;height:8px;background:var(--track);vertical-align:middle;margin-right:var(--space-s)}
.meter .fill{display:block;height:100%;background:var(--ink)}
.timeline{display:grid;gap:var(--space-xs)}
.trow{display:grid;grid-template-columns:minmax(90px,220px) 1fr auto;gap:var(--space-s);align-items:center;
font-size:var(--size-note)}
.trow .tname{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.trow .track{position:relative;display:block;height:14px;background:var(--track)}
.trow .seg{position:absolute;top:0;height:100%}
.trow .seg.run{background:var(--ink)}
.trow .seg.wait{background:transparent;border-top:3px dashed var(--muted);height:0;top:6px}
.trow .num{text-align:right;font-variant-numeric:tabular-nums}
@media (max-width:640px){.trow{grid-template-columns:1fr auto}.trow .track{grid-column:1/-1;grid-row:2}}
""" + "".join(f".fill[data-pct='{n}']{{width:{n}%}}\n" for n in range(0, 105, 5)) + _positions()

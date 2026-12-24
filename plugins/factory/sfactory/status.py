"""The factory's status words and shapes: one owner for how a state reads on every page and in every terminal line.

A state is always a word plus a shape, never colour alone (CLAUDE.md rule 6, the principal is red-green
colour-deficient): the shape is a glyph in plain text and an icon on a page, and the colour (a tone) only adds to
them. Pages (the Solo Desk, the costs page) take `mark()` and, through sfactory/ui, `MARK_CSS`; terminal output takes `text()`.

States:

    done · failed · interrupted · skipped     how a team run ended (engine.models.Outcome)
    running · continued                        a team run open now; one that went on as a new run
    active · paused                            a team's schedule
    within · approaching · near · over         a budget against its limit (F-33's states, same keys)
    stopped · degraded · reading               the engine as a whole (with running: its health; reading: its first
                                               read is under way)
    current · draining · drained               a build: new runs go to it; open runs finish on it; nothing left
    queued · passed · cancelled · stuck        a CI job or pipeline (with running, failed, skipped); stuck: nothing
                                               will take it (sfactory/ci)
    blocked · waiting                          a task: waits on another; its run waits for a person (with running,
                                               stopped: sfactory/board.py)
    planned                                    a part of a page that is not built yet: a placeholder, never a figure
    draft                                      a change made but not published (a step the flow designer changed)
    unknown                                    not known (a read failed, a state not seen before)
"""

from __future__ import annotations

import html
from dataclasses import dataclass

NEUTRAL, INFO, ATTENTION, NEGATIVE, DONE = "neutral", "info", "attention", "negative", "done"  # tones
URGENCY = (DONE, NEUTRAL, INFO, ATTENTION, NEGATIVE)  # every tone, rising: what decides a report's page (reports/layout)

# Icon bodies for a 24×24, stroke-drawn SVG (round caps and joins, no fill).
_CIRCLE = '<circle cx="12" cy="12" r="10"/>'
_CHECK = _CIRCLE + '<path d="m9 12 2 2 4-4"/>'
_CROSS = _CIRCLE + '<path d="m15 9-6 6"/><path d="m9 9 6 6"/>'
_TRIANGLE = ('<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/>'
             '<path d="M12 9v4"/><path d="M12 17h.01"/>')
_MOON = '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>'
_SKIP = _CIRCLE + '<path d="M8 12h8"/><path d="m12 8 4 4-4 4"/>'
_ONWARD = '<path d="m15 10 5 5-5 5"/><path d="M4 4v7a4 4 0 0 0 4 4h12"/>'
_PLAY = _CIRCLE + '<path d="m10 8 6 4-6 4Z"/>'
_CLOCK = _CIRCLE + '<path d="M12 6v6l4 2"/>'
_PAUSE = _CIRCLE + '<path d="M10 15V9"/><path d="M14 15V9"/>'
_STOP = _CIRCLE + '<path d="M9 9h6v6H9Z"/>'
_DOT = _CIRCLE + '<circle cx="12" cy="12" r="3"/>'
_HOURGLASS = '<path d="M6 2h12"/><path d="M6 22h12"/><path d="M7 2v4l5 6 5-6V2"/><path d="M7 22v-4l5-6 5 6v4"/>'
_BAN = _CIRCLE + '<path d="m4.9 4.9 14.2 14.2"/>'
_DIAMOND = '<path d="M12 2.5 21.5 12 12 21.5 2.5 12Z"/>'
_DASHED = ('<path d="M10.1 2.2a10 10 0 0 1 3.8 0"/><path d="M17.6 3.9a10 10 0 0 1 2.5 2.9"/>'
           '<path d="M21.8 10.1a10 10 0 0 1 0 3.8"/><path d="M20.1 17.6a10 10 0 0 1-2.9 2.5"/>'
           '<path d="M13.9 21.8a10 10 0 0 1-3.8 0"/><path d="M6.4 20.1a10 10 0 0 1-2.5-2.9"/>'
           '<path d="M2.2 13.9a10 10 0 0 1 0-3.8"/><path d="M3.9 6.4a10 10 0 0 1 2.9-2.5"/>')
_FUNNEL = '<path d="M3 4h18l-7 8.5V19l-4 2v-8.5Z"/>'
_PENCIL = '<path d="M17 3a2.85 2.85 0 0 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/><path d="m15 5 4 4"/>'
_QUESTION = _CIRCLE + '<path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3"/><path d="M12 17h.01"/>'


@dataclass(frozen=True)
class Status:
    key: str
    word: str  # the default word; a page may say more ("Paused after 3 failures"), never less
    glyph: str  # the shape in plain text
    tone: str
    icon: str  # the shape on a page: an SVG body


STATUSES: dict[str, Status] = {s.key: s for s in (
    Status("done", "Done", "✓", DONE, _CHECK),
    Status("failed", "Failed", "✕", NEGATIVE, _CROSS),
    Status("interrupted", "Interrupted", "☾", ATTENTION, _MOON),  # the machine slept through the run's budget
    Status("skipped", "Skipped", "»", NEUTRAL, _SKIP),
    Status("running", "Running", "▶", INFO, _PLAY),
    Status("continued", "Continued", "↪", NEUTRAL, _ONWARD),  # continued as new: its wakes went on in the next run
    Status("active", "Active", "◷", NEUTRAL, _CLOCK),
    Status("paused", "Paused", "‖", ATTENTION, _PAUSE),
    Status("within", "Within budget", "✓", NEUTRAL, _CHECK),
    Status("approaching", "Approaching", "!", ATTENTION, _TRIANGLE),
    Status("near", "Near limit", "!", NEGATIVE, _TRIANGLE),
    Status("over", "Over limit", "✕", NEGATIVE, _CROSS),
    Status("stopped", "Stopped", "■", NEGATIVE, _STOP),
    Status("degraded", "Degraded", "!", ATTENTION, _TRIANGLE),
    Status("current", "Current", "●", INFO, _DOT),
    Status("draining", "Draining", "⧗", NEUTRAL, _HOURGLASS),
    Status("drained", "Drained", "○", NEUTRAL, _CIRCLE),
    Status("queued", "Queued", "◷", NEUTRAL, _CLOCK),
    Status("reading", "Being read", "◷", NEUTRAL, _CLOCK),  # a first read under way: neither a value nor unknown
    Status("passed", "Passed", "✓", DONE, _CHECK),
    Status("cancelled", "Cancelled", "■", NEUTRAL, _STOP),
    Status("stuck", "Stuck", "!", NEGATIVE, _TRIANGLE),
    Status("blocked", "Blocked", "⊘", ATTENTION, _BAN),  # a task waiting on another (docs/designs/backlog.md)
    Status("waiting", "Waits for you", "◆", ATTENTION, _DIAMOND),  # a run at a person's decision
    Status("bottleneck", "Longest wait", "▽", ATTENTION, _FUNNEL),  # where work has waited longest (a rail)
    Status("planned", "Not built yet", "◌", NEUTRAL, _DASHED),  # a placeholder: what will fill it, and who owns it
    Status("draft", "Not published", "✎", NEUTRAL, _PENCIL),  # a change in the flow designer's draft: new, changed
    Status("unknown", "Unknown", "?", NEUTRAL, _QUESTION),
)}


def status(key: str) -> Status:
    """The state's status; an unseen key reads as unknown rather than failing a page."""
    return STATUSES.get(key, STATUSES["unknown"])


def text(key: str, word: str | None = None) -> str:
    """Plain text: glyph and word, e.g. `✕ Failed`."""
    s = status(key)
    return f"{s.glyph} {word or s.word}"


def mark(key: str, word: str | None = None, cls: str = "") -> str:
    """HTML: the icon and the word (escaped), toned. The icon is decorative to a screen reader, the word is not.
    `cls`: how it is drawn besides (a pill)."""
    s = status(key)
    extra = f" {html.escape(cls)}" if cls else ""
    return (f'<span class="mark {s.tone}{extra}" data-state="{html.escape(s.key)}"><svg viewBox="0 0 24 24" '
            f'aria-hidden="true">{s.icon}</svg><span>{html.escape(word or s.word)}</span></span>')


# The mark's rules; the tokens they use (tones, sizes) are the design system's (sfactory/ui/tokens.py), and pages take
# both through sfactory/ui/html.py CSS. A tone always comes with its shape and word
# (red-green colour deficiency).
MARK_CSS = """
.mark{white-space:nowrap}
.mark svg{width:1em;height:1em;vertical-align:-0.15em;margin-right:.3em;fill:none;stroke:currentColor;stroke-width:2;
stroke-linecap:round;stroke-linejoin:round}
.mark.neutral{color:var(--muted)}.mark.info{color:var(--ink)}.mark.attention{color:var(--warn)}
.mark.done{color:var(--done)}.mark.negative{color:var(--danger);font-weight:600}
.mark.pill{display:inline-block;padding:0 var(--space-s);border-radius:999px;font-size:var(--size-label);
line-height:20px}
.mark.pill.neutral{background:var(--pill-neutral)}.mark.pill.info{background:var(--pill-info)}
.mark.pill.done{background:var(--pill-done)}.mark.pill.attention{background:var(--pill-attention)}
.mark.pill.negative{background:var(--pill-negative)}
"""

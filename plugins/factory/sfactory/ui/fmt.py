"""How the factory writes a number, an amount, a duration or a count, everywhere: the Desk, the costs page and the
terminal. One owner, so the same figure never reads two ways (the data-presentation rules: precision matches the
decision; missing is a dash; every figure can say what it is compared to).

Plain text: a page escapes what it puts around these (sfactory/ui/html.py).
"""

from __future__ import annotations

import statistics

DASH = "—"
SLOWER = 1.5  # a duration this many times its usual (and a minute more) is called out, with ▲ and the word


def usd(amount: float | None) -> str:
    """Dollars at the precision a decision needs: whole dollars from $10, cents below, "<$0.01" for less."""
    if amount is None:
        return DASH
    if amount == 0:
        return "$0"
    if abs(amount) < 0.01:
        return "<$0.01"
    return f"${amount:,.2f}" if abs(amount) < 10 else f"${amount:,.0f}"


def usd_exact(amount: float, decimals: int | None = None) -> str:
    """A ledger's figure: cents from a dollar, four places below (a small session's cost doesn't read as nothing)."""
    places = decimals if decimals is not None else (2 if abs(amount) >= 1 or amount == 0 else 4)
    return f"${amount:,.{places}f}"


def tokens(n: float | None) -> str:
    """A count in K, M or B to three figures, so columns of very different sizes stay readable."""
    if n is None:
        return DASH
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(n) >= size:
            v = n / size
            out = f"{v:.2f}" if abs(v) < 10 else f"{v:.1f}" if abs(v) < 100 else f"{v:.0f}"
            return (out.rstrip("0").rstrip(".") if "." in out else out) + suffix  # never "310" cut to "31"
    return f"{n:,.0f}"


def duration(seconds: float | None) -> str:
    """`<1 s`, `45 s`, `1 min 58 s`, `2 h 05 min`: whole units, the second unit only while it matters."""
    if seconds is None:
        return DASH
    s = int(round(seconds))
    if seconds < 1:
        return "<1 s"
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min" + (f" {s % 60:02d} s" if s < 600 and s % 60 else "")
    return f"{s // 3600} h {s % 3600 // 60:02d} min"


def age(seconds: float | None) -> str:
    """How long something has waited, at the precision a decision needs: `40 s`, `12 min`, `5 h`, `2 days`."""
    if seconds is None:
        return DASH
    s = max(0, int(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    return f"{s // 3600} h" if s < 48 * 3600 else f"{s // 86400} days"


def ago(seconds: float | None) -> str:
    if seconds is None:
        return "never"
    minutes = int(seconds // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    return f"{hours} h ago" if hours < 48 else f"{hours // 24} days ago"


def plural(n: int, word: str, many: str | None = None) -> str:
    """`1 step`, `2 steps`; `many` for a word that doesn't take an s (`1 entry`, `2 entries`)."""
    return f"{n:,} {word if n == 1 else many or word + 's'}"


def share(part: float, whole: float) -> str:
    """A part of a whole as a whole percent; `<1%` for a part too small to round up, a dash with no whole."""
    if not whole:
        return DASH
    pct = 100 * part / whole
    return "<1%" if 0 < pct < 1 else f"{pct:.0f}%"


def clip(text: str, chars: int) -> str:
    """Text at most `chars` long, cut at a word and marked with an ellipsis; whole when it fits."""
    if len(text) <= chars:
        return text
    cut = text[: chars - 1]
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ,;:([") + "…"


def commit(sha: str | None) -> str:
    """A commit as people quote it: seven characters."""
    return sha[:7] if sha else DASH


def usual(samples: list[float]) -> float | None:
    """What a duration usually is: the median of earlier ones (none from fewer than three)."""
    clean = [s for s in samples if s is not None and s >= 0]
    return statistics.median(clean) if len(clean) >= 3 else None


def against(value: float | None, typical: float | None) -> tuple[str, bool]:
    """(`usual 1 min 50 s`, whether the value is notably slower: SLOWER times its usual and a minute more)."""
    if value is None or typical is None:
        return "", False
    slow = value >= typical * SLOWER and value - typical >= 60
    return f"usual {duration(typical)}", slow

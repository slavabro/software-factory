"""How the factory writes a number, an amount, a duration or a count, everywhere: the Desk, the costs page and the
terminal. One owner, so the same figure never reads two ways (the data-presentation rules: precision matches the
decision; missing is a dash; every figure can say what it is compared to).

Plain text: a page escapes what it puts around these (sfactory/ui/html.py).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

DASH = "—"
# A figure is outside its usual when it lies past the upper quartile by this many times the spread between the quartiles
# source: Tukey, Exploratory Data Analysis (1977), ch. 2: the inner fence, beyond which a value is "outside"
FENCE = 1.5
QUARTERS = 4  # source: a quartile is a quarter of the samples, so quartiles need four of them at least
# The units a figure is written in.
MINUTE = 60  # source: seconds in a minute
HOUR = 60 * MINUTE  # minutes in an hour
DAY = 24 * HOUR  # hours in a day
WEEK = 7 * DAY  # days in a week
KIB = 1024  # source: IEC 80000-13, bytes in a kibibyte (what "KB" says here, as in the OS's own file sizes)
CENT = 0.01  # source: the smallest part of a dollar
# The precision a decision needs, the data-presentation rule (plugins/factory/skills/data-presentation/SKILL.md).
WHOLE_DOLLARS = 10  # source: data-presentation, "whole dollars above $10, cents below"
FIGURES = 3  # source: data-presentation, "counts in K, M, B to three figures"


def usd(amount: float | None) -> str:
    """Dollars at the precision a decision needs: whole dollars from $10, cents below, "<$0.01" for less."""
    if amount is None:
        return DASH
    if amount == 0:
        return "$0"
    if abs(amount) < CENT:
        return f"<${CENT}"
    return f"${amount:,.2f}" if abs(amount) < WHOLE_DOLLARS else f"${amount:,.0f}"


def usd_exact(amount: float, decimals: int | None = None) -> str:
    """A ledger's figure: cents from a dollar, four places below (a small session's cost doesn't read as nothing)."""
    places = decimals if decimals is not None else (2 if abs(amount) >= 1 or amount == 0 else 4)
    return f"${amount:,.{places}f}"


def figures(v: float, n: int = FIGURES) -> str:
    """`v` to `n` figures, the digits before the point counted (`1.23`, `12.3`, `123`; below 1, `0.50`)."""
    return f"{v:.{max(0, n - len(str(int(abs(v)))))}f}"


def size(n: int) -> str:
    """Bytes as people read a file's size: `512 B`, `300 KB`, `5.0 MB`."""
    if n < KIB:
        return f"{n} B"
    return f"{n / KIB:.0f} KB" if n < KIB * KIB else f"{n / KIB / KIB:.1f} MB"


def tokens(n: float | None) -> str:
    """A count in K, M or B to three figures, so columns of very different sizes stay readable."""
    if n is None:
        return DASH
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(n) >= size:
            out = figures(n / size)
            return (out.rstrip("0").rstrip(".") if "." in out else out) + suffix  # never "310" cut to "31"
    return f"{n:,.0f}"


def duration(seconds: float | None) -> str:
    """`<1 s`, `45 s`, `1 min 58 s`, `2 h 05 min`: whole units, the second unit only while the first is one digit
    (minutes) and always beside hours."""
    if seconds is None:
        return DASH
    s = int(round(seconds))
    if seconds < 1:
        return "<1 s"
    if s < MINUTE:
        return f"{s} s"
    if s < HOUR:
        return f"{s // MINUTE} min" + (f" {s % MINUTE:02d} s" if len(str(s // MINUTE)) == 1 and s % MINUTE else "")
    return f"{s // HOUR} h {s % HOUR // MINUTE:02d} min"


def age(seconds: float | None) -> str:
    """How long something has waited, at the precision a decision needs: `40 s`, `12 min`, `5 h`, `2 days`."""
    if seconds is None:
        return DASH
    s = max(0, int(seconds))
    if s < MINUTE:
        return f"{s} s"
    if s < HOUR:
        return f"{s // MINUTE} min"
    return f"{s // HOUR} h" if s < DAY else plural(s // DAY, "day")


def ago(seconds: float | None) -> str:
    if seconds is None:
        return "never"
    if seconds < MINUTE:
        return "just now"
    return f"{age(seconds)} ago"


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


@dataclass(frozen=True)
class Spread:
    """What a figure usually is, from its own earlier samples: their quartiles and median, and how many there were. The
    one definition of usual and of slow (a step's time, a CI check's, a runner's wait, a day's spend): no ratio, margin or
    count chosen by hand, each figure judged against how much it strays on its own."""

    low: float  # the lower quartile
    median: float  # the usual
    high: float  # the upper quartile
    n: int  # the samples it rests on

    @property
    def fence(self) -> float:
        """Past this a value is outside the samples' spread (FENCE, Tukey's)."""
        return self.high + FENCE * (self.high - self.low)

    def outside(self, value: float | None) -> bool:
        return value is not None and value > self.fence


def spread(samples: list[float | None] | list[float]) -> Spread | None:
    """The samples' spread; None from fewer than four (a quartile is a quarter of them: four quarters need four), so a
    page says there is no usual yet, never 0. A missing or negative figure is no sample."""
    clean = sorted(float(s) for s in samples if s is not None and s >= 0)
    if len(clean) < QUARTERS:
        return None
    low, _, high = statistics.quantiles(clean, n=4)
    return Spread(low, statistics.median(clean), high, len(clean))


def against(value: float | None, usual: Spread | None) -> tuple[str, bool]:
    """(`usual 1 min 50 s`, whether the value is outside its usual spread: slower than the samples say it strays)."""
    if value is None or usual is None:
        return "", False
    return f"usual {duration(usual.median)}", usual.outside(value)

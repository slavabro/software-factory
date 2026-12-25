"""The same report as plain text, for a terminal: no template, a fixed layout, every state a shape glyph and its word, the
title before the tag, no colour assumed."""

from __future__ import annotations

from typing import Any

from ..ui import fmt

from .. import status


def _state(word: str, text: str) -> str:
    st = status.status(word)
    return f"[{st.glyph} {st.word.upper():<13}] {text}"


def minutes(m: float) -> str:
    """A duration given in minutes, in words: `59 seconds`, `1 minute`, `2.5 minutes`."""
    seconds = round(m * fmt.MINUTE)
    if seconds < fmt.MINUTE:
        return f"{seconds} second{'' if seconds == 1 else 's'}"
    x = round(m, 1)
    return f"{x:g} minute{'' if x == 1 else 's'}"


def render(report: dict[str, Any]) -> str:
    s = report["subject"]
    out = [f"{s['title']}  [{s['kind']}-{s['key']}]", f"Updated {report.get('updated', '?')}"]
    for st in report.get("states", []) or []:
        out.append(_state(st["word"], st["text"]))
    if stages := report.get("stages"):
        here = stages["at"]
        words = [f"[{n}: {'FAILED HERE' if stages.get('failed') else 'you are here'}]" if i == here else n for i, n in enumerate(stages["items"])]
        out += ["", "Where it is:  " + " > ".join(words) + (f"  ({stages['note']})" if stages.get("note") else "")]
    if tl := report.get("timeline"):
        out += ["", f"Where the time went: {tl['claim']}"]
        for r in tl["rows"]:
            usual = "no usual yet" if r.get("usual") is None else f"usual {minutes(r['usual'])}"
            slow = "  ▲ slower than usual" if r.get("flag") == "slow" else ""
            out.append(f"  {r['step']:<22} {minutes(r['duration']):>14}   {usual}{slow}")
    if proof := report.get("proof"):
        out += ["", "Proof:"]
        out += [f"  {b['label']}: {b.get('note', '')}  ({b['ok']:g} ok, {b['bad']:g} not, of {b['total']:g})" for b in proof.get("bars", [])]
    if details := report.get("details"):
        out += ["", "Technical details:", *(f"  {d['k']}: {d['v']}" for d in details)]
    return "\n".join(out) + "\n"

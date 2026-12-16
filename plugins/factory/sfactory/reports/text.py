"""The same report as plain text, for a terminal: no template, a fixed layout, every state a shape glyph and its word, the
title before the tag, no colour assumed."""

from __future__ import annotations

from typing import Any

from .. import status


def _state(word: str, text: str) -> str:
    st = status.status(word)
    return f"[{st.glyph} {st.word.upper():<13}] {text}"


def _minutes(m: float) -> str:
    return f"{round(m * 60)} seconds" if m < 1 else f"{round(m, 1):g} minutes"


def render(report: dict[str, Any]) -> str:
    s = report["subject"]
    out = [f"{s['title']}  [{s['kind']}-{s['key']}]", f"Updated {report.get('updated', '?')}"]
    if report.get("stale"):
        out.append(f"! {report['stale']}")
    if report.get("finding"):
        out += ["", report["finding"]]
    for st in report.get("states", []) or []:
        out.append(_state(st["word"], st["text"]))
    if report.get("words"):
        out += ["", "In plain words:", *("  " + ln for ln in report["words"].splitlines())]
    if stages := report.get("stages"):
        here = stages["at"]
        words = [f"[{n}: {'FAILED HERE' if stages.get('failed') else 'you are here'}]" if i == here else n for i, n in enumerate(stages["items"])]
        out += ["", "Where it is:  " + " > ".join(words) + (f"  ({stages['note']})" if stages.get("note") else "")]
    if parts := report.get("parts"):
        out += ["", f"How it works: {parts['claim']}"]
        names = {n["id"]: n["name"] for n in parts["nodes"]}
        for n in parts["nodes"]:
            out.append(f"  {status.text(n['state'])}  {n['name']}: {n.get('note', '')}")
        out += [f"  {names[e['from']]} --{e['label']}--> {names[e['to']]}" for e in parts["edges"]]
    if tl := report.get("timeline"):
        out += ["", f"Where the time went: {tl['claim']}"]
        for r in tl["rows"]:
            usual = "no usual yet" if r.get("usual") is None else f"usual {_minutes(r['usual'])}"
            slow = "  ▲ slower than usual" if r.get("flag") == "slow" else ""
            out.append(f"  {r['step']:<22} {_minutes(r['duration']):>14}   {usual}{slow}")
    if proof := report.get("proof"):
        out += ["", "Proof:"]
        for b in proof.get("bars", []):
            out.append(f"  {b['label']}: {b.get('note', '')}  ({b['ok']:g} ok, {b['bad']:g} not, of {b['total']:g})")
        out += [f"  ✓ {f}" for f in proof.get("facts", [])]
    for u in report.get("unknown", []) or []:
        out.append(f"  ○ Not known: {u}")
    for ask in report.get("decisions", []) or []:
        out += ["", f"Decision: {ask['question']}  [{ask['status']}]"]
        if ask["status"] == "answered":
            a = ask["answer"]
            chosen = next((o["label"] for o in ask["options"] if o["key"] == a.get("option")), "")
            out.append(f"  Answered: {chosen or 'in your own words'}" + (f" · “{a['words']}”" if a.get("words") else "") + f", by {a.get('who', '?')}")
        else:
            for o in ask["options"]:
                careful = f"  ▲ careful: {o['careful']}" if o.get("careful") else ""
                out.append(f"  {o['key']}  {o['label']}{'  (recommended)' if o.get('recommended') else ''}"
                           f"   {o.get('time', '')}; {o.get('reversible', '')}; {o.get('effect', '')}{careful}")
    for q in report.get("asks_for_more", []) or []:
        out.append(f"Asked: “{q['text']}”  [{q['status']}]")
    for block in report.get("extra", []) or []:
        data = block.get("data")
        out += ["", f"{block['title']}:", *("  " + ln for ln in (data if isinstance(data, str) else "\n".join(map(str, data or []))).splitlines())] \
            if block["kind"] in ("words", "list") else ["", f"{block['title']}: (a mechanism: open the page)"]
    if details := report.get("details"):
        out += ["", "Technical details:", *(f"  {d['k']}: {d['v']}" for d in details)]
    return "\n".join(out) + "\n"

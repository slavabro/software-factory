"""The same report as plain text, for a terminal: no template, a fixed layout, every state a shape glyph and its word, the
title before the tag, no colour assumed. What waits for the reader comes right after what happened, as on the page."""

from __future__ import annotations

from typing import Any

from .. import status

ASK_WORDS = {"open": "waits for you", "left-open": "left open", "answered": "answered", "withdrawn": "no longer needed",
             "answered-elsewhere": "answered by someone else"}


def _state(word: str, text: str) -> str:
    st = status.status(word)
    return f"[{st.glyph} {st.word.upper():<13}] {text}"


def _minutes(m: float) -> str:
    seconds = round(m * 60)
    if seconds < 60:
        return f"{seconds} second{'' if seconds == 1 else 's'}"
    x = round(m, 1)
    return f"{x:g} minute{'' if x == 1 else 's'}"


def _decisions(report: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for ask in report.get("decisions", []) or []:
        out += ["", f"Decision: {ask['question']}  ({ASK_WORDS.get(ask['status'], ask['status'])})"]
        if ask.get("why"):
            out += ["  " + ln for ln in ask["why"].splitlines()]
        if ask["status"] in ("answered", "answered-elsewhere"):
            a = ask["answer"]
            chosen = next((o["label"] for o in ask["options"] if o["key"] == a.get("option")), "")
            out.append(f"  Answered: {chosen or 'in your own words'}" + (f" · “{a['words']}”" if a.get("words") else "") + f", by {a.get('who', '?')}")
        elif ask["status"] != "withdrawn":
            for o in ask["options"]:
                careful = f"  ▲ careful: {o['careful']}" if o.get("careful") else ""
                facts = "; ".join(x for x in (o.get("time"), o.get("reversible"), o.get("effect")) if x)
                out.append(f"  {o['key']}  {o['label']}{'  (recommended)' if o.get('recommended') else ''}" + (f"   {facts}" if facts else "") + careful)
    return out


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
    out += _decisions(report)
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
    for q in report.get("asks_for_more", []) or []:
        out.append(f"Asked: “{q['text']}”  ({'answered' if q['status'] == 'answered' else 'waiting for the assistant'})")
    for block in report.get("extra", []) or []:
        data = block.get("data")
        if block["kind"] in ("words", "list"):
            body = data if isinstance(data, str) else "\n".join(map(str, data or []))
            out += ["", f"{block['title']}:", *("  " + ln for ln in body.splitlines())]
        else:
            out += ["", f"{block['title']}: (a mechanism: open the page)"]
    if ctx := report.get("context"):
        if ctx.get("about"):
            out += ["", "What this is:", *("  " + ln for ln in ctx["about"].splitlines())]
        if ctx.get("terms"):
            out += ["", "The words used here:", *(f"  {t['term']}: {t['meaning']}" for t in ctx["terms"])]
        if built := ctx.get("built"):
            out += ["", f"How it is built: {built['summary']}", *(f"  {x['name']}: {x['what']}" + (f"  [{x['where']}]" if x.get("where") else "") for x in built.get("pieces", []))]
    if details := report.get("details"):
        out += ["", "Technical details:", *(f"  {d['k']}: {d['v']}" for d in details)]
    return "\n".join(out) + "\n"

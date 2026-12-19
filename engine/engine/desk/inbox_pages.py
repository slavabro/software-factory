"""The Inbox: every decision a flow run waits for, as a list to scan and one panel to decide in.

A row says what is decided, in one sentence, and how long it has waited: nothing to click but the row. The panel leads
with the finding and the question, then what each answer does and the files under review in full, what is not known and
what to read; the rest of the brief and the files the run kept are folded. Answering opens the next decision, so a long queue is worked through in one pass."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote, urlencode
from datetime import datetime, timezone

from factory_runtime.support.core import model

from engine.factory import ui
from engine.settings import EngineSettings
from engine.support import service

from .pages import (INBOX, Col, OUTCOME_LABELS, answered_html, confirm_button, decide_url, details, doc_url, e, has_report, hidden, info, kept_url, layout, lede, link, note_field, project_label,
                    report_url, run_url_of, since_words, subject_html, table, trust_words, when)

FILTERS = (("project", "Project"), ("step_name", "Decision"))
SEARCH_FROM = 8  # a list this long gets a box to search it
ANSWERS = ("approved", "changes", "rejected")
KIND_WORDS = {"run": "runs", "ci": "CI", "pr": "pull requests"}  # a support case's kind; any other reads as it is


def key_of(item: dict[str, Any]) -> str:
    return f'{item["run"]}.{item["step"]}'


def inbox_url(chosen: dict[str, str], open_: str = "") -> str:
    query = {k: v for k, v in chosen.items() if v} | ({"open": open_} if open_ else {})
    return INBOX + ("?" + urlencode(query) if query else "")


def title_of(item: dict[str, Any], titles: dict[tuple[str, str], str]) -> str:
    subject = item.get("subject", "")
    return (item.get("title") or titles.get((item["project"], subject), "")
            or (f'{item["step_name"]}: #{subject}' if subject.isdigit() else subject) or item["step_name"])


def _form(item: dict[str, Any], form: str, then: str, keep: str, outcome: str, inner: str, label: str,
          css: str = "") -> str:
    fields = {"run": item["run"], "step": item["step"], "outcome": outcome, "then": then, "keep": keep, "form": form}
    return (f'<form method="post" action="/act/answer">{hidden(fields)}{inner}'
            f'<button type="submit"{css}>{e(label)}</button></form>')


def _choices(item: dict[str, Any], form: str, then: str = "", keep: str = "", at: str = "",
             css: str = "") -> str:
    """The answers one decision takes: Approve is one press; a change needs its words; Reject asks again. `css`: how
    Approve looks (quiet on a row, the page's main action in a panel); `at`: tells a row's fields from the panel's."""
    outcomes = [o for o in ANSWERS if o in item.get("outcomes", [])]
    out = ""
    if "approved" in outcomes and not item.get("boxes"):  # a form's boxes are ticked on its page
        out += _form(item, form, then, keep, "approved", "", OUTCOME_LABELS["approved"], css)
    if "changes" in outcomes:
        words = note_field(at + item["run"]).replace("<textarea ", "<textarea required ")
        out += ui.reveal("Ask for changes…", _form(item, form, then, keep, "changes", words,
                                                   OUTCOME_LABELS["changes"]))
    if "rejected" in outcomes:
        sure = f'<p>Reject “{e(item["step_name"])}” for this run?</p>'
        out += ui.reveal("Reject…", _form(item, form, then, keep, "rejected", sure, "Yes, reject", " class=danger"))
    return out


def _row(item: dict[str, Any], titles: dict[tuple[str, str], str], href: str, current: bool, form: str,
         keep: str) -> ui.QueueRow:
    meta = [item["step_name"], item["name"], project_label(item["project"])]
    if item.get("subject", "").isdigit():
        meta.append(f'#{item["subject"]}')
    if item.get("executor") != "engine":
        meta.append("answered in a developer’s session")
    elif item.get("boxes"):
        meta.append(f'{len(item["boxes"])} boxes to tick')
    acts = ""
    if item.get("executor") == "engine" and form:
        if item.get("boxes"):
            acts = link(decide_url(item["run"], item["step"]), "Review and approve…")
        acts += _choices(item, form, keep=keep, at="row-", css=" class=secondary")
    return ui.QueueRow(title_of(item, titles), href, since_words(item.get("since")),
                       item.get("case", {}).get("headline") or item.get("shows", ""), meta, current, acts)


def inbox_html(items: list[dict[str, Any]], linked: bool = True, titles: dict[tuple[str, str], str] | None = None,
               chosen: dict[str, str] | None = None, current: str = "", total: int = 0, form: str = "") -> str:
    """Waiting for you: one row for each decision, oldest first, answered in place or opened in its panel."""
    if not items:
        return ""  # the page's finding says nothing waits
    keep = urlencode({k: v for k, v in (chosen or {}).items() if v})  # an answer from a row keeps the filter
    rows = [_row(i, titles or {}, inbox_url(chosen or {}, key_of(i)), key_of(i) == current, form, keep)
            for i in items]
    title = link(INBOX, "Waiting for you") if linked else "Waiting for you"  # elsewhere than the Inbox: its link
    return (f'<section class="inbox"><h2>{title} <span class="count">{total or len(items)}</span></h2>'
            f'{ui.queue(rows, "" if linked else "Search what waits")}</section>')


def filters_html(items: list[dict[str, Any]], chosen: dict[str, str]) -> str:
    """Narrow a long queue by project or by kind of decision, where there is more than one to choose from."""
    out = []
    for field, label in FILTERS:
        counts: dict[str, int] = {}
        for i in items:
            counts[i[field]] = counts.get(i[field], 0) + 1
        if len(counts) < 2:
            continue
        links = [("", "All", len(items))] + [(v, project_label(v) if field == "project" else v, n)
                                             for v, n in sorted(counts.items())]
        out.append(ui.chips(label, [(name, inbox_url(chosen | {field: v}), n, chosen.get(field, "") == v)
                                    for v, name, n in links]))
    return "".join(out)


def case_html(case: dict[str, Any], shows: str) -> str:
    """What a decision leads with, on its panel and its page: the finding, the question, what each answer does."""
    lead = case.get("headline") or shows
    body = f'<p class="finding">{e(lead)}</p>' if lead else ""
    body += str(ui.prose(case.get("words", "")))
    if case.get("question"):
        body += f'<h3>You are deciding</h3><p><strong>{e(case["question"])}</strong></p>'
        body += details("Why this is asked", f'<p>{e(case["why"])}</p>') if case.get("why") else ""
    elif shows and shows != lead:
        body += f'<h3>You are deciding</h3><p>{e(shows[:1].upper() + shows[1:])}.</p>'
    choices = [ui.Option(o["label"], o["effect"], o["reversible"], bool(o["recommended"]))
               for o in case.get("options", [])]
    if choices:
        body += f'<h3>What each answer does</h3>{ui.options(choices)}'
    return body


def _file_html(run: str, f: dict[str, Any]) -> str:
    """A file the decision's review names, in full: it is what is being decided about, so it is never a link only."""
    if f["missing"]:
        body = '<p class="note">Not kept in this run.</p>'
    elif f["text"] is not None:
        body = _brief_text(f["text"])
    else:
        body = f'<p>{link(kept_url(run, f["seq"], f["name"]), "Open " + f["name"])}</p>'
    return (f'<section class="part view"><h3>📄 {e(f["name"])} <span class="note">from {e(f["from"])}</span>'
            f'</h3>{body}</section>')


def _read(item: dict[str, Any], made: dict[str, Any]) -> tuple[str, str]:
    """(what to read before deciding, every other file the run left): the documents and pages of the change and the
    report are read; the files a step kept for the machine are folded."""
    main = []
    if item.get("subject") and item.get("target") and has_report(item["project"], item["target"], item["subject"]):
        main.append(link(report_url(item["project"], item["target"], item["subject"]), "Stage, times and proof counts"))
    main += [link(doc_url(item["run"], d), d["title"]) for d in made.get("documents", [])]
    kept = [f'<li>{link(kept_url(item["run"], k["seq"], k["name"]), k["name"])} '
            f'<span class="note">from {e(k["from"])}</span></li>' for k in made.get("kept", [])]
    other = made.get("other", 0)
    tail = f'<p class="note">{other} other file{"" if other == 1 else "s"} changed.</p>' if other else ""
    files = f'<ul class="plain">{"".join(kept)}</ul>{tail}' if kept else tail
    return ("".join(f"<li>{x}</li>" for x in main), files)


def _trust(item: dict[str, Any], form: str) -> str:
    out = f'<p class="note">{trust_words(item.get("trust_lost"))}</p>' if item.get("trust_lost") else ""
    if item.get("asks") != "until-trusted":
        return out
    streak, after = int(item.get("streak") or 0), int(item.get("trust_after") or 10)
    out += f'<p class="note">Approved as is {streak} time{"" if streak == 1 else "s"} in a row'
    if streak >= after and form:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return out + (": it can stop asking (D-7). "
                      + confirm_button("flow-change", {"project": item["project"], "process": item["process"],
                                                       "step": item["step"], "f.trusted_since": today}, "Trust it…",
                                       quiet=True) + "</p>")
    return out + f" (it offers to stop asking after {after})</p>"


def _answers(item: dict[str, Any], form: str, then: str) -> str:
    """The answers, at the foot of the panel: Approve is one press; a change needs its words; Reject asks again."""
    page = link(decide_url(item["run"], item["step"]),
                "Review and approve…" if item.get("boxes") else "Open the whole brief")
    if item.get("executor") != "engine":
        return f'<p>This run is in a developer’s session: answer it there.</p>{page}'
    if not form:
        return page
    out = _choices(item, form, then)
    return f'<div class="answers">{out}</div><p class="note">{page}</p>'


def panel(item: dict[str, Any], detail: dict[str, Any], items: list[dict[str, Any]], chosen: dict[str, str],
          titles: dict[tuple[str, str], str], form: str) -> str:
    """One decision, ready to answer: the finding first, the files and the brief folded after it."""
    case = item.get("case", {})
    at = next(n for n, i in enumerate(items) if key_of(i) == key_of(item))
    around = [inbox_url(chosen, key_of(items[n])) if 0 <= n < len(items) else "" for n in (at - 1, at + 1)]
    then = next((key_of(items[n]) for n in (at + 1, at - 1) if 0 <= n < len(items)), "")
    move = str(ui.pager(*around, at + 1, len(items))) if len(items) > 1 else ""
    on = ""
    if item.get("subject"):
        words = f'#{item["subject"]}' if item["subject"].isdigit() else ""
        on = subject_html(item["project"], item.get("target", ""), item["subject"], words) + " · "
    body = move + f'<p class="note">{on}waiting {e(since_words(item.get("since")))}</p>'
    body += case_html(case, item.get("shows", ""))
    body += "".join(_file_html(item["run"], f) for f in detail.get("files", []))
    read, files = _read(item, detail.get("outputs", {}))
    if read:
        body += f'<h3>Read</h3><ul class="plain reading-list">{read}</ul>'
    if case.get("unknown"):
        body += details("Not known yet", '<ul>' + "".join(f"<li>{e(u)}</li>" for u in case["unknown"]) + "</ul>",
                        str(len(case["unknown"])))
    for v in detail.get("views", []):
        if v["applies"] and not v.get("pending") and not v.get("items") and v["text"].strip():
            body += details(v["name"], str(ui.prose(v["text"])))
    if files:
        body += details("Files the steps kept", files, str(len(detail.get("outputs", {}).get("kept", []))))
    run = run_url_of(item["project"], item["process"], item["run"])
    body += f'<p class="note">{link(run, "Open the run")}</p>{_trust(item, form)}'
    body += f'<footer class="panel-foot">{_answers(item, form, then)}</footer>'
    kicker = " · ".join(e(x) for x in (item["step_name"], item["name"], project_label(item["project"])))
    return str(ui.panel("decision", kicker, title_of(item, titles), f'<div class="case">{body}</div>', close=inbox_url(chosen), opened=True))


def narrowed(items: list[dict[str, Any]], chosen: dict[str, str]) -> list[dict[str, Any]]:
    return [i for i in items if all(not chosen.get(f) or i[f] == chosen[f] for f, _ in FILTERS)]


def _cause(line: service.Line) -> str:
    """What is wrong, linked to what failed: its run, or the page its signal named."""
    case, data = line.case, line.case.data
    says, url = case.summary, data.get("url", "")
    if case.kind == "run" and data.get("run") and data.get("flow"):
        says = link(run_url_of(case.project, data["flow"], data["run"]), says)
    elif case.kind in service.ON_A_BRANCH and url.startswith(("https://", "http://")):
        says = link(url, says, external=True)
    else:
        says = e(says)
    return f'<div class="summary">{says}</div><div class="note">{e(project_label(case.project))}</div>'


def _state(line: service.Line, settings: EngineSettings) -> str:
    """The case's state in support's own words, its times in the page's; the question and the task are links."""
    case = line.case
    said = re.sub("\0(.+?)\0", lambda m: when(datetime.fromisoformat(m[1]), settings),
                  e(line.state(lambda at: f"\0{at}\0")))
    if line.asking:
        return f'<a href="{e(decide_url(case.run, line.asking))}">{said}</a>'
    if case.waiting_on == model.FIX and line.task_title:
        return f'{said}: {subject_html(case.project, "task", case.task, line.task_title)}'
    return said


def _close(line: service.Line, chosen: dict[str, str], form: str) -> str:
    """Close… with its reason: the catalog's action on the project, which starts the flow bound to it."""
    case, at = line.case, f"close-{line.case.id}"
    fields = {"project": case.project, "act": "support.close", "in.case": str(case.id), "back": inbox_url(chosen),
              "form": form, "confirmed": "yes"}
    return str(ui.reveal("Close…", (
        f'<form method="post" action="/act/act">{hidden(fields)}<label for="{at}">Why it needs nothing more</label>'
        f'<textarea id="{at}" name="in.reason" rows="2" required></textarea>'
        f'<button type="submit">Close case</button></form>')))


def support_html(boards: Sequence[service.Board], settings: EngineSettings, chosen: dict[str, str], form: str) -> str:
    """The open support cases of the projects shown, and what support may do there; nothing where none has support."""
    shown = [b for b in boards if (b.enabled or b.lines) and chosen.get("project", b.project) == b.project]
    if not shown:
        return ""
    said = "".join(f'<p class="alert">Support is not working for {e(project_label(b.project))}: {e(p)}</p>'
                   for b in shown for p in b.problems)
    rows = [[_cause(x), e(x.tried), _state(x, settings),
             f'{x.case.count} time{"" if x.case.count == 1 else "s"}, since '
             f'{when(datetime.fromisoformat(x.case.opened), settings)}', _close(x, chosen, form) if form else ""]
            for b in shown for x in b.lines]
    cases = table([Col("Cause"), Col("Tried"), Col("State"), Col("Seen"), Col("")], rows,
                  empty_text="No open support cases.")
    may = "".join(f"<h3>{e(project_label(b.project))}</h3>" + table(
        [Col("Operation"), Col("For"), Col("How")],
        [[e(o.says[:1].upper() + o.says[1:]), e(", ".join(KIND_WORDS.get(k, k) for k in o.kinds)),
          e(service.MODE_WORDS[mode])] for o, mode in b.operations])
        for b in shown if b.enabled and b.operations)
    return (f'<section class="part"><h2>Open support cases</h2>{said}{cases}'
            + (ui.reveal("What support does on its own", may) if may else "") + "</section>")


def inbox_page(settings: EngineSettings, items: list[dict[str, Any]], answered: list[dict[str, Any]], form: str = "",
               notice_html: str = "", chosen: dict[str, str] | None = None, open_: str = "",
               detail: dict[str, Any] | None = None, titles: dict[tuple[str, str], str] | None = None,
               support: Sequence[service.Board] = ()) -> str:
    """The finding, the queue (narrowed as asked), the open support cases, the open decision's panel, then what was
    answered lately."""
    chosen, titles = chosen or {}, titles or {}
    shown = narrowed(items, chosen)
    if items and not shown:  # what the filter showed is answered: the whole queue again
        chosen, shown = {}, items
    oldest = since_words(items[0].get("since")) if items else ""
    finding = ("Nothing waits for you." if not items else f"1 decision waits for you, asked {e(oldest)}."
               if len(items) == 1 else f"{len(items)} decisions wait for you; the oldest was asked {e(oldest)}.")
    explain = info("A flow run that reaches a “You decide” step saves its place and waits here. Answer from its row, or "
                   "open it to read first; answered from its panel, the next one opens. Keys: j and k move, Esc closes.")
    body = (notice_html + lede(f"{finding} {explain}") + filters_html(items, chosen)
            + inbox_html(shown, linked=False, titles=titles, chosen=chosen, current=open_, form=form)
            + support_html(support, settings, chosen, form))
    body += details("Answered lately", answered_html(answered, settings), str(len(answered)))
    found = next((i for i in shown if key_of(i) == open_), None)
    if found is not None:
        body += panel(found, detail or {}, shown, chosen, titles, form)
    return layout("Inbox", INBOX, settings, None, body)


def _brief_text(text: str) -> str:
    """A view's Markdown, readable: a page never runs what an agent wrote (ui.prose escapes all of it)."""
    return str(ui.prose(text))


def decide_page(settings: EngineSettings, b: dict[str, Any], form: str, waiting: bool) -> str:
    """A decision, as `factory brief` prints it: the views by group, the kept files in full, the form's answers and
    boxes, then the answers. Approve needs every box ticked (checked again on the server)."""
    parts, group, skipped = [], "", []
    for v in b["views"]:
        if not v["applies"] and not v.get("pending"):
            skipped.append(v["name"])  # said once at the end: a heading each for what isn't there is noise
            continue
        if v["group_name"] != group:
            group = v["group_name"]
            parts.append(f"<h2>{e(group)}</h2>")
        if v.get("pending"):
            body = f'<p class="note">Not written yet: {e(v["pending"])}</p>'
        elif v.get("items"):
            body = '<ul class="plain">' + "".join(
                f'<li>{link(doc_url(b["run"], i), i.get("title") or i["name"])}'
                + (f' <span class="note">{e(i["path"])}</span>' if i.get("path") and "seq" not in i else
                   f' <span class="note">from {e(i["from"])}</span>')
                + "</li>" for i in v["items"]) + "</ul>"
        else:
            body = _brief_text(v["text"])
        parts.append(f'<section class="part view"><h3>{e(v["name"])}</h3>{body}</section>')
    parts += [_file_html(b["run"], f) for f in b["files"]]
    boxes = ""
    if b["form"]:
        answers = "".join(f'<h3>{e(s["title"])}</h3>' + (_brief_text(s["answer"]) or '<p class="note">Not answered.</p>')
                          for s in b["form"]["sections"])
        parts.append(f'<section class="part view"><h2>Form: {e(b["form"]["template"])}</h2>{answers}</section>')
        boxes = "".join(f'<label class="check"><input type="checkbox" name="box-{i}"> {e(x)}</label>'
                        for i, x in enumerate(b["form"]["boxes"]))
    if not waiting:
        act = '<p class="note">This decision is no longer waiting.</p>'
    elif b["executor"] != "engine":
        act = (f'<p class="note">This run is in a developer’s session: answer it there with '
               f'<code>{e(b["answer"])}</code>.</p>')
    elif form:
        buttons = "".join(f'<button type="submit" name="outcome" value="{o}"{"" if o == "approved" else " class=secondary"}>'
                          f'{e(OUTCOME_LABELS.get(o, o))}</button>'
                          for o in ("approved", "changes", "rejected") if o in b["outcomes"])
        tick = (f'<fieldset class="boxes"><legend>Before you approve, tick each</legend>{boxes}</fieldset>'
                if boxes else "")
        act = (f'<form method="post" action="/act/answer" class="decide">'
               f'{hidden({"run": b["run"], "step": b["step"], "form": form})}{tick}'
               + (note_field(b["run"]) if "changes" in b["outcomes"] else "")
               + f'<div class="actions">{buttons}</div></form>')
    else:
        act = ""
    case = b.get("case") or {}
    head_line = (e(b["shows"][:1].upper() + b["shows"][1:] + ".") if b["shows"] else e(b["step_name"]))
    if b["written"]:
        parts.insert(0, f'<p class="note">Some parts could not be written: {e(b["written"])}</p>')
    if skipped:
        parts.append(f'<p class="note">Nothing to show for: {e(", ".join(skipped))}.</p>')
    crumbs = (f'<p class="crumbs">{link(INBOX, "Inbox")} › {e(b["name"])} · {e(b["subject"] or b["run"])}</p>')
    top = case_html(case, b["shows"]) if case.get("headline") else lede(head_line)
    body = f'<div class="case">{top}</div>{"".join(parts)}<section class="card confirm">{act}</section>'
    return layout(f'{b["step_name"]} · {b["name"]}', INBOX, settings, None, body, crumbs)

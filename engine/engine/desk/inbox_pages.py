"""The Inbox: every decision a flow run waits for, as a list to scan and one panel to decide in.

A row says what is decided, in one sentence, and how long it has waited: nothing to click but the row. The panel leads
with the finding and the question, then what each answer does and the files under review in full, what is not known and
what to read; the rest of the brief and the files the run kept are folded. When a step made a page for the decision (the
report step's `brief.html`), the panel is the ask in one sentence, the page, one fold with everything else and small
answers. Answering opens the next decision, so a long queue is worked through in one pass."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote, urlencode
from datetime import datetime, timezone

from factory_runtime.support.core import model

from engine.factory import keptpage, ui, ui_detail, ui_form, ui_list
from engine.readings import Reading, every
from engine.settings import EngineSettings
from engine.support import service

from .pages import (INBOX, Col, OUTCOME_LABELS, alert, answered_html, confirm_button, decide_url, details, doc_url, e, has_report, hidden, info, kept_url, layout, lede, link, live_region, mark, note_field,
                    notice, project_label, report_url, run_url_of, since_words, subject_html, table, trust_words, unread as unread_html, being_read, when)

FILTERS = (("project", "Project"), ("step_name", "Decision"))  # the address's keys: an answer keeps them (server.py)
ANSWERS = ("approved", "revise", "changes", "rejected", "answered", "continue", "stop")
NEEDS_WORDS = {"revise": "Revise…", "changes": "Ask for changes…", "answered": "Answer…"}
DISCUSS = "factory engine flow discuss"  # the command a discussion is opened with, on the engine's machine
CHANGE_WORDS = "You wrote what to change: press Revise or Ask for changes, or clear it to approve"
NOTE_WORDS = "Your words are in the note for later steps: move them to What to change"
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


def effect(item: dict[str, Any], outcome: str) -> str:
    """What an answer that needs words does, in one plain line above its box."""
    if outcome == "answered":
        return f'The agent of “{item["step_name"]}” goes on with your answer, in the same session.'
    if outcome == "revise":
        on = f'The run goes on from “{item["goes_on"]}” and asks you again.' if item.get("goes_on") else "Then you are asked again."
        return f'The agent of “{item["author"]}” changes only this. {on}'
    back = f'“{item["goes_to"]}”' if item.get("goes_to") else "an earlier step"
    return f"The work goes back to {back} and through every step after it. Then you are asked again."


def _discuss(item: dict[str, Any], form: str, then: str, keep: str, label: str = "Discuss") -> str:
    fields = {"run": item["run"], "then": then or key_of(item), "keep": keep, "form": form}
    return (f'<form method="post" action="/act/discuss">{hidden(fields)}'
            f'<button type="submit" class=secondary>{e(label)}</button></form>')


def _in_discussion(item: dict[str, Any], form: str, then: str, keep: str) -> str:
    """A discussion in place of the answers, while it needs the person: open on its machine (exit it there), or left
    with changes not recorded yet (continue it, here or by its command there)."""
    machine = item.get("machine") or "the engine’s machine"
    if item["discussion"] == "open":
        return notice("running", "In discussion", f"In discussion on {machine}: exit the session there to go on.")
    return (notice("degraded", "Not recorded", "A discussion left changes that are not recorded yet.")
            + _discuss(item, form, then, keep, "Continue the discussion")
            + f'<p class="note">Or on {e(machine)}, run:<code class="cmd">{e(DISCUSS)} {e(item["run"])}</code></p>')


def _choices(item: dict[str, Any], form: str, then: str = "", keep: str = "", at: str = "",
             css: str = "", row: str = "") -> str:
    """The answers one decision takes: Approve is one press, or with a note; Revise and a change need their words;
    Discuss opens the author's session; Reject asks again. `css`: how Approve looks; `at`: tells a row's fields from
    the panel's; `row`: the decision's own address, on a row, which shows the first answers and leads to the rest."""
    if item.get("discussion"):
        return _in_discussion(item, form, then, keep)
    outcomes = [o for o in ANSWERS if o in item.get("outcomes", [])]
    words_for = [o for o in NEEDS_WORDS if o in outcomes]
    out = ""
    if "approved" in outcomes and not item.get("boxes"):  # a form's boxes are ticked on its page
        out += _form(item, form, then, keep, "approved", "", OUTCOME_LABELS["approved"], css)
        if item.get("approve_note") and not row:
            words = note_field(at + "ok-" + item["run"], "A note for later steps")
            out += ui.reveal("Approve with a note…", _form(item, form, then, keep, "approved", words,
                                                           "Approve with this note"))
    for outcome in words_for[:1] if row else words_for:
        words = (f'<p class="note">{e(effect(item, outcome))}</p>'
                 + note_field(at + outcome + "-" + item["run"]).replace("<textarea ", "<textarea required "))
        out += ui.reveal(NEEDS_WORDS[outcome], _form(item, form, then, keep, outcome, words, OUTCOME_LABELS[outcome]))
        if outcome == "revise" and item.get("discuss") and not row:
            out += _discuss(item, form, then, keep)
    if "continue" in outcomes:  # a step past its time budget: on in its own session, with a fresh budget; overdue: wait
        out += _form(item, form, then, keep, "continue", "", "Keep waiting" if item.get("working")
                     else OUTCOME_LABELS["continue"], css)
    if row:
        return out + link(row, "More answers")
    if "stop" in outcomes:
        name = e(item["step_name"])
        sure = (f'<p>Stop this run? Its session in “{name}” is stopped and the run ends stopped.</p>'
                if item.get("working") else f'<p>Stop “{name}”? The step fails, past its time budget.</p>')
        out += ui.reveal("Stop…", _form(item, form, then, keep, "stop", sure, "Yes, stop", " class=danger"))
    if "rejected" in outcomes:
        sure = f'<p>Reject “{e(item["step_name"])}” for this run?</p>'
        out += ui.reveal("Reject…", _form(item, form, then, keep, "rejected", sure, "Yes, reject", " class=danger"))
    return out


def _row(item: dict[str, Any], titles: dict[tuple[str, str], str], href: str, current: bool, form: str,
         keep: str) -> ui.QueueRow:
    if item.get("unread"):  # its wait could not be read: where it stands and why, and nothing to answer
        return ui.QueueRow(title_of(item, titles), run_url_of(item["project"], item["process"], item["run"]),
                           since_words(item.get("since")), f'Whether it waits for you is unknown: {item["unread"]}',
                           [item["step_name"], item["name"], project_label(item["project"])], current, "")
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
        acts += _choices(item, form, keep=keep, at="row-", css=" class=secondary", row=href)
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
    return (f'<section><h2>{title} <span class="count">{total or len(items)}</span></h2>'
            f'{ui.queue(rows, "" if linked else "Search what waits")}</section>')


def inbox_list(items: list[dict[str, Any]], chosen: dict[str, str]) -> ui_list.Spec[dict[str, Any]]:
    """The Inbox's registry: narrowed by project or by kind of decision where there is more than one to choose from
    (or one is in the address); one list, oldest first, as `ops.inbox` gives it."""
    def values(key: str) -> list[ui_list.Choice]:
        seen = sorted({i[key] for i in items} | ({chosen[key]} if chosen.get(key) else set()))
        return [ui_list.Choice(v, project_label(v) if key == "project" else v) for v in seen]

    facets = [ui_list.Facet(key, label, values(key), lambda i, key=key: (i[key],)) for key, label in FILTERS
              if len({i[key] for i in items}) > 1 or chosen.get(key)]
    return ui_list.Spec(INBOX, name=lambda i: i["step_name"], facets=facets, groupings=(ui_list.ONE_LIST,),
                        sorts=(ui_list.Sort("oldest", "Oldest first"),))


def _revised(case: dict[str, Any]) -> str:
    """A decision asked again after a revision leads with what the revision did."""
    return f'<p>Revised as you asked: {e(case["revised"])}</p>' if case.get("revised") else ""


def case_html(case: dict[str, Any], shows: str) -> str:
    """What a decision leads with, on its panel and its page: the finding, the question, what each answer does."""
    lead = case.get("headline") or shows
    body = _revised(case) + (f'<p class="finding">{ui.clamp(lead)}</p>' if lead else "")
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
    return note + case_html(case | {"headline": "", "revised": ""}, "")


def _file_html(run: str, f: dict[str, Any]) -> str:
    """A file the decision's review names, in full: it is what is being decided about, so it is never a link only."""
    url = "" if f["missing"] else kept_url(run, f["seq"], f["name"])
    if f["missing"]:
        body = '<p class="note">Not kept in this run.</p>'
    elif _drawn([f]):  # drawn in place; the frame and the file's own policy let it run nothing
        return (f'<section class="part view">{ui_detail.kept_page(url, "Report page: what you are deciding", keptpage.SANDBOX, "Open the page full size")}'
                '</section>')
    elif f["text"] is not None:
        body = _brief_text(f["text"])
    else:
        body = f'<p>{link(url, "Open " + f["name"])}</p>'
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
        body += _revised(case) + f'<p class="finding">{e(_ask(case, item["step_name"]))}</p>'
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
    shown = [b for b in boards if b.shown and chosen.get("project", b.project) == b.project]
    if not shown:
        return ""
    said = "".join(alert("failed", "Support", f"Support is not working for {e(project_label(b.project))}: {e(p)}")
                   for b in shown for p in b.problems)
    said += "".join(alert("failed", "Support", f"The open support cases of {e(project_label(b.project))} are not known: they "
                                   "could not be read.") for b in shown if b.lines is None and not b.problems)  # else said above
    said += "".join(f'<p class="note">Support is off for {e(project_label(b.project))}: its open cases stay as they '
                    "are until you close them or turn support on.</p>" for b in shown if not b.enabled and b.lines)
    rows = [[_cause(x), e(x.tried), _state(x, settings),
             f'{x.case.count} time{"" if x.case.count == 1 else "s"}, since '
             f'{when(datetime.fromisoformat(x.case.opened), settings)}', _close(x, chosen, form) if form else ""]
            for b in shown for x in b.lines or ()]
    known = all(b.lines is not None for b in shown)
    cases = table([Col("Cause"), Col("Tried"), Col("State"), Col("Seen"), Col("")], rows,
                  empty_text="No open support cases." if known else "No open support cases could be read.")
    may = "".join(f"<h3>{e(project_label(b.project))}</h3>" + table(
        [Col("Operation"), Col("For"), Col("How")],
        [[e(o.says[:1].upper() + o.says[1:]), e(", ".join(KIND_WORDS.get(k, k) for k in o.kinds)),
          e(service.MODE_WORDS[mode])] for o, mode in b.operations])
        for b in shown if b.enabled and b.operations)
    return (f'<section class="part"><h2>Open support cases</h2>{said}{cases}'
            + (ui.reveal("What support may do", may) if may else "") + "</section>")


def answered_part(got: Reading[list[dict[str, Any]]], settings: EngineSettings, days: int | None = None,
                  chosen: dict[str, str] | None = None) -> str:
    """What was answered, every one or in the window the person picked (`days`), folded and open once they picked one;
    before its first read comes back, being read or why it couldn't be. A live region: the page asks again while it is
    being read, so "Reading…" never stays until a reload."""
    title = "Answered" if days is None else f"Answered {ui_list.window_words(days)}"
    pick = ui.windows(INBOX, {**(chosen or {}), **({"days": str(days)} if days else {})}, days)
    if got.value is not None:
        fold = details(title, pick + answered_html(got.value, settings, days), str(len(got.value)), open_=days is not None)
    else:
        said = unread_html(got.error) if got.error else being_read("the action log")
        fold = details(title, f"{pick}<p>{said}</p>", "—", open_=days is not None)
    return live_region("answered", every(got), fold)


def inbox_page(settings: EngineSettings, items: list[dict[str, Any]],
               answered: list[dict[str, Any]] | Reading[list[dict[str, Any]]], form: str = "",
               notice_html: str = "", chosen: dict[str, str] | None = None, open_: str = "",
               detail: dict[str, Any] | None = None, titles: dict[tuple[str, str], str] | None = None,
               support: Sequence[service.Board] = (), unread: str = "", answered_days: int | None = None) -> str:
    """The finding, the queue (narrowed as asked), the open support cases, the open decision's panel, then what was
    answered (every one, or in the person's window `answered_days`). `answered`: those decisions, or the kept read of
    them (with no value yet: being read, or why it couldn't be; never "nothing answered"). `unread`: why what waits could not be read (no queue was ever read):
    unknown, never "nothing"."""
    chosen, titles = chosen or {}, titles or {}
    items = [{"machine": settings.machine} | i for i in items]  # where a discussion opens: the engine's machine
    state = ui_list.State.read(inbox_list(items, chosen), chosen)
    shown = state.shown(items)
    if items and not shown:  # what the filter showed is answered: the whole queue again
        chosen, shown = {}, items
        state = ui_list.State.read(inbox_list(items, chosen), chosen)
    read = [i for i in items if not i.get("unread")]
    oldest = since_words(read[0].get("since")) if read else ""
    blind = len(items) - len(read)  # runs whose wait could not be read: listed, never counted as nothing
    finding = (f"What waits for you couldn’t be read: {e(unread)}." if unread and not items
               else "Nothing waits for you." if not items else "" if not read
               else f"1 decision waits for you, asked {e(oldest)}." if len(read) == 1
               else f"{len(read)} decisions wait for you; the oldest was asked {e(oldest)}.")
    if blind:
        more = "" if not read else " more"
        finding = (finding + " " if finding else "") + (
            f"Whether 1{more} run waits for you couldn’t be read." if blind == 1
            else f"Whether {blind}{more} runs wait for you couldn’t be read.")
    explain = info("A flow run that reaches a “You decide” step saves its place and waits here. Answer from its row, or "
                   "open it to read first; answered from its panel, the next one opens. Keys: j and k move, Esc closes.")
    tools = str(ui.toolbar(state, items, "decision")) if state.spec.facets else ""
    body = (notice_html + lede(f"{finding} {explain}") + tools
            + inbox_html(shown, linked=False, titles=titles, chosen=chosen, current=open_, form=form)
            + support_html(support, settings, chosen, form))
    body += answered_part(answered if isinstance(answered, Reading) else Reading(answered, 0.0), settings, answered_days,
                          chosen)
    found = next((i for i in shown if key_of(i) == open_ and not i.get("unread")), None)
    if found is not None:
        body += panel(found, detail or {}, shown, chosen, titles, form)
    return layout("Inbox", INBOX, settings, None, body)


def _brief_text(text: str) -> str:
    """A view's Markdown, readable: a page never runs what an agent wrote (ui.prose escapes all of it)."""
    return str(ui.prose(text))


def _decide_answers(b: dict[str, Any], form: str, boxes: list[tuple[str, str, bool]], drawn: bool,
                    typed: dict[str, str]) -> str:
    """The decision page's answers: one form, its two boxes of words each sent with its own answers (a note for later
    steps with Approve, what to change with Revise or Ask for changes), what each of those does under them, the
    buttons; Discuss is a form of its own after it. `typed`: the words as the person left them, when refused."""
    if b.get("discussion"):
        return _in_discussion(b, form, "", "")
    outcomes = [o for o in ANSWERS if o in b["outcomes"]]
    buttons = "".join(f'<button type="submit" name="outcome" value="{o}"{"" if o == "approved" else " class=secondary"}>'
                      f'{e(OUTCOME_LABELS.get(o, o))}</button>' for o in outcomes)
    tick = ui_form.checks("", "Before you approve, tick each", boxes, named=True) if boxes else ""
    words = ""
    if b.get("approve_note") and "approved" in outcomes:
        words += note_field("ok-" + b["run"], "A note for later steps (sent with Approve)", "approve_note",
                            typed.get("approve_note", ""))
    changes = [o for o in NEEDS_WORDS if o in outcomes]
    if changes:
        sent = " or ".join(OUTCOME_LABELS[o] for o in changes)
        words += note_field(b["run"], f"What to change (sent with {sent})", value=typed.get("note", ""))
        words += "".join(f'<p class="note effect">{e(OUTCOME_LABELS[o])}: {e(effect(b, o)[:1].lower() + effect(b, o)[1:])}</p>'
                         for o in changes)
    discuss = _discuss(b, form, "", "") if b.get("discuss") and "revise" in outcomes else ""
    return (f'<form method="post" action="/act/answer" class="decide">'
            f'{hidden({"run": b["run"], "step": b["step"], "form": form})}{tick}{words}'
            f'<div class="actions{" q-acts" if drawn else ""}">{buttons}</div></form>'
            + (f'<div class="actions">{discuss}</div>' if discuss else ""))


def decide_page(settings: EngineSettings, b: dict[str, Any], form: str, waiting: bool,
                typed: dict[str, str] | None = None, refused: str = "") -> str:
    """A decision, as `factory brief` prints it: the views by group, the kept files in full, the form's answers and
    boxes, then the answers. Approve needs every box ticked (checked again on the server). `refused`: why the answer
    just sent was not taken, shown above with `typed`, the words as they were left, in their boxes."""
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
            body = ui_detail.plain_list(
                link(doc_url(b["run"], i), i.get("title") or i["name"])
                + (f' <span class="note">{e(i["path"])}</span>' if i.get("path") and "seq" not in i else
                   f' <span class="note">from {e(i["from"])}</span>') for i in v["items"])
        else:
            body = _brief_text(v["text"])
        parts.append(f'<section class="part view"><h3>{e(v["name"])}</h3>{body}</section>')
    drawn, case = _drawn(b["files"]), b.get("case") or {}
    if drawn:
        parts.insert(0, _said(case, b["shows"]))
    parts += [_file_html(b["run"], f) for f in b["files"] if f not in drawn]
    nothing = f'<p class="note">Nothing to show for: {e(", ".join(skipped))}.</p>' if skipped else ""
    if drawn:  # the page is what is read; a form, what could not be written and the answers stay in the open
        folded = "".join(parts) + nothing
        parts = [details("Everything else", folded, FOLDED)] if folded else []
    boxes: list[tuple[str, str, bool]] = []
    if b["form"]:
        answers = "".join(f'<h3>{e(s["title"])}</h3>' + (_brief_text(s["answer"]) or '<p class="note">Not answered.</p>')
                          for s in b["form"]["sections"])
        parts.append(f'<section class="part view"><h2>Form: {e(b["form"]["template"])}</h2>{answers}</section>')
        boxes = [(f"box-{i}", x, False) for i, x in enumerate(b["form"]["boxes"])]
    if not waiting:
        act = alert("skipped", "Not waiting", "This decision is no longer waiting.")
    elif b["executor"] != "engine":
        act = alert("active", "In a session", f'This run is in a developer’s session: answer it there with '
                    f'<code>{e(b["answer"])}</code>.')
    elif form:
        act = _decide_answers({"machine": settings.machine} | b, form, boxes, bool(drawn), typed or {})
    else:
        act = ""
    head_line = (e(b["shows"][:1].upper() + b["shows"][1:] + ".") if b["shows"] else e(b["step_name"]))
    if b["written"]:
        parts.insert(0, alert("interrupted", "Not all written", f'Some parts could not be written: {e(b["written"])}'))
    if nothing and not drawn:
        parts.append(nothing)
    if drawn:
        top = _revised(case) + f'<p class="finding">{e(_ask(case, b["step_name"]))}</p>'
    else:
        top = case_html(case, b["shows"]) if case.get("headline") else _revised(case) + lede(head_line)
    page = "".join(_file_html(b["run"], f) for f in drawn)
    said = notice("degraded", "Not sent", refused) if refused else ""
    body = f'{said}<div class="case">{top}</div>{page}{"".join(parts)}<section class="card confirm">{act}</section>'
    return layout(f'{b["step_name"]} · {b["name"]}', INBOX, settings, None, body, back=("Inbox", INBOX))

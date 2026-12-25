"""The Desk's Review tab of a project and its Rules page: who reviews the project's work and by which rules.

The Review tab draws the `lenses` read (each reviewer, when it runs, where it comes from) and the `practices` read
(each practice: whether it applies here and why, its rules with the factory's fixed ones and the project's waivers
marked, the project's addendum), with a form per factory practice that changes the addendum, waivers and all, through
the `practice-set` action. The Rules page draws the `rules` read: the factory's rules every project follows, shown and
not changed here, since they change by a PR to the factory. All three are engine/api.py's, so the faces can't differ
(CLAUDE.md rule 12). A project's own `[[lens]]` entries are its settings, changed as TOML on the Settings tab.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from engine.desk.pages import (Col, alert, change_started, details, e, empty, info, layout, lede, notice, part, plural,
                               project_label, system_tabs, table)
from engine.factory import ui_form
from engine.settings import EngineSettings

PRACTICE_INFO = ("A practice is the factory's best practice for one technology: builders read its rules, and its "
                 "reviewer checks the work against them. Your addendum adds what is true only here, and a waiver "
                 "(`waive: <rule id> — <reason>`, one per line) says where this project does otherwise. A rule the "
                 "factory fixes can't be waived. Saved as one PR, which applies once you merge it.")
LENS_INFO = ("Each reviewer the delivery flow runs on a design or a diff, and what calls for it: changed paths, a "
             "design's words, a diff's added lines. Your own `[[lens]]` entries add reviewers or change these; they are "
             "settings of the project, changed as TOML on its Settings tab.")
RULES_INFO = ("The rules every system the factory builds is designed and reviewed against. A project adds to them in "
              "its own rules and practices and never relaxes them, so they change only by a PR to the factory.")


def review_url(project: str, done: dict[str, str] | None = None) -> str:
    return "/review?" + urlencode({"project": project, **(done or {})})


def _words(items: list[str]) -> str:
    return ", ".join(f"<code>{e(i)}</code>" for i in items) or "—"


def lenses_part(read: dict[str, Any], project: str) -> str:
    rows = []
    for lens in read["lenses"]:
        calls = [x for x in (_words(lens["when"]) if lens["when"] else "",
                             f"words {_words(lens['when_text'])}" if lens["when_text"] else "",
                             f"added lines {_words(lens['when_added'])}" if lens["when_added"] else "") if x]
        rows.append([f"<strong>{e(lens['name'])}</strong>", e(lens["mode"]), "; ".join(calls) or "every change",
                     e(lens["from"]), "on" if lens["enabled"] else "off"])
    body = table([Col("Reviewer", phone=False), Col("Reads"), Col("Called for by"), Col("From"), Col("")], rows,
                 empty_text="No reviewer applies.")
    settings = f'/settings?{urlencode({"project": project})}#s-lens'
    return part("Reviewers", body + f'<p class="note">Your own: <a href="{settings}">[[lens]] on Settings</a></p>',
                info(LENS_INFO), anchor="lenses")


def _rules(practice: dict[str, Any]) -> str:
    rows = []
    for rule in practice["rules"]:
        mark = ("waived here: " + e(rule["waived"]) if rule["waived"] else
                "fixed by the factory" if rule["fixed"] else "")
        rows.append([f"<code>{e(rule['id'])}</code>", e(rule["rule"]), mark])
    return table([Col("Rule", phone=False), Col("Says"), Col("Here")], rows, empty_text="No rules.")


def _addendum_form(project: str, practice: dict[str, Any], form: str, lines: int) -> str:
    fid = f"addendum-{practice['name']}"
    text = practice["addendum"]
    box = (f'<textarea id="{e(fid)}" name="addendum" rows="{max(4, text.count(chr(10)) + 3)}">'
           f"{e(text + chr(10) if text else '')}</textarea>")
    help_ = (f"{e(practice['file'])}: rules and pointers only, at most {plural(lines, 'line')}, no code; a waiver one "
             "per line; empty takes it out")
    hidden = (f'<input type="hidden" name="project" value="{e(project)}">'
              f'<input type="hidden" name="name" value="{e(practice["name"])}">'
              f'<input type="hidden" name="form" value="{e(form)}">')
    field = str(ui_form.field("Your addendum", box, help=help_, wide=True, for_id=fid))
    submit = ui_form.sticky_actions('<button type="submit">Review changes…</button>')
    return (f'<form method="post" action="/act/practice-set" data-dirty>{hidden}{ui_form.form_grid([field])}'
            f'{submit}</form>')


def practice_part(project: str, practice: dict[str, Any], form: str, lines: int) -> str:
    applies = "applies here" if practice["applies"] else "does not apply here"
    fact = f"{applies}: {e(practice['why'])}"
    body = f'<p>{e(practice["description"])}</p>' + _rules(practice)
    if not practice["changeable"]:
        folder = practice["file"].removesuffix(".md")
        body += f'<p class="note">This project\'s own practice: changed in the repo, under {e(folder)}/</p>'
    elif form:
        body += _addendum_form(project, practice, form, lines)
    elif practice["addendum"]:
        body += f'<pre>{e(practice["addendum"])}</pre>'
    return details(f"{practice['name']} · v{practice['version']}", body, fact, open_=False)


def review_page(settings: EngineSettings, project: str, practices: dict[str, Any] | None,
                lenses: dict[str, Any] | None, error: str, form: str, done: str, pr: str) -> str:
    title = f"{project_label(project)} · Review"
    if practices is None or lenses is None:
        return layout(title, "/projects", settings, None, alert("failed", "Not read", e(error)), project=project,
                      tab="review")
    note = ""
    if done == "practice-set":
        note = notice("running", "PR opened", f"the change is {pr}; it applies once you merge it") if pr \
            else change_started()
    found = practices["practices"]
    applying = sum(1 for p in found if p["applies"])
    waived = sum(1 for p in found for r in p["rules"] if r["waived"])
    body = note + lede(f"{plural(len(lenses['lenses']), 'reviewer')} on {lenses['ref']}; {applying} of "
                       f"{plural(len(found), 'practice')} apply here, {plural(waived, 'rule')} waived.")
    if practices["problems"]:
        body += alert("failed", "The project's practice files", "<br>".join(e(p) for p in practices["problems"]))
    body += lenses_part(lenses, project)
    if not form:
        body += empty("Sign in with the link <code>factory engine desk</code> prints to change an addendum.")
    parts = "".join(practice_part(project, p, form, practices["addendum_lines"]) for p in found)
    body += part("Practices", parts or empty("No practice."), info(PRACTICE_INFO), anchor="practices")
    body += f'<p class="note">Every project also follows <a href="/rules">the factory\'s rules</a>.</p>'
    return layout(title, "/projects", settings, None, body, project=project, tab="review")


def rules_page(settings: EngineSettings, read: dict[str, Any]) -> str:
    """The factory's rules, each by its number: shown only (`read["changes"]` says where they change)."""
    body = lede(f"{plural(sum(len(f['rules']) for f in read['files']), 'rule')} every project follows; they change "
                f"{e(read['changes'])}.")
    for f in read["files"]:
        rows = "".join(details(f"{r['number']}. {r['title']}", f'<pre class="wrap">{e(r["text"])}</pre>')
                       for r in f["rules"])
        body += part(f["title"], rows or empty("No rules."), info(RULES_INFO), anchor=f["name"])
    return layout("The factory's rules", "/engine", settings, None, system_tabs("/rules") + body)

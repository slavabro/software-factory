"""The Desk's Settings tab of a project: every setting of its `.factory.toml` as the default branch has it, each with
its value in force and whether the project sets it or its default holds, and one form per section that changes them
through the `settings-set` action (the same as the API and `factory engine do settings-set`); a table as its TOML.

The read and the change are engine/api.py's `settings` and `settings-set` (ops.project_settings, its preview and its
save): the page draws what they return and posts to the one table, so the three faces can't differ (CLAUDE.md rule 12).
A setting another form owns (CI's settings, the delivery policy) is shown here and changed where it says.
"""

from __future__ import annotations

import json
from itertools import groupby
from typing import Any
from urllib.parse import urlencode

from engine.desk.pages import (alert, change_started, e, empty, info, layout, lede, part, plural,
                               project_label)
from engine.factory import ui_form
from engine.settings import EngineSettings

SETTINGS_INFO = ("Saved as one PR to the project's .factory.toml, which applies once you merge it. Each change is "
                 "shown before and after first. A list takes one item per line; a table is its TOML, with its header; "
                 "an empty field puts the setting back to its default.")
ELSEWHERE = {"ci": ("CI's settings", "/ci/project"), "deploy": ("Production", "/production/project")}


def settings_url(project: str, done: dict[str, str] | None = None) -> str:
    return "/settings?" + urlencode({"project": project, **(done or {})})


def section_anchor(title: str) -> str:
    """Where a factory.toml table's part sits on the settings page: what another page links to."""
    return "s-" + title.replace(".", "-")


def shown(value: Any) -> str:
    """A value as a form shows it: yes or no, a list one item per line, a table as JSON."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None:
        return ""
    if isinstance(value, list) and all(isinstance(v, (str, int)) for v in value):
        return "\n".join(str(v) for v in value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, indent=1, ensure_ascii=False)
    return str(value)


def _control(row: dict[str, Any]) -> str:
    name, value, fid = row["name"], row["value"], "s-" + row["name"].replace(".", "-")
    if row["table"]:
        text = row.get("toml", "")
        return (f'<textarea id="{e(fid)}" name="{e(name)}" class="code" rows="{max(3, text.count(chr(10)) + 2)}" '
                f'placeholder="[{e(name)}] or [[{e(name)}]], then its keys">{e(text)}</textarea>')
    if isinstance(row["default"], bool):
        options = "".join(f'<option value="{w}"{" selected" if shown(value) == w else ""}>{w}</option>'
                          for w in ("yes", "no"))
        return f'<select id="{e(fid)}" name="{e(name)}">{options}</select>'
    if isinstance(row["default"], list):
        text = shown(value)
        return f'<textarea id="{e(fid)}" name="{e(name)}" rows="{max(2, text.count(chr(10)) + 2)}">{e(text)}</textarea>'
    return f'<input type="text" id="{e(fid)}" name="{e(name)}" value="{e(shown(value))}">'


def _where(row: dict[str, Any]) -> str:
    if row["table"]:
        return ("set by the project: its TOML, with its header; empty takes it out" if row["written"] is not None
                else f"its default{': ' + shown(row['default']) if row['default'] else ''}; give its TOML, with its "
                     "header, to set it")
    return "set by the project" if row["written"] is not None else "its default"


def _field(row: dict[str, Any]) -> str:
    key = row["name"].split(".", 1)[-1]  # `lens` is a table of its own: its name is its section
    fid = "s-" + row["name"].replace(".", "-")
    return str(ui_form.field(key, _control(row), help=_where(row),
                             wide=row["table"] or isinstance(row["default"], list), for_id=fid))


def _fixed(row: dict[str, Any], project: str) -> str:
    """A setting this page shows and does not change, with where it changes."""
    section = row["name"].split(".", 1)[0]
    owner = ELSEWHERE.get(section)
    where = (f'changed on <a href="{owner[1]}?{urlencode({"project": project})}">{e(owner[0])}</a>' if owner
             else "changed by hand")
    return (f'<div><strong>{e(row["name"].split(".", 1)[1] if "." in row["name"] else row["name"])}</strong> '
            f'<span class="note">{_where(row)} · {where}</span><pre>{e(shown(row["value"])) or "—"}</pre></div>')


def section(project: str, title: str, rows: list[dict[str, Any]], form: str) -> str:
    """One section of the file: its settings as a form (a table as its TOML), those another form owns shown."""
    changeable = [r for r in rows if r["writable"]]
    fixed = "".join(_fixed(r, project) for r in rows if not r["writable"])
    body = ""
    if changeable and form:
        hidden = (f'<input type="hidden" name="project" value="{e(project)}">'
                  f'<input type="hidden" name="form" value="{e(form)}">')
        submit = ui_form.sticky_actions('<button type="submit">Review changes…</button>')
        body += (f'<form method="post" action="/act/settings-set" class="settings-form" data-dirty>{hidden}'
                 f'{ui_form.form_grid([_field(r) for r in changeable])}{submit}</form>')
    elif changeable:
        body += empty("Sign in with the link <code>factory engine desk</code> prints to change them.")
    return part(f"[{title}]", body + fixed, anchor=section_anchor(title))


def settings_page(settings: EngineSettings, project: str, view: dict[str, Any] | None, error: str, form: str,
                  done: str, workflow: str = "") -> str:
    title = f"{project_label(project)} · Settings"
    if view is None:
        return layout(title, "/projects", settings, None, alert("failed", "Not read", e(error)), project=project,
                      tab="settings")
    rows = view["settings"]
    note = change_started(workflow=workflow) if done == "settings-set" else ""  # read back from its run
    set_here = sum(1 for r in rows if r["written"] is not None)
    body = note + lede(f"{plural(len(rows), 'setting')} on {view['ref']}: {set_here} set by the project, the rest "
                       f"their defaults.") + info(SETTINGS_INFO)
    for title_, group in groupby(rows, key=lambda r: r["name"].rpartition(".")[0] or r["name"]):
        body += section(project, title_, list(group), form)
    return layout(title, "/projects", settings, None, body, project=project, tab="settings")

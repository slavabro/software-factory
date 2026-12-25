"""Your own settings on the Desk: ~/.config/solo/factory.toml, drawn from the `user-settings` read and changed through
the `user-set` action (the same as the API and `factory engine do user-set`), so the faces can't differ (CLAUDE.md
rule 12). Spend, budgets and the org sit on the Costs page; this machine's [machine] on the Machines page.
"""

from __future__ import annotations

import json
from typing import Any

from engine.desk.pages import e, empty, hidden, info, part
from engine.factory import ui_form

USER_INFO = ("Your own file on this machine, not a repository's, so a change is written at once (and logged), as the "
             "engine's settings are. It is checked by the readers every run uses first, and written whole or not at "
             "all. A table is its TOML, with its header; an empty field puts the setting back to its default.")
TITLES = {"cost": "Spend", "budgets": "Budgets", "org": "The org", "machine": "This machine"}


def _value(written: Any) -> str:
    if written is None:
        return ""
    if isinstance(written, (dict, list)):
        return json.dumps(written, ensure_ascii=False)
    return str(written)


def _field(row: dict[str, Any]) -> str:
    name = row["name"]
    fid = "u-" + name.replace(".", "-")
    if row["table"]:
        text = row.get("toml", "")
        control = (f'<textarea id="{e(fid)}" name="{e(name)}" class="code" rows="{max(3, text.count(chr(10)) + 2)}" '
                   f'placeholder="[{e(name)}] or [[{e(name)}]], then its keys">{e(text)}</textarea>')
    else:
        control = f'<input type="text" id="{e(fid)}" name="{e(name)}" value="{e(_value(row["written"]))}">'
    where = "set in your file" if row["written"] is not None else "the factory's default"
    label = name.split(".", 1)[-1]
    return str(ui_form.field(label, control, help=where, wide=row["table"], for_id=fid))


def user_part(read: dict[str, Any], sections: tuple[str, ...], form: str, page: str) -> str:
    """The sections of the user's file this page holds, as one form (signed in) or as what the file says."""
    rows = [r for r in read["settings"] if r["name"].split(".", 1)[0] in sections]
    title = " · ".join(TITLES.get(s, s) for s in sections)
    if not form:
        listed = "".join(f'<div><strong>{e(r["name"])}</strong> <pre>{e(r.get("toml") or _value(r["written"])) or "—"}'
                         f"</pre></div>" for r in rows)
        body = listed + empty("Sign in with the link <code>factory engine desk</code> prints to change them.")
    else:
        submit = ui_form.sticky_actions('<button type="submit">Review changes…</button>')
        body = (f'<form method="post" action="/act/user-set" class="settings-form" data-dirty>'
                f'{hidden({"form": form, "page": page})}{ui_form.form_grid([_field(r) for r in rows])}{submit}</form>')
    note = f'<p class="note">{e(read["file"])}</p>'
    return part(f"Your settings: {title}", note + body, info(USER_INFO), anchor="yours")

"""The Tasks settings form, as a project's tasks.toml (docs/designs/backlog.md §5): the fields a face sends (the Desk's
Tasks page, the CLI, the API) turned into settings, and settings written as the file. One owner for both the preview a
face shows and the file the `settings.change` flow writes (sfactory/settingskinds.py), so they never differ.
"""

from __future__ import annotations

import re
from typing import Any

from . import port
from .settings import DEFAULT_DESIGNS, Kind, SettingsError, TaskSettings, parse


def _toml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_settings(ts: TaskSettings) -> str:
    """tasks.toml from settings: the file the Tasks page writes (its own reader reads it back the same)."""
    lines = ["# Where this project's tasks live and how they map (docs/designs/backlog.md §5). Changed on the Desk",
             "# (Projects → project → Tasks) or by hand; `factory task check` checks it.", "",
             f"designs = {_toml_str(ts.designs)}", "", "[tracker]", f"kind = {_toml_str(ts.tracker_kind)}"]
    tables = []
    for key, value in ts.tracker.items():
        if isinstance(value, str):
            lines.append(f"{key} = {_toml_str(value)}")
        elif isinstance(value, (list, tuple)):
            lines.append(f"{key} = [" + ", ".join(_toml_str(str(v)) for v in value) + "]")
        elif isinstance(value, dict):  # a table of its own, e.g. the commands adapter's [tracker.commands]
            tables += ["", f"[tracker.{key}]"] + [f"{k} = {_toml_str(str(v))}" for k, v in value.items()]
    lines += tables
    if ts.map:
        lines += ["", "[tracker.map]"] + [f"{k} = {_toml_str(v)}" for k, v in ts.map.items()]
    lines += ["", "[buckets]", "parked = [" + ", ".join(_toml_str(b) for b in ts.parked) + "]",
              "order = [" + ", ".join(_toml_str(b) for b in ts.order) + "]"]
    for k in ts.kinds:
        lines += ["", "[[kinds]]", f"id = {_toml_str(k.id)}", f"department = {_toml_str(k.department)}"]
        if k.name:
            lines.append(f"name = {_toml_str(k.name)}")
    return "\n".join(lines) + "\n"


def _rows(form: dict[str, str], prefix: str) -> list[dict[str, str]]:
    """`<prefix>.<n>.<field>` fields as rows, in n's order (the form's kind.0.id, bucket.3.place, …)."""
    rows: dict[int, dict[str, str]] = {}
    for key, value in form.items():
        m = re.fullmatch(rf"{re.escape(prefix)}\.(\d+)\.(\w+)", key)
        if m:
            rows.setdefault(int(m.group(1)), {})[m.group(2)] = value.strip()
    return [rows[n] for n in sorted(rows)]


def settings_from_form(now: TaskSettings | None, path: str, form: dict[str, str]) -> TaskSettings:
    """The settings a change asks for, applied to the settings `now` (None: the project has none yet), for the file at
    `path` (repo-relative). The fields, by the same names on every face:

    tracker_kind, tracker.<option>, map.<field>, designs
    kind.<n>.id, kind.<n>.name, kind.<n>.department, kind.<n>.remove   one row per kind of task, in order
    bucket.<n>.name, bucket.<n>.place (plan, parked or empty), bucket.<n>.pos   the plan's order by pos

    A field left out keeps what the settings say now (kinds and buckets as a whole: no kind.* field keeps the kinds).
    SettingsError with the reason when the change can't be written."""
    kind = form.get("tracker_kind", now.tracker_kind if now else "github").strip()
    options: dict[str, Any] = {}
    if now is not None and now.tracker_kind == kind:  # what the form can't show (lists, tables) is kept as it is
        options = {k: v for k, v in now.tracker.items() if not isinstance(v, str)}
        if not any(k.startswith("tracker.") for k in form):
            options = dict(now.tracker)
    options |= {k.removeprefix("tracker."): v.strip() for k, v in form.items() if k.startswith("tracker.") and v.strip()}
    default_map = port.describe(kind).map if kind in port.kinds() else {}
    if any(k.startswith("map.") for k in form) or now is None or now.tracker_kind != kind:
        # the file names only what differs from the source's own default (a page shows every field, filled in)
        mapping = {k.removeprefix("map."): v.strip() for k, v in form.items()
                   if k.startswith("map.") and v.strip() and v.strip() != default_map.get(k.removeprefix("map."))}
    else:
        mapping = dict(now.map)
    if any(k.startswith("kind.") for k in form):
        kinds = []
        for row in _rows(form, "kind"):
            if row.get("remove") or not row.get("id"):
                continue
            if not row.get("department"):
                if row.get("suggested"):  # a kind found in the tasks, offered: left without a department, not added
                    continue
                raise SettingsError(f"the kind {row['id']} needs a department: the one that runs its flows")
            kinds.append(Kind(id=row["id"], department=row["department"], name=row.get("name", "")))
        kinds_t = tuple(kinds)
    else:
        kinds_t = now.kinds if now else ()
    if any(k.startswith("bucket.") for k in form):
        rows = [r for r in _rows(form, "bucket") if r.get("name")]

        def pos(i_row: tuple[int, dict[str, str]]) -> tuple[float, int]:
            i, row = i_row
            try:
                return float(row.get("pos", "")), i
            except ValueError:
                return float("inf"), i
        ordered = [r for _, r in sorted(enumerate(rows), key=pos)]
        order = tuple(r["name"] for r in ordered if r.get("place") == "plan")
        parked = tuple(r["name"] for r in ordered if r.get("place") == "parked")
    else:
        order, parked = (now.order, now.parked) if now else ((), ())
    made = TaskSettings(path=path, tracker_kind=kind, tracker=options, map=mapping,
                        designs=form.get("designs", "").strip() or (now.designs if now else DEFAULT_DESIGNS),
                        parked=parked, order=order, kinds=kinds_t)
    parse(render_settings(made), path)  # the file it would write must read back as the same settings
    return made

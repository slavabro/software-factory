"""The Desk's Line tab of a project: whether the line is over a limit (the stop rule), the lane onto the default branch,
who holds the run places and who waits for one, and the ruler over a window, each flow's numbers.

Each part draws one read of engine/api.py's table (`limits`, `landing`, `places`, `ruler`), the same the API and
`factory engine get` return, so the three faces can't differ (CLAUDE.md rule 12). The limits are changed on the
project's Settings tab (`[limits]`), the run places there (`[dispatch] max_parallel`) and on the System page (this
machine's `max_parallel`).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from engine import ops
from engine.desk.pages import (Col, alert, e, facts, info, layout, lede, link, mark, part, plural, project_label,
                               run_url_of, table)
from engine.desk.settings_pages import section_anchor, settings_url
from engine.factory import ui_fmt
from engine.settings import EngineSettings

RULER_WINDOWS = ("7d", "2w", "30d")  # the windows the page offers; the read takes any (`since`)
LIMITS_INFO = ("Over a limit, dispatch starts only a fix to the line (a task the release department owns), and "
               "support opens a case in the Inbox, which asks you whether to end the stop. The stop ends when every "
               "number is back under its limit, when you say yes to that ask (for the numbers over then, while they "
               "stay over), when you start a task by hand, or when you change a limit on the Settings tab and its PR "
               "merges.")


def line_url(project: str, since: str = "") -> str:
    return "/line?" + urlencode({"project": project, **({"since": since} if since else {})})


def figure_value(f: dict[str, Any]) -> str:
    if f["value"] is None:
        return "—"
    return f"{f['value']:.1f} h" if f["unit"] == "hours" else f"{f['value']:.0f}%"


def figure_limit(f: dict[str, Any]) -> str:
    return f"{f['limit']} h" if f["unit"] == "hours" else f"{f['limit']}%"


def limits_part(project: str, reading: dict[str, Any] | None, error: str) -> str:
    if reading is None:
        return part("Limits", alert("failed", "Not read", e(error)))
    rows, ended = [], set((reading.get("ended") or {}).get("keys", ()))
    for f in reading["figures"]:
        state = (mark("paused", "Over, stop ended") if f["key"] in ended else mark("failed", "Over") if f["over"] else mark("skipped", "Too few to judge")
                 if f["value"] is not None and f["backing"] < f["least"] else mark("done", "Under")
                 if f["value"] is not None else mark("skipped", "Nothing to measure"))
        rows.append([e(f["words"]), figure_value(f), figure_limit(f), str(f["backing"]), state])
    body = (table([Col("Number"), Col("Now", num=True), Col("Limit", num=True), Col("Rests on", num=True),
                   Col("State")], rows)
            + f'<p class="note">Over the last {e(plural(len(reading["tasks"]), "task"))} of the delivery flows (at most '
              f'{reading["window"]}). {link(settings_url(project) + "#" + section_anchor("limits"), "Change the limits")}.</p>')
    return part("Limits", body, info(LIMITS_INFO), anchor="limits")


def lane_part(lane: dict[str, Any] | None, error: str) -> str:
    if lane is None:
        return part("Lane onto the default branch", alert("failed", "Not read", e(error)))
    head = (alert("paused", "Held", e(lane["held"]) + (f" (since {e(lane['since'])})" if lane["since"] else ""))
            if lane["held"] else "")

    def rows(entries: list[dict[str, Any]]) -> list[list[str]]:
        return [[f"#{x['pr']}" + (f' <span class="note">{e(x["title"])}</span>' if x["title"] else ""),
                 e(x["state"]) + (" · first" if x["priority"] else ""), e(x["reason"] or x["outcome"]),
                 e(x["updated"])] for x in entries]
    cols = [Col("Change"), Col("State"), Col("Why"), Col("Updated")]
    body = (head + table(cols, rows(lane["queue"]), empty_text="Nothing waits in the lane.")
            + (part("Left the lane last", table(cols, rows(lane["recent"]))) if lane["recent"] else ""))
    return part("Lane onto the default branch", body)


def places_part(project: str, places: ops.RunPlaces | None, error: str) -> str:
    if places is None:
        return part("Run places", alert("failed", "Not read", e(error)))
    mine = next((p for p in places.projects if p.project == project), None)
    if mine is None:
        return ""

    def rows(runs: tuple[ops.PlaceRun, ...]) -> list[list[str]]:
        return [[link(run_url_of(project, r.flow, r.run), r.run), e(r.flow), e(r.subject or r.target), e(r.since)
                 + (" · goes on" if r.resume else "")] for r in runs]
    cols = [Col("Run"), Col("Flow"), Col("About"), Col("Since")]
    limit = mine.problem or f"{len(mine.holders)} of {mine.limit} held"
    body = (facts([("This project", e(limit) + " · " + link(settings_url(project) + "#" + section_anchor("dispatch"), "change")),
                   ("This machine", f"{places.used} of {places.machine} held · " + link("/engine", "change"))])
            + table(cols, rows(mine.holders), empty_text="No run holds a place.")
            + (part("Waiting for a place, in their turn", table(cols, rows(mine.waiting))) if mine.waiting else ""))
    return part("Run places", body)


def share(value: float | None) -> str:
    return "—" if value is None else f"{100 * value:.0f}%"


def ruler_part(project: str, ruler: dict[str, Any] | None, error: str, since: str) -> str:
    windows = " · ".join(e(w) if w == since else link(line_url(project, w), w) for w in RULER_WINDOWS)
    if ruler is None:
        return part("Ruler", f'<p class="note">Over {windows}</p>' + alert("failed", "Not read", e(error)))
    rows = []
    for pid, f in sorted(ruler["flows"].items(), key=lambda kv: -kv[1]["runs"]):
        if not f["runs"]:
            continue
        if "error" in f:
            rows.append([e(f["name"]), str(f["runs"]), e(f["error"]), "", "", "", ""])
            continue
        median = f["median"]
        rows.append([link(f"/flow?{urlencode({'project': project, 'process': pid})}", f["name"]), str(f["runs"]),
                     ui_fmt.duration(median["seconds"]),
                     " · ".join(ui_fmt.duration(median[k]) for k in ("machine", "person", "queue")),
                     share(f["failed_share"]) + "".join(f' <span class="note">{e(c)} {n}</span>'
                                                        for c, n in sorted(f["classes"].items())),
                     share(f["repeated_share"]),
                     f"{f['landings']}" + (f' <span class="note">{share(f["rollout_failed_share"])} troubled</span>'
                                           if f["landings"] else "")])
    changes = ruler.get("settings_changes") or []
    body = (f'<p class="note">Over {windows}, until {e(ruler["until"])}</p>'
            + table([Col("Flow"), Col("Runs", num=True), Col("Task, median", num=True),
                     Col("Machine · person · queue", num=True), Col("Failed", num=True), Col("Repeated", num=True),
                     Col("Landed", num=True)], rows, empty_text="No run in this window.")
            + (part("Settings changed in this window",
                    "".join(f'<div>{e(c["title"])} <span class="note">{e(c["landed"])} · '
                            f'{ui_fmt.commit(c["commit"])}</span></div>' for c in changes))
               if changes else ""))
    return part("Ruler", body)


def line_page(settings: EngineSettings, project: str, since: str,
              reads: dict[str, tuple[Any | None, str]]) -> str:
    """`reads`: each part's read (limits, landing, places, ruler) as (value, why it is None)."""
    limits, limits_error = reads["limits"]
    finding = (f"Over a limit: {limits['says']}. Only a fix to the line starts." if limits and limits["stops"]
               else "Under every limit." if limits and not limits["over"]
               else f"Over a limit, but the stop was ended at {limits['ended']['at']} ({limits['ended']['by']}): "
                    "tasks start while those numbers stay over." if limits else "The limits could not be read.")
    lane = reads["landing"][0]
    if lane and lane["held"]:
        finding += f" The lane holds: {lane['held']}."
    body = (lede(e(finding)) + limits_part(project, limits, limits_error)
            + lane_part(lane, reads["landing"][1])
            + places_part(project, *reads["places"]) + ruler_part(project, *reads["ruler"], since))
    return layout(f"{project_label(project)} · Line", "/projects", settings, None, body, project=project, tab="line")

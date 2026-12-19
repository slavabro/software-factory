"""The Flows pages: every flow across projects, by department, and one flow with the projects that have it.
Read only; attaching and detaching are catalog actions, so their buttons open the action's confirm page."""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlencode

from engine import ops
from engine.desk.pages import (as_of, base_flow_url, cron_words, e, empty, facts, flow_body, flow_url, layout, lede,
                               link, mark, part, plural, project_label)
from engine.desk.repos import RepoGitHub
from engine.factory import flow, flowlib, sdlc, ui, ui_fmt
from engine.readings import Reading
from engine.settings import EngineSettings

HOW = {flowlib.AS_IS: "Follows the library", flowlib.CHANGED: "Changed here", flowlib.COPY: "Its own copy",
       flowlib.OWN: "Its own flow"}
NONE = "No department"
VIEWS = ("cards", "table")
GROUPS = {"department": "Department", "starts": "What starts it", "from": "Who has it"}
SORTS = {"name": "Name", "runs": "Runs", "tokens": "Tokens", "cost": "Cost", "avg": "Average cost"}
STARTS = {"event": "On an event", "schedule": "On a schedule", "manual": "By hand"}  # a heading per sdlc.TRIGGER_KINDS
WINDOW = ("Runs and spend over the last {days} days. Cost is at API list rates: plan usage, not a bill, except where "
          "billed is named. A turn two flows share counts in each. An average is the total ÷ runs.")


def flows_url(**query: str) -> str:
    kept = {k: v for k, v in query.items() if v and v not in ("cards", "department", "name")}  # defaults stay out
    return "/flows" + ("?" + urlencode(kept) if kept else "")


def group_of(entry: flowlib.Entry, how: str, names: dict[str, str], total: int) -> tuple[int, str, str]:
    """(order, id, title) of the group a flow sits in under `how`."""
    if how == "starts":  # the kinds are sdlc.TRIGGER_KINDS'; only their headings are the page's
        kinds = {k for t in entry.triggers for k in sdlc.TRIGGER_KINDS if k in t}
        first = next((i for i, k in enumerate(sdlc.TRIGGER_KINDS) if k in kinds), None)
        if first is None:
            return len(sdlc.TRIGGER_KINDS), "called", "Only started by another flow"
        kind = sdlc.TRIGGER_KINDS[first]
        return first, kind, STARTS[kind]
    if how == "from":
        if entry.home:
            return 4, f"own-{entry.home}", f"{project_label(entry.home)}’s own"
        if entry.everywhere:
            return 0, "all", "Every project"
        return (1, "some", "Library: some projects") if entry.uses else (2, "none", "Library: no project")
    order = list(names)  # the org's departments in its order, "No department" last
    found = order.index(entry.department) if entry.department in names else len(order)
    return found, entry.department if entry.department in names else "none", names.get(entry.department, NONE)


def figures_words(f: flow.Figures | None, window: int) -> str:
    """The card's line: what decides, in words; plain text, the caller escapes."""
    if f is None:
        return "Spend is being read"
    if f.uncounted:
        return "Not counted"
    part_ = f" ({', '.join(map(project_label, f.missing))} not counted)" if f.missing else ""
    if not f.runs:
        return f"No runs in {window} days{part_}"
    billed = f" · {ui_fmt.usd(f.billed)} billed" if f.billed else ""  # as the flow page names it
    return f"{plural(f.runs, 'run')} · {ui_fmt.usd(f.cost)} · {ui_fmt.usd(f.avg_cost)} a run{billed}{part_}"


def sort_value(f: flow.Figures | None, sort: str) -> float | None:
    """What a figure sort orders by, largest first; None for a flow that sorts last (no runs, not counted, not read)."""
    if f is None or f.uncounted or not f.runs:
        return None
    return {"runs": f.runs, "tokens": f.tokens, "cost": f.cost, "avg": f.avg_cost}.get(sort)


SORTED_BY = {"Flow": "name", "Runs": "runs", "Tokens": "tokens", "Cost": "cost", "Avg cost": "avg"}


def figures_table(rows: list[tuple[flowlib.Entry, str, flow.Figures | None]], window: int, sort: str,
                  billed: bool, sort_url: Callable[[str], str] = lambda k: flows_url(view="table", sort=k)) -> str:
    """The flows of one group as rows to compare: the title, then runs, tokens, cost, the two averages, billed (when
    any flow on the page has billed spend) and what starts it. Every figure column keeps its phone label; the title is
    the row's title on a phone. Headings link to their sort (`sort_url`); the sorted one says so."""
    def col(label: str, key: str, num: bool = True, phone: bool = True) -> ui.Col:
        return ui.Col(label, num=num, phone=phone, href=sort_url(key),
                      sort=("ascending" if key == "name" else "descending") if key == sort else "")

    head = [col("Flow", "name", num=False, phone=False), col(f"Runs, {window} days", "runs"), col("Tokens", "tokens"),
            col("Cost at list rates", "cost"), ui.Col("Avg tokens", num=True), col("Avg cost", "avg"),
            *([ui.Col("Billed", num=True)] if billed else []), ui.Col("Starts")]
    body = []
    for x, starts, f in rows:
        if f is None or f.uncounted:  # words, and empty figure cells: never "—", which means "no runs"
            cells = ["Being read" if f is None else "Not counted", "", "", "", ""]
        elif not f.runs:
            cells = ["None", "—", "—", "—", "—"]
        else:
            cells = [f"{f.runs:,}", ui_fmt.tokens(f.tokens), ui_fmt.usd(f.cost), ui_fmt.tokens(f.avg_tokens),
                     ui_fmt.usd(f.avg_cost)]
        if f is not None and f.missing and not f.uncounted:
            cells[0] += f" ({e(', '.join(map(project_label, f.missing)))} not counted)"
        extra = [ui_fmt.usd(f.billed) if f and f.billed else ""] if billed else []
        body.append([link(entry_url(x), x.name), *cells, *extra, e(starts)])
    return str(ui.table(head, body, cls="flows-table"))


def entry_url(entry: flowlib.Entry) -> str:
    return base_flow_url(entry.id, entry.home)


def steps_words(entry: flowlib.Entry) -> str:
    """The card's size: its own steps, and how many of them run another flow (the flow page numbers those flows'
    steps too, so the card says why its count is smaller)."""
    calls = sum(k == "flow" for k in entry.shape)
    return plural(len(entry.shape), "step") + (f", {calls} {'runs' if calls == 1 else 'run'} another flow" if calls else "")


def starts_words(entry: flowlib.Entry) -> str:
    words = []
    for t in entry.triggers:
        if "manual" in t:
            words.append("by hand")
        elif "schedule" in t:
            words.append(cron_words(str(t["schedule"])))
        elif "event" in t:
            words.append(f'on {t["event"]}')
    return ", ".join(dict.fromkeys(words)) or "by hand"  # plain text: the caller escapes


def from_words(entry: flowlib.Entry) -> str:
    if entry.home:
        return e(f"{project_label(entry.home)}’s own")
    return "Library: every project" if entry.everywhere else "Library"


def projects_words(entry: flowlib.Entry, total: int) -> str:
    if not entry.uses:
        return '<span class="note">Not attached</span>'
    changed = [f'{e(project_label(u.project))}: <span class="note">{e(HOW[u.how].lower())}</span>'
               for u in entry.uses if u.how in (flowlib.CHANGED, flowlib.COPY)]
    if len(entry.uses) == total and total > 1:
        return "; ".join([f"All {total} projects", *changed])  # "All 2 projects; web-app: changed here"
    return ", ".join(e(project_label(u.project)) + (f': <span class="note">{e(HOW[u.how].lower())}</span>'
                                                    if u.how in (flowlib.CHANGED, flowlib.COPY) else "")
                     for u in entry.uses)  # "software-factory: its own copy"


def open_changes(view: ops.FlowsView, github: dict[str, RepoGitHub], flow_id: str = "") -> str:
    """The attach and detach PRs not merged yet, as GitHub lists them, each by the flow's name: said as open, never
    as done."""
    by_key = {(x.home, x.id): x for x in view.entries}
    out = ""
    for project, root in sorted(view.roots.items()):
        gh = github.get(root)
        for pr in (gh.prs.value or ()) if gh else ():
            if (seen := flowlib.pending(pr.branch)) is None:
                continue
            verb, fid = seen
            if flow_id and fid != flow_id:
                continue
            x = by_key.get((project, fid)) or by_key.get(("", fid))
            use = next((u for u in x.uses if u.project == project), None) if x else None
            words = flowlib.change_words(verb, use.how if use else flowlib.AS_IS, bool(x and x.everywhere))
            said = words.format(name=x.name if x else fid, project=project_label(project)) + ": applies once merged."
            out += (f'<p class="notice" role="status">{mark("running", "PR open")} {e(said)} '
                    f'{link(pr.url, f"PR #{pr.number}", external=True)}</p>')
    return out


def notices(args: dict[str, str], changes: str) -> str:
    """One notice about a change just sent: the open PR when GitHub lists it (`changes`), else that the run is still
    going, with a link to Runs. Never two notices for one PR."""
    if changes or args.get("done") != "act":
        return changes
    return (f'<p class="notice" role="status">{mark("queued", "Sent")} {e(args.get("what", ""))}: the run has not '
            f'opened its PR yet. {link("/runs", "See Runs")}</p>')


def flows_page(settings: EngineSettings, view: ops.FlowsView, github: dict[str, RepoGitHub],
               args: dict[str, str], form: str, figures: Reading[ops.FlowsFigures] | None = None) -> str:
    project, dept = args.get("project", ""), args.get("department", "")
    how = args.get("view", "") if args.get("view", "") in VIEWS else "cards"
    grouping = args.get("group", "") if args.get("group", "") in GROUPS else "department"
    sort = args.get("sort", "") if args.get("sort", "") in SORTS else "name"
    window = ops.FIGURES_DAYS
    names = dict(view.departments)
    read = figures.value if figures is not None else None
    by_flow = read.by_flow if read is not None else {}

    def url(**change: str) -> str:
        now = {"view": how, "group": grouping, "sort": sort, "department": dept, "project": project}
        return flows_url(**(now | change))

    in_project = [x for x in view.entries if not project or any(u.project == project for u in x.uses)]
    shown = [x for x in in_project if not dept or (x.department or "none") == dept]
    order = [*(d for d, _ in view.departments), ""]
    counts = {d: sum(1 for x in in_project if x.department == d) for d in order}
    everywhere = sum(x.everywhere for x in view.entries)
    own = sum(bool(x.home) for x in view.entries)
    unused = sum(not x.uses for x in view.entries)
    finding = (f"{plural(len(view.entries), 'flow')}: {everywhere} every project has, "
               f"{len(view.entries) - everywhere - own} more in the library, {own} a project’s own; "
               f"{unused} attached to no project.")
    body = notices(args, open_changes(view, github)) + lede(e(finding) + " " + e(WINDOW.format(days=window)))
    if figures is not None and figures.read_at is not None:
        body += as_of(figures)
    if view.unreadable:
        body += f'<p class="note">{mark("unknown")} Not listed: {e("; ".join(view.unreadable))}</p>'
    body += str(ui.choice("View", [(w.capitalize(), url(view=w), how == w) for w in VIEWS]))
    body += str(ui.choice("Group by", [(word, url(group=k), grouping == k) for k, word in GROUPS.items()]))
    body += str(ui.choice("Sort by", [(word, url(sort=k), sort == k) for k, word in SORTS.items()]))
    body += str(ui.chips("Department", [
        ("All", url(department=""), len(in_project), not dept),
        *((names.get(d, NONE), url(department=d or "none"), counts[d], dept == (d or "none"))
          for d in order if counts[d])]))
    body += str(ui.chips("Project", [
        ("All", url(project=""), len(view.entries), not project),
        *((project_label(p), url(project=p), sum(1 for x in view.entries if any(u.project == p for u in x.uses)),
           project == p) for p in view.projects)]))
    rows = ".flow-card" if how == "cards" else ".flows-table tbody tr"
    body += (f'<input type="search" class="filter" data-filter="{rows}" placeholder="Filter by name, project or '
             'called flow" aria-label="Filter flows" hidden>')
    if how == "cards":
        body += ui.flow_key()
    if figures is None or (read is None and not figures.error):
        body += '<p class="note" role="status">Spend is being read.</p>'
    elif read is None:
        body += f'<p class="note" role="status">{mark("unknown")} Spend could not be read: {e(figures.error)}</p>'
    if read is not None and read.unread:
        body += f'<p class="note">{mark("unknown")} Spend not counted for {e("; ".join(read.unread))}</p>'
    by_key = {(x.home, x.id): x.name for x in view.entries}

    def fig(x: flowlib.Entry) -> flow.Figures | None:
        return by_flow.get((x.home, x.id)) if read is not None else None

    def card(x: flowlib.Entry) -> ui.FlowCard:
        composed = [f'{word} {e(", ".join(names_))}' for word, names_ in
                    (("Calls", [by_key.get(c, c[1]) for c in x.calls]), ("Called by", x.called_by)) if names_]
        return ui.FlowCard(entry_url(x), x.name, x.id, x.shape,
                           [f"{from_words(x)} · {projects_words(x, len(view.projects))}",
                            f"Starts {e(starts_words(x))} · {steps_words(x)}", *composed,
                            e(figures_words(fig(x), window))])

    def ordered(x: flowlib.Entry) -> tuple[bool, float, str, str]:
        value = sort_value(fig(x), sort)
        return value is None if sort != "name" else False, -(value or 0), x.name.lower(), x.home

    billed = any((f := fig(x)) is not None and f.billed for x in shown)
    groups: dict[tuple[int, str, str], list[flowlib.Entry]] = {}
    for x in sorted(shown, key=ordered):
        groups.setdefault(group_of(x, grouping, names, len(view.projects)), []).append(x)
    for (_, gid, title), found in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][2].lower())):
        inner = (ui.flow_cards([card(x) for x in found]) if how == "cards" else
                 figures_table([(x, starts_words(x), fig(x)) for x in found], window, sort, billed,
                               lambda k: url(sort=k)))
        anchor = f"dept-{gid}" if grouping == "department" else f"group-{gid}"
        body += f'<div id="{e(anchor)}">' + ui.details(title, inner, plural(len(found), "flow"), open_=True) + "</div>"
    if not shown:
        body += empty("No flow matches.", link("/flows", "Show all"))
    if form and view.projects:
        options = "".join(f'<option value="{e(p)}">{e(project_label(p))}</option>' for p in view.projects)
        body += part("New flow", '<p class="note">Built from one project’s own skills.</p>'
                     f'<form method="get" action="/setup" class="act"><label>Project <select name="project">{options}'
                     '</select></label><button type="submit" class="secondary">New flow…</button></form>')
    return layout("Flows", "/flows", settings, None, body)


def open_prs(view: ops.FlowsView, github: dict[str, RepoGitHub], flow_id: str) -> dict[str, str]:
    """project -> why it can't change: its open attach or detach PR for this flow, by flowlib's rule (the same rule
    `plan_flow_projects` refuses on), read from the PRs the Desk already fetched."""
    out = {}
    for project, root in view.roots.items():
        gh = github.get(root)
        heads = tuple((pr.branch, pr.number) for pr in (gh.prs.value or ())) if gh else ()
        if (found := flowlib.open_change(heads, flow_id)) is not None:
            out[project] = flowlib.open_words(found)
    return out


def setup_html(entry: flowlib.Entry, project: str) -> str:
    """What the project needs for this flow, in place under its row: each setting in plain words, a missing one open
    and said "Needs setup", a set one folded behind "Change"; one that can't be written in place says where to change
    it. Fields only (`set.<project>.<setting>`): the picker's one form sends them with the ticks."""
    out = ""
    for need in dict(entry.needs).get(project, ()):
        body = f"<h3>{e(need.label)}</h3>"
        if need.settable:
            name = f"set.{project}.{need.name}"
            box = (f'<textarea name="{e(name)}" rows="3" aria-label="{e(need.label)}">{e(need.value)}</textarea>'
                   if need.many else
                   f'<input type="text" name="{e(name)}" value="{e(need.value)}" aria-label="{e(need.label)}">')
            hint = "One command per line. " if need.many else ""
            note = f"{hint}Saved to .factory.toml, {need.where}, in the PR."
            body += (f'{box}<p class="note">{e(note)}</p>' if not need.value
                     else str(ui.reveal(f'{need.value.splitlines()[0]}{" …" if chr(10) in need.value else ""} · Change',
                                        f'{box}<p class="note">{e(note)}</p>')))
        else:
            body += (f'<pre class="text">{e(need.value)}</pre>' if need.value else "")
            body += f'<p class="note">{e(f"Change it in .factory.toml, {need.where}: the desk can’t rewrite it in place.")}</p>'
        out += f'<div class="setting">{body}</div>'
    return out


def project_picks(view: ops.FlowsView, entry: flowlib.Entry, github: dict[str, RepoGitHub],
                  paused: set[tuple[str, str]]) -> list[ui.Pick]:
    """One row per readable project: ticked where it has the flow, how it has it, a paused schedule, its links, and
    what it needs under it."""
    uses = {u.project: u for u in entry.uses}
    needs = dict(entry.needs)
    waiting = open_prs(view, github, entry.id)
    picks = []
    for project in view.projects:
        use = uses.get(project)
        if project in waiting:
            locked = waiting[project]
        elif entry.everywhere:
            locked = "every project has it"
        elif entry.home and project != entry.home:
            locked = f"only {project_label(entry.home)}: it runs that repo’s own skills"
        else:
            locked = use.kept if use else ""
        how = [e(HOW[use.how].lower())] if use else []
        how += ["schedule paused"] if (project, entry.id) in paused else []
        links = link(flow_url(project, entry.id), "Open steps") if use else ""
        if use and entry.everywhere and use.how in (flowlib.CHANGED, flowlib.COPY) and not waiting.get(project):
            links += " · " + link("/confirm?" + urlencode({"action": "act", "project": project, "act": "flow.detach",
                                                          "in.flow_id": entry.id, "back": entry_url(entry)}),
                                  use.remove[0])
        picks.append(ui.Pick(project, project_label(project), on=use is not None, locked=locked,
                             note=" · ".join(how), links=links,
                             unset="Needs setup" if any(not n.value for n in needs.get(project, ())) else "",
                             setup=setup_html(entry, project)))
    return picks


def flow_entry_page(settings: EngineSettings, view: ops.FlowsView, entry: flowlib.Entry, flow: ops.FlowView | None,
                    problem: str, schedules: list[ops.FlowSchedule], github: dict[str, RepoGitHub],
                    args: dict[str, str], form: str) -> str:
    here = entry_url(entry)
    names = dict(view.departments)
    paused = {(s.project_id, s.process) for s in schedules if s.schedule.paused}
    body = notices(args, open_changes(view, github, entry.id))
    body += lede(e(f"{entry.description} " if entry.description else "")
                 + e(f"Used by {len(entry.uses)} of {plural(len(view.projects), 'project')}."))
    body += facts([("Department", e(names.get(entry.department, NONE))), ("From", from_words(entry)),
                   ("Starts", e(starts_words(entry))),
                   *([("Based on", e(entry.based_on))] if entry.based_on else [])])
    body += part("The flow", flow_body(settings, flow, None, form, [])  # can_edit blanks the form for the base
                 if flow else f'<p class="note">{e(problem)}</p>')
    picks = project_picks(view, entry, github, paused)
    body += part("Projects", ui.picker("Projects", picks, "/confirm" if form else "",
                                       {"action": "flow-projects", "flow_id": entry.id, "flow_name": entry.name,
                                        "home": entry.home, "back": here})
                 if picks else '<p class="note">No project can be read.</p>')
    crumbs = f'<p class="crumbs">{link("/flows", "Flows")} › {e(entry.name)}</p>'
    return layout(entry.name, "/flows", settings, None, body, crumbs)

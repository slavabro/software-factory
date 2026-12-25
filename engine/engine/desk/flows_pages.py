"""The Flows pages: every flow across projects, by department, and one flow with the projects that have it.
Read only; attaching and detaching are catalog actions, so their buttons open the action's confirm page."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlencode

from engine import ops, readings
from engine.desk.pages import (PROJECT_HOW, as_of, base_flow_url, cron_words, e, empty, facts, flow_body, flow_url, layout, lede, link,
                               live_region, mark, part, plural, project_label, project_links, read_note)
from engine.desk import figures as fig_words
from engine.desk.repos import RepoGitHub
from engine.factory import flow, flowlib, flowstats, sdlc, ui, ui_detail, ui_fmt, ui_list
from engine.readings import Reading
from engine.settings import EngineSettings

HOW = {flowlib.AS_IS: "Follows the library", flowlib.CHANGED: "Changed here", flowlib.COPY: "Its own copy",
       flowlib.OWN: "Its own flow"}
NONE = "No department"
STARTS = {"event": "On an event", "schedule": "On a schedule", "manual": "By hand"}  # a heading per sdlc.TRIGGER_KINDS
VIEWS = (ui_list.Choice("cards", "Cards"), ui_list.Choice("table", "Table"))
FIGURE_SORTS = (("runs", "Runs"), ("tokens", "Tokens"), ("cost", "Cost"),
                ("avg_tokens", "Tokens per run"), ("avg", "Cost per run"))
TIME_METRICS = tuple(m for m in flowstats.METRICS if not m.step)  # the flow's timing figures: columns, sorts, card line
FigureHref = Callable[[flowlib.Entry, str], str]  # a flow and a metric key → the page of the runs behind it
METHOD = ("Runs, tokens and cost cover every run {days}, read from the session transcripts and the run log.",
          "Cost is at API list rates: plan usage, not a bill, except where billed is named.",
          "A turn two flows share counts in each. A “per run” figure is the total ÷ runs.",
          "“no agent”: the flow runs no agent step, so it spends no tokens. “—”: no figure, "
          "because the flow had no runs, was not counted, or its spend is not read yet.")


def start_triggers(entry: flowlib.Entry) -> tuple[Mapping[str, Any], ...]:
    """What starts a flow; one that names nothing is started by hand. The group and the words both read this."""
    return tuple(entry.triggers) or ({"manual": True},)


def department_band(names: dict[str, str]) -> Callable[[flowlib.Entry], ui_list.Band]:
    order = list(names)  # the org's departments in its order, "No department" last

    def band(x: flowlib.Entry) -> ui_list.Band:
        if x.department not in names:
            return ui_list.Band(len(order), "none", NONE)
        return ui_list.Band(order.index(x.department), x.department, names[x.department])
    return band


def starts_band(x: flowlib.Entry) -> ui_list.Band:
    """By the first of sdlc.TRIGGER_KINDS that starts it; only the headings are the page's."""
    kinds = {k for t in start_triggers(x) for k in sdlc.TRIGGER_KINDS if k in t}
    first, kind = next((i, k) for i, k in enumerate(sdlc.TRIGGER_KINDS) if k in kinds)
    return ui_list.Band(first, kind, STARTS[kind])


def from_band(x: flowlib.Entry) -> ui_list.Band:
    if x.home:
        return ui_list.Band(4, f"own-{x.home}", f"{project_label(x.home)}’s own")
    if x.everywhere:
        return ui_list.Band(0, "all", "Every project")
    return (ui_list.Band(1, "some", "Library: some projects") if x.uses
            else ui_list.Band(2, "none", "Library: no project"))


def sort_value(f: flow.Figures | None, sort: str) -> float | None:
    """What a figure sort orders by, largest first; None for a flow that sorts last (no runs, not counted, not read)."""
    if f is None or f.uncounted or not f.runs:
        return None
    return {"runs": f.runs, "tokens": f.tokens, "cost": f.cost, "avg_tokens": f.avg_tokens,
            "avg": f.avg_cost}.get(sort)


def time_value(f: flow.Figures | None, metric: flowstats.Metric) -> float | None:
    """What a timing sort orders by, largest first; None (sorted last) for a flow with no such figure."""
    return None if f is None or f.uncounted else metric.value(f.times)


def time_cell(f: flow.Figures | None, metric: flowstats.Metric, href: str) -> str:
    """A timing figure's cell: "—" (never a zero, never a link) with no figure, else the figure linked to its runs."""
    return str(ui_fmt.DASH) if f is None or f.uncounted else fig_words.cell(metric, f.times, href)


def time_line(f: flow.Figures | None, href: Callable[[str], str]) -> str:
    """The card's timing line (HTML): each figure that has a value, linked; "" when none has."""
    return "" if f is None or f.uncounted else fig_words.card_line(f.times, href)


def composed(entry: flowlib.Entry, by_key: Mapping[tuple[str, str], str]) -> list[str]:
    """What the flow calls and what calls it, a line each; plain text, the caller escapes."""
    return [f"{word} {', '.join(names)}" for word, names in
            (("Calls", [by_key.get(c, c[1]) for c in entry.calls]), ("Called by", entry.called_by)) if names]


def flows_list(view: ops.FlowsView, fig: Callable[[flowlib.Entry], flow.Figures | None],
               failed: bool = False, window: int | None = None) -> ui_list.Spec[flowlib.Entry]:
    """The Flows list's registry: a new filter is one more `Facet`, a new grouping one more `Grouping`. `failed`: the
    figures' read did, which the cards say and a search finds. `window`: the days the person picked, which the list's
    own choices keep (None: every run)."""
    names = dict(view.departments)
    departments = [ui_list.Choice(d, name) for d, name in view.departments] + [ui_list.Choice("none", NONE)]
    projects = [ui_list.Choice(p, project_label(p)) for p in view.projects] + [ui_list.Choice("none", "No project")]
    by_key = {(x.home, x.id): x.name for x in view.entries}

    def words(x: flowlib.Entry) -> list[str]:
        """What a flow is found by besides its name: all its card and its row say, so Enter finds what typing does."""
        f = fig(x)
        tokens = [ui_fmt.tokens(f.tokens), ui_fmt.tokens(f.avg_tokens)] if f and f.runs else []
        return [department_words(x, names), *(project_label(u.project) for u in x.uses),
                *(by_key.get(c, c[1]) for c in x.calls), *x.called_by, *composed(x, by_key), x.id,
                *dict.fromkeys(PROJECT_HOW[u.how] for u in x.uses if u.how in PROJECT_HOW),
                *([] if x.uses else ["No project"]), from_words(x), f"Starts {starts_words(x)}",
                steps_words(x), figures_words(f, window, failed), *tokens,
                *(["no agent"] if no_agent(x) else [])]

    return ui_list.Spec(
        f"/flows?days={window}" if window else "/flows", name=lambda x: x.name, views=VIEWS, words=words,
        facets=(ui_list.Facet("department", "Department", departments,
                              lambda x: (x.department if x.department in names else "none",)),
                ui_list.Facet("project", "Project", projects, lambda x: tuple(u.project for u in x.uses) or ("none",))),
        groupings=(ui_list.Grouping("department", "Department", department_band(names)),
                   ui_list.Grouping("starts", "What starts it", starts_band),
                   ui_list.Grouping("from", "Who has it", from_band),
                   ui_list.ONE_LIST),
        sorts=(ui_list.Sort("name", "Name"),
               *(ui_list.Sort(key, label, lambda x, key=key: sort_value(fig(x), key)) for key, label in FIGURE_SORTS),
               *(ui_list.Sort(m.key, m.label, lambda x, m=m: time_value(fig(x), m)) for m in TIME_METRICS)))


def figures_words(f: flow.Figures | None, window: int | None, failed: bool = False) -> str:
    """The card's line: what decides, in words; plain text, the caller escapes."""
    if f is None:
        return "Spend could not be read" if failed else "Spend is being read"
    if f.uncounted:
        return "Not counted"
    part_ = f" ({', '.join(map(project_label, f.missing))} not counted)" if f.missing else ""
    if not f.runs:
        return f"No runs {ui_list.window_words(window)}{part_}"
    billed = f" · {ui_fmt.usd(f.billed)} billed" if f.billed else ""  # as the flow page names it
    return f"{plural(f.runs, 'run')} · {ui_fmt.usd(f.cost)} · {ui_fmt.usd(f.avg_cost)} a run{billed}{part_}"


def no_agent(entry: flowlib.Entry) -> bool:
    """None of its steps runs an agent (nor another flow, which may)."""
    return not {"agent", "flow"} & set(entry.shape)


def figure(entry: flowlib.Entry, f: flow.Figures | None, key: str, window: int | None) -> str:
    """One figure's cell. No data is always "—"; a zero is a number, with what it means on it."""
    if f is None or f.uncounted:
        return str(ui_fmt.DASH)
    if key == "runs":
        return f"{f.runs:,}" if f.runs else f'<span title="No run {ui_list.window_words(window)}">0</span>'
    if not f.runs:
        return str(ui_fmt.DASH)
    if key in ("tokens", "avg_tokens") and not f.tokens and no_agent(entry):
        return '<span title="This flow runs no agent, so it spends no tokens">no agent</span>'
    if key == "billed":
        return str(ui_fmt.usd(f.billed) if f.billed else ui_fmt.DASH)
    return str({"tokens": ui_fmt.tokens(f.tokens), "cost": ui_fmt.usd(f.cost),
                "avg_tokens": ui_fmt.tokens(f.avg_tokens), "avg": ui_fmt.usd(f.avg_cost)}[key])


def name_cell(entry: flowlib.Entry, f: flow.Figures | None) -> str:
    """The row's title, with a tag when some or all of its projects are not in its figures."""
    out = f'<a href="{e(entry_url(entry))}" title="{e(entry.name)}">{e(entry.name)}</a>'
    if f is not None and f.missing:
        names = ", ".join(map(project_label, f.missing))
        short = names if len(f.missing) <= 2 else plural(len(f.missing), "project")
        out += f' <span class="tag" title="{e(names)}">{e(short)} not counted</span>'
    return out


def flow_projects(entry: flowlib.Entry, total: int, where: str) -> str:
    """Who has the flow, by the one component (`ui.projects`). `where` keeps two on one page apart."""
    links = project_links(((u.project, u.how) for u in entry.uses), entry.id)
    return str(ui.projects(links, f"{where}-{entry.home}-{entry.id}", entry.name, total))


def department_words(entry: flowlib.Entry, names: Mapping[str, str]) -> str:
    """A flow's department, where no band says it; plain text, the caller escapes."""
    return names.get(entry.department, NONE)


def figures_columns(fig: Callable[[flowlib.Entry], flow.Figures | None], window: int, total: int, billed: bool,
                    departments: Mapping[str, str], href: FigureHref,
                    looks: Callable[[flowlib.Entry], ops.TriggerReads | None] = lambda x: None
                    ) -> list[ui.ListCol[flowlib.Entry]]:
    """The table's columns (billed only when any flow on the page has billed spend; `departments`: each one's name;
    `href`: where a timing figure's runs are listed)."""
    def number(label: str, key: str, sort: str = "", hint: str = "") -> ui.ListCol[flowlib.Entry]:
        return ui.ListCol(label, lambda x: figure(x, fig(x), key, window), num=True, sort=sort, hint=hint)

    return [ui.ListCol("Flow", lambda x: name_cell(x, fig(x)), sort="name"),
            ui.ListCol("Department", lambda x: e(department_words(x, departments)), band="department"),
            ui.ListCol("Projects", lambda x: flow_projects(x, total, "row")),
            ui.ListCol("Starts", lambda x: e(starts_words(x)) + (f'<div class="note">{e(reads_words(looks(x)))}</div>'
                                                                 if looks(x) else ""), fold=True),
            number("Runs", "runs", "runs", f"Runs {ui_list.window_words(window)}"),
            number("Tokens", "tokens", "tokens"),
            number("Cost", "cost", "cost", "At API list rates"),
            number("Tokens/run", "avg_tokens", "avg_tokens"),
            number("Cost/run", "avg", "avg"),
            *([number("Billed", "billed")] if billed else []),
            *(ui.ListCol(m.label, lambda x, m=m: time_cell(fig(x), m, href(x, m.key)), num=True, sort=m.key)
              for m in TIME_METRICS)]


def reads_words(got: ops.TriggerReads | None) -> str:
    """A flow that decides at its trigger: what its reads found in the window; "" for any other flow. Plain text."""
    if got is None:
        return ""
    return (f"decides at its trigger: looked {plural(got.looked, 'time')}, {got.started} started a run, "
            f"{got.idle} found nothing to do")


def entry_url(entry: flowlib.Entry) -> str:
    return base_flow_url(entry.id, entry.home)


def steps_words(entry: flowlib.Entry) -> str:
    """The card's size: its own steps, and how many of them run another flow (the flow page numbers those flows'
    steps too, so the card says why its count is smaller)."""
    calls = sum(k == "flow" for k in entry.shape)
    return plural(len(entry.shape), "step") + (f", {calls} {'runs' if calls == 1 else 'run'} another flow" if calls else "")


def starts_words(entry: flowlib.Entry) -> str:
    words = []
    for t in start_triggers(entry):
        if "manual" in t:
            words.append("by hand")
        elif "schedule" in t:
            words.append(cron_words(str(t["schedule"])))
        elif "event" in t:
            words.append(f'on {t["event"]}')
    return ", ".join(dict.fromkeys(words))  # plain text: the caller escapes


def from_words(entry: flowlib.Entry) -> str:
    if entry.home:
        return f"{project_label(entry.home)}’s own"
    return "Library: every project" if entry.everywhere else "Library"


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
            out += ui_detail.callout("running", f'{e(said)} {link(pr.url, f"PR #{pr.number}", external=True)}',
                                     "PR open", live=True)
    return out


def notices(args: dict[str, str], changes: str) -> str:
    """One notice about a change just sent: the open PR when GitHub lists it (`changes`), else that the run is still
    going, with a link to Runs. Never two notices for one PR."""
    if changes or args.get("done") != "act":
        return changes
    return str(ui_detail.callout("queued", f'{e(args.get("what", ""))}: the run has not opened its PR yet. '
                                 f'{link("/runs", "See Runs")}', "Sent", live=True))


def flows_page(settings: EngineSettings, view: ops.FlowsView, github: dict[str, RepoGitHub],
               args: dict[str, str], form: str, figures: Reading[ops.FlowsFigures] | None = None,
               kept: Reading[ops.FlowsView] | None = None) -> str:
    """`kept`: the kept catalogue's reading, whose age (and a failed refresh's reason) the page says."""
    window = ui_list.window(args.get("days"))  # every run until the person picks a window
    read = figures.value if figures is not None else None
    failed = read is None and figures is not None and bool(figures.error)
    project = args.get("project", "") if args.get("project") != "none" else ""  # a project's own place, or ""

    def fig(x: flowlib.Entry) -> flow.Figures | None:
        """The flow's figures: in the project whose place this is, else over every project that has it."""
        if read is None:
            return None
        return read.by_project.get((project, x.home, x.id)) if project else read.by_flow.get((x.home, x.id))

    def looks(x: flowlib.Entry) -> ops.TriggerReads | None:
        """What the flow's reads at its trigger found: in this project's place, else over every project."""
        if read is None:
            return None
        return read.reads_by_project.get((project, x.home, x.id)) if project else read.reads.get((x.home, x.id))

    def href(x: flowlib.Entry, key: str) -> str:
        """A figure's runs: this project's on its own place, else every project the row sums (the catalogue flow's)."""
        return (fig_words.behind_url(x.id, key, project=project, days=window) if project
                else fig_words.behind_url(x.id, key, home=x.home, days=window))

    state = ui_list.State.read(flows_list(view, fig, failed, window), args)
    cards = state.view == "cards"
    names = dict(view.departments)
    here = [x for x in view.entries if not project or any(u.project == project for u in x.uses)]
    everywhere = sum(x.everywhere for x in here)
    own = sum(bool(x.home) for x in here)
    unused = sum(not x.uses for x in here)
    total = plural(len(here), "flow")
    if project:
        finding = f"{total} on {project_label(project)}" if here else f"No flows on {project_label(project)}."
    else:
        finding = ("No flows yet." if not here else f"{total} · {unused} attached to no project" if unused
                   else f"{total}, each attached to a project")
    method = [line.format(days=ui_list.window_words(window)) for line in METHOD]
    method.append(f"By where they come from: {everywhere} in every project, {len(here) - everywhere - own} "
                  f"more in the library, {own} a project’s own.")
    fresh = read_note(figures, "Spend " + (f"on {project_label(project)} " if project else "")
                      + f"at list rates {ui_list.window_words(window)}")
    every = readings.every(*([figures] if figures is not None else []))
    body = notices(args, open_changes(view, github)) + (as_of(kept) if kept is not None else "")
    body += str(ui.summary(e(finding), "".join(f"<p>{e(line)}</p>" for line in method) if view.entries else "",
                           live_region("flows-as-of", every, fresh) if view.entries else ""))
    if view.unreadable:
        body += f'<p class="note">{mark("unknown")} Not listed: {e("; ".join(view.unreadable))}</p>'
    if view.entries:
        body += ui.windows("/flows", state.query(), window)  # the figures' window: every run until the person picks one
        body += str(ui.toolbar(state, view.entries, "flow", "Search flows or projects", headings_sort=not cards))
    by_key = {(x.home, x.id): x.name for x in view.entries}

    def banded(x: flowlib.Entry) -> list[str]:
        """The department, when only the band says it: a search finds the same flows however they are grouped."""
        return [department_words(x, names)] if state.group == "department" else []

    def card(x: flowlib.Entry) -> ui.FlowCard:
        return ui.FlowCard(entry_url(x), x.name, x.id, x.shape,
                           [" · ".join([*([] if state.group == "department" else [e(department_words(x, names))]),
                                        e(from_words(x)), flow_projects(x, len(view.projects), "card")]),
                            f"Starts {e(starts_words(x))} · {steps_words(x)}",
                            *([e(reads_words(looks(x)).capitalize())] if looks(x) else []), *map(e, composed(x, by_key)),
                            e(figures_words(fig(x), window, failed)),
                            *filter(None, [time_line(fig(x), lambda key: href(x, key))])],
                           (*banded(x), *(project_label(u.project) for u in x.uses)))

    live = ""  # the list and its figures; an empty catalogue has none
    if read is not None and read.unread:
        live += f'<p class="note">{mark("unknown")} Spend not counted for {e("; ".join(read.unread))}</p>'
    bands = state.arranged(view.entries)
    if not bands:
        live += empty("No flow matches.", link(state.cleared_url(), "Show all"))
    elif cards:
        live += ui.flow_key()
        live += str(ui.list_cards(state, bands, lambda found: ui.flow_cards([card(x) for x in found]), "flow"))
    else:
        billed = any((f := fig(x)) is not None and f.billed for x in state.shown(view.entries))
        page = state.paged(view.entries)
        live += str(ui.list_table(state, page.bands,
                                  figures_columns(fig, window, len(view.projects), billed, names, href, looks),
                                  "flow", page))
    if view.entries:
        body += live_region("flows-list", every, live)
    if form and view.projects:
        options = "".join(f'<option value="{e(p)}"{" selected" if p == project else ""}>{e(project_label(p))}</option>'
                          for p in view.projects)
        body += part("New flow", '<p class="note">Built from one project’s own skills.</p>'
                     f'<form method="get" action="/setup" class="inline"><label>Project <select name="project">'
                     f'{options}</select></label><button type="submit" class="secondary">New flow…</button></form>')
    return layout("Flows", "/flows", settings, None, body, project=state.chosen.get("project", ""), tab="flows")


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
            body += ui_detail.codeblock(need.value) if need.value else ""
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
                    args: dict[str, str], form: str, kept: Reading[ops.FlowsView] | None = None) -> str:
    """`kept`: the kept catalogue's reading, whose age (and a failed refresh's reason) the page says."""
    here = entry_url(entry)
    names = dict(view.departments)
    paused = {(s.project_id, s.process) for s in schedules if s.schedule.paused}
    body = notices(args, open_changes(view, github, entry.id)) + (as_of(kept) if kept is not None else "")
    body += lede(e(f"{entry.description} " if entry.description else "")
                 + e(f"Used by {len(entry.uses)} of {plural(len(view.projects), 'project')}."))
    body += facts([*([("Projects", flow_projects(entry, len(view.projects), "head"))] if entry.uses else []),
                   ("Department", e(names.get(entry.department, NONE))), ("From", e(from_words(entry))),
                   ("Starts", e(starts_words(entry))),
                   *([("Based on", e(entry.based_on))] if entry.based_on else [])])
    body += part("The flow", flow_body(settings, flow, None, form, [])  # can_edit blanks the form for the base
                 if flow else f'<p class="note">{e(problem)}</p>')
    picks = project_picks(view, entry, github, paused)
    body += part("Projects", ui.picker("Projects", picks, "/confirm" if form else "",
                                       {"action": "flow-projects", "flow_id": entry.id, "flow_name": entry.name,
                                        "home": entry.home, "back": here})
                 if picks else '<p class="note">No project can be read.</p>')
    return layout(entry.name, "/flows", settings, None, body, back=("Flows", "/flows"))

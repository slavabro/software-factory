"""The Flows pages: every flow across projects, by department, and one flow with the projects that have it.
Read only; attaching and detaching are catalog actions, so their buttons open the action's confirm page."""

from __future__ import annotations

from urllib.parse import urlencode

from engine import ops
from engine.desk.pages import (OUTCOME_WORDS, cron_words, e, empty, facts, flow_url, layout, lede, link, mark,
                               part, plural, project_label)
from engine.desk.repos import RepoGitHub
from engine.factory import flowgraph, flowlib, ui
from engine.settings import EngineSettings

HOW = {flowlib.AS_IS: "Follows the library", flowlib.CHANGED: "Changed here", flowlib.COPY: "Its own copy",
       flowlib.OWN: "Its own flow"}
NONE = "No department"


def flows_url(**query: str) -> str:
    kept = {k: v for k, v in query.items() if v}
    return "/flows" + ("?" + urlencode(kept) if kept else "")


def entry_url(entry: flowlib.Entry) -> str:
    return "/flows/one?" + urlencode({"id": entry.id, **({"home": entry.home} if entry.home else {})})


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
               args: dict[str, str], form: str) -> str:
    project, dept = args.get("project", ""), args.get("department", "")
    names = dict(view.departments)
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
    body = notices(args, open_changes(view, github)) + lede(e(finding))
    if view.unreadable:
        body += f'<p class="note">{mark("unknown")} Not listed: {e("; ".join(view.unreadable))}</p>'
    body += str(ui.chips("Department", [
        ("All", flows_url(project=project), len(in_project), not dept),
        *((names.get(d, NONE), flows_url(project=project, department=d or "none"), counts[d], dept == (d or "none"))
          for d in order if counts[d])]))
    body += str(ui.chips("Project", [
        ("All", flows_url(department=dept), len(view.entries), not project),
        *((project_label(p), flows_url(project=p, department=dept),
           sum(1 for x in view.entries if any(u.project == p for u in x.uses)), project == p)
          for p in view.projects)]))
    body += ('<input type="search" class="filter" data-filter=".flow-card" placeholder="Filter by name, project or called flow" '
             'aria-label="Filter flows" hidden>')
    body += ui.flow_key()
    by_key = {(x.home, x.id): x.name for x in view.entries}

    def card(x: flowlib.Entry) -> ui.FlowCard:
        composed = [f'{word} {e(", ".join(names_))}' for word, names_ in
                    (("Calls", [by_key.get(c, c[1]) for c in x.calls]), ("Called by", x.called_by)) if names_]
        return ui.FlowCard(entry_url(x), x.name, x.id, x.shape,
                           [f"{from_words(x)} · {projects_words(x, len(view.projects))}",
                            f"Starts {e(starts_words(x))} · {steps_words(x)}", *composed])

    for d in order:
        found = [x for x in sorted(shown, key=lambda x: (x.name.lower(), x.home)) if x.department == d]
        if found:
            body += f'<div id="dept-{e(d or "none")}">' + ui.details(
                names.get(d, NONE), ui.flow_cards([card(x) for x in found]), plural(len(found), "flow"),
                open_=True) + "</div>"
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


def flow_entry_page(settings: EngineSettings, view: ops.FlowsView, entry: flowlib.Entry, plan: ops.EntryPlan,
                    schedules: list[ops.FlowSchedule], github: dict[str, RepoGitHub], args: dict[str, str],
                    form: str) -> str:
    here = entry_url(entry)
    names = dict(view.departments)
    paused = {(s.project_id, s.process) for s in schedules if s.schedule.paused}
    body = notices(args, open_changes(view, github, entry.id))
    body += lede(e(f"{entry.description} " if entry.description else "")
                 + e(f"Used by {len(entry.uses)} of {plural(len(view.projects), 'project')}."))
    body += facts([("Department", e(names.get(entry.department, NONE))), ("From", from_words(entry)),
                   ("Starts", e(starts_words(entry))),
                   *([("Based on", e(entry.based_on))] if entry.based_on else [])])

    def face(node: flowgraph.Node) -> ui.NodeFace:  # read only: nothing to open; a call names what it runs
        return ui.NodeFace(sub=e(f"flow: {plan.title_of(node.flow)}") if node.flow else "")

    picture = (ui.flowchart(flowgraph.nodes(plan.entries, plan.stages, plan.title_of), face, OUTCOME_WORDS)
               if plan.entries
               else f'<p class="note">{e(plan.problem)}</p>')
    body += part("The flow", ui.flow_key() + picture
                 + '<p class="note">Read only here: open it in a project to change a step.</p>')
    picks = project_picks(view, entry, github, paused)
    body += part("Projects", ui.picker("Projects", picks, "/confirm" if form else "",
                                       {"action": "flow-projects", "flow_id": entry.id, "flow_name": entry.name,
                                        "home": entry.home, "back": here})
                 if picks else '<p class="note">No project can be read.</p>')
    crumbs = f'<p class="crumbs">{link("/flows", "Flows")} › {e(entry.name)}</p>'
    return layout(entry.name, "/flows", settings, None, body, crumbs)

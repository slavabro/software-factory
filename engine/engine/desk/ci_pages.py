"""The Desk's CI pages (docs/factory-ci.md, "On the Desk"): every project's CI, one project's CI with the order its
targets are tried in, and one pipeline as named stages with its checks, what each proves and how long it took against
its usual (sfactory/ci/view.py).

Built from the design system's parts (sfactory/ui) like every page: the finding first, the meaning in tables, the
mechanics (commits, events, attempts, runners, labels) folded away. Every state is a word and a shape; the stages are a
`ui.flowchart` and the time bars a `detail.timeline`, placed by classes, not inline styles (the desk's CSP allows
none).
"""

from __future__ import annotations

from functools import partial
from itertools import permutations
from typing import Any, TypeAlias
from urllib.parse import urlencode

from engine import readings
from engine.readings import Reading
from engine.desk.pages import shown as with_age
from engine.desk.pages import (Col, actions, ago, alert, as_of, change_started, live_region, project_label, project_url, tab_back, confirm_button, confirm_page, details, e, empty, info, layout, lede,
                               link, mark, mechanics, notice, part, plural, post_form, table)
from engine.factory import display as display_mod
from engine.factory import ui_list
from engine.factory import ci_model, ci_providers, ci_view, ci_words, flowgraph, ui, ui_detail, ui_fmt, ui_form, ui_frame, ci, install
from engine.settings import EngineSettings

State = ci_model.State
# sfactory's types (standard library, outside this package's type check) as the pages see them
Job: TypeAlias = Any
Pipeline: TypeAlias = Any
Snapshot: TypeAlias = Any
Stuck: TypeAlias = Any
View: TypeAlias = Any
STATE_KEY = ci_words.STATE_KEY
PIPELINES_INFO = ("Every run still going, and the finished ones of each project's [ci] listed_hours, across projects, newest first: each one going or failed "
                  "is shown, a few of the others, and the rest fold below. Each row is one workflow run on one "
                  "commit; the shapes are its "
                  "stages left to right, ◆ the gate merge and deploy wait for. Plumbing (the router, a retry) is left "
                  "out.")
TIMELINE_INFO = "From the first job ready to the last one done. Dashed: waiting for a free runner. Solid: running."


def ci_url(name: str) -> str:
    return project_url(name, "ci")


def pipeline_url(name: str, pid: str) -> str:
    return "/ci/pipeline?" + urlencode({"project": name, "id": pid})


def state_mark(state: Any, word: str | None = None) -> str:
    return mark(STATE_KEY[state], word)


def duration(seconds: float | None) -> str:
    return e(ui_fmt.duration(seconds))


def progress(view: View | None) -> str:
    """The run's stages in order, each by its name with its state's shape: `Checks ✓ → Tests ▶ running → CI OK ◆` (the gate last, its diamond after its name so the state's shape stands alone).
    A stage that passed shows its shape; any other says its state in a word too."""
    if view is None:
        return '<span class="note">—</span>'
    if not view.stages:
        return '<span class="note">nothing ran</span>'
    return str(ui.progress([((st.checks[0].name if len(st.checks) == 1 else st.name) if st.gate else st.name,
                             STATE_KEY[st.state], st.gate) for st in view.stages]))


def target_word(snap: Snapshot, name: str) -> str:
    t = snap.targets.get(name)
    if t is None:
        return e(name or "not set")
    return f'<strong>{e(name)}</strong> <span class="note">{e(t.kind.words)}</span>'


def health_mark(snap: Snapshot, name: str) -> str:
    h = snap.health.get(name)
    if h is None:
        return mark("unknown")
    return (mark("passed", "Healthy") if h.ok else mark("stuck", "Down")) + f' <span class="note">{e(h.why)}</span>'


def finding(snap: Snapshot) -> str:
    """The page's first sentence: where CI runs, whether that is healthy, and what needs a look."""
    if snap.error and not snap.health:
        return f"{e(snap.project)}'s CI could not be read: {e(snap.error)}"
    # the newest run on the default branch that ran: a workflow that skips by design (a retry on green) says nothing
    main = next((p for p in snap.pipelines if snap.default_branch and p.branch == snap.default_branch
                 and p.state is not State.SKIPPED), None)
    where = (f"CI runs on {e(snap.current)}" if snap.current else
             "CI control has not chosen a target yet" if snap.steered else "CI runs where its workflows name")
    h = snap.health.get(snap.current)
    health = "" if h is None else (f", which is healthy ({e(h.why)})" if h.ok else f", which is down ({e(h.why)})")
    stuck = (f" {plural(len(snap.stuck), 'job')} {'is' if len(snap.stuck) == 1 else 'are'} stuck." if snap.stuck
             else " Nothing is stuck.")
    last = f" The latest run on {e(main.branch)} {STATE_KEY[main.state]}." if main else ""
    return f"{where}{health}.{stuck}{last}"


def shown(snap: Snapshot) -> list[Pipeline]:
    """The runs worth a row: those that ran something besides plumbing."""
    out = []
    for p in snap.pipelines:
        v = snap.views.get(p.id)
        if v is not None and not v.stages and p.state is State.SKIPPED:
            continue  # a workflow that skips by design, e.g. a retry on a green run
        out.append(p)
    return out


# ---- every project ---------------------------------------------------------------------------------------------------

def ci_page(settings: EngineSettings, rows: list[tuple[str, Reading[Snapshot]]], now: float) -> str:
    """Every project's CI: where it runs and why, its order, what is stuck; then the newest runs across them."""
    projects, pipes, healthy, stuck = [], [], 0, 0
    for name, read in rows:
        snap = read.value
        if snap is None:
            projects.append([link(ci_url(name), project_label(name)), with_age(read, "").strip(), "", "", ""])
            continue
        stale = with_age(read, "", quiet=True)
        h = snap.health.get(snap.current)
        healthy += bool(h and h.ok)
        stuck += len(snap.stuck)
        order = " → ".join(e(t) for t in snap.order) + (' <span class="note">(live)</span>'
                                                         if snap.order_source == "live" else "")
        projects.append([link(ci_url(name), project_label(name)) + stale
                         + (f'<div class="note">{link(ci_url(name) + "#settings", "Settings")}</div>'
                            if has_settings(snap) else ""),
                         target_word(snap, snap.current) + " " + (health_mark(snap, snap.current) if h else ""),
                         order + ("" if snap.steered else ' <span class="note">shown only: no [ci]</span>'),
                         mark("stuck", f"{len(snap.stuck)} stuck") if snap.stuck else mark("passed", "None"),
                         str(len([r for r in snap.runners if r.online]))])
        pipes += [(name, snap, p) for p in shown(snap)]
    pipes.sort(key=lambda x: x[2].created or 0.0, reverse=True)
    said = (f"{plural(len(rows), 'project')}, CI on a healthy target for {healthy}; "
            + (f"{plural(stuck, 'job')} stuck." if stuck else "nothing is stuck."))
    body = lede(e(said)) + as_of(*(read for _, read in rows)) + table(
        [Col("Project", phone=False), Col("Runs on"), Col("Order"), Col("Stuck"), Col("Own runners online", num=True)],
        projects)
    body += part("Runs", pipelines_table(pipes, now, with_project=True), info(PIPELINES_INFO))
    return layout("CI", "/ci", settings, None, live_region("ci", readings.every(*(r for _, r in rows)), body))


def pipelines_table(rows: list[tuple[str, Snapshot, Pipeline]], now: float, with_project: bool = False) -> str:
    """The runs, newest first: every one still going or failed, however many, and a glance of the rest; the others
    fold behind "N more runs", every one kept."""
    shown_, rest = ui_list.fold(rows, lambda r: not r[2].state.finished or r[2].state is State.FAILED,
                                display_mod.glance())
    return _runs(shown_, now, with_project) + (details(plural(len(rest), "more run"), _runs(rest, now, with_project))
                                               if rest else "")


def _runs(rows: list[tuple[str, Snapshot, Pipeline]], now: float, with_project: bool) -> str:
    out = []
    for name, snap, p in rows:
        cells = [link(ci_url(name), project_label(name))] if with_project else []
        cells += [state_mark(p.state), f'{link(pipeline_url(name, p.id), p.workflow)}<div class="note">'
                  f'{e(p.title[:80])}</div>', f"<code>{e(p.branch[:40])}</code>", progress(snap.views.get(p.id)),
                  duration(p.took()), e(ago(now - p.created) if p.created else "—")]
        out.append(cells)
    cols = [Col("Project", phone=False)] if with_project else []
    cols += [Col("Result"), Col("Workflow", phone=False), Col("Branch"), Col("Progress"), Col("Took", num=True),
             Col("Started")]
    return table(cols, out, "pipes", empty_text="No runs yet.")


# ---- one project -----------------------------------------------------------------------------------------------------

def orders(targets: list[str]) -> list[tuple[str, ...]]:
    """Every order of the project's targets worth offering: each target alone and every arrangement of all of them
    (more than three targets: each alone; `factory ci use` takes any)."""
    if len(targets) > 3:
        return [(t,) for t in targets]
    out = [p for n in range(len(targets), 0, -1) for p in permutations(targets, n)]
    return [p for p in out if len(p) in (1, len(targets))]


def ci_project_page(settings: EngineSettings, name: str, read: Reading[Snapshot], form: str, note: str,
                    now: float) -> str:
    snap, often = read.value, readings.every(read)
    if snap is None:  # nothing read yet: the page keeps asking, and shows the CI once it is read
        return layout(f"{project_label(name)} · CI", "/ci", settings, None, live_region("ci-now", often, as_of(read)),
                      project=name, tab="ci")
    note_line = alert("unknown", "Note", e(snap.error)) if snap.error else ""
    body = note + live_region("ci-now", often, note_line + lede(finding(snap)) + as_of(read))
    body += targets_section(snap, name, form, often)
    body += settings_section(snap, name, form)  # forms are never in a live region: nothing moves under a click
    if snap.stuck:
        body += stuck_section(snap, name, form)
    rest = part("Runs", pipelines_table([(name, snap, p) for p in shown(snap)], now))
    if snap.runners:
        rest += part("Own runners", table(
            [Col("Runner", phone=False), Col("State"), Col("Now"), Col("Labels")],
            [[f"<code>{e(r.name)}</code>", mark("passed", "Online") if r.online else mark("stuck", "Offline"),
              "busy" if r.busy else "idle", f'<span class="note">{e(", ".join(r.labels))}</span>'] for r in snap.runners]))
    if snap.moves:
        rest += part("Changes", ui_detail.plain_list(
            f"<span class=\"note\">{e(m.get('at', ''))} · {e(m.get('who', ''))}</span> {e(ci_words.move_words(m))}"
            for m in snap.moves)
            + f'<p class="note">The latest; every change is in <code>{e(install.home_form(ci.moves_path(name)))}</code>.</p>')
    rest += mechanics([("CI system", e(snap.provider)),
                       ("Gate", e(snap.gate) if snap.gate else "none named ([ci] gate)"),
                       ("Order from", "the Desk (live)" if snap.order_source == "live" else ".factory.toml")])
    body += live_region("ci-runs", often, rest)
    return layout(f"{project_label(name)} · CI", "/ci", settings, None, body, project=name, tab="ci")


def targets_section(snap: Snapshot, name: str, form: str, every: float) -> str:
    """Where CI runs: the targets' table kept current (a live region); the order's buttons outside it, so nothing
    moves under a click."""
    rows = []
    for tname, t in snap.targets.items():
        labels = t.label or " / ".join(dict.fromkeys(t.light + t.heavy))
        place = f"#{snap.order.index(tname) + 1}" if tname in snap.order else "not in the order"
        here = " " + mark("current", "In use") if tname == snap.current else ""
        rows.append([f"<strong>{e(tname)}</strong>{here}<div class=\"note\">{e(t.kind.words)} · "
                     f"<code>{e(labels)}</code></div>", e(place), health_mark(snap, tname)])
    why = info("CI runs on the first healthy target in the order. When the target in use goes down, it keeps CI for "
               "the fail-over time (a pool rebuilding, a blip), then the next healthy one takes over; when an earlier "
               "target is healthy again, CI moves back at once. Runs left waiting on a target CI moved away from are "
               "re-run. CI control checks every poll (engine.toml poll_seconds).")
    choose = ""
    if not snap.steered:
        choose = empty("This project has no <code>[ci]</code> in <code>.factory.toml</code>: its CI is shown, not "
                       "moved. Add <code>[ci]</code> with its targets and order (docs/factory-ci.md), then "
                       "<code>factory ci init</code>.")
    elif not snap.routable:
        choose = (alert("stuck", "Can't move", "Its jobs don&#39;t take their runner from the router, so changing "
                        "the order would change nothing yet:")
                  + ui_detail.plain_list(e(p) for p in snap.problems))
    elif form:
        buttons = []
        for order in orders(list(snap.targets)):
            label = " → ".join(order) + (" only" if len(order) == 1 and len(snap.targets) > 1 else "")
            if order == snap.order:
                buttons.append(ui.pill("current", label))
            else:
                buttons.append(confirm_button("ci-use", {"project": name, "order": ",".join(order)}, label, quiet=True))
        if snap.order_source == "live":
            buttons.append(confirm_button("ci-use", {"project": name, "order": "default"},
                                          "Back to .factory.toml's order", quiet=True))
        choose = (f'<h3>The order {why}</h3>{actions("", *buttons)}'
                  '<p class="note">Also <code>factory ci use pool,hosted</code> in the project\'s checkout.</p>')
    tbl = table([Col("Target", phone=False), Col("Order"), Col("Health")], rows)
    if snap.superseded:  # factory ci check names the same: a new push would leave a pull request's older runs going
        choose += (alert("stuck", "Old runs keep going", "A new push to a pull request doesn&#39;t cancel its older "
                         "runs here, so CI queues work nobody reads. Add the factory&#39;s concurrency "
                         "(<code>factory ci check</code> prints it):")
                   + ui_detail.plain_list(e(p.splitlines()[0]) for p in snap.superseded))
    return part("Where CI runs", live_region("ci-targets", every, tbl) + choose)


SETTINGS_INFO = ("Saved as one PR to the project's .factory.toml ([ci]), which applies once you merge it; the order "
                 "buttons above switch where CI runs at once instead. Each change is shown before and after first.")


def has_settings(snap: Snapshot) -> bool:
    """Whether the project's CI page has a Settings section: only a project whose .factory.toml has [ci]."""
    return bool(snap.steered and snap.fields)


def settings_section(snap: Snapshot, name: str, form: str) -> str:
    """The project's [ci] as one form: change any field, review the changes, save them as one PR."""
    f = snap.fields
    if not has_settings(snap):
        return ""
    if not form:
        return part("Settings", empty("Sign in with the link <code>factory engine desk</code> prints to change them."),
                    info(SETTINGS_INFO), anchor="settings")

    def text(key: str, label: str, help_: str, wide: bool = False) -> str:
        box = f'<input type="text" id="ci-{e(key)}" name="{e(key)}" value="{e(f.get(key, ""))}">'
        return str(ui_form.field(label, box, help=help_, wide=wide, for_id=f"ci-{key}"))

    def area(key: str, label: str, help_: str) -> str:
        rows = max(3, f.get(key, "").count("\n") + 2)
        box = f'<textarea id="ci-{e(key)}" name="{e(key)}" rows="{rows}">{e(f.get(key, ""))}</textarea>'
        return str(ui_form.field(label, box, help=help_, wide=True, for_id=f"ci-{key}"))

    options = "".join(f'<option{" selected" if v == f.get("provider") else ""}>{e(v)}</option>'
                      for v in ci_providers.PROVIDERS)
    provider = str(ui_form.field("Provider", f'<select id="ci-provider" name="provider">{options}</select>',
                                 help="where the router workflow runs CI; changing it rewrites that workflow",
                                 for_id="ci-provider"))
    where = (provider
             + text("order", "Order (from the file)", "targets, first healthy runs CI; the order buttons above override "
                                                      "it live")
             + text("fail_over_minutes", "Fail over after (minutes)", "how long the target in use may be down")
             + text("stall_minutes", "Stuck after (minutes)", "a job queued this long with nothing to take it")
             + text("refused_retry_minutes", "Try a refused target again after (minutes)",
                    "GitHub says nothing when a spending limit is raised; a run there or setting the order tries it now")
             + text("listed_hours", "Finished runs listed (hours)", "how far back finished runs are listed")
             + text("gate", "Gate", "the job merge and deploy wait for"))
    targets = "".join(text(k, f"Target {k.split('.')[1]}: {k.split('.')[2]}",
                           "its runners' label" if k.endswith(".label") else "runs-on label(s), comma-separated")
                      for k in f if k.startswith("target."))
    meaning = (area("stages", "Stages", "one per line, in order: Name: job, job* (globs on job names)")
               + area("checks", "What each check proves", "one per line: job (or glob) = what it proves")
               + text("plumbing", "Plumbing", "workflows or jobs that only run CI itself, comma-separated", wide=True))
    inner = (f'<h3>Where it runs</h3>{ui_form.form_grid([where, targets])}'
             f'<h3>What a run means</h3>{ui_form.form_grid([meaning])}')
    submit = ui_form.sticky_actions('<button type="submit">Review changes…</button>',
                                    '<span class="note">Nothing changes until you open the PR on the next page.</span>')
    body = (f'<form method="post" action="/act/ci-settings" class="settings-form" data-dirty>'
            f'<input type="hidden" name="repo" value="{e(name)}"><input type="hidden" name="form" value="{e(form)}">'
            f'{inner}{submit}</form>')
    return part("Settings", body, info(SETTINGS_INFO), anchor="settings")


def stuck_section(snap: Snapshot, name: str, form: str) -> str:
    items = ui_detail.plain_list(stuck_item(name, s) for s in snap.stuck)
    button = ""
    if form and any(s.rescue for s in snap.stuck) and snap.steered and snap.routable:
        button = actions(post_form("ci-tick", {"project": name}, "Re-run what can move now", form, css="secondary",
                                   busy="Re-running…"))
    return part("Stuck", items + button)


def stuck_item(name: str, s: Stuck) -> str:
    """One stuck job, a list item's content: where it is, why, and what to do."""
    return (f"{mark('stuck')} {link(pipeline_url(name, s.pipeline.id), s.pipeline.workflow)} · "
            f"<strong>{e(s.job.name)}</strong> on <code>{e(s.pipeline.branch)}</code><div>{e(s.why)}</div>"
            f"<div class=\"note\">{e(s.fix)}{' (CI control re-runs it within a minute)' if s.rescue else ''}</div>")


# ---- one pipeline ----------------------------------------------------------------------------------------------------

def ci_pipeline_page(settings: EngineSettings, name: str, gate: str, view: View, now: float) -> str:
    p = view.pipeline
    said = e(ci_view.verdict(view, gate, now))
    slowest = view.slowest(now)
    if slowest is not None and p.state.finished and len(view.checks()) > 1:
        said += f" The longest was {e(slowest.name)}, {duration(slowest.took(now))}."
    waits = [w for c in view.checks() if (w := c.waited(now)) is not None]
    if waits and view.usual_wait is not None and view.usual_wait.outside(max(waits)):  # longer than it usually strays
        said += f" Jobs waited up to {duration(max(waits))} for a runner."
    body = lede(said) + stage_graph(view)
    for st in view.stages:
        body += part(("◆ " if st.gate else "") + st.name, checks_table(st, now))
    for run in view.suites:
        body += part(f"Test suite: {run.name}", f"<p>{e(run.says)}.</p>"
                     + (f'<p>{mark("degraded", "Note")} {e(run.finding)}</p>' if run.finding else ""))
    if view.skipped:
        body += f'<p class="note">Not run this time: {e(", ".join(c.name for c in view.skipped))}.</p>'
    body += details("Where the time went", timeline(p.jobs or (), now), duration(p.took()))
    plumbing = ", ".join(f"{j.name} ({ui_fmt.duration(j.took(now))})" for j in view.plumbing)
    runners = sorted({j.runner for j in p.jobs or () if j.runner})
    body += mechanics([("Commit", f"<code>{e(p.commit[:12])}</code> · {e(p.title)}"), ("Event", e(p.event)),
                       ("Attempt", e(p.attempt)), ("Plumbing", e(plumbing or "none")),
                       ("Runners", e(", ".join(runners) or "—")),
                       ("On the CI system", link(p.url, "the run", external=True) if p.url else "—")])
    head = partial(ui_frame.page_head, status=ui.pill(STATE_KEY[p.state]))
    return layout(f"{p.workflow} · {p.branch}", "/ci", settings, None, body, head=head, project=name,
                  back=tab_back(name, "ci"))


def stage_graph(view: View) -> str:
    """The run's stages left to right as the one flow picture (`ui.flowchart`): a stage starts a line under its name
    (the gate's with its diamond), each check a box with its state's shape and word."""
    if not view.stages:
        return empty("Nothing ran.")
    number = 0

    def check(c: Any) -> flowgraph.Node:
        nonlocal number
        number += 1
        return flowgraph.Node(f"check-{number}", "script", c.name, number)  # whole: the box's width clamps it

    level = [flowgraph.Node(f"stage-{i}", "stage", ("◆ " if st.gate else "") + st.name,
                            inside=tuple(check(c) for c in st.checks)) for i, st in enumerate(view.stages)]
    states = {f"check-{n}": STATE_KEY[c.state] for n, c in enumerate(view.checks(), 1)}

    def face(node: flowgraph.Node) -> ui.NodeFace:
        return ui.NodeFace(state=states.get(node.id, ""))

    return str(ui.flowchart(level, face, {}, "Stages"))


def checks_table(stage: Any, now: float) -> str:
    rows = []
    for c in stage.checks:
        result = " · ".join(f"{e(v.label)} {state_mark(v.job.state)}" if v.label else state_mark(v.job.state)
                            for v in c.variants)
        took = " · ".join(f"{e(v.label) + ' ' if v.label else ''}{duration(v.job.took(now))}" for v in c.variants)
        usual, slow = ui_fmt.against(c.took(now), c.usual)
        pace = (f'<div class="note">{mark("approaching", "slower than usual")} {e(usual)}</div>' if slow
                else f'<div class="note">{e(usual)}</div>' if usual else "")
        waited = c.waited(now)
        wait = (f'<div class="note">{mark("approaching", "waited")} {duration(waited)} for a runner</div>'
                if waited is not None and c.waited_long(now) else "")
        one = c.variants[0].job if len(c.variants) == 1 else None
        name = link(one.url, c.name, external=True) if one is not None and one.url else e(c.name)
        rows.append([f"<strong>{name}</strong>" + (f'<div class="note">{e(c.proves)}</div>' if c.proves else ""),
                     result, took + pace + wait])
    return table([Col("Check", phone=False), Col("Result"), Col("Took", num=True)], rows)


def timeline(jobs: tuple[Job, ...], now: float) -> str:
    """Each job's wait (dashed) and run (solid) on one time scale, from the pipeline's first ready job
    (`detail.timeline`)."""
    timed = [j for j in jobs if j.created is not None and j.state is not State.SKIPPED]
    if not timed:
        return empty("Nothing ran.")
    start = min(j.created for j in timed if j.created is not None)
    end = max((j.finished or now) for j in timed)
    total = max(1.0, end - start)
    rows = []
    for j in sorted(timed, key=lambda x: (x.created or 0.0, x.name)):
        created = j.created or start
        began = j.started if j.started is not None else (now if j.state is State.QUEUED else created)
        stop = j.finished or now
        queued, started, ended = ((v - start) / total for v in (created, began, stop))
        waited = j.waited(now)
        rows.append(ui_detail.Bar(j.name, queued, started, ended, ui_fmt.duration(j.took(now)),
                                  ui_fmt.duration(waited) if waited and began - created >= 1 else ""))
    return f'<p class="note">{e(TIMELINE_INFO)}</p>{ui_detail.timeline(rows)}'


# ---- the change ------------------------------------------------------------------------------------------------------

def confirm_ci_use(settings: EngineSettings, name: str, snap: Snapshot | None, order: str, form: str) -> str:
    back = ci_url(name)
    if order == "default":
        what = "back to the order in <code>.factory.toml</code>"
    else:
        what = "<strong>" + " → ".join(e(t) for t in order.split(",")) + "</strong>"
    costs = ""
    if snap is not None:
        hosted = [t for t, x in snap.targets.items() if x.kind.value == "hosted" and t in order.split(",")]
        if hosted:
            costs = "<p>Runs on the CI system's runners spend its minutes; runs on your own runners spend none.</p>"
    body = (f"<p>Set the order {e(project_label(name))}'s CI tries its targets in to {what}. New runs go to the first healthy one at "
            "once; runs still waiting on a target CI leaves are re-run there within a minute.</p>" + costs)
    return confirm_page(settings, "Change where CI runs?", body, "ci-use", {"project": name, "order": order},
                        "Change the order", form, back)


def confirm_ci_settings(settings: EngineSettings, name: str, rows: list[tuple[str, str, str]], fields: dict[str, str],
                        form: str) -> str:
    """The changes to [ci], before → after, and the one button that opens the PR."""
    tbl = table([Col("", phone=False), Col("Now"), Col("After")],
                [[f"<strong>{e(what)}</strong>", _lines(before), f"<strong>{_lines(after)}</strong>"]
                 for what, before, after in rows])
    body = (f"<p><strong>{e(project_label(name))}</strong> · <code>.factory.toml</code> [ci]</p>{tbl}"
            "<p class=\"note\">This opens one PR that changes only the [ci] table (and the router workflow when its "
            "fallback changes). Runs read the default branch, so it applies once you merge it.</p>")
    title = "Open a PR for this change?" if len(rows) == 1 else f"Open a PR for these {len(rows)} changes?"
    return confirm_page(settings, title, body, "ci-settings", {"project": name, **fields}, "Open the PR", form,
                        ci_url(name) + "#settings")


def _lines(text: str) -> str:
    return "<br>".join(e(x) for x in text.splitlines()) or "—"


def ci_notice(done: str, snap: Snapshot | None, workflow: str = "") -> str:
    """What the change did, read back from the CI system after the redirect (never echoed from the form); a settings
    change from its run (`workflow`)."""
    if done == "ci-settings":
        return change_started(workflow=workflow)
    if snap is None or done not in ("ci-use", "ci-tick"):
        return ""
    where = f"CI runs on {snap.current or 'no target yet'}; order {' → '.join(snap.order)}"
    if done == "ci-use":
        return notice("active", "Order set", where)
    return notice("active", "Checked", f"{where}; {len(snap.stuck)} stuck")

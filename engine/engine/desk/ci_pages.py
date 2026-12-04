"""The Desk's CI pages (docs/factory-ci.md, "On the Desk"): every project's CI, one project's CI with the order its
targets are tried in, and one pipeline as named stages with its checks, what each proves and how long it took against
its usual (sfactory/ci/view.py).

Built from the design system's parts (sfactory/ui) like every page: the finding first, the meaning in tables, the
mechanics (commits, events, attempts, runners, labels) folded away. Every state is a word and a shape; the time bars
are SVG drawn with attributes, not inline styles (the desk's CSP allows none).
"""

from __future__ import annotations

from itertools import permutations
from typing import Any, TypeAlias
from urllib.parse import urlencode

from engine.desk.kept import Read
from engine.desk.pages import (Col, actions, ago, confirm_button, confirm_page, details, e, empty, info, layout, lede,
                               link, mark, mechanics, notice, part, plural, post_form, table)
from engine.factory import ci_model, ci_view, ci_words, ui_fmt
from engine.settings import EngineSettings

State = ci_model.State
# sfactory's types (standard library, outside this package's type check) as the pages see them
Job: TypeAlias = Any
Pipeline: TypeAlias = Any
Snapshot: TypeAlias = Any
Stuck: TypeAlias = Any
View: TypeAlias = Any
STATE_KEY = ci_words.STATE_KEY
SHOWN = 12  # pipelines on a project's page
ALL_SHOWN = 20  # across projects
PIPELINES_INFO = ("The newest runs across projects. Each row is one workflow run on one commit; the shapes are its "
                  "stages left to right, ◆ the gate merge and deploy wait for. Plumbing (the router, a retry) is left "
                  "out.")
TIMELINE_INFO = "From the first job ready to the last one done. Dotted: waiting for a free runner. Solid: running."


def project_url(name: str) -> str:
    return "/ci/project?" + urlencode({"repo": name})


def pipeline_url(name: str, pid: str) -> str:
    return "/ci/pipeline?" + urlencode({"repo": name, "id": pid})


def state_mark(state: Any, word: str | None = None) -> str:
    return mark(STATE_KEY[state], word)


def duration(seconds: float | None) -> str:
    return e(ui_fmt.duration(seconds))


def mini(view: View | None) -> str:
    """The run's stages as a row of shapes, the gate as ◆ (read aloud as words)."""
    if view is None:
        return '<span class="note">—</span>'
    said = ", ".join(f"{'gate' if s.gate else s.name}: {STATE_KEY[s.state]}" for s in view.stages)
    dots = "".join(f'<span class="ms{" gate" if s.gate else ""}" data-state="{STATE_KEY[s.state]}" title="{e(s.name)}">'
                   f'{"◆" if s.gate else ""}{e(ci_words.words.status(STATE_KEY[s.state]).glyph)}</span>'
                   for s in view.stages)
    return f'<span class="mini" role="img" aria-label="{e(said or "no stage ran")}">{dots}</span>'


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
    # the newest run that ran: a workflow that skips by design (a retry on green) says nothing about main
    main = next((p for p in snap.pipelines if p.branch in ("main", "master") and p.state is not State.SKIPPED), None)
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

def ci_page(settings: EngineSettings, rows: list[tuple[str, Read[Snapshot]]], now: float) -> str:
    """Every project's CI: where it runs and why, its order, what is stuck; then the newest runs across them."""
    projects, pipes, healthy, stuck = [], [], 0, 0
    for name, read in rows:
        snap = read.value
        if snap is None:
            projects.append([link(project_url(name), name), mark("unknown") + f' <span class="note">'
                             f'{e(read.error or "not read yet")}</span>', "", "", ""])
            continue
        stale = f' <span class="note">(last read {e(ago(read.age()))}: {e(read.error)})</span>' if read.error else ""
        h = snap.health.get(snap.current)
        healthy += bool(h and h.ok)
        stuck += len(snap.stuck)
        order = " → ".join(e(t) for t in snap.order) + (' <span class="note">(live)</span>'
                                                         if snap.order_source == "live" else "")
        projects.append([link(project_url(name), name) + stale,
                         target_word(snap, snap.current) + " " + (health_mark(snap, snap.current) if h else ""),
                         order + ("" if snap.steered else ' <span class="note">shown only: no [ci]</span>'),
                         mark("stuck", f"{len(snap.stuck)} stuck") if snap.stuck else mark("passed", "None"),
                         str(len([r for r in snap.runners if r.online]))])
        pipes += [(name, snap, p) for p in shown(snap)]
    pipes.sort(key=lambda x: x[2].created or 0.0, reverse=True)
    said = (f"{plural(len(rows), 'project')}, CI on a healthy target for {healthy}; "
            + (f"{plural(stuck, 'job')} stuck." if stuck else "nothing is stuck."))
    body = lede(e(said)) + table([Col("Project", phone=False), Col("Runs on"), Col("Order"), Col("Stuck"),
                                  Col("Own runners online", num=True)], projects)
    body += part("Runs", pipelines_table(pipes[:ALL_SHOWN], now, with_project=True), info(PIPELINES_INFO))
    return layout("CI", "/ci", settings, None, body)


def pipelines_table(rows: list[tuple[str, Snapshot, Pipeline]], now: float, with_project: bool = False) -> str:
    out = []
    for name, snap, p in rows:
        cells = [link(project_url(name), name)] if with_project else []
        cells += [state_mark(p.state), f'{link(pipeline_url(name, p.id), p.workflow)}<div class="note">'
                  f'{e(p.title[:80])}</div>', f"<code>{e(p.branch[:40])}</code>", mini(snap.views.get(p.id)),
                  duration(p.took()), e(ago(now - p.created) if p.created else "—")]
        out.append(cells)
    cols = [Col("Project", phone=False)] if with_project else []
    cols += [Col("Result"), Col("Workflow", phone=False), Col("Branch"), Col("Stages"), Col("Took", num=True),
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


def ci_project_page(settings: EngineSettings, name: str, read: Read[Snapshot], form: str, note: str,
                    now: float) -> str:
    crumbs = f'<p class="crumbs">{link("/ci", "CI")} ›</p>'
    snap = read.value
    if snap is None:
        body = f'<p class="alert">{mark("unknown")} {e(read.error or "not read yet")}</p>'
        return layout(f"{name} · CI", "/ci", settings, None, body, crumbs)
    stale = (f'<p class="alert">{mark("unknown", "Not current")} the last read failed {e(ago(read.age()))}: '
             f"{e(read.error)}</p>" if read.error else "")
    note_line = f'<p class="alert">{mark("unknown", "Note")} {e(snap.error)}</p>' if snap.error else ""
    body = note + stale + note_line + lede(finding(snap))
    body += targets_section(snap, name, form)
    if snap.stuck:
        body += stuck_section(snap, name, form)
    body += part("Runs", pipelines_table([(name, snap, p) for p in shown(snap)[:SHOWN]], now))
    if snap.runners:
        body += part("Own runners", table(
            [Col("Runner", phone=False), Col("State"), Col("Now"), Col("Labels")],
            [[f"<code>{e(r.name)}</code>", mark("passed", "Online") if r.online else mark("stuck", "Offline"),
              "busy" if r.busy else "idle", f'<span class="note">{e(", ".join(r.labels))}</span>'] for r in snap.runners]))
    if snap.moves:
        items = "".join(f"<li><span class=\"note\">{e(m.get('at', ''))} · {e(m.get('who', ''))}</span> "
                        f"{e(ci_words.move_words(m))}</li>" for m in snap.moves)
        body += part("Changes", f'<ul class="plain">{items}</ul>')
    body += mechanics([("CI system", e(snap.provider)),
                       ("Gate", e(snap.gate) if snap.gate else "none named ([ci] gate)"),
                       ("Order from", "the Desk (live)" if snap.order_source == "live" else ".factory.toml")])
    return layout(f"{name} · CI", "/ci", settings, None, body, crumbs)


def targets_section(snap: Snapshot, name: str, form: str) -> str:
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
               "re-run. CI control checks every minute.")
    choose = ""
    if not snap.steered:
        choose = empty("This project has no <code>[ci]</code> in <code>.factory.toml</code>: its CI is shown, not "
                       "moved. Add <code>[ci]</code> with its targets and order (docs/factory-ci.md), then "
                       "<code>factory ci init</code>.")
    elif not snap.routable:
        problems = "".join(f"<li>{e(p)}</li>" for p in snap.problems)
        cant = mark("stuck", "Can't move")
        choose = (f'<p class="alert">{cant} Its jobs don&#39;t take their runner from the router, so changing the '
                  f'order would change nothing yet:</p><ul class="plain">{problems}</ul>')
    elif form:
        buttons = []
        for order in orders(list(snap.targets)):
            label = " → ".join(order) + (" only" if len(order) == 1 and len(snap.targets) > 1 else "")
            if order == snap.order:
                buttons.append(f'<span class="chosen">{mark("current", label)}</span>')
            else:
                buttons.append(confirm_button("ci-use", {"repo": name, "order": ",".join(order)}, label, quiet=True))
        if snap.order_source == "live":
            buttons.append(confirm_button("ci-use", {"repo": name, "order": "default"},
                                          "Back to .factory.toml's order", quiet=True))
        choose = (f'<h3>The order {why}</h3>{actions("", *buttons)}'
                  '<p class="note">Also <code>factory ci use pool,hosted</code> in the project\'s checkout.</p>')
    tbl = table([Col("Target", phone=False), Col("Order"), Col("Health")], rows)
    return part("Where CI runs", tbl + choose)


def stuck_section(snap: Snapshot, name: str, form: str) -> str:
    items = "".join(stuck_item(name, s) for s in snap.stuck)
    button = ""
    if form and any(s.rescue for s in snap.stuck) and snap.steered and snap.routable:
        button = actions(post_form("ci-tick", {"repo": name}, "Re-run what can move now", form, css="secondary",
                                   busy="Re-running…"))
    return part("Stuck", f'<ul class="plain needs">{items}</ul>{button}')


def stuck_item(name: str, s: Stuck) -> str:
    return (f"<li>{mark('stuck')} {link(pipeline_url(name, s.pipeline.id), s.pipeline.workflow)} · "
            f"<strong>{e(s.job.name)}</strong> on <code>{e(s.pipeline.branch)}</code><div>{e(s.why)}</div>"
            f"<div class=\"note\">{e(s.fix)}{' (CI control re-runs it within a minute)' if s.rescue else ''}</div></li>")


# ---- one pipeline ----------------------------------------------------------------------------------------------------

def ci_pipeline_page(settings: EngineSettings, name: str, gate: str, view: View, now: float) -> str:
    p = view.pipeline
    crumbs = f'<p class="crumbs">{link("/ci", "CI")} › {link(project_url(name), name)} ›</p>'
    said = e(ci_view.verdict(view, gate, now))
    slowest = view.slowest(now)
    if slowest is not None and p.state.finished and len(view.checks()) > 1:
        said += f" The longest was {e(slowest.name)}, {duration(slowest.took(now))}."
    waits = [w for c in view.checks() if (w := c.waited(now)) is not None]
    if waits and max(waits) >= ci_view.WAIT_SAID:
        said += f" Jobs waited up to {duration(max(waits))} for a runner."
    body = lede(f"{state_mark(p.state)} {said}") + f'<p>{mini(view)}</p>'
    for st in view.stages:
        body += part(("◆ " if st.gate else "") + st.name, checks_table(st, now))
    if view.skipped:
        body += f'<p class="note">Not run this time: {e(", ".join(c.name for c in view.skipped))}.</p>'
    body += details("Where the time went", timeline(p.jobs or (), now), duration(p.took()))
    plumbing = ", ".join(f"{j.name} ({ui_fmt.duration(j.took(now))})" for j in view.plumbing)
    runners = sorted({j.runner for j in p.jobs or () if j.runner})
    body += mechanics([("Commit", f"<code>{e(p.commit[:12])}</code> · {e(p.title)}"), ("Event", e(p.event)),
                       ("Attempt", e(p.attempt)), ("Plumbing", e(plumbing or "none")),
                       ("Runners", e(", ".join(runners) or "—")),
                       ("On the CI system", link(p.url, "the run", external=True) if p.url else "—")])
    return layout(f"{p.workflow} · {p.branch}", "/ci", settings, None, body, crumbs)


def checks_table(stage: Any, now: float) -> str:
    rows = []
    for c in stage.checks:
        result = " ".join(
            (f'<span class="variant">{e(v.label)} {mark(STATE_KEY[v.job.state])}</span>' if v.label
             else state_mark(v.job.state)) for v in c.variants)
        took = " · ".join(f"{e(v.label) + ' ' if v.label else ''}{duration(v.job.took(now))}" for v in c.variants)
        usual, slow = ui_fmt.against(c.took(now), c.usual)
        pace = (f'<div class="note">{mark("approaching", "slower than usual")} {e(usual)}</div>' if slow
                else f'<div class="note">{e(usual)}</div>' if usual else "")
        waited = c.waited(now)
        wait = (f'<div class="note">{mark("approaching", "waited")} {duration(waited)} for a runner</div>'
                if waited is not None and waited >= ci_view.WAIT_FLAGGED else "")
        one = c.variants[0].job if len(c.variants) == 1 else None
        name = link(one.url, c.name, external=True) if one is not None and one.url else e(c.name)
        rows.append([f"<strong>{name}</strong>" + (f'<div class="note">{e(c.proves)}</div>' if c.proves else ""),
                     result, took + pace + wait])
    return table([Col("Check", phone=False), Col("Result"), Col("Took", num=True)], rows)


def timeline(jobs: tuple[Job, ...], now: float) -> str:
    """Each job's wait (dotted) and run (solid) on one time scale, from the pipeline's first ready job."""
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
        x0, x1, x2 = ((v - start) / total * 1000 for v in (created, began, stop))
        wait = (f'<line class="wait" x1="{x0:.1f}" y1="7" x2="{max(x0, x1):.1f}" y2="7"/>' if x1 - x0 > 1 else "")
        run = (f'<rect class="run" x="{x1:.1f}" y="2" width="{max(2.0, x2 - x1):.1f}" height="10" rx="2"/>'
               if j.started is not None else "")
        rows.append(f'<div class="trow"><span class="tname">{e(j.name)}</span><svg viewBox="0 0 1000 14" '
                    f'preserveAspectRatio="none" role="img" aria-label="waited {duration(j.waited(now))}, took '
                    f'{duration(j.took(now))}"><rect class="track" x="0" y="2" width="1000" height="10" rx="2"/>{wait}'
                    f'{run}</svg><span class="note num">{duration((j.waited(now) or 0) + (j.took(now) or 0))}</span>'
                    "</div>")
    return f'<p class="note">{e(TIMELINE_INFO)}</p><div class="timeline">{"".join(rows)}</div>'


# ---- the change ------------------------------------------------------------------------------------------------------

def confirm_ci_use(settings: EngineSettings, name: str, snap: Snapshot | None, order: str, form: str) -> str:
    back = project_url(name)
    if order == "default":
        what = "back to the order in <code>.factory.toml</code>"
    else:
        what = "<strong>" + " → ".join(e(t) for t in order.split(",")) + "</strong>"
    costs = ""
    if snap is not None:
        hosted = [t for t, x in snap.targets.items() if x.kind.value == "hosted" and t in order.split(",")]
        if hosted:
            costs = "<p>Runs on the CI system's runners spend its minutes; runs on your own runners spend none.</p>"
    body = (f"<p>Set the order {e(name)}'s CI tries its targets in to {what}. New runs go to the first healthy one at "
            "once; runs still waiting on a target CI leaves are re-run there within a minute.</p>" + costs)
    return confirm_page(settings, "Change where CI runs?", body, "ci-use", {"repo": name, "order": order},
                        "Change the order", form, back)


def ci_notice(done: str, snap: Snapshot | None) -> str:
    """What the change did, read back from the CI system after the redirect (never echoed from the form)."""
    if snap is None or done not in ("ci-use", "ci-tick"):
        return ""
    where = f"CI runs on {snap.current or 'no target yet'}; order {' → '.join(snap.order)}"
    if done == "ci-use":
        return notice("active", "Order set", where)
    return notice("active", "Checked", f"{where}; {len(snap.stuck)} stuck")

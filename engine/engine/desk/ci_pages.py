"""The Desk's CI pages (docs/designs/ci.md, "On the Desk"): every project's CI, one project's CI with the order its
targets are tried in, and one pipeline drawn as stages left to right with the gate as its own shape.

Pure, like pages.py: HTML strings from what the server read. Every state is a word and a shape (status.mark); the
pipeline's time bars are SVG drawn with attributes, not inline styles (the desk's CSP allows none).
"""

from __future__ import annotations

from itertools import permutations
from typing import Any, TypeAlias
from urllib.parse import urlencode

from engine.desk.kept import Read
from engine.desk.pages import (actions, ago, confirm_button, confirm_page, e, facts, info, layout, link, mark,
                               notice, post_form)
from engine.factory import ci_graph, ci_model, ci_words
from engine.settings import EngineSettings

State = ci_model.State
# sfactory's types (standard library, outside this package's type check) as the pages see them
Job: TypeAlias = Any
Pipeline: TypeAlias = Any
Snapshot: TypeAlias = Any
Stuck: TypeAlias = Any
STATE_KEY = ci_words.STATE_KEY
SHOWN = 12  # pipelines on a project's page
ALL_SHOWN = 20  # across projects
PIPELINES_INFO = ("The newest runs across projects. Each row is one workflow run on one commit; the shapes are its "
                  "stages left to right, ◆ the gate merge and deploy wait for.")
STAGES_INFO = ("Jobs that became ready together form a stage; a stage starts when the jobs it needs have finished. ◆ "
               "marks the gate: the job merge and deploy wait for.")
TIMELINE_INFO = "From the first job ready to the last one done. Dotted: waiting for a free runner. Solid: running."
KIND_WORDS = {"pool": "your own runners", "hosted": "the CI system's runners"}


def project_url(name: str) -> str:
    return "/ci/project?" + urlencode({"repo": name})


def pipeline_url(name: str, pid: str) -> str:
    return "/ci/pipeline?" + urlencode({"repo": name, "id": pid})


def state_mark(state: Any, word: str | None = None) -> str:
    return mark(STATE_KEY[state], word)


def span(seconds: float | None) -> str:
    return str(ci_words.span(seconds))


def mini(p: Pipeline, gate: str) -> str:
    """The pipeline's stages as a row of shapes, the gate as ◆ (its words: the label read aloud and the row's state)."""
    if p.jobs is None:
        return '<span class="note">—</span>'
    stages = ci_graph.stages(p.jobs, gate)
    said = ", ".join(("gate " if s.gate else "") + STATE_KEY[s.state] for s in stages)
    dots = "".join(f'<span class="ms{" gate" if s.gate else ""}" data-state="{STATE_KEY[s.state]}">'
                   f'{"◆" if s.gate else ""}{e(ci_words.words.status(STATE_KEY[s.state]).glyph)}</span>'
                   for s in stages)
    return f'<span class="mini" role="img" aria-label="{len(stages)} stages: {e(said)}">{dots}</span>'


def target_word(snap: Snapshot, name: str) -> str:
    t = snap.targets.get(name)
    if t is None:
        return e(name or "not set")
    return f"<strong>{e(name)}</strong> <span class=\"note\">{e(KIND_WORDS.get(t.kind.value, t.kind.value))}</span>"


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
    stuck = (f" {len(snap.stuck)} job{'s are' if len(snap.stuck) != 1 else ' is'} stuck." if snap.stuck
             else " Nothing is stuck.")
    last = f" The latest run on {e(main.branch)} {STATE_KEY[main.state]}." if main else ""
    return f"{where}{health}.{stuck}{last}"


# ---- every project ---------------------------------------------------------------------------------------------------

def ci_page(settings: EngineSettings, rows: list[tuple[str, Read[Snapshot]]], now: float) -> str:
    """Every project's CI: where it runs and why, its order, what is stuck; then the newest pipelines across them."""
    table, pipes = [], []
    for name, read in rows:
        snap = read.value
        if snap is None:
            table.append(f"<tr><td>{link(project_url(name), name)}</td><td colspan=\"5\">{mark('unknown')} "
                         f'<span class="note">{e(read.error or "not read yet")}</span></td></tr>')
            continue
        stale = f' <span class="note">(last read {e(ago(read.age()))}: {e(read.error)})</span>' if read.error else ""
        h = snap.health.get(snap.current)
        health = "" if h is None else (mark("passed", "Healthy") if h.ok else mark("stuck", "Down"))
        stuck = mark("stuck", f"{len(snap.stuck)} stuck") if snap.stuck else mark("passed", "None")
        order = " → ".join(snap.order) + (" <span class=\"note\">(live)</span>" if snap.order_source == "live" else "")
        steer = "" if snap.steered else ' <span class="note">shown only: no [ci]</span>'
        table.append(f"<tr><td>{link(project_url(name), name)}{stale}</td><td>{target_word(snap, snap.current)} "
                     f"{health}</td><td>{order}{steer}</td><td>{stuck}</td>"
                     f"<td>{len([r for r in snap.runners if r.online])} online</td></tr>")
        pipes += [(name, snap, p) for p in snap.pipelines]
    pipes.sort(key=lambda x: x[2].created or 0.0, reverse=True)
    body = ('<section><div class="scroll"><table><thead><tr><th>Project</th><th>Runs on</th><th>Order</th>'
            f'<th>Stuck</th><th>Own runners</th></tr></thead><tbody>{"".join(table)}</tbody></table></div></section>')
    body += (f"<section><h2>Pipelines {info(PIPELINES_INFO)}</h2>"
             + pipelines_table(pipes[:ALL_SHOWN], now, with_project=True) + "</section>")
    return layout("CI", "/ci", settings, None, body)


def pipelines_table(rows: list[tuple[str, Snapshot, Pipeline]], now: float, with_project: bool = False) -> str:
    if not rows:
        return '<p class="note">No runs yet.</p>'
    head = "<th>Project</th>" if with_project else ""
    out = []
    for name, snap, p in rows:
        proj = f"<td>{link(project_url(name), name)}</td>" if with_project else ""
        out.append(f"<tr>{proj}<td>{state_mark(p.state)}</td><td>{link(pipeline_url(name, p.id), p.workflow)}"
                   f'<div class="note">{e(p.title[:80])}</div></td><td><code>{e(p.branch[:40])}</code>'
                   f'<div class="note"><code>{e(p.commit[:7])}</code> · {e(p.event)}</div></td>'
                   f"<td>{mini(p, snap.gate)}</td><td class=\"num\">{e(span(p.took()))}</td>"
                   f"<td>{e(ago(now - p.created) if p.created else '—')}</td></tr>")
    return (f'<div class="scroll"><table class="pipes"><thead><tr>{head}<th>State</th><th>Workflow</th><th>Branch</th>'
            f'<th>Stages</th><th>Took</th><th>Started</th></tr></thead><tbody>{"".join(out)}</tbody></table></div>')


# ---- one project -----------------------------------------------------------------------------------------------------

def orders(targets: list[str]) -> list[tuple[str, ...]]:
    """Every order of the project's targets worth offering: each target alone and every arrangement of all of them
    (three targets: 9; more: each alone and the file's order — the CLI takes any)."""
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
    body = note + stale + note_line + f'<p class="finding">{finding(snap)}</p>'
    body += facts([
        ("Runs on", target_word(snap, snap.current)),
        ("Order", " → ".join(e(t) for t in snap.order) + f' <span class="note">from '
                  f'{"the Desk (live)" if snap.order_source == "live" else ".factory.toml"}</span>'),
        ("CI system", e(snap.provider)),
        ("Gate", e(snap.gate) if snap.gate else '<span class="note">none named ([ci] gate)</span>'),
    ])
    body += targets_section(snap, name, form)
    if snap.stuck:
        body += stuck_section(snap, name, form)
    if snap.runners:
        rows = "".join(f"<tr><td><code>{e(r.name)}</code></td><td>"
                       f"{mark('passed', 'Online') if r.online else mark('stuck', 'Offline')}</td>"
                       f"<td>{'busy' if r.busy else 'idle'}</td><td class=\"note\">{e(', '.join(r.labels))}</td></tr>"
                       for r in snap.runners)
        body += (f'<section><h2>Own runners</h2><div class="scroll"><table><thead><tr><th>Runner</th><th>State</th>'
                 f"<th>Now</th><th>Labels</th></tr></thead><tbody>{rows}</tbody></table></div></section>")
    body += ("<section><h2>Pipelines</h2>"
             + pipelines_table([(name, snap, p) for p in snap.pipelines[:SHOWN]], now) + "</section>")
    if snap.moves:
        items = "".join(f"<li><span class=\"note\">{e(m.get('at', ''))} · {e(m.get('who', ''))}</span> "
                        f"{e(ci_words.move_words(m))}</li>" for m in snap.moves)
        body += f'<section><h2>Changes</h2><ul class="plain">{items}</ul></section>'
    return layout(f"{name} · CI", "/ci", settings, None, body, crumbs)


def targets_section(snap: Snapshot, name: str, form: str) -> str:
    rows = []
    for tname, t in snap.targets.items():
        labels = t.label or " / ".join(dict.fromkeys(t.light + t.heavy))
        place = f"#{snap.order.index(tname) + 1}" if tname in snap.order else "not in the order"
        here = " " + mark("current", "In use") if tname == snap.current else ""
        rows.append(f"<tr><td><strong>{e(tname)}</strong>{here}<div class=\"note\">"
                    f"{e(KIND_WORDS.get(t.kind.value, t.kind.value))} · <code>{e(labels)}</code></div></td>"
                    f"<td>{e(place)}</td><td>{health_mark(snap, tname)}</td></tr>")
    table = ('<div class="scroll"><table><thead><tr><th>Target</th><th>Order</th><th>Health</th></tr></thead>'
             f'<tbody>{"".join(rows)}</tbody></table></div>')
    why = info("CI runs on the first healthy target in the order. When the target in use goes down, it keeps CI for "
               "the fail-over time (a pool rebuilding, a blip), then the next healthy one takes over; when an earlier "
               "target is healthy again, CI moves back at once. Runs left waiting on a target CI moved away from are "
               "re-run. CI control checks every minute.")
    choose = ""
    if not snap.steered:
        choose = ('<p class="note">This project has no <code>[ci]</code> in <code>.factory.toml</code>: its CI is '
                  "shown, not moved. Add <code>[ci]</code> with its targets and order (docs/factory-ci.md), then "
                  "<code>factory ci init</code>.</p>")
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
        choose = (f'<h3>Where CI runs: the order {why}</h3>{actions(*buttons)}'
                  '<p class="note">Also <code>factory ci use pool,hosted</code> in the project\'s checkout.</p>')
    return f"<section><h2>Targets</h2>{table}{choose}</section>"


def stuck_section(snap: Snapshot, name: str, form: str) -> str:
    items = "".join(stuck_item(name, s) for s in snap.stuck)
    button = ""
    if form and any(s.rescue for s in snap.stuck) and snap.steered and snap.routable:
        button = actions(post_form("ci-tick", {"repo": name}, "Re-run what can move now", form, css="secondary",
                                   busy="Re-running…"))
    return f'<section><h2>{mark("stuck", "Stuck")}</h2><ul class="plain needs">{items}</ul>{button}</section>'


def stuck_item(name: str, s: Stuck) -> str:
    return (f"<li>{link(pipeline_url(name, s.pipeline.id), s.pipeline.workflow)} · <strong>{e(s.job.name)}</strong> "
            f"on <code>{e(s.pipeline.branch)}</code><div>{e(s.why)}</div><div class=\"note\">{e(s.fix)}"
            f"{' (CI control re-runs it within a minute)' if s.rescue else ''}</div></li>")


# ---- one pipeline ----------------------------------------------------------------------------------------------------

def where(job: Job, snap_targets: dict[str, Any]) -> str:
    return str(ci_words.where(job, snap_targets))


def ci_pipeline_page(settings: EngineSettings, name: str, targets: dict[str, Any], gate: str, p: Pipeline,
                     now: float) -> str:
    crumbs = f'<p class="crumbs">{link("/ci", "CI")} › {link(project_url(name), name)} ›</p>'
    jobs = p.jobs or ()
    stages = ci_graph.stages(jobs, gate)
    slow = ci_graph.waited_most(jobs, now)
    lead = (f"{e(p.workflow)} on <code>{e(p.branch)}</code> {state_mark(p.state)} in {e(span(p.took()))}"
            + (f". {e(slow.name)} waited {e(span(slow.waited(now)))} for a runner." if slow else "."))
    body = f'<p class="finding">{lead}</p>'
    body += facts([("Commit", f"<code>{e(p.commit[:12])}</code> · {e(p.title)}"), ("Event", e(p.event)),
                   ("Attempt", e(p.attempt)), ("On GitHub", link(p.url, "the run", external=True) if p.url else "—")])
    cols = []
    for i, st in enumerate(stages):
        cards = "".join(job_card(j, targets, now) for j in st.jobs)
        head = "Gate" if st.gate else f"Stage {sum(1 for s in stages[:i + 1] if not s.gate)}"
        cols.append(f'<div class="pstage{" pgate" if st.gate else ""}"><h3>{e(head)}</h3>{cards}</div>')
    graph = '<div class="pconn" aria-hidden="true">→</div>'.join(cols)
    body += (f'<section><h2>Stages {info(STAGES_INFO)}</h2>'
             f'<div class="scroll"><div class="pgraph">{graph}</div></div></section>')
    body += timeline(jobs, now)
    return layout(f"{p.workflow} · {p.branch}", "/ci", settings, None, body, crumbs)


def job_card(j: Job, targets: dict[str, Any], now: float) -> str:
    waited = j.waited(now)
    meta = [f"took {span(j.took(now))}"] if j.took(now) is not None else []
    if waited is not None and waited >= 1:
        meta.append(f"waited {span(waited)}")
    ran = where(j, targets)
    title = link(j.url, j.name, external=True) if j.url else e(j.name)
    refused = f'<div class="note">refused: {e(j.refused)}</div>' if j.refused else ""
    return (f'<div class="pjob" data-state="{STATE_KEY[j.state]}"><div class="row">{state_mark(j.state)}</div>'
            f'<div class="pname">{title}</div><div class="note">{e(" · ".join(meta))}</div>'
            f'<div class="note"><code>{e(ran)}</code></div>{refused}</div>')


def timeline(jobs: tuple[Job, ...], now: float) -> str:
    """Each job's wait (dotted) and run (solid) on one time scale, from the pipeline's first ready job."""
    timed = [j for j in jobs if j.created is not None and j.state is not State.SKIPPED]
    if not timed:
        return ""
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
                    f'preserveAspectRatio="none" role="img" aria-label="waited {e(span(j.waited(now)))}, took '
                    f'{e(span(j.took(now)))}"><rect class="track" x="0" y="2" width="1000" height="10" rx="2"/>{wait}'
                    f'{run}</svg><span class="note num">{e(span((j.waited(now) or 0) + (j.took(now) or 0)))}</span>'
                    "</div>")
    return (f'<section><h2>Where the time went {info(TIMELINE_INFO)}</h2><div class="timeline">{"".join(rows)}</div>'
            "</section>")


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

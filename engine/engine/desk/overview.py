"""The Overview: the command center (docs/designs/desk.md, "The Overview").

It answers six questions in a few seconds: is anything broken or waiting on the principal, is the engine healthy, what
ran in the last 24 hours, what it cost, where each project stands, and what is next. Every part opens the page that
owns its detail; what isn't built yet is a placeholder that says so and names its backlog item, never a figure.

Pure, like every page module: the server reads (`Reads`), this renders. Built from the design system (sfactory/ui):
the finding, the vitals strip, windows (`tiles`), placeholders (`planned`), tables.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

from engine import ops, readings, schedules
from engine.factory import targets as factory_targets
from engine.desk import pages
from engine.desk.pages import (Col, actions, anchor, as_of, ci_mark, confirm_button, e, empty, flow_url, inbox_html,
                               info, layout, lede, link, live_region, mark, part, plural, post_form, prs_html, shown,
                               table, usd, when)
from engine.desk.repos import RepoGitHub
from engine.factory import install, ui, ui_fmt
from engine.readings import Reading
from engine.settings import EngineSettings

WAITING_SHOWN = 3  # decisions answered on the Overview itself; the rest are on the Inbox
RUNS_SHOWN = 4  # the latest runs in the Runs window
COMING_SHOWN = 5  # scheduled runs in Coming up
USUAL_DAYS = 14  # a usual day's spend: the median of this many days before today
DIDNT_FINISH = {"failed", "interrupted", "budget", "timeout"}  # a run's results that call for a look
HEALTH_ORDER = ("down", "unknown", "degraded", "healthy", "unchecked")  # worst first: a product reads as its worst

# What is not built yet, the window it will fill and the backlog item that owns it (the factory's own tasks).
PLANNED = (
    ("Incidents", "What broke in production, what the support agent found and the fix it proposes.", "135",
     "Support"),
    ("Ideas in flight", "Each idea you gave, from your words to shipped: where it stands and what it waits for.", "107",
     "Decision queue"),
    ("Delivery", "Lead time, deploy frequency, change failure rate and time to restore, each against its usual.", "210",
     "Delivery measures"),
)
TOPOLOGY = ("209", "Control, build boxes and Run sidecars")


# The design system's parts, typed for this package (sfactory is checked by its own tests).
def tile(title: str, href: str, body: str, fact: str = "", cls: str = "") -> str:
    return str(ui.tile(title, href, body, fact, cls))


def planned(title: str, fills: str, owner_html: str) -> str:
    return str(ui.planned(title, fills, owner_html))


@dataclass(frozen=True)
class Reads:
    """What the Overview shows, as the server read it for one page."""

    live: pages.Live
    github: dict[str, RepoGitHub] = field(default_factory=dict)  # repo root → main's CI and the factory's PRs
    waiting: list[dict[str, Any]] = field(default_factory=list)  # ops.inbox: decisions, oldest first
    answered_today: int = 0  # decisions answered through ops since midnight
    runs: list[Any] = field(default_factory=list)  # runlog.Run started in the last 48 h, newest first
    costs: Reading[Any] | None = None  # ops.CostsView
    production: Reading[Any] | None = None  # production.Production
    backlog: dict[str, Reading[Any]] = field(default_factory=dict)  # project → its board's counts (None: no tracker)
    machines: list[Any] = field(default_factory=list)  # registry.Machine
    plan: ops.DeployPlan | None = None
    now: float = 0.0  # seconds since the epoch, as the page was read

    @property
    def day(self) -> list[Any]:
        """The runs that started in the last 24 hours."""
        return [r for r in self.runs if _started(r) >= self.now - 86400]

    @property
    def day_before(self) -> list[Any]:
        return [r for r in self.runs if self.now - 2 * 86400 <= _started(r) < self.now - 86400]


def _started(run: Any) -> float:
    return datetime.fromisoformat(run.started).timestamp()


def factory_project(r: Reads) -> str:
    """The factory's own project among the engine's repos (where its backlog items live), or ""."""
    source = install.recorded_source()
    if source is None or r.live.snap is None:
        return ""
    return next((x.project for x in r.live.snap.repos if x.project and install.same_repo(x.entry, source)), "")


def task_link(r: Reads, key: str, name: str) -> str:
    """A backlog item of the factory's own, opened in its Backlog's drawer; plain words when it isn't served here."""
    project = factory_project(r)
    text = f"#{key} {name}"
    if not project:
        return e(text)
    return link("/backlog?" + urlencode({"project": project, "task": key}), text)


# ---- the finding and the vitals -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Problem:
    """Something broken, in Needs you: what it is (HTML, links to its page), why, and what to do (HTML)."""

    key: str  # its status (a word and a shape)
    word: str
    what: str
    why: str = ""
    act: str = ""


def problems(r: Reads, settings: EngineSettings, form: str = "") -> list[Problem]:
    """What is broken now, worst first; read from current state, so it empties when things are fixed."""
    out: list[Problem] = []
    snap = r.live.snap
    if snap is not None:
        for repo in snap.repos:
            if repo.problem is not None:  # a repo the engine can't read: nothing of it runs right
                out.append(Problem("failed", repo.problem.what[0].upper() + repo.problem.what[1:],
                                   f'<strong>{link("/projects#" + anchor(repo.key), repo.label)}</strong>',
                                   e(repo.problem.detail), f"<strong>What to do:</strong> {e(repo.problem.fix)}"))
        for repo in snap.repos:
            gh = r.github.get(repo.root)
            ci = gh.ci.value if gh else None
            if ci is not None and ci.state == "failing":
                failing = ", ".join(ci.failing)
                out.append(Problem("failed", "Main’s CI fails",
                                   f'<strong>{link("/ci/project?" + urlencode({"project": repo.project}), repo.label)}'
                                   '</strong>', e(failing), link(ci.url, "The failing run", external=True)
                                   if ci.url else ""))
    for p in (r.production.value.products if r.production and r.production.value else ()):
        down = [v for v in p.instances if v.health and v.health.value and v.health.value.state == "down"]
        if down:
            where = ", ".join(v.instance.environment for v in down)
            out.append(Problem("stopped", "Down", f'<strong>{link(pages.production_url(p.project), p.label)}</strong>',
                               e(f"{where}: {down[0].health.value.says}" if down[0].health.value.says else where)))
    costs = r.costs.value if r.costs else None
    for m in (costs.meters if costs else ()):
        if m["state"] in ("near", "over"):
            out.append(Problem(pages.METER_KEYS[m["state"]], m["word"], f'<strong>{link("/costs", m["label"])}</strong>',
                               e(f'{m["window"]}: {m["used"]} of {m["limit"]}' + (" · stops runs" if m["hard"]
                                                                                   else ""))))
    if snap is not None:
        for repo in snap.repos:  # a flow's paused schedule: new (run it once by hand first) or after failures
            for fs in repo.flows:
                if not fs.schedule.paused:
                    continue
                new = fs.schedule.note == schedules.NEW_FLOW_NOTE
                act = actions(confirm_button("flow-run", {"project": repo.project, "process": fs.process,
                                                          "schedule": str(fs.index)}, "Run once now…"),
                              post_form("resume", {"schedule": fs.schedule.schedule_id}, "Resume its schedule", form,
                                        css="secondary")) if form else ""
                out.append(Problem("paused", "Waits for a first run by hand" if new else "Schedule paused",
                                   f'<strong>{link(flow_url(repo.project, fs.process), f"{repo.label} · {fs.process}")}'
                                   '</strong>', e("Its schedule starts once the flow has run once and you resume it."
                                                  if new else f"Its note: {fs.schedule.note or 'none'}"), act))
    return out


def run_counts(runs: list[Any]) -> tuple[int, int, int]:
    """(runs, how many didn't finish well, how many are still open)."""
    return (len(runs), sum(1 for x in runs if x.ended and x.result in DIDNT_FINISH),
            sum(1 for x in runs if not x.ended))


def spend_usual(costs: Any) -> float | None:
    """A usual day's spend: the median of the USUAL_DAYS days before today (none from fewer than three)."""
    before = [float(v) for _, v in costs.by_day[:-1]][-USUAL_DAYS:]
    usual = ui_fmt.usual(before)
    return float(usual) if usual is not None else None


def finding(r: Reads, settings: EngineSettings, broken: list[Problem]) -> str:
    """The first sentence: what waits for the principal, what is broken, the runs, the spend, the switch."""
    said = [f"{plural(len(r.waiting), 'decision')} {'waits' if len(r.waiting) == 1 else 'wait'} for you."
            if r.waiting else "Nothing waits for you."]
    failing = [p for p in broken if p.key != "paused"]
    paused = len(broken) - len(failing)
    if failing:
        said.append(f"{plural(len(failing), 'thing')} {'is' if len(failing) == 1 else 'are'} broken (below).")
    else:
        said.append("Nothing is broken.")
    if paused:
        said.append(f"{plural(paused, 'schedule')} {'is' if paused == 1 else 'are'} paused.")
    n, bad, open_ = run_counts(r.day)
    if n:
        tail = (f", {bad} didn’t finish" if bad else "") + (f", {open_} still open" if open_ else "")
        said.append(f"{plural(n, 'run')} in the last 24 h{tail}.")
    else:
        said.append("No run in the last 24 h.")
    costs = r.costs.value if r.costs else None
    if costs is not None:
        usual = spend_usual(costs)
        said.append(f"{usd(costs.today)} spent today" + (f"; a usual day is {usd(usual)}." if usual is not None
                                                          else "."))
    said.append("Unattended runs are on." if settings.unattended else "Unattended runs are off.")
    return " ".join(said)


def vitals(r: Reads, settings: EngineSettings, broken: list[Problem], form: str = "") -> str:
    """The headline figures, each against what it is compared to, each label opening its page."""
    oldest = pages.since_words(r.waiting[0].get("since")) if r.waiting else ""
    waiting = (str(len(r.waiting)), f"asked {e(oldest)}" if r.waiting
               else f"{plural(r.answered_today, 'answer')} today" if r.answered_today else "nothing to answer")
    failing = [p for p in broken if p.key != "paused"]
    needs = (str(len(broken)), e(ui_fmt.clip(", ".join(p.word.lower() for p in failing or broken), 40))
             if broken else "nothing broken")
    n, bad, open_ = run_counts(r.day)
    before = len(r.day_before)
    runs = (f"{n}" + (f' <span class="note">· {bad} didn’t finish</span>' if bad else ""),
            f"{before} the 24 h before" + (f"; {open_} still open" if open_ else ""))
    costs = r.costs.value if r.costs else None
    if costs is None:
        spend = ((mark("unknown", "Couldn’t read"), e(r.costs.error)) if r.costs and r.costs.error
                 else (mark("queued", "Reading…"), "the first read is under way"))
    else:
        usual = spend_usual(costs)
        spend = (usd(costs.today), f"a usual day: {usd(usual)}" if usual is not None else "no usual yet")
    key, word, _ = pages.health(r.live)
    build = r.live.snap.current_build if r.live.snap else None
    engine = (mark(key, word.removeprefix("Engine ").capitalize()), f"build <code>{e(build)}</code>" if build else "")
    switch = (mark("active", "On") if settings.unattended else mark("paused", "Off"),
              "flows may start agent sessions" if settings.unattended else "no flow starts an agent session")
    return str(ui.strip([("Waiting for you", *waiting, pages.INBOX), ("Needs you", *needs, "#needs"),
                     ("Runs, last 24 h", *runs, "/runs"), ("Spend today", *spend, "/costs"),
                     ("Engine", *engine, "/engine"), ("Unattended runs", *switch, "#actions" if form else "/engine")]))


# ---- what you act on ----------------------------------------------------------------------------------------------

def quick_actions(r: Reads, settings: EngineSettings, form: str) -> str:
    """The changes the Overview offers, each through its own confirm page or form, as everywhere on the Desk."""
    if not form:
        return ""
    snap = r.live.snap
    flows = [(f"{repo.project}/{pid}", f"{repo.label} · {name}") for repo in (snap.repos if snap else ())
             if repo.problem is None for pid, name in repo.processes.items()]
    run = ""
    if flows:
        options = "".join(f'<option value="{e(v)}">{e(t)}</option>' for v, t in flows)
        run = ('<form method="get" action="/confirm" class="act"><input type="hidden" name="action" value="flow-run">'
               f'<label class="sr" for="qa-flow">Flow</label><select id="qa-flow" name="flow">{options}</select>'
               '<button type="submit" class="quiet">Run now…</button></form>')
    trackers = [p for p, read in r.backlog.items() if read.value is not None]
    task = ""
    if trackers:
        options = "".join(f'<option value="{e(p)}">{e(pages.project_label(p))}</option>' for p in trackers)
        task = ('<form method="get" action="/backlog/new" class="act">'
                f'<label class="sr" for="qa-task">Project</label><select id="qa-task" name="project">{options}</select>'
                '<button type="submit" class="quiet">New task…</button></form>')
    switch = (post_form("spend-off", {}, "Turn unattended runs off", form, css="quiet") if settings.unattended
              else confirm_button("spend-on", {}, "Turn unattended runs on…", quiet=True))
    plan = r.plan
    deploy = (confirm_button("deploy", {}, "Deploy the engine’s newer code…", quiet=True)
              if plan and plan.head and plan.head != plan.commit and not plan.refusal and not plan.busy else "")
    why = info("Each opens what it changes first: a run and a deploy have a confirm page, a task its form, the "
               "switch asks before it turns on. Turning it off stops runs that haven’t started a session yet.")
    return (f'<section class="part quick" id="actions"><h2>Quick actions{why}</h2>'
            f'{actions("", run, task, switch, deploy)}</section>')


def waiting_window(r: Reads, settings: EngineSettings, form: str) -> str:
    """The oldest decisions, answered here with one click; the rest are one link away, on the Inbox."""
    if not r.waiting:
        return ""
    more = len(r.waiting) - WAITING_SHOWN
    rest = f'<p>{link(pages.INBOX, plural(more, "more decision") + " in the Inbox")}</p>' if more > 0 else ""
    return inbox_html(r.waiting[:WAITING_SHOWN], settings, form) + rest


def needs_html(broken: list[Problem]) -> str:
    items = "".join(f'<li>{mark(p.key, p.word)} {p.what}' + (f'<div class="note">{p.why}</div>' if p.why else "")
                    + (f"<div>{p.act}</div>" if p.act else "") + "</li>" for p in broken)
    body = f'<ul class="plain needs">{items}</ul>' if broken else empty("Nothing needs you right now.")
    return f'<section class="part" id="needs"><h2>Needs you</h2>{body}</section>'


# ---- where each project stands ------------------------------------------------------------------------------------

def production_cell(r: Reads, project: str) -> str:
    prod = r.production.value if r.production else None
    if prod is None:
        return shown(r.production, "", quiet=True) if r.production else "—"
    if project in prod.undeclared:
        return '<span class="note">not declared</span>'
    p = next((x for x in prod.products if x.project == project), None)
    if p is None:
        return "—"
    if p.problem:
        return mark("unknown", "Can’t be read")
    state = product_health(p)
    if state == "unchecked":
        return link(pages.production_url(project), "not checked")
    key, word = pages.HEALTH_MARK.get(state, pages.HEALTH_MARK["unknown"])
    return f'<a href="{e(pages.production_url(project))}">{mark(key, word)}</a>'


def product_health(p: Any) -> str:
    """A product's health as its worst instance's: down, unknown, degraded, healthy, or unchecked (no probe)."""
    states = [("unchecked" if v.health is None else v.health.value.state if v.health.value else "unknown")
              for v in p.instances]
    return next((s for s in HEALTH_ORDER if s in states), "unchecked")


def backlog_cell(r: Reads, project: str) -> str:
    read = r.backlog.get(project)
    url = "/backlog?" + urlencode({"project": project})
    if read is None:
        return "—"
    if read.read_at is None:
        return shown(read, "", quiet=True)
    if read.value is None:
        return '<span class="note">no tracker</span>'
    n = read.value
    said = f"{n['open']} open" + (f", {n['waits']} {'waits' if n['waits'] == 1 else 'wait'} for you" if n["waits"]
                                  else "") + (f", {n['blocked']} blocked" if n["blocked"] else "")
    return shown(read, link(url, said), quiet=True)


def schedules_cell(repo: ops.RepoView, settings: EngineSettings) -> str:
    if not repo.flows:
        return f'<span class="note">{plural(len(repo.processes), "flow")}, none on a schedule</span>'
    paused = sum(1 for f in repo.flows if f.schedule.paused)
    nxt = min((f.schedule.next_run for f in repo.flows if not f.schedule.paused and f.schedule.next_run), default=None)
    out = f"next {when(nxt, settings)}" if nxt else ""
    if paused:
        out += (" · " if out else "") + mark("paused", f"{paused} paused")
    return out or "—"


def projects_html(r: Reads, settings: EngineSettings) -> str:
    """Every project in one row: main's CI, the factory's open PRs, production, schedules, backlog; each cell opens
    the page that owns it."""
    snap = r.live.snap
    if snap is None:
        return pages.unreachable(r.live)
    rows: list[list[str]] = []
    for repo in snap.repos:
        name = link("/projects#" + anchor(repo.key), repo.label)
        if repo.problem is not None:
            rows.append([name, mark("failed", "Can’t be read"), "—", "—", schedules_cell(repo, settings), "—"])
            continue
        gh = r.github.get(repo.root)
        ci = link("/ci/project?" + urlencode({"project": repo.project}), "CI") if repo.project else ""
        rows.append([name, (ci_mark(gh.ci) if gh else "—") + f' <span class="note">· {ci}</span>',
                     prs_html(gh.prs) if gh else "—", production_cell(r, repo.project),
                     schedules_cell(repo, settings), backlog_cell(r, repo.project)])
    reads = [x for gh in r.github.values() for x in (gh.ci, gh.prs)] + list(r.backlog.values())
    tbl = table([Col("Project", phone=False), Col("Main CI"), Col("Factory PRs"), Col("Production"),
                 Col("Schedules"), Col("Backlog")], rows, empty_text="No repos yet: add one on Projects.")
    return (f'<section class="part"><h2>{link("/projects", "Projects")}</h2>'
            + live_region("projects", readings.every(*reads), (as_of(*reads) if reads else "") + tbl) + "</section>")


# ---- the windows --------------------------------------------------------------------------------------------------

def subject_words(run: Any) -> str:
    """What a run is on, as a page names it (its target's `display`), else its flow."""
    target = factory_targets.BY_KEY.get(run.target)
    return str(target.display(run.subject)) if target and run.subject else str(run.process)


def run_mark(run: Any) -> tuple[str, str]:
    """A run's state as a status key and its word: its result once it ended, else running."""
    if run.ended:
        return pages.RUN_RESULT_MARKS.get(run.result or "", ("unknown", run.result or "Unknown"))
    if run.held:
        return ("paused", pages.runlog_holds(run.held))
    return ("running", "Running")


def runs_window(r: Reads, settings: EngineSettings) -> str:
    day = r.day
    if not day:
        return tile("Runs, last 24 h", "/runs", empty("No flow ran in the last 24 h."), fact="0")
    by: dict[tuple[str, str], int] = {}
    for x in day:
        k = run_mark(x)
        by[k] = by.get(k, 0) + 1
    counts = " · ".join(f"{mark(k, w)} {n}" for (k, w), n in sorted(by.items(), key=lambda i: -i[1]))
    latest = "".join(f'<li>{mark(*run_mark(x))} '
                     f'{link(pages.run_url_of(x.project, x.process, x.id), subject_words(x))} '
                     f'<span class="note">{e(x.process)} · {e(pages.since_words(x.started))}</span></li>'
                     for x in day[:RUNS_SHOWN])
    return tile("Runs, last 24 h", "/runs", f'<p>{counts}</p><ul class="plain">{latest}</ul>', fact=str(len(day)))


def spend_window(r: Reads) -> str:
    read = r.costs
    if read is None or read.value is None:
        return tile("Spend", "/costs", f"<p>{shown(read, '')}</p>" if read else empty("Not read yet."))
    c = read.value
    usual = spend_usual(c)
    days = [v for _, v in c.by_day][-(USUAL_DAYS + 1):]
    chart = str(ui.bars(days, f"Spend per day, the last {len(days)} days, today last", f"the last {len(days)} days, today darkest"))
    week = sum(days[-7:])
    meters = c.meters
    if meters:
        worst = max(meters, key=lambda m: ("within", "approaching", "near", "over").index(m["state"])
                    if m["state"] in ("within", "approaching", "near", "over") else 0)
        budget = (f'{mark(pages.METER_KEYS.get(worst["state"], "unknown"), worst["word"])} '
                  f'<span class="note">{e(worst["label"])}: {e(worst["used"])} of {e(worst["limit"])}</span>')
    else:
        budget = '<span class="note">No budgets set: they live in <code>[[budgets]]</code> (Costs says how).</span>'
    body = (chart + f'<p class="note">{"a usual day " + usd(usual) if usual is not None else "no usual day yet"}'
            f' · {usd(week)} in the last 7 days</p><p>{budget}</p>' + as_of(read))
    return tile("Spend today", "/costs", body, fact=usd(c.today))


def production_window(r: Reads) -> str:
    read = r.production
    if read is None or read.value is None:
        return tile("Production", "/production", f"<p>{shown(read, '')}</p>" if read else empty("Not read yet."))
    prod = read.value
    rows = []
    worst = "unchecked"
    for p in prod.products:
        state = "unknown" if p.problem else product_health(p)
        worst = min(worst, state, key=HEALTH_ORDER.index)
        key, word = (("unknown", "Can’t be read") if p.problem else ("unknown", "Not checked") if state == "unchecked"
                     else pages.HEALTH_MARK.get(state, pages.HEALTH_MARK["unknown"]))
        release = next((v.running.release for v in p.instances if v.running is not None), "")
        rows.append(f'<li>{mark(key, word)} {link(pages.production_url(p.project), p.label)}'
                    + (f' <span class="note">runs {e(release)}</span>' if release else "") + "</li>")
    if not rows:
        return tile("Production", "/production", empty("No product declares its production yet."))
    undeclared = (f'<p class="note">Not declared: {e(", ".join(pages.project_label(x) for x in prod.undeclared))}'
                  "</p>" if prod.undeclared else "")
    fact = {"down": "Down", "unknown": "Can’t tell", "degraded": "Degraded", "healthy": "Healthy",
            "unchecked": "Not checked"}[worst]
    return tile("Production", "/production", f'<ul class="plain">{"".join(rows)}</ul>{undeclared}' + as_of(read),
                fact=e(fact))


def engine_window(r: Reads, settings: EngineSettings) -> str:
    key, word, why = pages.health(r.live)
    snap = r.live.snap
    lines = []
    if why:
        lines.append(f'<p class="note">{e(why)}</p>')
    if snap is not None and snap.current_build:
        build = next((b for b in snap.builds if b.build_id == snap.current_build), None)
        lines.append(f'<p>Build <code>{e(snap.current_build)}</code>'
                     + (f' <span class="note">from {e(ui_fmt.commit(build.commit))}</span>' if build else "") + "</p>")
        others = [b for b in snap.builds if not b.current]
        if others:
            lines.append(f'<p class="note">{plural(len(others), "older build")} draining or kept</p>')
    plan = r.plan
    if plan is not None and plan.busy:
        lines.append(f'<p>{mark("running", "Deploying")} <span class="note">{e(plan.busy)}</span></p>')
    elif plan is not None and plan.head and plan.head != plan.commit and not plan.refusal:
        lines.append(f'<p>{mark("current", "Newer code")} <span class="note">the source checkout is at '
                     f'{e(ui_fmt.commit(plan.head))}: Quick actions deploys it</span></p>')
    if snap is not None:
        active = sum(1 for s in snap.schedules if not s.paused)
        lines.append(f'<p class="note">{plural(active, "schedule")} active, '
                     f'{len(snap.schedules) - active} paused · times in {e(settings.time_zone)}</p>')
    return tile("Engine", "/engine", "".join(lines), fact=mark(key, word.removeprefix("Engine ").capitalize()))


def coming_window(r: Reads, settings: EngineSettings) -> str:
    """What runs next on its own: the next scheduled runs, soonest first, and what is paused."""
    snap = r.live.snap
    if snap is None:
        return tile("Coming up", "/projects", pages.unreachable(r.live))
    flows = [(repo, fs) for repo in snap.repos for fs in repo.flows]
    upcoming = sorted(((repo, fs) for repo, fs in flows if not fs.schedule.paused and fs.schedule.next_run),
                      key=lambda x: x[1].schedule.next_run or datetime.max.replace(tzinfo=timezone.utc))
    paused = [(repo, fs) for repo, fs in flows if fs.schedule.paused]
    items = "".join(f'<li>{when(fs.schedule.next_run, settings)} '
                    f'{link(flow_url(repo.project, fs.process), f"{repo.label} · {fs.process}")}</li>'
                    for repo, fs in upcoming[:COMING_SHOWN])
    items += "".join(f'<li>{mark("paused")} {link(flow_url(repo.project, fs.process), f"{repo.label} · {fs.process}")}'
                     "</li>" for repo, fs in paused)
    if not items:
        return tile("Coming up", "/projects", empty("Nothing on a schedule: flows start by hand or on events."))
    nxt = upcoming[0][1].schedule.next_run if upcoming else None
    fact = when(nxt, settings) if nxt else mark("paused", "All paused")
    return tile("Coming up", "/projects", f'<ul class="plain">{items}</ul>', fact=fact)


def machines_window(r: Reads, settings: EngineSettings) -> str:
    silent = [m for m in r.machines if (rep := pages.machine_report(m, r.now)).read_at is None or rep.stale(r.now)]
    items = "".join(f'<li>{mark("degraded", "Silent") if m in silent else mark("done", "Reporting")} {e(m.label)}'
                    f'<span class="note"> · {e(", ".join(x.replace("-", " ") for x in m.roles) or "no role yet")}'
                    "</span></li>" for m in r.machines)
    fact = (f"{len(r.machines)}" + (f' <span class="note">· {len(silent)} silent</span>' if silent else "")
            if r.machines else "0")
    planned = (f'<p class="note">{mark("planned")} · build boxes and Run sidecars. '
               f'Owner: {task_link(r, TOPOLOGY[0], TOPOLOGY[1])}</p>')
    return tile("Machines", "/fleet", f'<ul class="plain">{items}</ul>{planned}', fact=fact)


def planned_windows(r: Reads) -> list[str]:
    return [planned(title, fills, task_link(r, key, name)) for title, fills, key, name in PLANNED]


# ---- the page -----------------------------------------------------------------------------------------------------

def page(settings: EngineSettings, r: Reads, form: str = "", notice: str = "") -> str:
    broken = problems(r, settings, form)
    every = readings.every(*(x for x in (r.costs, r.production) if x))
    head = live_region("now", every, lede(e(finding(r, settings, broken))) + vitals(r, settings, broken, form))
    windows = live_region("windows", every, str(ui.tiles(
        runs_window(r, settings), spend_window(r), production_window(r), engine_window(r, settings),
        coming_window(r, settings), machines_window(r, settings), *planned_windows(r))))
    body = (notice + head + quick_actions(r, settings, form) + waiting_window(r, settings, form) + needs_html(broken)
            + projects_html(r, settings) + windows)
    return layout("Overview", "/", settings, r.live, body)


def answered_today(answered: list[dict[str, Any]], settings: EngineSettings) -> int:
    """How many decisions were answered since midnight, in the engine's time zone."""
    midnight = datetime.now(pages.zone(settings)).replace(hour=0, minute=0, second=0, microsecond=0)
    return sum(1 for a in answered if datetime.fromisoformat(a["time"]) >= midnight)


def since_48h() -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=2)

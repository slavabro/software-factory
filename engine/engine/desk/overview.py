"""The Overview: the command center (docs/designs/desk.md, "The Overview").

It answers in a few seconds: is anything broken or waiting on the principal, is the engine healthy, where work
waits (the flow of work, from backlog to production, and the CI queue), what ran and what it cost (the trends), how
many of everything there are and where each project stands, and what is next. Every part opens the page that owns
its detail; what isn't built yet is a placeholder that says so and names its backlog item, never a figure.

Pure, like every page module: the server reads (`Reads`), this renders. Built from the design system (sfactory/ui):
the finding, the vitals strip, the rail, the split with its card, windows (`tiles`), small charts (`bars`,
`shares`), placeholders (`planned`), tables.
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
TREND_DAYS = 14  # the trends' window, and the history a step's usual is taken from
SLOW = 2.0  # a run is slow in a step past this many times the step's usual
FEW = 3  # a usual needs this many samples; a chart from fewer says how few
CI_SHOWN = 20  # CI runs in the trend: the newest across projects
STEPS_SHOWN = 6  # steps in Time per step: the ones that took the most
RELEASE_KEYS = ("ships", "waits", "rolling", "held", "paused")  # an environment with something on its way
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
    runs: list[Any] = field(default_factory=list)  # runlog.Run started in the last TREND_DAYS, newest first
    open_runs: list[Any] = field(default_factory=list)  # runlog.Run not ended, oldest first (however old)
    ci: dict[str, Reading[Any]] = field(default_factory=dict)  # project → its CI snapshot (sfactory/ci/model.py)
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


def _ts(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def age(seconds: float | None) -> str:
    return str(ui_fmt.age(seconds))


def snapshots(r: Reads) -> list[Any]:
    """The CI snapshots read so far, each project's."""
    return [read.value for read in r.ci.values() if read.value is not None]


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
    for cs in snapshots(r):
        for st in cs.stuck:  # a CI job that will not start by itself (sfactory/ci/policy.py)
            where = link("/ci/project?" + urlencode({"project": cs.project}), pages.project_label(cs.project))
            out.append(Problem("stuck", "CI job stuck",
                               f'<strong>{where}</strong> · {e(st.pipeline.workflow)} · {e(st.job.name)}', e(st.why),
                               f"<strong>What to do:</strong> {e(st.fix)}"))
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
    queue = ci_queue(r)
    if queue.waiting:
        said.append(f"CI: {plural(queue.waiting, 'job')} {'waits' if queue.waiting == 1 else 'wait'} for a runner, "
                    f"the longest {age(queue.longest)}.")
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


# ---- where work waits: the flow of work ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Queue:
    """CI across projects now: jobs waiting for a runner and the longest wait, runs going, stuck jobs, free runners."""

    waiting: int = 0
    longest: float | None = None
    running: int = 0
    stuck: int = 0
    free: int = 0  # own runners online and idle
    online: int = 0


def ci_queue(r: Reads) -> Queue:
    waits: list[float] = []
    running = stuck = free = online = 0
    for snap in snapshots(r):
        for pipe in snap.pipelines:
            if pipe.state == "running":
                running += 1
            queued = [j for j in (pipe.jobs or ()) if j.state == "queued"]
            if queued:
                waits += [w for j in queued if (w := j.waited(r.now)) is not None]
            elif pipe.state == "queued" and pipe.created is not None:  # its jobs not read: the run itself waits
                waits.append(max(0.0, r.now - pipe.created))
        stuck += len(snap.stuck)
        online += sum(h.online for h in snap.health.values())
        free += sum(max(0, h.online - h.busy) for h in snap.health.values())
    return Queue(len(waits), max(waits, default=None), running, stuck, free, online)


@dataclass(frozen=True)
class Stop:
    """One stage of the flow of work, as measured: what sits in it, its oldest item's wait (None: no age to tell)
    and what won't move by itself (a mark), if anything."""

    name: str
    href: str
    figure: str
    note: str = ""
    oldest: float | None = None
    stuck: str = ""


def _unit(n: int | str, unit: str) -> str:
    return f'{n} <span class="note">{e(unit)}</span>'


def backlog_stop(r: Reads) -> Stop:
    reads = list(r.backlog.values())
    counts = [x.value for x in reads if x.value is not None]
    if not counts:
        pending = any(x.read_at is None and not x.error for x in reads)
        return Stop("Backlog", "/backlog", mark("queued", "Reading…") if pending else "—",
                    "" if pending else "no project keeps its tasks in a tracker" if reads else "no project yet")
    total = {k: sum(c.get(k, 0) for c in counts) for k in ("open", "blocked", "by_hand", "in_flow")}
    note = ", ".join(x for x in (f"{total['blocked']} blocked" if total["blocked"] else "",
                                 f"{total['by_hand']} by hand" if total["by_hand"] else "") if x)
    return Stop("Backlog", "/backlog", _unit(total["open"], "open"), note or "none blocked")


def step_usuals(runs: list[Any]) -> dict[tuple[str, str], float]:
    """Each (process, step)'s usual time: the median of its finished attempts in the trend window, from FEW or more."""
    took: dict[tuple[str, str], list[float]] = {}
    for run in runs:
        for st in run.steps:
            b, x = _ts(st.begun), _ts(st.ended)
            if b is not None and x is not None:
                took.setdefault((run.process, st.step), []).append(x - b)
    out: dict[tuple[str, str], float] = {}
    for key, samples in took.items():
        usual = ui_fmt.usual(samples) if len(samples) >= FEW else None
        if usual is not None:
            out[key] = float(usual)
    return out


def running_stop(r: Reads) -> Stop:
    """Open runs that are working (not at a person's decision: those wait for you), by the step each is in."""
    asked = {w.get("run") for w in r.waiting}
    going = [x for x in r.open_runs if x.id not in asked]
    if not going:
        return Stop("Running", "/runs", "0", "no run in progress")
    usual = step_usuals(r.runs)
    rows = []
    for x in going:
        st = x.open_step
        since = _ts(st.begun if st else x.started)
        rows.append((st.step if st else "starting", x.process, r.now - since if since is not None else None))
    by: dict[str, int] = {}
    for step, _, _ in rows:
        by[step] = by.get(step, 0) + 1
    at = ", ".join(f"{n} at {step}" for step, n in sorted(by.items(), key=lambda i: -i[1]))
    slow = [(step, process, t) for step, process, t in rows
            if t is not None and (u := usual.get((process, step))) and t > SLOW * u]
    oldest = max((t for *_, t in rows if t is not None), default=None)
    flag = mark("degraded", f"{len(slow)} slow") if slow else ""
    if slow:
        step, process, t = max(slow, key=lambda x: x[2] or 0)
        at += f"; {step} for {age(t)}, usually {age(usual[(process, step)])}"
    return Stop("Running", "/runs", _unit(len(going), "run" if len(going) == 1 else "runs"), e(at), oldest, flag)


def waiting_stop(r: Reads) -> Stop:
    if not r.waiting:
        return Stop("Waiting for you", pages.INBOX, "0", "nothing to answer")
    since = _ts(r.waiting[0].get("since"))
    oldest = r.now - since if since is not None else None
    return Stop("Waiting for you", pages.INBOX, _unit(len(r.waiting), "decision" if len(r.waiting) == 1 else
                                                     "decisions"), f"the oldest asked {age(oldest)} ago", oldest)


def prs_stop(r: Reads) -> Stop:
    reads = [gh.prs for gh in r.github.values()]
    prs = [pr for read in reads for pr in (read.value or ())]
    if not prs and any(read.read_at is None and not read.error for read in reads):
        return Stop("Factory PRs", "/projects", mark("queued", "Reading…"))
    if not prs:
        return Stop("Factory PRs", "/projects", "0", "none open")
    opened = [t for pr in prs if (t := _ts(pr.created)) is not None]
    oldest = r.now - min(opened) if opened else None
    drafts = sum(1 for pr in prs if pr.draft)
    note = (f"the oldest open {age(oldest)}" if oldest is not None else "") + (f", {drafts} draft" if drafts else "")
    return Stop("Factory PRs", "/projects", _unit(len(prs), "open"), note, oldest)


STOPPED = "can’t tell while the engine isn’t answering"  # the projects come from the engine's snapshot


def ci_stop(r: Reads) -> Stop:
    if not r.ci:
        return Stop("CI", "/ci", "—", STOPPED if r.live.snap is None else "no project runs CI through the factory")
    if not snapshots(r):
        return Stop("CI", "/ci", mark("queued", "Reading…"))
    q = ci_queue(r)
    note = ", ".join(x for x in (f"{q.running} running" if q.running else "",
                                 f"the longest wait {age(q.longest)}" if q.waiting else "",
                                 f"{q.free} of {q.online} own runners free" if q.online else "") if x)
    flag = mark("stuck", f"{q.stuck} stuck") if q.stuck else ""
    return Stop("CI", "/ci", _unit(q.waiting, "queued"), note or "nothing waits for a runner", q.longest, flag)


def release_stop(r: Reads) -> Stop:
    prod = r.production.value if r.production else None
    if prod is None:
        return Stop("Release", "/production", mark("queued", "Reading…") if r.production and not r.production.error
                    else "—")
    nexts = [n for p in prod.products for n in p.next]
    by = {k: sum(1 for n in nexts if n.state == k) for k in RELEASE_KEYS}
    moving = sum(by.values())
    if not nexts:
        return Stop("Release", "/production", "—", "no product decides its releases here yet")
    words = {"ships": "ships next", "waits": "waits for you", "rolling": "rolling out", "held": "held",
             "paused": "paused"}
    unknown = sum(1 for n in nexts if n.state == "unknown")
    note = ", ".join([f"{by[k]} {words[k]}" for k in RELEASE_KEYS if by[k]]
                     + ([f"{unknown} can’t tell yet"] if unknown else [])) or "every environment up to date"
    flag = mark("stopped", f"{by['held']} held") if by["held"] else ""
    return Stop("Release", "/production", _unit(moving, "on the way"), note, None, flag)


def production_stop(r: Reads) -> Stop:
    prod = r.production.value if r.production else None
    if prod is None:
        return Stop("Production", "/production", mark("queued", "Reading…") if r.production and not r.production.error
                    else "—")
    if not prod.products:
        return Stop("Production", "/production", "—", "no product declares its production yet")
    states = ["unknown" if p.problem else product_health(p) for p in prod.products]
    healthy, down = states.count("healthy"), states.count("down")
    unchecked = states.count("unchecked")
    note = ", ".join(x for x in (f"{unchecked} not checked" if unchecked else "",
                                 f"{states.count('unknown')} can’t tell" if "unknown" in states else "",
                                 f"{states.count('degraded')} degraded" if "degraded" in states else "") if x)
    flag = mark("stopped", f"{down} down") if down else ""
    return Stop("Production", "/production", _unit(f"{healthy} of {len(states)}", "healthy"), note, None, flag)


def stops(r: Reads) -> list[Stop]:
    return [backlog_stop(r), running_stop(r), waiting_stop(r), prs_stop(r), ci_stop(r), release_stop(r),
            production_stop(r)]


def flow_html(r: Reads) -> str:
    """The flow of work: each stage's count and its oldest item, the stage where work waited longest marked."""
    found = stops(r)
    aged = [s for s in found if s.oldest is not None and s.oldest > 0]
    longest = max(aged, key=lambda s: s.oldest or 0.0) if aged else None
    rail = str(ui.rail([ui.Stage(s.name, s.href, s.figure, s.note, " ".join(
        x for x in (s.stuck, mark("bottleneck") if s is longest else "") if x)) for s in found],
        "Where work is now, from the backlog to production"))
    said = (f"Work has waited longest at {longest.name.lower()}: {age(longest.oldest)}." if longest
            else "Nothing is waiting anywhere.")
    why = info("Each stage counts what sits in it now and says how long its oldest item has been there. ▽ Longest "
               "wait marks the stage whose oldest item has waited longest; ! marks what won’t move by itself. A run "
               "is slow in a step past twice that step’s usual (the median of the last 14 days).")
    return (f'<section class="part" id="flow"><h2>Flow of work{why}</h2><p class="note">{e(said)}</p>{rail}'
            "</section>")


# ---- what you act on ----------------------------------------------------------------------------------------------

def quick_actions(r: Reads, settings: EngineSettings, form: str) -> str:
    """The changes the Overview offers, in one card, each beside what it changes now and through its own confirm page
    or form, as everywhere on the Desk."""
    if not form:
        return ""
    snap = r.live.snap
    flows = [(f"{repo.project}/{pid}", f"{repo.label} · {name}") for repo in (snap.repos if snap else ())
             if repo.problem is None for pid, name in repo.processes.items()]
    rows: list[tuple[str, str]] = []
    if flows:
        options = "".join(f'<option value="{e(v)}">{e(t)}</option>' for v, t in flows)
        rows.append(("Run a flow", '<form method="get" action="/confirm" class="act"><input type="hidden" '
                     'name="action" value="flow-run"><label class="sr" for="qa-flow">Flow</label>'
                     f'<select id="qa-flow" name="flow">{options}</select>'
                     '<button type="submit" class="quiet">Run now…</button></form>'))
    trackers = [p for p, read in r.backlog.items() if read.value is not None]
    if trackers:
        options = "".join(f'<option value="{e(p)}">{e(pages.project_label(p))}</option>' for p in trackers)
        rows.append(("New task", '<form method="get" action="/backlog/new" class="act">'
                     f'<label class="sr" for="qa-task">Project</label><select id="qa-task" name="project">{options}'
                     '</select><button type="submit" class="quiet">New task…</button></form>'))
    switch = (post_form("spend-off", {}, "Turn off", form, css="quiet") if settings.unattended
              else confirm_button("spend-on", {}, "Turn unattended runs on…", quiet=True))
    rows.append(("Unattended runs", (mark("active", "On") if settings.unattended else mark("paused", "Off"))
                 + f" {switch}"))
    plan = r.plan
    if plan and plan.head and plan.head != plan.commit and not plan.refusal and not plan.busy:
        rows.append(("Engine code", f'{mark("current", "Newer code")} '
                     + confirm_button("deploy", {}, "Deploy the engine’s newer code…", quiet=True)))
    elif plan and plan.busy:
        rows.append(("Engine code", mark("running", "Deploying")))
    else:
        rows.append(("Engine code", mark("done", "Up to date")))
    if r.waiting:
        rows.append(("Decisions", link(pages.INBOX, f"Answer {plural(len(r.waiting), 'decision')} in the Inbox")))
    why = info("Each opens what it changes first: a run and a deploy have a confirm page, a task its form, the "
               "switch asks before it turns on. Turning it off stops runs that haven’t started a session yet.")
    return str(ui.card("Quick actions", str(ui.facts(rows)), "actions", why))


def waiting_part(r: Reads, settings: EngineSettings, form: str) -> str:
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


def flows_cell(repo: ops.RepoView) -> str:
    n = len(repo.processes)
    if not repo.flows:
        return f'{n} <span class="note">none on a schedule</span>' if n else "—"
    paused = sum(1 for f in repo.flows if f.schedule.paused)
    on = len(repo.flows) - paused
    return f'{n} <span class="note">{on} on a schedule</span>' + (f" {mark('paused', f'{paused} paused')}"
                                                                   if paused else "")


def ci_now_cell(r: Reads, project: str) -> str:
    read = r.ci.get(project)
    if read is None:
        return "—"
    snap = read.value
    if snap is None:
        return shown(read, "", quiet=True)
    queued = sum(1 for p in snap.pipelines for j in (p.jobs or ()) if j.state == "queued")
    running = sum(1 for p in snap.pipelines if p.state == "running")
    said = ", ".join(x for x in (f"{queued} queued" if queued else "", f"{running} running" if running else "") if x)
    out = mark("stuck", f"{len(snap.stuck)} stuck") + " " if snap.stuck else ""
    url = "/ci/project?" + urlencode({"project": project})
    return out + link(url, said or "idle")


NEXT_ORDER = ("held", "waits", "rolling", "ships", "paused", "unknown", "current", "nothing", "elsewhere")


def release_cell(r: Reads, project: str) -> str:
    prod = r.production.value if r.production else None
    if prod is None:
        return shown(r.production, "", quiet=True) if r.production else "—"
    p = next((x for x in prod.products if x.project == project), None)
    if p is None or not p.next:
        return "—"
    n = min(p.next, key=lambda x: NEXT_ORDER.index(x.state) if x.state in NEXT_ORDER else len(NEXT_ORDER))
    key, word = pages.NEXT_MARK.get(n.state, pages.NEXT_MARK["unknown"])
    return f'<a href="{e(pages.production_url(project))}">{mark(key, word)}</a>'


def prs_cell(gh: RepoGitHub | None) -> str:
    if gh is None:
        return "—"
    prs = gh.prs.value
    if prs is None:
        return shown(gh.prs, "", quiet=True)
    return prs_html(gh.prs) if prs else '<span class="note">none</span>'


def census(r: Reads) -> str:
    """How many of everything there are, in one line: projects, products and how many are healthy, flows, tasks,
    PRs."""
    snap = r.live.snap
    if snap is None:
        return ""
    said = [plural(len(snap.repos), "project")]
    prod = r.production.value if r.production else None
    if prod is not None:
        states = ["unknown" if p.problem else product_health(p) for p in prod.products]
        said.append(f"{len(states)} in production, {states.count('healthy')} healthy" if states
                    else "none in production yet")
    flows = sum(len(x.processes) for x in snap.repos)
    on = sum(1 for x in snap.repos for f in x.flows if not f.schedule.paused)
    said.append(f"{plural(flows, 'flow')}, {on} on a schedule")
    counts = [x.value for x in r.backlog.values() if x.value is not None]
    if counts:
        said.append(f"{sum(c['open'] for c in counts)} open tasks")
    prs = [pr for gh in r.github.values() for pr in (gh.prs.value or ())]
    said.append(plural(len(prs), "factory PR"))
    return " · ".join(said)


def projects_html(r: Reads, settings: EngineSettings) -> str:
    """Every project in one row with its counts, and the totals under: main's CI, CI now, the factory's open PRs,
    the next release, production, flows, tasks; each cell opens the page that owns it."""
    snap = r.live.snap
    if snap is None:
        return pages.unreachable(r.live)
    rows: list[list[str]] = []
    for repo in snap.repos:
        name = link("/projects#" + anchor(repo.key), repo.label)
        if repo.problem is not None:
            rows.append([name, mark("failed", "Can’t be read"), "—", "—", "—", "—", flows_cell(repo), "—"])
            continue
        gh = r.github.get(repo.root)
        rows.append([name, ci_mark(gh.ci) if gh else "—", ci_now_cell(r, repo.project), prs_cell(gh),
                     release_cell(r, repo.project), production_cell(r, repo.project), flows_cell(repo),
                     backlog_cell(r, repo.project)])
    cis = [gh.ci.value for gh in r.github.values() if gh.ci.value is not None]
    failing = sum(1 for c in cis if c.state == "failing")
    q = ci_queue(r)
    prs = [pr for gh in r.github.values() for pr in (gh.prs.value or ())]
    rel = release_stop(r)
    prod = production_stop(r)
    counts = [x.value for x in r.backlog.values() if x.value is not None]
    foot = ["All", f"{failing} failing" if failing else ("all passing" if cis else "—"),
            ", ".join(x for x in (f"{q.waiting} queued" if q.waiting else "", f"{q.stuck} stuck" if q.stuck else "")
                      if x) or ("idle" if r.ci else "—"),
            str(len(prs)), rel.figure, prod.figure, str(sum(len(x.processes) for x in snap.repos)),
            f"{sum(c['open'] for c in counts)} open" if counts else "—"]
    reads = ([x for gh in r.github.values() for x in (gh.ci, gh.prs)] + list(r.backlog.values())
             + list(r.ci.values()))
    tbl = str(ui.table([Col("Project", phone=False), Col("Main CI"), Col("CI now"), Col("Factory PRs"),
                        Col("Release"), Col("Production"), Col("Flows"), Col("Tasks")], rows,
                       empty_text="No repos yet: add one on Projects.", foot=foot if rows else None))
    return (f'<section class="part"><h2>{link("/projects", "Projects")}</h2><p class="note">{e(census(r))}</p>'
            + live_region("projects", readings.every(*reads), (as_of(*reads) if reads else "") + tbl) + "</section>")


# ---- the trends: small charts of the last 14 days -----------------------------------------------------------------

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


def by_day(r: Reads, settings: EngineSettings) -> list[str]:
    """The trend's days in the engine's time zone, oldest first, today last (ISO dates)."""
    today = datetime.fromtimestamp(r.now, pages.zone(settings)).date()
    return [(today - timedelta(days=i)).isoformat() for i in range(TREND_DAYS - 1, -1, -1)]


def runs_trend(r: Reads, settings: EngineSettings) -> str:
    days = by_day(r, settings)
    done = {d: 0.0 for d in days}
    bad = {d: 0.0 for d in days}
    zone = pages.zone(settings)
    for x in r.runs:
        d = datetime.fromtimestamp(_started(x), zone).date().isoformat()
        if d in done:
            (bad if x.ended and x.result in DIDNT_FINISH else done)[d] += 1
    total, failed = int(sum(done.values()) + sum(bad.values())), int(sum(bad.values()))
    if not total:
        return tile("Runs per day", "/runs", empty(f"No flow ran in the last {TREND_DAYS} days."), fact="0")
    chart = str(ui.bars([done[d] for d in days], f"Runs per day, the last {TREND_DAYS} days, today last",
                        hollow=[bad[d] for d in days], wide=True, now=False))
    key = str(ui.legend(("now", "finished or still open"), ("hollow", "didn’t finish")))
    latest = "".join(f'<li>{mark(*run_mark(x))} '
                     f'{link(pages.run_url_of(x.project, x.process, x.id), subject_words(x))} '
                     f'<span class="note">{e(x.process)} · {e(pages.since_words(x.started))}</span></li>'
                     for x in r.runs[:RUNS_SHOWN - 1])
    said = (f"{failed} didn’t finish" if failed else "all finished or still open")
    return tile("Runs per day", "/runs", chart + key + f'<ul class="plain">{latest}</ul>',
                fact=f'{total} <span class="note">in {TREND_DAYS} days · {said}</span>')


def spend_trend(r: Reads) -> str:
    read = r.costs
    if read is None or read.value is None:
        return tile("Spend per day", "/costs", f"<p>{shown(read, '')}</p>" if read else empty("Not read yet."))
    c = read.value
    usual = spend_usual(c)
    days = [v for _, v in c.by_day][-TREND_DAYS:]
    chart = str(ui.bars(days, f"Spend per day, the last {len(days)} days, today last", wide=True))
    key = str(ui.legend(("now", "today"), ("", "the days before")))
    meters = c.meters
    if meters:
        worst = max(meters, key=lambda m: ("within", "approaching", "near", "over").index(m["state"])
                    if m["state"] in ("within", "approaching", "near", "over") else 0)
        budget = (f'{mark(pages.METER_KEYS.get(worst["state"], "unknown"), worst["word"])} '
                  f'<span class="note">{e(worst["label"])}: {e(worst["used"])} of {e(worst["limit"])}</span>')
    else:
        budget = '<span class="note">No budgets set: they live in <code>[[budgets]]</code> (Costs says how).</span>'
    fact = usd(c.today) + (f' <span class="note">today · a usual day {usd(usual)}</span>' if usual is not None
                           else ' <span class="note">today</span>')
    return tile("Spend per day", "/costs", chart + key + f"<p>{budget}</p>" + as_of(read), fact=fact)


def ci_trend(r: Reads) -> str:
    """Minutes per CI run, the newest across projects: the wait for a runner hollow on top of the run."""
    if not r.ci:
        return tile("CI minutes per run", "/ci", empty(STOPPED[0].upper() + STOPPED[1:] + "." if r.live.snap is None
                                                       else "No project runs CI through the factory."))
    snaps = snapshots(r)
    if not snaps:
        reads = list(r.ci.values())
        return tile("CI minutes per run", "/ci", as_of(*reads))
    pipes = sorted((p for snap in snaps for p in snap.pipelines if p.state in ("passed", "failed")
                    and p.took() is not None), key=lambda p: p.created or 0)[-CI_SHOWN:]
    if len(pipes) < FEW:
        return tile("CI minutes per run", "/ci", empty(f"{plural(len(pipes), 'finished run')} so far: too few to "
                                                       "draw."))
    waited = [max((w for j in (p.jobs or ()) if (w := j.waited(r.now)) is not None), default=0.0) for p in pipes]
    ran = [max(0.0, (p.took() or 0.0) - w) / 60 for p, w in zip(pipes, waited)]
    wait = [w / 60 for w in waited]
    usual = ui_fmt.usual([(p.took() or 0.0) for p in pipes])
    chart = str(ui.bars(ran, f"Minutes per CI run, the newest {len(pipes)} across projects", hollow=wait, wide=True,
                        now=False))
    key = str(ui.legend(("now", "running"), ("hollow", "waiting for a runner")))
    longest = max(pipes, key=lambda p: p.took() or 0.0)
    failed = sum(1 for p in pipes if p.state == "failed")
    note = (f'<p class="note">The longest: {e(longest.workflow)}, {e(str(ui_fmt.duration(longest.took())))}. '
            f'{plural(failed, "run")} failed of {len(pipes)}.</p>')
    fact = (f'{ui_fmt.duration(usual)} <span class="note">a usual run · the newest {len(pipes)}</span>'
            if usual is not None else "—")
    return tile("CI minutes per run", "/ci", chart + key + note + as_of(*r.ci.values()), fact=fact)


def steps_trend(r: Reads) -> str:
    """Where flow time went in the trend window: each (process, step)'s share of the time runs spent in steps, open
    steps counted to now (a step waiting for a decision is time too)."""
    spent: dict[tuple[str, str], list[float]] = {}
    runs = {x.id: x for x in r.runs}
    for x in r.open_runs:
        runs.setdefault(x.id, x)
    for x in runs.values():
        for st in x.steps:
            b = _ts(st.begun)
            end = _ts(st.ended) if st.ended else (r.now if not x.ended else None)
            if b is not None and end is not None:
                spent.setdefault((x.process, st.step), []).append(max(0.0, end - b))
    whole = sum(sum(v) for v in spent.values())
    if not whole:
        return tile("Time per step", "/runs", empty(f"No step ran in the last {TREND_DAYS} days."))
    open_steps = {(x.process, x.open_step.step) for x in runs.values() if not x.ended and x.open_step}
    rows = []
    for (process, step), took in spent.items():
        note = (f"{ui_fmt.share(sum(took), whole)} · {plural(len(took), 'time')}"
                + (" · one still open" if (process, step) in open_steps else ""))
        rows.append((f'{e(step)} <span class="note">{e(process)}</span>', sum(took), e(note)))
    rows.sort(key=lambda x: -x[1])
    step = max(spent, key=lambda k: sum(spent[k]))[1]
    fact = f'{e(step)} <span class="note">took the most, {e(str(ui_fmt.share(rows[0][1], whole)))}</span>'
    few = (f'<p class="note">From {plural(len(runs), "run")}: too few to say what is usual.</p>'
           if len(runs) < FEW else "")
    return tile("Time per step", "/runs", str(ui.shares(rows[:STEPS_SHOWN], f"Share of flow time per step, the last "
                                                        f"{TREND_DAYS} days")) + few, fact=fact)


# ---- the windows --------------------------------------------------------------------------------------------------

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


def coming_html(r: Reads, settings: EngineSettings) -> str:
    """What runs next on its own: the next scheduled runs, soonest first, and what is paused."""
    snap = r.live.snap
    if snap is None:
        return pages.part("Coming up", pages.unreachable(r.live))
    flows = [(repo, fs) for repo in snap.repos for fs in repo.flows]
    upcoming = sorted(((repo, fs) for repo, fs in flows if not fs.schedule.paused and fs.schedule.next_run),
                      key=lambda x: x[1].schedule.next_run or datetime.max.replace(tzinfo=timezone.utc))
    paused = [(repo, fs) for repo, fs in flows if fs.schedule.paused]
    items = "".join(f'<li>{when(fs.schedule.next_run, settings)} '
                    f'{link(flow_url(repo.project, fs.process), f"{repo.label} · {fs.process}")}</li>'
                    for repo, fs in upcoming[:COMING_SHOWN])
    items += "".join(f'<li>{mark("paused")} {link(flow_url(repo.project, fs.process), f"{repo.label} · {fs.process}")}'
                     "</li>" for repo, fs in paused)
    body = (f'<ul class="plain">{items}</ul>' if items
            else empty("Nothing on a schedule: flows start by hand or on events."))
    return f'<section class="part" id="coming"><h2>{link("/projects", "Coming up")}</h2>{body}</section>'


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
    slow = [x for x in (r.costs, r.production, *r.ci.values(), *r.backlog.values()) if x]
    every = readings.every(*slow)
    head = live_region("now", every, lede(e(finding(r, settings, broken))) + vitals(r, settings, broken, form))
    flow = live_region("flow", every, flow_html(r))
    main = waiting_part(r, settings, form) + needs_html(broken)
    side = quick_actions(r, settings, form) + coming_html(r, settings)
    trends = live_region("trends", every, '<section class="part" id="trends"><h2>Last 14 days</h2>' + str(ui.tiles(
        runs_trend(r, settings), spend_trend(r), ci_trend(r), steps_trend(r), two=True)) + "</section>")
    windows = str(ui.tiles(engine_window(r, settings), machines_window(r, settings), *planned_windows(r)))
    body = (notice + head + flow + str(ui.split(main, side)) + trends + projects_html(r, settings) + windows)
    return layout("Overview", "/", settings, r.live, body)


def answered_today(answered: list[dict[str, Any]], settings: EngineSettings) -> int:
    """How many decisions were answered since midnight, in the engine's time zone."""
    midnight = datetime.now(pages.zone(settings)).replace(hour=0, minute=0, second=0, microsecond=0)
    return sum(1 for a in answered if datetime.fromisoformat(a["time"]) >= midnight)


def since_trend() -> datetime:
    """Where the run log is read from: the trend window (the last 24 h and the 24 h before are inside it)."""
    return datetime.now(timezone.utc) - timedelta(days=TREND_DAYS)

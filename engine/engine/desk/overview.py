"""The Overview: the command center (docs/designs/desk.md, "The Overview").

It answers in a few seconds: is anything broken or waiting on the principal, is the engine healthy, where work
waits (the flow of work, from backlog to production, and the CI queue), what ran and what it cost (the trends), how
many of everything there are and where each project stands, and what is next. Every part opens the page that owns
its detail; what isn't built yet is a placeholder that says so and names its backlog item, never a figure.

Pure, like every page module: the server reads (`Reads`), this renders. Built from the design system (sfactory/ui):
the finding, the vitals strip, the rail, the split with its card, windows (`tiles`), small charts (`bars`,
`shares`), placeholders (`planned`), tables, and `detail`'s plain lists and budget meter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any, NamedTuple
from urllib.parse import urlencode

from engine import ops, readings, schedules
from engine.factory import targets as factory_targets
from engine.desk import pages
from engine.desk.inbox_pages import inbox_html
from engine.desk.pages import (Col, actions, anchor, as_of, ci_mark, confirm_button, e, empty, flow_url,
                               info, layout, lede, link, live_region, mark, part, plural, post_form, prs_html, shown,
                               table, usd, when)
from engine.desk.repos import RepoGitHub
from engine.factory import ci_model, install, runlog, ui, ui_detail, ui_fmt, ui_list, ui_tokens
from engine.readings import Reading
from engine.settings import EngineSettings

USUAL_DAYS = 14  # a usual day's spend: the median of this many days before today
TREND_DAYS = 14  # the trends' window, and the history a step's usual is taken from
SLOW = 2.0  # a run is slow in a step past this many times the step's usual
FEW = 3  # a usual needs this many samples; a chart from fewer says how few
SPEND_DAYS = max(TREND_DAYS, USUAL_DAYS + 1)  # the spend the Overview reads: its trend's days, and a usual day's
RELEASE_KEYS = ("ships", "waits", "rolling", "held", "paused")  # an environment with something on its way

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
class Tasks:
    """A project's board as the Overview needs it: its counts (sfactory/board.py: open, in_flow, by_hand, blocked,
    waits) and its tasks' titles by key, which name a run on a task."""

    counts: dict[str, int]
    titles: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Reads:
    """What the Overview shows, as the server read it for one page."""

    live: pages.Live
    github: dict[str, RepoGitHub] = field(default_factory=dict)  # repo root → main's CI and the factory's PRs
    waiting: list[dict[str, Any]] = field(default_factory=list)  # ops.inbox: decisions, oldest first
    answered_today: int = 0  # decisions answered through ops since midnight
    runs: list[Any] = field(default_factory=list)  # runlog.Run started in the last TREND_DAYS, newest first
    running: dict[str, Reading[Any]] = field(default_factory=dict)  # project → its open runs (ops.FlowRunNow), named
    steps: dict[str, Reading[Any]] = field(default_factory=dict)  # project → process → step id → name (ops.flow_step_names)
    ci: dict[str, Reading[Any]] = field(default_factory=dict)  # project → its CI snapshot (sfactory/ci/model.py)
    costs: Reading[Any] | None = None  # ops.CostsView
    production: Reading[Any] | None = None  # production.Production
    backlog: dict[str, Reading[Any]] = field(default_factory=dict)  # project → Tasks (None: no tracker)
    machines: list[Any] = field(default_factory=list)  # registry.Machine
    plan: ops.DeployPlan | None = None
    now: float = 0.0  # seconds since the epoch, as the page was read
    glance: int = ui_tokens.GLANCE  # items a list shows besides what needs you (engine.toml glance, display.py)
    # the kept reads some of these came from (None: given as they are, as in tests): with no value yet, what they
    # hold is unknown (being read, or couldn't be read and why), never none
    runs_read: Reading[Any] | None = None  # the run log's runs (overview.runs); its error: the runs are unknown
    machines_read: Reading[Any] | None = None  # registry.Machine list (the `fleet` reading)
    plan_read: Reading[Any] | None = None  # ops.DeployPlan or None (overview.plan)
    answered: Reading[Any] | None = None  # answered_today (answered)
    inbox: Reading[Any] | None = None  # waiting (inbox)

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
        return datetime.fromisoformat(iso).timestamp()
    except ValueError:
        return None


def age(seconds: float | None) -> str:
    return str(ui_fmt.age(seconds))


def snapshots(r: Reads) -> list[Any]:
    """The CI snapshots read so far, each project's."""
    return [read.value for read in r.ci.values() if read.value is not None]


def ci_queue(r: Reads) -> ci_model.Queue:
    """CI across the projects read so far (sfactory/ci/model.py `queue`)."""
    return ci_model.queue(snapshots(r), r.now)


COULDNT = "Couldn’t read"


def still_reading(reads: list[Reading[Any]]) -> bool:
    """None of a part's reads has come back, and one is still under way (`Reading.under_way`): the part is being
    read, as against couldn't be read."""
    return not any(x.read_at is not None for x in reads) and any(x.under_way for x in reads)


def unread(reads: list[Reading[Any]]) -> tuple[str, str] | None:
    """The figure and note of a part none of whose reads has come back: being read, or, once every read has been
    tried and failed, that it couldn't be and why. None once one has come back. Never a zero it doesn't know."""
    if any(x.read_at is not None for x in reads):
        return None
    if still_reading(reads):
        return pages.reading_mark(), ""
    return mark("unknown", COULDNT), e(reads[0].error)


def part_unread(read: Reading[Any] | None) -> tuple[str, str] | None:
    """`unread` of one kept read; None when the page was given its value as it is (tests)."""
    return unread([read]) if read is not None else None


def read_of(reads: list[Reading[Any]]) -> str:
    """"N of M read" while some of a part's reads haven't come back (being read, or failed), else ""."""
    got = sum(1 for x in reads if x.read_at is not None)
    return f"{got} of {len(reads)} read" if got < len(reads) else ""


def runs_reading(r: Reads) -> bool:
    """The runs' first read is under way (as against failed)."""
    return r.runs_read is not None and still_reading([r.runs_read])


def runs_unknown(r: Reads) -> tuple[str, str] | None:
    """Why the runs aren't known, as a figure and a note: being read, or the run log couldn't be read and why; None
    when they are known (none in the window is known too)."""
    if (got := part_unread(r.runs_read)) is not None:
        return got[0], f"the run log: {got[1] or pages.FIRST_READ}"
    if r.runs_read is not None and r.runs_read.error:  # a later refresh failed: the runs are unknown, never none
        return mark("unknown", COULDNT), f"the run log: {e(r.runs_read.error)}"
    return None


def waits_unknown(r: Reads) -> tuple[str, str] | None:
    """What waits for the principal before its first read comes back, as a figure and a note (being read, or why it
    couldn't be); None once it is known, so an empty queue is "nothing" only when it was read."""
    if r.waiting or r.inbox is None or (got := unread([r.inbox])) is None:
        return None
    return got[0], f"the queue: {got[1] or pages.FIRST_READ}"


def problem_reads(r: Reads) -> list[Reading[Any]]:
    """The kept reads `problems` looks at, besides the engine's state and the run log: the one list both use."""
    return [*(gh.ci for gh in r.github.values()), *r.ci.values(), *(x for x in (r.production, r.costs) if x)]


class BrokenUnread(NamedTuple):
    reading: bool  # under way (as against failed)
    part: str  # "" while reading; else the first failed read's source ("the run log")
    why: str  # "" while reading; else its reason, as the reading carries it


def broken_unread(r: Reads) -> BrokenUnread | None:
    """What is broken has not been fully read: the engine's state, the run log or one of `problem_reads` has not come
    back for the first time, so an empty list of problems is not "nothing broken". Under way, or failed and why."""
    firsts = [x for x in (r.runs_read, *problem_reads(r)) if x is not None and x.read_at is None]
    if r.live.reading or any(x.under_way for x in firsts):
        return BrokenUnread(True, "", "")
    if firsts:
        bad = firsts[0]
        return BrokenUnread(False, bad.source or "a source", bad.error)
    return None


def joined(*parts: str) -> str:
    return ", ".join(x for x in parts if x)


def flow_name(r: Reads, project: str, process: str) -> str:
    """A flow as its project names it (its `name`), else its id."""
    snap = r.live.snap
    repo = next((x for x in snap.repos if x.project == project), None) if snap else None
    return str(repo.processes.get(process, process)) if repo else process


def task_titles(r: Reads) -> dict[tuple[str, str], str]:
    """(project, task key) → the task's title, from the boards read so far."""
    return {(p, k): t for p, read in r.backlog.items() if isinstance(read.value, Tasks)
            for k, t in read.value.titles.items()}


def step_name(r: Reads, project: str, process: str, step: str) -> str | None:
    """A step as its flow names it; None while its project's flows aren't read (or couldn't be): never its id."""
    read = r.steps.get(project)
    names = read.value if read is not None else None
    if names is None:
        return None
    return str(names.get(process, {}).get(step) or step)


def names_note(r: Reads, projects: list[str]) -> str:
    """Why a step shows "—": its project's flows couldn't be read (and why), are being read, or aren't served here."""
    reads = [r.steps.get(p) for p in projects]
    failed = next((x.error for x in reads if x is not None and x.value is None and x.error), "")
    if failed:
        return f'<p class="note">— : the step names couldn’t be read: {e(failed)}</p>'
    if any(x is not None and x.value is None for x in reads):
        return f'<p class="note">— : {pages.reading_mark()} the step names</p>'
    if any(x is None for x in reads):
        return '<p class="note">— : a project the engine doesn’t serve here, so its step names aren’t read</p>'
    return ""


def several_projects(r: Reads) -> bool:
    return r.live.snap is not None and len({x.project for x in r.live.snap.repos}) > 1


def subject_words(r: Reads, run: Any) -> str:
    """What a run is on, as a page names it: a task by its title (its project too when there are several), else its
    target's `display` ("#12" while the title isn't read), else its flow's name."""
    target = factory_targets.BY_KEY.get(run.target)
    if target is None or not run.subject:
        return flow_name(r, run.project, run.process)
    board = r.backlog.get(run.project)
    tasks = board.value if board is not None else None
    title = tasks.titles.get(run.subject, "") if isinstance(tasks, Tasks) else ""
    words = title or str(target.display(run.subject))
    return f"{pages.project_label(run.project)} · {words}" if several_projects(r) else words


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


def off_by_choice(schedule: ops.ScheduleView) -> bool:
    """A flow that runs one at a time and was never turned on (dispatch): off is its normal state, so nothing to show."""
    return schedule.coalesce and schedule.paused and schedule.note == schedules.NEW_FLOW_NOTE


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
            out.append(Problem(m["state"], m["word"], f'<strong>{link("/costs", m["label"])}</strong>',
                               e(f'{m["window"]}: {m["used"]} of {m["limit"]}' + (" · stops runs" if m["hard"]
                                                                                   else ""))))
    if snap is not None:
        out += failed_runs(r, form)
        for repo in snap.repos:  # a flow's paused schedule: new (run it once by hand first) or after failures
            for fs in repo.flows:
                if not fs.schedule.paused:
                    continue
                new = fs.schedule.note == schedules.NEW_FLOW_NOTE
                if off_by_choice(fs.schedule):
                    continue
                act = actions(confirm_button("flow-run", {"project": repo.project, "process": fs.process,
                                                          "schedule": str(fs.index)}, "Run once now…"),
                              confirm_button("resume", {"schedule": fs.schedule.schedule_id}, "Turn on…", quiet=True)
                              if fs.schedule.coalesce else
                              post_form("resume", {"schedule": fs.schedule.schedule_id}, "Resume its schedule", form,
                                        css="secondary")) if form else ""
                out.append(Problem("paused", "Waits for a first run by hand" if new else "Schedule paused",
                                   f'<strong>{link(flow_url(repo.project, fs.process), f"{repo.label} · {fs.process}")}'
                                   '</strong>', e("Its schedule starts once the flow has run once and you resume it."
                                                  if new else f"Its note: {fs.schedule.note or 'none'}"), act))
    return out


def failed_runs(r: Reads, form: str) -> list[Problem]:
    """Work whose latest run failed, with why: it leaves the list while any run on it is open (a new one, or an older
    one resumed), and when a newer run on it ends otherwise."""
    def on(run: Any) -> tuple[str, str, str]:
        return (run.project, run.target, run.subject or run.process)

    seen = {on(run) for run in r.runs if not run.ended}
    out = []
    for run in r.runs:  # newest first
        if run.result == "skipped":
            continue
        if on(run) in seen:
            continue
        seen.add(on(run))
        if run.executor != "engine" or run.result != "failed":
            continue
        where = link(pages.run_url_of(run.project, run.process, run.id),
                     f"{pages.project_label(run.project)} · {run.process} {run.about}".strip())
        act = (actions(confirm_button("flow-resume", {"run": run.id}, "Resume…", quiet=True))
               if form and runlog.resumable(run) else "<strong>What to do:</strong> open it, then start a new run")
        out.append(Problem("failed", "Run failed", f"<strong>{where}</strong>", e(runlog.why(run)), act))
    return out


def spend_usual(costs: Any) -> float | None:
    """A usual day's spend: the median of the USUAL_DAYS days before today (none from fewer than three)."""
    before = [float(v) for _, v in costs.by_day[:-1]][-USUAL_DAYS:]
    usual = ui_fmt.usual(before)
    return float(usual) if usual is not None else None


def waits_sentence(r: Reads) -> str:
    """The first sentence of the finding: what waits for the principal; "nothing" only once the queue was read."""
    if r.waiting:
        return f"{plural(len(r.waiting), 'decision')} {'waits' if len(r.waiting) == 1 else 'wait'} for you."
    if waits_unknown(r) is None:
        return "Nothing waits for you."
    return ("What waits for you is being read." if r.inbox is not None and still_reading([r.inbox])
            else "What waits for you couldn’t be read.")


def finding(r: Reads, settings: EngineSettings, broken: list[Problem]) -> str:
    """The first sentence: what waits for the principal, what is broken, the runs, the spend, the switch."""
    said = [waits_sentence(r)]
    failing = [p for p in broken if p.key != "paused"]
    paused = len(broken) - len(failing)
    if failing:
        said.append(f"{plural(len(failing), 'thing')} {'is' if len(failing) == 1 else 'are'} broken (below).")
    elif (unread_ := broken_unread(r)) is not None:
        said.append("What is broken is being read." if unread_.reading
                    else f"What is broken couldn’t be fully read: {unread_.part}.")  # the why is the vitals' note
    else:
        said.append("Nothing is broken.")
    if paused:
        said.append(f"{plural(paused, 'schedule')} {'is' if paused == 1 else 'are'} paused.")
    queue = ci_queue(r)
    if queue.waiting:
        said.append(f"CI: {plural(queue.waiting, 'job')} {'waits' if queue.waiting == 1 else 'wait'} for a runner, "
                    f"the longest {age(queue.longest)}.")
    if runs_reading(r):
        said.append("The runs are being read.")
    elif runs_unknown(r):
        said.append("The run log couldn’t be read, so the runs are unknown.")
    elif r.day:
        tail = "".join(f", {x}" for x in pages.tally_words(pages.run_tally(r.day)))
        said.append(f"{plural(len(r.day), 'run')} in the last 24 h{tail}.")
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
    waiting = waits_unknown(r) or (
        str(len(r.waiting)), f"asked {e(oldest)}" if r.waiting
        else f"{plural(r.answered_today, 'answer')} today" if r.answered_today else answers_unknown(r)
        or "nothing to answer")
    failing = [p for p in broken if p.key != "paused"]
    if not broken and (unread_ := broken_unread(r)) is not None:  # never "0, nothing broken" before it is read
        needs = ((pages.reading_mark(), f"what is broken: {pages.FIRST_READ}") if unread_.reading
                 else (mark("unknown", COULDNT),
                       e(ui_fmt.clip(f"{unread_.part} couldn’t be read ({unread_.why})", 40))))
    else:
        needs = (str(len(broken)), e(ui_fmt.clip(", ".join(p.word.lower() for p in failing or broken), 40))
                 if broken else "nothing broken")
    if (unknown := runs_unknown(r)) is not None:
        runs = unknown
    else:
        tally = pages.run_tally(r.day)
        bad = joined(f"{tally['didnt_finish']} didn’t finish" if tally["didnt_finish"] else "",
                     f"{tally['didnt_start']} didn’t start" if tally["didnt_start"] else "")
        runs = (f"{len(r.day)}" + (f' <span class="note">· {bad}</span>' if bad else ""),
                f"{len(r.day_before)} the 24 h before" + (f"; {tally['open']} still open" if tally["open"] else ""))
    costs = r.costs.value if r.costs else None
    if costs is None:
        spend = ((mark("unknown", "Couldn’t read"), e(r.costs.error)) if r.costs and r.costs.error
                 else (pages.reading_mark(), "the first read is under way"))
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
class Stop:
    """One stage of the flow of work, as measured: what sits in it, its oldest item's wait (None: no age to tell, or
    a stage that isn't a wait: only Waiting for you, CI's queue and PRs ready for review take part in the longest
    wait), what won't move by itself (a mark), and whether it couldn't be read."""

    name: str
    href: str
    figure: str
    note: str = ""
    oldest: float | None = None
    stuck: str = ""
    failed: bool = False


def _unit(n: int | str, unit: str) -> str:
    return f'{n} <span class="note">{e(unit)}</span>'


def unread_stop(name: str, href: str, reads: list[Reading[Any]]) -> Stop | None:
    """The stage while none of its reads has come back: being read, or couldn't read and why."""
    got = unread(reads)
    return Stop(name, href, got[0], got[1], failed=bool(got[1])) if got else None


def backlog_stop(r: Reads) -> Stop:
    reads = list(r.backlog.values())
    if not reads:
        return Stop("Backlog", "/backlog", "—", no_snapshot(r) if r.live.snap is None else "no project yet")
    if (waiting := unread_stop("Backlog", "/backlog", reads)) is not None:
        return waiting
    counts = [x.value.counts for x in reads if x.value is not None]
    partial = read_of(reads)
    if not counts:
        return Stop("Backlog", "/backlog", "—", joined("no project keeps its tasks in a tracker", partial))
    total = {k: sum(c.get(k, 0) for c in counts) for k in ("open", "blocked", "by_hand", "in_flow")}
    note = joined(f"{total['blocked']} blocked" if total["blocked"] else "",
                  f"{total['by_hand']} by hand" if total["by_hand"] else "")
    return Stop("Backlog", "/backlog", _unit(total["open"], "open"), joined(note or "none blocked", partial))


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


def open_runs(r: Reads) -> list[Any]:
    """Every project's open runs read so far (ops.FlowRunNow), oldest first."""
    return sorted((x for read in r.running.values() for x in (read.value or ())), key=lambda x: x.since)


def held_runs(r: Reads) -> list[Any]:
    """Open runs a hold keeps from going on (the spend switch): they wait for you, not for work."""
    return [x for x in open_runs(r) if x.held and not x.waits_for_you]


def running_stop(r: Reads) -> Stop:
    """Open runs that are working, by the step each is in, named as their flow names it: a run at a person's decision
    or held by the spend switch waits for you, and is counted there."""
    reads = list(r.running.values())
    if reads and (waiting := unread_stop("Running", "/runs", reads)) is not None:
        return waiting
    partial = read_of(reads)
    going = [x for x in open_runs(r) if not x.waits_for_you and not x.held and x.support_case is None]
    if not going:
        return Stop("Running", "/runs", "0", joined("no run in progress", partial))
    usual = step_usuals(r.runs)
    flows = {x.process for x in going}
    rows = []
    for x in going:
        since = _ts(x.since)
        step = x.step or "between steps"
        where = f"{step} in {x.flow}" if len(flows) > 1 else step
        rows.append((where, (x.process, x.step_id), r.now - since if since is not None else None))
    by: dict[str, int] = {}
    for where, _, _ in rows:
        by[where] = by.get(where, 0) + 1
    at = ", ".join(f"{n} at {where}" for where, n in sorted(by.items(), key=lambda i: -i[1]))
    slow = [(where, key, t) for where, key, t in rows if t is not None and (u := usual.get(key)) and t > SLOW * u]
    flag = mark("degraded", f"{len(slow)} slow") if slow else ""
    if slow:
        where, key, t = max(slow, key=lambda x: x[2] or 0)
        at += f"; {where} for {age(t)}, usually {age(usual[key])}"
    if runs_unknown(r):
        at += "; no usual to compare: " + ("the runs are being read" if runs_reading(r)
                                           else "the run log couldn’t be read")
    return Stop("Running", "/runs", _unit(len(going), "run" if len(going) == 1 else "runs"), joined(e(at), partial),
                stuck=flag)


def waiting_stop(r: Reads) -> Stop:
    """What waits for the principal: decisions, and runs held by the spend switch, the oldest's wait."""
    held = held_runs(r)
    n = len(r.waiting) + len(held)
    if not n:
        return Stop("Waiting for you", pages.INBOX, "0", "nothing to answer")
    since = [t for t in [_ts(w.get("since")) for w in r.waiting] + [_ts(x.since) for x in held] if t is not None]
    oldest = r.now - min(since) if since else None
    holds = ", ".join(f"{plural(k, 'run')} {runlog.HOLDS.get(why, why)}" for why, k in
                      sorted({x.held: sum(1 for y in held if y.held == x.held) for x in held}.items()))
    note = joined(holds, f"the oldest has waited {age(oldest)}" if oldest is not None else "")
    unit = ("decision" if n == 1 else "decisions") if not held else "waiting"
    return Stop("Waiting for you", pages.INBOX, _unit(n, unit), e(note), oldest)


def prs_stop(r: Reads) -> Stop:
    """The factory's open PRs; the oldest ready for review is a wait (a draft is still being worked on)."""
    reads = [gh.prs for gh in r.github.values()]
    if not reads:
        return Stop("Factory PRs", "/projects", "—", no_snapshot(r) if r.live.snap is None else "no project yet")
    if (waiting := unread_stop("Factory PRs", "/projects", reads)) is not None:
        return waiting
    partial = read_of(reads)
    prs = [pr for read in reads for pr in (read.value or ())]
    if not prs:
        return Stop("Factory PRs", "/projects", "0", joined("none open", partial))
    opened = [t for pr in prs if not pr.draft and (t := _ts(pr.created)) is not None]
    oldest = r.now - min(opened) if opened else None
    drafts = sum(1 for pr in prs if pr.draft)
    note = joined(f"the oldest ready for review open {age(oldest)}" if oldest is not None else "",
                  f"{drafts} draft, still being worked on" if drafts == 1 else f"{drafts} drafts, still being worked on"
                  if drafts else "", partial)
    return Stop("Factory PRs", "/projects", _unit(len(prs), "open"), note, oldest)


STOPPED = "can’t tell while the engine isn’t answering"  # the projects come from the engine's snapshot


def no_snapshot(r: Reads) -> str:
    """Why a part that needs the engine's projects shows none: its first read is under way, or it isn't answering."""
    return "being read: the engine’s first read is under way" if r.live.reading else STOPPED


def ci_stop(r: Reads) -> Stop:
    if not r.ci:
        return Stop("CI", "/ci", "—", no_snapshot(r) if r.live.snap is None else "no project runs CI through the factory")
    reads = list(r.ci.values())
    if (waiting := unread_stop("CI", "/ci", reads)) is not None:
        return waiting
    q = ci_queue(r)
    note = joined(f"{q.running} running" if q.running else "", f"the longest wait {age(q.longest)}" if q.waiting else "",
                  f"{q.free} of {q.online} own runners free" if q.online else "")
    flag = mark("stuck", f"{q.stuck} stuck") if q.stuck else ""
    return Stop("CI", "/ci", _unit(q.waiting, "queued"), joined(note or "nothing waits for a runner", read_of(reads)),
                q.longest, flag)


def production_unread(r: Reads, name: str) -> Stop | None:
    if r.production is None:
        return Stop(name, "/production", "—", no_snapshot(r))
    return unread_stop(name, "/production", [r.production])


def release_stop(r: Reads) -> Stop:
    if (waiting := production_unread(r, "Release")) is not None:
        return waiting
    prod = r.production.value if r.production else None
    nexts = [n for p in (prod.products if prod else ()) for n in p.next]
    if not nexts:
        return Stop("Release", "/production", "—", "no product decides its releases here yet")
    by = {k: sum(1 for n in nexts if n.state == k) for k in RELEASE_KEYS}
    moving = sum(by.values())
    words = {"ships": "ships next", "waits": "waits for you", "rolling": "rolling out", "held": "held",
             "paused": "paused"}
    unknown = sum(1 for n in nexts if n.state == "unknown")
    note = ", ".join([f"{by[k]} {words[k]}" for k in RELEASE_KEYS if by[k]]
                     + ([f"{unknown} can’t tell yet"] if unknown else [])) or "every environment up to date"
    flag = mark("stopped", f"{by['held']} held") if by["held"] else ""
    return Stop("Release", "/production", _unit(moving, "on the way"), note, None, flag)


def product_health(p: Any) -> str:
    """A product's health: its worst instance's, read the Production page's way; one that can't be read is unknown."""
    return "unknown" if p.problem else pages.serving_state(p.instances)


def production_stop(r: Reads) -> Stop:
    if (waiting := production_unread(r, "Production")) is not None:
        return waiting
    prod = r.production.value if r.production else None
    if prod is None or not prod.products:
        return Stop("Production", "/production", "—", "no product declares its production yet")
    states = [product_health(p) for p in prod.products]
    healthy, down = states.count("healthy"), states.count("down")
    unchecked = states.count("unchecked")
    note = joined(f"{unchecked} not checked" if unchecked else "",
                  f"{states.count('unknown')} can’t tell" if "unknown" in states else "",
                  f"{states.count('degraded')} degraded" if "degraded" in states else "")
    flag = mark("stopped", f"{down} down") if down else ""
    return Stop("Production", "/production", _unit(f"{healthy} of {len(states)}", "healthy"), note, None, flag)


def stops(r: Reads) -> list[Stop]:
    return [backlog_stop(r), running_stop(r), waiting_stop(r), prs_stop(r), ci_stop(r), release_stop(r),
            production_stop(r)]


def flow_html(r: Reads) -> str:
    """The flow of work: each stage's count, the waiting stage whose oldest item has waited longest marked."""
    found = stops(r)
    aged = [s for s in found if s.oldest is not None and s.oldest > 0]
    longest = max(aged, key=lambda s: s.oldest or 0.0) if aged else None
    rail = str(ui.rail([ui.Stage(s.name, s.href, s.figure, s.note, " ".join(
        x for x in (s.stuck, mark("bottleneck") if s is longest else "") if x)) for s in found],
        "Where work is now, from the backlog to production"))
    failed = [s.name for s in found if s.failed]
    said = (f"Work has waited longest at {longest.name}: {age(longest.oldest)}." if longest
            else "Nothing is waiting where it could be read." if failed else "Nothing is waiting anywhere.")
    if failed:
        said += f" Couldn’t read {', '.join(failed)}."
    why = info("Each stage counts what sits in it now. ▽ Longest wait marks, of the stages where work waits for "
               "someone (you, a CI runner, a review of a PR that isn’t a draft), the one whose oldest item has waited "
               "longest; ! marks what won’t move by itself. A run is slow in a step past twice that step’s usual (the "
               "median of the last 14 days).")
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
        rows.append(("Run a flow", '<form method="get" action="/confirm" class="inline"><input type="hidden" '
                     'name="action" value="flow-run"><label class="sr" for="qa-flow">Flow</label>'
                     f'<select id="qa-flow" name="flow">{options}</select>'
                     '<button type="submit" class="quiet">Run now…</button></form>'))
    trackers = [p for p, read in r.backlog.items() if read.value is not None]
    if trackers:
        options = "".join(f'<option value="{e(p)}">{e(pages.project_label(p))}</option>' for p in trackers)
        rows.append(("New task", '<form method="get" action="/backlog/new" class="inline">'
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
    elif (got := part_unread(r.plan_read)) is not None:  # never "up to date" before the deploy plan is read
        rows.append(("Engine code", f'{got[0]} <span class="note">the deploy plan{": " + got[1] if got[1] else ""}'
                     "</span>"))
    else:
        rows.append(("Engine code", mark("done", "Up to date")))
    rows.append(("Engine updates itself", 'Like any product: when a merge passes CI is set by its release gate on '
                 f'{link("/production", "the Production page")}, where the code comes from by '
                 '<code>factory engine deploy-source</code>.'))
    if r.waiting:
        rows.append(("Decisions", link(pages.INBOX, f"Answer {plural(len(r.waiting), 'decision')} in the Inbox")))
    why = info("Each opens what it changes first: a run and a deploy have a confirm page, a task its form, the "
               "switch asks before it turns on. Turning it off stops runs that haven’t started a session yet.")
    return str(ui.card("Quick actions", str(ui.facts(rows)), "actions", why))


def waiting_part(r: Reads, settings: EngineSettings, form: str) -> str:
    """Every decision that waits for you, oldest first, answered here with one click: each needs you, so none folds."""
    if not r.waiting:
        return ""
    return inbox_html(r.waiting, titles=task_titles(r), total=len(r.waiting), form=form)


def needs_html(broken: list[Problem]) -> str:
    items = [f'{mark(p.key, p.word)} {p.what}' + (f'<div class="note">{p.why}</div>' if p.why else "")
             + (f"<div>{p.act}</div>" if p.act else "") for p in broken]
    body = ui_detail.plain_list(items) if broken else empty("Nothing needs you right now.")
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


def backlog_cell(r: Reads, project: str) -> str:
    read = r.backlog.get(project)
    url = "/backlog?" + urlencode({"project": project})
    if read is None:
        return "—"
    if read.read_at is None:
        return shown(read, "", quiet=True)
    if read.value is None:
        return '<span class="note">no tracker</span>'
    n = read.value.counts
    said = f"{n['open']} open" + (f", {n['waits']} {'waits' if n['waits'] == 1 else 'wait'} for you" if n["waits"]
                                  else "") + (f", {n['blocked']} blocked" if n["blocked"] else "")
    return shown(read, link(url, said), quiet=True)


def flows_cell(repo: ops.RepoView) -> str:
    n = len(repo.processes)
    flows = [f for f in repo.flows if not off_by_choice(f.schedule)]
    if not flows:
        return f'{n} <span class="note">none on a schedule</span>' if n else "—"
    paused = sum(1 for f in flows if f.schedule.paused)
    on = len(flows) - paused
    return f'{n} <span class="note">{on} on a schedule</span>' + (f" {mark('paused', f'{paused} paused')}"
                                                                   if paused else "")


def ci_now_cell(r: Reads, project: str) -> str:
    read = r.ci.get(project)
    if read is None:
        return "—"
    snap = read.value
    if snap is None:
        return shown(read, "", quiet=True)
    q = ci_model.queue([snap], r.now)
    said = joined(f"{q.waiting} queued" if q.waiting else "", f"{q.running} running" if q.running else "")
    out = mark("stuck", f"{q.stuck} stuck") + " " if q.stuck else ""
    url = "/ci/project?" + urlencode({"project": project})
    return out + link(url, said or "idle")


NEXT_ORDER = ("held", "empty", "waits", "rolling", "ships", "paused", "unknown", "current", "nothing", "elsewhere")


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
        states = [product_health(p) for p in prod.products]
        said.append(f"{len(states)} in production, {states.count('healthy')} healthy" if states
                    else "none in production yet")
    flows = sum(len(x.processes) for x in snap.repos)
    on = sum(1 for x in snap.repos for f in x.flows if not f.schedule.paused)
    said.append(f"{plural(flows, 'flow')}, {on} on a schedule")
    counts = [x.value.counts for x in r.backlog.values() if x.value is not None]
    if counts:
        said.append(f"{sum(c['open'] for c in counts)} open tasks")
    reads = [gh.prs for gh in r.github.values()]
    if reads and unread(reads) is None:  # a count from the PRs read, never a zero it doesn't know
        prs = [pr for read in reads for pr in (read.value or ())]
        said.append(joined(plural(len(prs), "factory PR"), read_of(reads)))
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
    prs_read = prs_stop(r)
    rel = release_stop(r)
    prod = production_stop(r)
    counts = [x.value.counts for x in r.backlog.values() if x.value is not None]
    foot = ["All", f"{failing} failing" if failing else ("all passing" if cis else "—"),
            ", ".join(x for x in (f"{q.waiting} queued" if q.waiting else "", f"{q.stuck} stuck" if q.stuck else "")
                      if x) or ("idle" if r.ci else "—"),
            prs_read.figure, rel.figure, prod.figure, str(sum(len(x.processes) for x in snap.repos)),
            f"{sum(c['open'] for c in counts)} open" if counts else "—"]
    reads = ([x for gh in r.github.values() for x in (gh.ci, gh.prs)] + list(r.backlog.values())
             + list(r.ci.values()) + ([r.live.read] if r.live.read else []))
    tbl = str(ui.table([Col("Project", phone=False), Col("Main CI"), Col("CI now"), Col("Factory PRs"),
                        Col("Release"), Col("Production"), Col("Flows"), Col("Tasks")], rows,
                       empty_text="No repos yet: add one on Projects.", foot=foot if rows else None))
    return (f'<section class="part"><h2>{link("/projects", "Projects")}</h2><p class="note">{e(census(r))}</p>'
            + live_region("projects", readings.every(*reads), (as_of(*reads, now=r.now) if reads else "") + tbl) + "</section>")


# ---- the trends: small charts of the last 14 days -----------------------------------------------------------------

def run_mark(run: Any) -> tuple[str, str]:
    """A run's state as a status key and its word: its result once it ended, else running."""
    if run.ended:
        return pages.RUN_RESULT_MARKS.get(run.result or "", ("unknown", run.result or "Unknown"))
    if run.held:
        return ("paused", pages.runlog_holds(run.held, getattr(run, "data", None)))
    return ("running", "Running")


def by_day(r: Reads, settings: EngineSettings) -> list[str]:
    """The trend's days in the engine's time zone, oldest first, today last (ISO dates)."""
    today = datetime.fromtimestamp(r.now, settings.zone).date()
    return [(today - timedelta(days=i)).isoformat() for i in range(TREND_DAYS - 1, -1, -1)]


def day_words(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%a} {d.day} {d:%b}"


def peak_words(days: list[str], values: list[float], figure: Callable[[float], str]) -> str:
    """A day chart's direct labels: today's value and the peak's, with its day ("today 3 · the peak 7, Tue 12 Nov")."""
    if not values:
        return ""
    top = max(range(len(values)), key=lambda i: values[i])
    today = f"Today {figure(values[-1])}"
    if top == len(values) - 1 or values[top] <= values[-1]:
        return today + (", the peak" if values[-1] else "")
    return f"{today} · the peak {figure(values[top])}, {day_words(days[top])}"


def runlog_unread(r: Reads, title: str, href: str) -> str | None:
    """A trend's tile while the runs aren't known (being read, or why not), else None."""
    if (unknown := runs_unknown(r)) is None:
        return None
    return tile(title, href, f'<p>{unknown[0]} <span class="note">{unknown[1]}</span></p>')


def runs_trend(r: Reads, settings: EngineSettings) -> str:
    """Runs per day, counted the Runs page's way (pages.run_outcome): finished or open solid, didn't finish hollow,
    didn't start dashed."""
    if (unknown := runlog_unread(r, "Runs per day", "/runs")) is not None:
        return unknown
    days = by_day(r, settings)
    parts = {k: dict.fromkeys(days, 0.0) for k in pages.RUN_OUTCOMES}
    for x in r.runs:
        d = datetime.fromtimestamp(_started(x), settings.zone).date().isoformat()
        if d in parts["open"]:
            parts[pages.run_outcome(x)][d] += 1
    tally = {k: int(sum(v.values())) for k, v in parts.items()}
    total = sum(tally.values())
    if not total:
        return tile("Runs per day", "/runs", empty(f"No flow ran in the last {TREND_DAYS} days."), fact="0")
    whole = [sum(parts[k][d] for k in pages.RUN_OUTCOMES) for d in days]
    chart = str(ui.bars([parts["finished"][d] + parts["open"][d] for d in days],
                        f"Runs per day, the last {TREND_DAYS} days, today last",
                        last=peak_words(days, whole, lambda v: str(int(v))),
                        hollow=[parts["didnt_finish"][d] for d in days],
                        dashed=[parts["didnt_start"][d] for d in days], wide=True, now=False))
    key = str(ui.legend(("now", "finished or still open"), ("hollow", "didn’t finish"),
                        *((("dashed", "didn’t start"),) if tally["didnt_start"] else ())))
    waits = {str(w.get("run")) for w in r.waiting}
    latest_of: dict[tuple[str, str], str] = {}  # each flow's latest run: one that didn't finish is that flow failing now
    for x in r.runs:  # newest first
        latest_of.setdefault((x.project, x.process), x.id)

    def needs(x: Any) -> bool:
        return x.id in waits or (latest_of[(x.project, x.process)] == x.id and pages.run_outcome(x) == "didnt_finish")
    shown, folded = ui_list.fold(r.runs, needs, r.glance)
    latest = ui_detail.plain_list(f'{mark(*run_mark(x))} '
                                  f'{link(pages.run_url_of(x.project, x.process, x.id), subject_words(r, x))} '
                                  f'<span class="note">{e(flow_name(r, x.project, x.process))} · '
                                  f'{e(pages.since_words(x.started))}</span>' for x in shown)
    if folded:
        latest += f'<p class="note">{link("/runs", plural(len(folded), "more run"))}</p>'

    said = ", ".join(pages.tally_words(tally)) or "all finished"
    return tile("Runs per day", "/runs", chart + key + latest,
                fact=f'{total} <span class="note">in {TREND_DAYS} days · {said}</span>')


def spend_trend(r: Reads) -> str:
    read = r.costs
    if read is None or read.value is None:
        return tile("Spend per day", "/costs", f"<p>{shown(read, '')}</p>" if read else empty("Not read yet."))
    c = read.value
    usual = spend_usual(c)
    window = c.by_day[-TREND_DAYS:]  # the engine's days (ops.costs_view), today last
    days, values = [d for d, _ in window], [float(v) for _, v in window]
    chart = str(ui.bars(values, f"Spend per day, the last {len(values)} days, today last", wide=True,
                        last=peak_words(days, values, lambda v: str(usd(v)))))
    key = str(ui.legend(("now", "today"), ("", "the days before")))
    meters = c.meters
    if meters:
        rising = ui_detail.BUDGET_STATES  # the budget's states are status keys, rising: the worst is the last
        worst = max(meters, key=lambda m: rising.index(m["state"]) if m["state"] in rising else 0)
        said = f'{worst["label"]}: {worst["used"]} of {worst["limit"]}'
        budget = (ui_detail.meter(float(worst["pct"]), 100.0, said, worst["state"], worst["word"])
                  if worst["state"] in rising and worst.get("pct") is not None
                  else f'{mark(worst["state"], worst["word"])} <span class="note">{e(said)}</span>')
    else:
        budget = '<span class="note">No budgets set: they live in <code>[[budgets]]</code> (Costs says how).</span>'
    fact = usd(c.today) + (f' <span class="note">today · a usual day {usd(usual)}</span>' if usual is not None
                           else ' <span class="note">today</span>')
    return tile("Spend per day", "/costs", chart + key + f"<p>{budget}</p>" + as_of(read, now=r.now), fact=fact)


def ci_trend(r: Reads) -> str:
    """Minutes per CI run, the newest across projects: the wait for a runner hollow on top of the run."""
    if not r.ci:
        return tile("CI minutes per run", "/ci", empty(no_snapshot(r)[0].upper() + no_snapshot(r)[1:] + "." if r.live.snap is None
                                                       else "No project runs CI through the factory."))
    reads = list(r.ci.values())
    if (got := unread(reads)) is not None:
        return tile("CI minutes per run", "/ci", f"<p>{got[0]} <span class=\"note\">{got[1]}</span></p>"
                    if got[1] else as_of(*reads, now=r.now))
    pipes = sorted((p for snap in snapshots(r) for p in snap.pipelines if p.state in ("passed", "failed")
                    and p.took() is not None and (p.created or 0) >= r.now - timedelta(days=TREND_DAYS).total_seconds()),
                   key=lambda p: p.created or 0)  # the trend's days, as every trend on the page
    if len(pipes) < FEW:
        return tile("CI minutes per run", "/ci", empty(f"{plural(len(pipes), 'finished run')} so far: too few to "
                                                       "draw."))
    waited = [p.waited(r.now) for p in pipes]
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
    return tile("CI minutes per run", "/ci", chart + key + note + as_of(*reads, now=r.now), fact=fact)


def steps_trend(r: Reads) -> str:
    """Where flow time went in the trend window: each (flow, step)'s share of the time runs spent in steps, open steps
    counted to now (a step waiting for a decision is time too)."""
    if (unknown := runlog_unread(r, "Time per step", "/runs")) is not None:
        return unknown
    spent: dict[tuple[str, str, str], list[float]] = {}
    for x in r.runs:
        for st in x.steps:
            b = _ts(st.begun)
            end = _ts(st.ended) if st.ended else (r.now if not x.ended else None)
            if b is not None and end is not None:
                spent.setdefault((x.project, x.process, st.step), []).append(max(0.0, end - b))
    whole = sum(sum(v) for v in spent.values())
    if not whole:
        return tile("Time per step", "/runs", empty(f"No step ran in the last {TREND_DAYS} days."))
    open_steps = {(x.project, x.process, x.open_step.step) for x in r.runs if not x.ended and x.open_step}
    rows = []
    for (project, process, step), took in spent.items():
        note = (f"{ui_fmt.share(sum(took), whole)} · {plural(len(took), 'time')}"
                + (" · one still open" if (project, process, step) in open_steps else ""))
        named = step_name(r, project, process, step)
        rows.append((f'{e(named or "—")} <span class="note">{e(flow_name(r, project, process))}</span>', sum(took),
                     e(note)))
    rows.sort(key=lambda x: -x[1])
    project, process, step = max(spent, key=lambda k: sum(spent[k]))
    top = step_name(r, project, process, step)
    fact = f'{e(top or "—")} <span class="note">took the most, {e(str(ui_fmt.share(rows[0][1], whole)))}</span>'
    few = (f'<p class="note">From {plural(len(r.runs), "run")}: too few to say what is usual.</p>'
           if len(r.runs) < FEW else "")
    names = names_note(r, sorted({p for p, _, _ in spent}))
    rest = (f'<p class="note">{plural(len(rows) - r.glance, "more step")} took less</p>' if len(rows) > r.glance
            else "")
    return tile("Time per step", "/runs", str(ui.shares(rows[:r.glance], f"Share of flow time per step, the last "
                                                        f"{TREND_DAYS} days")) + rest + names + few, fact=fact)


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
    elif (got := part_unread(r.plan_read)) is not None:
        lines.append(f'<p>{got[0]} <span class="note">the deploy plan{": " + got[1] if got[1] else ""}</span></p>')
    if snap is not None:
        active = sum(1 for s in snap.schedules if not s.paused)
        lines.append(f'<p class="note">{plural(active, "schedule")} active, '
                     f'{len(snap.schedules) - active} paused · times in {e(settings.time_zone)}</p>')
    if r.live.read is not None:  # the engine's kept read: how old what this tile and the strip say is
        lines.append(as_of(r.live.read, now=r.now))
    return tile("Engine", "/engine", "".join(lines), fact=mark(key, word.removeprefix("Engine ").capitalize()))


def coming_html(r: Reads, settings: EngineSettings) -> str:
    """What runs next on its own: the next scheduled runs, soonest first, and what is paused."""
    snap = r.live.snap
    if snap is None:
        return pages.part("Coming up", pages.unreachable(r.live))
    flows = [(repo, fs) for repo in snap.repos for fs in repo.flows]
    upcoming = sorted(((repo, fs) for repo, fs in flows if not fs.schedule.paused and fs.schedule.next_run),
                      key=lambda x: x[1].schedule.next_run or datetime.max.replace(tzinfo=timezone.utc))
    paused = [(repo, fs) for repo, fs in flows if fs.schedule.paused and not off_by_choice(fs.schedule)]
    items = [f'{when(fs.schedule.next_run, settings)} '
             f'{link(flow_url(repo.project, fs.process), f"{repo.label} · {fs.process}")}'
             for repo, fs in upcoming[:r.glance]]  # none needs you: a glance, the rest counted
    if len(upcoming) > r.glance:
        items.append(f'<span class="note">{plural(len(upcoming) - r.glance, "more scheduled run")}</span>')
    items += [f'{mark("paused")} {link(flow_url(repo.project, fs.process), f"{repo.label} · {fs.process}")}'
              for repo, fs in paused]
    body = (ui_detail.plain_list(items) if items
            else empty("Nothing on a schedule: flows start by hand or on events."))
    return f'<section class="part" id="coming"><h2>{link("/projects", "Coming up")}</h2>{body}</section>'


def machines_window(r: Reads, settings: EngineSettings) -> str:
    if (got := part_unread(r.machines_read)) is not None:  # never "0" before the machine registry is read
        return tile("Machines", "/fleet", f'<p class="note">the machine registry{": " + got[1] if got[1] else ""}</p>',
                    fact=got[0])
    silent = [m for m in r.machines if (rep := pages.machine_report(m, r.now)).read_at is None or rep.stale(r.now)]
    items = ui_detail.plain_list(
        f'{mark("degraded", "Silent") if m in silent else mark("done", "Reporting")} {e(m.label)}'
        f'<span class="note"> · {e(", ".join(x.replace("-", " ") for x in m.roles) or "no role yet")}</span>'
        for m in r.machines)
    fact = (f"{len(r.machines)}" + (f' <span class="note">· {len(silent)} silent</span>' if silent else "")
            if r.machines else "0")
    planned = (f'<p class="note">{mark("planned")} · build boxes and Run sidecars. '
               f'Owner: {task_link(r, TOPOLOGY[0], TOPOLOGY[1])}</p>')
    return tile("Machines", "/fleet", items + planned, fact=fact)


def planned_windows(r: Reads) -> list[str]:
    return [planned(title, fills, task_link(r, key, name)) for title, fills, key, name in PLANNED]


# ---- the page -----------------------------------------------------------------------------------------------------

def page(settings: EngineSettings, r: Reads, form: str = "", notice: str = "") -> str:
    broken = problems(r, settings, form)
    slow = [x for x in (r.costs, r.production, *r.ci.values(), *r.backlog.values(), *r.running.values(),
                        *r.steps.values(), r.runs_read, r.machines_read, r.plan_read, r.answered, r.inbox,
                        r.live.read) if x]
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


def answers_unknown(r: Reads) -> str:
    """Why today's answers aren't counted yet ("" once they are): being read, or couldn't be read and why."""
    got = unread([r.answered]) if r.answered is not None else None
    if got is None:
        return ""
    return f"answers couldn’t be read: {got[1]}" if got[1] else "answers being read"


def answered_today(answered: list[dict[str, Any]], settings: EngineSettings) -> int:
    """How many decisions were answered since midnight, in the engine's time zone."""
    midnight = datetime.now(settings.zone).replace(hour=0, minute=0, second=0, microsecond=0)
    return sum(1 for a in answered if datetime.fromisoformat(a["time"]) >= midnight)


def since_trend() -> datetime:
    """Where the run log is read from: the trend window (the last 24 h and the 24 h before are inside it)."""
    return datetime.now(timezone.utc) - timedelta(days=TREND_DAYS)

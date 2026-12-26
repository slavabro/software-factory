"""The desk's pages as HTML strings, from what the server read (docs/designs/desk.md, "What it shows and does").

Pure: no I/O, so a test renders any state without a server. Every state is a word and a shape (`status.mark`), never
colour alone, and every string that isn't the desk's own (agent-written summaries and notes, PR titles, repo
config, file contents) goes through `e()`. No inline style or script: the desk serves CSP `default-src 'self'`, so
the look is one stylesheet, `/desk.css` (assets.STYLE: the design system's sheets). A page shows its action forms only when given
the form token (`form`); the notice after a change is built from what the engine says now, never from the form.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from engine import delivery, health as engine_health, ops, production, registry, schedules
from engine import settings as settings_mod
from engine.desk import figures
from engine.desk.repos import CI, PR, RepoGitHub
from engine import readings
from engine.readings import Reading
from engine.factory import display as display_mod
from engine.factory import deploy_policy, enginesource, flowgraph, flowlib, flowstats, identity, install, outputs, report_model, runlog, sdlc, status, ui, ui_detail, ui_fmt, ui_form, ui_frame
from engine.factory import flow as factory_flow
from engine.factory import targets as factory_targets
from engine.factory import agent as factory_agent
from engine.factory import ui_list
from engine.settings import NAMESPACE, EngineSettings, config_path

NAV = (
    ui_frame.NavSection((ui_frame.NavItem("/", "Overview", "overview"), ui_frame.NavItem("/inbox", "Inbox", "inbox"))),
    ui_frame.NavSection((ui_frame.NavItem("/backlog", "Backlog", "backlog"),
                         ui_frame.NavItem("/runs", "Runs", "runs")), "Work"),
    ui_frame.NavSection((ui_frame.NavItem("/projects", "All projects", "projects"),), "Projects"),
    ui_frame.NavSection((ui_frame.NavItem("/ci", "CI", "ci"),
                         ui_frame.NavItem("/production", "Production", "production")), "Shipping"),
    ui_frame.NavSection((ui_frame.NavItem("/flows", "Flows", "flows"), ui_frame.NavItem("/costs", "Costs", "costs"),
                         ui_frame.NavItem("/engine", "System", "system")), "Factory"))
PROJECT_TABS = (("backlog", "Backlog", "/backlog"), ("runs", "Runs", "/runs"), ("flows", "Flows", "/flows"),
                ("line", "Line", "/line"), ("ci", "CI", "/ci/project"), ("production", "Production", "/production/project"),
                ("review", "Review", "/review"), ("settings", "Settings", "/settings"), ("setup", "Setup", "/projects"))  # the first is where the sidebar's project leads
SYSTEM_TABS = (("Engine", "/engine"), ("Machines", "/fleet"), ("Rules", "/rules"))
DAYS = ("Sundays", "Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays")


@dataclass(frozen=True)
class Live:
    """What the engine's Temporal said for one page, or why it could not be read."""

    snap: ops.EngineSnapshot | None
    error: str = ""  # why there is no snapshot
    reachable: bool = True  # False: the server did not answer at all
    reading: bool = False  # True: its first read is under way, so nothing is known yet: neither up nor down
    # build → when its worker last polled; None when that read failed (pollers_error says why)
    pollers: dict[str, datetime] | None = field(default_factory=dict)
    pollers_error: str = ""
    read: Reading[Any] | None = field(default=None, compare=False)  # the kept read it came from: its age on the page


# The design system (sfactory/ui) owns escaping, marks, the page parts and how figures read; the desk's pages build
# on them and add only what is the desk's own (forms, drawers, the flow designer).
Col = ui.Col


def e(value: object) -> str:
    return str(ui.e(value))


def mark(key: str, word: str | None = None) -> str:
    return str(ui.mark(key, word))


def facts(rows: Iterable[tuple[str, str]]) -> str:
    return str(ui.facts(rows))


def lede(sentence: str) -> str:
    return str(ui.lede(sentence))


def strip(items: Iterable[tuple[str, str, str]]) -> str:
    return str(ui.strip(items))


def table(cols: list[Any], rows: Iterable[list[str]], cls: str = "", empty_text: str = "") -> str:
    return str(ui.table(cols, rows, cls, empty_text))


def part(title: str, body: str, info_html: str = "", anchor: str = "") -> str:
    """A group on the page (ui.section): space and a hairline, never a box."""
    return str(ui.section(title, body, info_html, anchor))


def details(summary: str, body: str, fact: str = "", open_: bool = False) -> str:
    return str(ui.details(summary, body, fact, open_))


def mechanics(rows: Iterable[tuple[str, str]], summary: str = "Technical details", fact: str = "") -> str:
    return str(ui.mechanics(rows, summary, fact))


def empty(text: str, how: str = "") -> str:
    return str(ui.empty(text, how))


# ---- small pieces -------------------------------------------------------------------------------------------------

def shown(read: Reading[Any], value_html: str, quiet: bool = False) -> str:
    """A live value with how current it is (ui.reading)."""
    return str(ui.reading(value_html, read.age(), read.error, read.stale(), read.source, quiet))


READ_AGAIN = "read-again"  # the page's one form for Try again (layout writes it, with the form token)


def try_again(read: Reading[Any]) -> str:
    """A failed reading's Try again: the reading-again action for its kind, through the page's one form (a person's
    event; the API's and the CLI's `reading-again` is the same service). "" when it didn't fail."""
    if not read.error or read.reader is None:
        return ""
    return (f' <button type="submit" class="quiet" form="{READ_AGAIN}" name="kind" value="{e(read.reader.kind)}">'
            "Try again</button>")


def as_of(*reads: Reading[Any], now: float | None = None) -> str:
    """When a section's live values were read: the one that says the most (failed, then stale, then oldest), its age
    taken at `now` (the page's own moment; the clock when None). A failed one offers to try again now."""
    if not reads:
        return ""
    worst = max(reads, key=lambda r: (r.read_at is None, bool(r.error), r.stale(now), r.age(now) or 0.0))
    said = str(ui.as_of(worst.age(now), worst.source, worst.error, worst.stale(now)))
    return said.replace("</p>", try_again(worst) + "</p>", 1) if worst.error else said


def read_note(read: Reading[Any] | None, what: str) -> str:
    """How current one reading is, in a list's finding line (ui.read_note); None: not asked for yet."""
    read = read if read is not None else Reading()
    return str(ui.read_note(what, read.age(), read.source, read.error, read.stale()))


def live_region(region: str, every: float, body: str) -> str:
    """A part of a page kept current while it is open (ui.live)."""
    return str(ui.live(region, every, body))


def zone(settings: EngineSettings) -> ZoneInfo:
    return settings.zone


def when(dt: datetime | None, settings: EngineSettings) -> str:
    """A moment in the engine's time zone, e.g. `Mon 16 Nov 06:00`; `—` for none."""
    if dt is None:
        return "—"
    local = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(zone(settings))
    return f'<time datetime="{e(local.isoformat())}">{e(local.strftime("%a %d %b %H:%M"))}</time>'


def ago(seconds: float | None) -> str:
    return str(ui_fmt.ago(seconds))


def cron_words(cron: str) -> str:
    """A cron in words where it is a plain daily or weekly time (`Mondays 06:00`), else the cron itself."""
    if cron in ("", "off"):
        return "no schedule: events and runs by hand only"
    parts = cron.split()
    if len(parts) != 5 or not (parts[0].isdigit() and parts[1].isdigit()) or parts[2:4] != ["*", "*"]:
        return cron
    at, dow = f"{int(parts[1]):02d}:{int(parts[0]):02d}", parts[4]
    if dow == "*":
        return f"Daily {at}"
    if dow == "1-5":
        return f"Weekdays {at}"
    if re.fullmatch(r"[0-7](,[0-7])*", dow):
        return f"{', '.join(DAYS[int(d) % 7] for d in dow.split(','))} {at}"
    return cron


def ui_url(settings: EngineSettings, *path: str) -> str:
    """A page of Temporal's own UI for the engine's namespace (each path part encoded: IDs hold slashes)."""
    base = f"http://localhost:{settings.ui_port}/namespaces/{NAMESPACE}"
    return "/".join([base, *(quote(p, safe="") for p in path)])


def link(href: str, text: str, external: bool = False) -> str:
    return f'<a href="{e(href)}">{e(text)}{" ↗" if external else ""}</a>'


def short(commit: str | None) -> str:
    return commit[:12] if commit else "unknown"


def health(live: Live) -> tuple[str, str, str]:
    """(status key, word, why) for the whole engine: running, degraded or stopped, with the reason in words
    (engine/health.py owns what it means)."""
    v = engine_health.vitals(live)
    return v.key, v.word, v.why


def ci_mark(read: Reading[CI], quiet: bool = True) -> str:
    """Main's latest CI run, as GitHub last said it: its state in a word and a shape, what failed, the run's link."""
    value = read.value
    if value is None:
        return shown(read, "")
    words = {"passing": ("done", "Passing"), "failing": ("failed", "Failing"), "running": ("running", "Running"),
             "none": ("unknown", "No runs")}
    key, word = words[value.state]
    out = mark(key, word)
    if value.failing:
        out += f' <span class="note">{e(", ".join(value.failing))}</span>'
    if value.url:
        out += " " + link(value.url, "run", external=True)
    return shown(read, out, quiet)


def prs_html(read: Reading[tuple[PR, ...]], quiet: bool = True) -> str:
    """The factory's open PRs, as GitHub last said them."""
    value = read.value
    if value is None:
        return shown(read, "")
    if not value:
        return shown(read, "none open", quiet)
    items = ui_detail.plain_list(f"{link(p.url, f'#{p.number}', external=True)} {e(p.title)}"
                                 f'{" (draft)" if p.draft else ""} <span class="note">{e(p.branch)}</span>' for p in value)
    return shown(read, f"{len(value)} open{items}", quiet)


def pins_html(pins: tuple[str, ...] | None) -> str:
    if pins is None:
        return mark("unknown") + ' <span class="note">its default branch could not be read</span>'
    if not pins:
        return "no pin"
    out = ", ".join(f"<code>{e(p[:12])}</code>" for p in pins)
    return out + (' <span class="note">(its pins differ)</span>' if len(pins) > 1 else "")


ACTIONS = ("production-deploy", "production-approve", "production-rollback", "production-pause", "production-resume",
           "production-retire",
           "production-settings",
           "fleet-code", "fleet-set", "fleet-remove", "spend-on", "spend-off", "deploy-source-set", "at-once-set", "pause", "resume", "add-repo",
           "remove-repo", "deploy", "flow-change",
           "draft-add", "draft-undo", "draft-discard", "draft-publish",
           "sdlc-init", "answer", "discuss", "trust-stop", "flow-run", "flow-stop", "flow-resume", "template-override", "ci-use", "ci-tick", "ci-settings",
            "act", "flow-projects", "task-sync", "tasks-settings", "reading-set", "reading-again", "settings-set",
            "engine-set", "feed-set", "user-set", "practice-set")
CONFIRM = ("production-deploy", "production-approve", "production-rollback", "production-pause", "production-retire",
           "production-resume", "production-settings", "deploy-source-set", "at-once-set", "fleet-remove", "spend-on", "remove-repo", "deploy", "flow-change", "sdlc-init", "flow-run", "flow-stop", "flow-resume",
           "draft-publish", "template-override", "ci-use", "ci-settings", "act", "flow-projects", "tasks-settings",
           "settings-set", "engine-set", "feed-set", "user-set", "practice-set")


def hidden(fields: dict[str, str]) -> str:
    return "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in fields.items())


def draft_form(fields: dict[str, str], inner: str, label: str, form: str, css: str = "settings-form",
               note: str = "") -> str:
    """A form whose answer goes into the flow's draft (nothing is published until the draft is reviewed)."""
    note_html = f'<span class="note">{e(note)}</span>' if note else ""
    return (f'<form method="post" action="/act/draft-add" class="{css}" data-dirty>{hidden({**fields, "form": form})}'
            f'<div class="settings">{inner}</div>'
            f'{ui.actions(f"<button type=\"submit\" class=\"secondary\">{e(label)}</button>", note_html)}</form>')


def draft_button(fields: dict[str, str], label: str, form: str, danger: bool = False) -> str:
    """One click into the draft (moves and removals: undoable there, reviewed before anything is published). A
    removal says so with its shape and word, never its colour alone."""
    css, text = ("danger", f'<span aria-hidden="true">✕</span> {e(label)}') if danger else ("secondary", e(label))
    return str(ui_form.inline_form("/act/draft-add", hidden({**fields, "form": form}),
                                   f'<button type="submit" class="{css}">{text}</button>'))


def post_form(action: str, fields: dict[str, str], label: str, form: str, inputs: str = "", css: str = "",
              busy: str = "") -> str:
    """A button that makes the change (`inputs`: the form's own fields, HTML); `css` "secondary" for one that isn't
    the page's main action; `busy` what it says while the change is made (desk.js; "Working…" by default)."""
    cls = f' class="{e(css)}"' if css else ""
    says = f' data-busy="{e(busy)}"' if busy else ""
    return str(ui_form.inline_form(f"/act/{action}", hidden({**fields, "form": form}),
                                   f'{inputs}<button type="submit"{cls}{says}>{e(label)}</button>'))


def confirm_url(action: str, fields: dict[str, str]) -> str:
    return "/confirm?" + urlencode({"action": action, **fields})


def confirm_button(action: str, fields: dict[str, str], label: str, quiet: bool = False, inputs: str = "") -> str:
    """A button that opens the action's confirm page (nothing changes yet); `quiet` for one that isn't the page's
    main action (removing something must never be the most prominent thing on a page); `inputs`: fields the person
    fills first (HTML)."""
    return (f'<form method="get" action="/confirm" class="inline">{hidden({"action": action, **fields})}{inputs}'
            f'<button type="submit"{" class=quiet" if quiet else ""}>{e(label)}</button></form>')


def actions(*forms: str) -> str:
    return f'<div class="actions">{"".join(forms)}</div>'


def notice(key: str, word: str, text: str) -> str:
    """What an action changed, read back from the engine after the redirect: a word and a shape, then the words; a
    screen reader announces it (detail.callout, live)."""
    return str(ui_detail.callout(key, e(text), word, live=True))


def alert(key: str, word: str, html: str) -> str:
    """What the page needs read before anything else (a problem, why a run ended): `html` is escaped by the caller."""
    return str(ui_detail.callout(key, html, word))


def change_started(subject: str = "", workflow: str = "") -> str:
    """A settings change: its settings.change run (`workflow`, the save's) is started, and opens the PR as it goes (a
    page never waits on a run). Read back from the run's record: the links its steps recorded (the PR) once they
    have, why it failed if it did, else that it runs; the region asks again until then. The one wording for every
    page that saves settings through a PR."""
    lead = f"{e(subject)}: " if subject else ""
    run = runlog.of_workflow(workflow) if workflow else None
    if run is None:
        return str(ui_detail.callout("running", f'{lead}the change runs now; its PR is opened in a moment '
                                     f'(<a href="/runs">Runs</a> shows its run); it applies once you merge it.',
                                     "Started", live=True))
    page = run_url_of(run.project, run.process, run.id)
    links = [link for out in runlog.outputs(run.id) for link in out.get("links") or [] if link.get("url")]
    if links:
        opened = ", ".join(f'<a href="{e(link["url"])}">{e(link.get("label") or link["url"])}</a>' for link in links)
        return str(ui_detail.callout("running", f"{lead}{opened} is open; the change applies once you merge it "
                                     f'(<a href="{e(page)}">its run</a>).', "PR opened"))
    if run.ended:
        return str(ui_detail.callout("failed", f'{lead}the change opened no PR: <a href="{e(page)}">its run</a> '
                                     "says why.", "Not opened"))
    return str(ui_detail.callout("running", f'{lead}the change runs now; its PR is opened in a moment '
                                 f'(<a href="{e(page)}">its run</a>); it applies once you merge it.', "Started",
                                 live=True))


# ---- page frame ---------------------------------------------------------------------------------------------------

FINE = ' class="fine"'  # on a phone the top bar leaves out what is well


def _s(n: int) -> str:
    """The verb's ending: "1 waits", "2 wait"."""
    return "s" if n == 1 else ""


@dataclass(frozen=True)
class DeskSettings(EngineSettings):
    """The engine's settings with what every page's frame shows, as the server read it (a page reads nothing)."""
    shell: ops.FrameState = ops.FrameState()
    form: str = ""  # the desk's form token: the page's Try again posts with it (READ_AGAIN)


def framed(settings: EngineSettings, shell: ops.FrameState, form: str = "") -> DeskSettings:
    return DeskSettings(**{f.name: getattr(settings, f.name) for f in fields(EngineSettings)}, shell=shell, form=form)


def project_url(project: str, tab: str = "backlog") -> str:
    """A project's place. The one builder of these addresses: `backlog_url`, `production_url` and `ci_pages.ci_url`
    start from it."""
    path = next(path for key, _, path in PROJECT_TABS if key == tab)
    return f"{path}?{urlencode({'project': project})}"


def place_url(shell: ops.FrameState, project: str) -> str:
    """Where a project's sidebar item leads: its Backlog; its Setup, which says what to fix, while it can't be read."""
    return project_url(project, "setup" if project in shell.broken else "backlog")


def sections(shell: ops.FrameState) -> list[ui_frame.NavSection]:
    """`NAV` with the projects listed and the waiting counts on their items."""
    waiting = dict(shell.waiting)
    names = identity.labels(set(shell.projects))
    out = []
    for section in NAV:
        items = [replace(x, count=sum(waiting.values())) if x.href == INBOX else x for x in section.items]
        if section.label == "Projects":
            items = [ui_frame.NavItem(place_url(shell, p), names[p], "project", waiting.get(p, 0))
                     for p in shell.projects] + items
        out.append(ui_frame.NavSection(items, section.label))
    return out


def system_tabs(here: str) -> str:
    return str(ui.tabs("System", [ui.Tab(label, href, current=href == here) for label, href in SYSTEM_TABS]))


def document(title: str, here: str, main: str, nav: Sequence[ui_frame.NavSection], status: str = "") -> str:
    """The one HTML document every page is, the preview's included (desk/preview.py)."""
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(title)} · Solo Desk</title><link rel="stylesheet" href="/desk.css">'
            '<script src="/desk.js" defer></script></head><body>'
            f'{ui_frame.frame("Solo Desk", nav, here, main, status)}</body></html>')


def layout(title: str, here: str, settings: EngineSettings, live: Live | None, body: str, *,
           head: Callable[..., str] = ui_frame.page_head, project: str = "", tab: str = "",
           back: tuple[str, str] = ("", "")) -> str:
    """A page of the Desk. `here`: the sidebar item it belongs to when it is no project's. `project`: whose page it is;
    one of the engine's lights its own item, anything else (a filter's "none", an unknown id) is not a place. With
    `tab` the page is that tab, under the project's name; with `back` (label, address) it is a page below one, with its
    own title and the way back above it. `head`: `frame.page_head` with what the page adds (`partial(page_head,
    primary=…, read=…)`); a tab's goes beside the project's name, without `count` (that is the project's line)."""
    shell = settings.shell if isinstance(settings, DeskSettings) else ops.FrameState()
    status = ""
    if total := sum(n for _, n in shell.waiting):
        status += f'<a href="{INBOX}">{mark("waiting", f"{total} wait{_s(total)} for you")}</a>'
    if not shell.read:
        status += f'<a href="{INBOX}">{mark("unknown", "What waits is not read")}</a>'
    if n := len(shell.broken):
        status += f'<a href="/projects">{mark("failed", f"{plural(n, 'project')} can’t be read")}</a>'
    if not settings.unattended:
        status += f'<a href="/">{mark("paused", "Runs off")}</a>'
    key, word, why = health(live) if live is not None else (*shell.health, "")
    if key:
        status += f'<a href="/engine"{FINE if key == "running" else ""}>{mark(key, word)}</a>'
    if lost := install.settings_problem(config_path()):
        body = alert("failed", "Settings missing", e(lost)) + body
    if why:
        body = alert(key, word, e(why)) + body
    top = ""
    if project in shell.projects:
        here = place_url(shell, project)
        if tab:
            places = [ui.Tab(label, project_url(project, key), current=key == tab) for key, label, _ in PROJECT_TABS]
            n = dict(shell.waiting).get(project, 0)
            waits = (f'<a href="{INBOX}?{urlencode({"project": project})}">'
                     f'{mark("waiting", f"{n} wait{_s(n)} for you")}</a>') if n else ""
            top = str(head(project_label(project), pills=waits)) + str(ui.tabs("Project", places))
    again = (f'<form id="{READ_AGAIN}" method="post" action="/act/reading-again" hidden>'
             f'<input type="hidden" name="form" value="{e(settings.form)}"></form>'
             if isinstance(settings, DeskSettings) and settings.form else "")
    return document(title, here, (top or str(head(title, back=back))) + body + again, sections(shell), status)


def tab_back(project: str, tab: str) -> tuple[str, str]:
    """The way back from a page below a project's tab: "shop · Runs" and its address."""
    return f"{project_label(project)} · {next(x for key, x, _ in PROJECT_TABS if key == tab)}", project_url(project, tab)


BELOW = {"/run": "/runs", "/decide": "/inbox", "/flow": "/flows", "/add-step": "/flows", "/skill": "/flows", "/setup": "/flows",
         "/templates": "/projects", "/template": "/projects", "/fleet": "/engine", "/deploy": "/engine"}


def place_of(address: str) -> tuple[str, str]:
    """(`here`, `project`) for a page that has no place of its own (a confirm step, an error, a file), from the
    address it goes back to."""
    url = urlsplit(address)
    top = "/" + url.path.strip("/").split("/")[0]
    return BELOW.get(top, top), dict(parse_qsl(url.query)).get("project", "")


def design_page(settings: EngineSettings, args: Mapping[str, str]) -> str:
    """Every component with sample data (desk/design_page.py)."""
    from engine.desk import design_page as design
    return layout("Sample runs", "", settings, None, design.body(args), head=design.head)


def unreachable(live: Live) -> str:
    """What a page shows instead of schedules when there is no snapshot (the header says why)."""
    if live.reading:
        return '<p class="empty">Schedules show once the engine\'s state is read: its first read is under way.</p>'
    if not live.reachable:
        return ('<p class="empty">Schedules show once the server answers again; '
                '<code>factory engine start</code> starts it.</p>')
    return '<p class="empty">Schedules show once the engine\'s state can be read again.</p>'


def problem_html(problem: schedules.Problem) -> str:
    """A repo the engine can't read: what is wrong (a shape and words), the reader's own words, and what to do."""
    return (f'{mark("failed", problem.what[0].upper() + problem.what[1:])}'
            f'<div class="note">{e(problem.detail)}</div><div><strong>What to do:</strong> {e(problem.fix)}</div>')


def schedules_html(repo: ops.RepoView, settings: EngineSettings) -> str:
    """The repo's flow schedules in a few words: the paused ones by name, the next run, and the rest folded. A repo
    that can't be read keeps the schedules it had, untouched, and says so."""
    if not repo.flows:
        if repo.problem is not None:
            return '<span class="note">none in the engine</span>'
        return '<span class="note">none: flows start by hand or on events</span>'

    def one(fs: ops.FlowSchedule) -> str:
        s = fs.schedule
        state = mark("paused") if s.paused else (f'next {when(s.next_run, settings)}' if s.next_run else "—")
        name = e(fs.process) if repo.problem is not None else link(flow_url(repo.project, fs.process), fs.process)
        return f'{name} {state}'

    paused = [f for f in repo.flows if f.schedule.paused]
    running = sorted((f for f in repo.flows if not f.schedule.paused),
                     key=lambda f: f.schedule.next_run.timestamp() if f.schedule.next_run else float("inf"))
    shown = [one(f) for f in (*paused, *running[:1])]
    rest = " · ".join(one(f) for f in running[1:])
    more = details(f"{len(running) - 1} more on a schedule", rest) if rest else ""
    kept = ('<div class="note">As they were before it broke: left alone until it can be read again.</div>'
            if repo.problem is not None else "")
    return " · ".join(shown) + more + kept


def project_label(project: str) -> str:
    """How a page names a project in running text: its repository's own name; links and forms carry the id."""
    return str(identity.label(project))


def anchor(key: str) -> str:
    """A project's anchor on the Projects page: its id with `/` as `~` (as its slug), anything else made safe."""
    return "repo-" + re.sub(r"[^A-Za-z0-9_.~-]", "-", key.replace("/", "~"))


def flow_url(project_id: str, process: str) -> str:
    return "/flow?" + urlencode({"project": project_id, "process": process})


def can_edit(view: ops.FlowView) -> bool:
    """The face's one reading of whether forms render: the service's answer on the view (`FlowView.editable`)."""
    return view.editable


def base_flow_url(process: str, home: str = "") -> str:
    """A flow's base page on the Flows page (a project's own flow: with its home)."""
    return "/flows/one?" + urlencode({"id": process, **({"home": home} if home else {})})


def scope_flow_url(view: ops.FlowView, process: str) -> str:
    """The page of `process` in this view's scope: its base page from the base flow, else its page in the project."""
    return (base_flow_url(process, view.call_homes.get(process, "")) if view.base
            else flow_url(view.project_id, process))


DEPENDS = {"agent": ("spend", "runs", "access", "last output"), "script": ("runs", "last output"),
           "human": ("runs",)}  # what of a step of each kind only a project has
DEPENDS_WORDS = {"spend": "its cost and tokens", "runs": "its recent runs", "access": "what it can reach",
                 "last output": "what its last run left"}


PROJECT_HOW = {flowlib.CHANGED: "changed here", flowlib.COPY: "its own copy"}  # as is needs no word


def project_links(uses: Iterable[tuple[str, str]], process: str, step: str = "") -> list[ui.ProjectLink]:
    """The projects <-> flow picture every page shows (`ui.projects`), from (project, how it has the flow): each
    leads to the flow's page there; to `step` in one that follows the flow as is, since a changed one may differ."""
    return [ui.ProjectLink(project_label(p), flow_url(p, process)
                           + (f"#step-{step}" if step and how in (flowlib.AS_IS, flowlib.OWN) else ""),
                           PROJECT_HOW.get(how, "")) for p, how in uses]


def depends_html(view: ops.FlowView, entry: dict[str, Any]) -> str:
    """What the base scope can't say about this step, by its kind, and where it is said: the same step in each project
    that follows the flow as is; the flow's top in one that patched or copied it, since its steps may differ."""
    words = [DEPENDS_WORDS[k] for k in DEPENDS[entry["kind"]]]
    said = (", ".join(words[:-1]) + " and " + words[-1]) if len(words) > 1 else words[0]
    if view.used_by:  # a div: many projects are a disclosure, which a paragraph can't hold
        links = project_links(view.used_by, view.process, entry["id"])
        where = f'<div>Open this step in: {ui.projects(links, "step-" + entry["id"], "this step")}</div>'
    else:
        where = ('<p class="note">No project has this flow yet. Attach it to a project under Projects on this page '
                 'to see them.</p>')
    return f"<p>{e(said[0].upper() + said[1:])} depend on the project: they are on the project’s flow page.</p>" + where


def processes_html(repo: ops.RepoView, departments: tuple[tuple[str, str], ...]) -> str:
    """The repo's flows in one line whatever their number: the count and each department's, each opening the Flows
    page narrowed to it; then what can be done here."""
    if repo.problem is not None:
        return f'<span class="note">not read while {e(repo.problem.what)} (above)</span>'
    add = link("/setup?" + urlencode({"project": repo.project}), "New flow…")
    tasks = link("/backlog?" + urlencode({"project": repo.project}), "Backlog")
    kept = link(templates_url(repo.project), "Templates")
    if not repo.processes:
        return f'<span class="note">none yet</span> · {add} · {kept} · {tasks}'
    names = dict(departments)  # the snapshot's department_names, passed in by project_card
    counts = Counter(repo.departments.get(pid, "") for pid in repo.processes)
    by_dept = ", ".join(
        link("/flows?" + urlencode({"project": repo.project, "department": d or "none"}),
             f"{names.get(d, 'No department')} {counts[d]}")
        for d in [*names, ""] if counts[d])
    every = link("/flows?" + urlencode({"project": repo.project}), plural(len(repo.processes), "flow"))
    return f"{every}: {by_dept} · {add} · {kept} · {tasks}"


def templates_url(project_id: str) -> str:
    return "/templates?" + urlencode({"project": project_id})


TEMPLATE_SOURCE = {"factory": "Factory", "overridden": "Overridden here", "project": "This project only"}


def templates_page(settings: EngineSettings, project_id: str, found: list[Any], form: str, note: str = "") -> str:
    """Every document template the repo's flows can use, whose file is used, and Preview and Override."""
    rows = []
    for t in found:
        whose = TEMPLATE_SOURCE.get(t.source, t.source)
        if t.factory_changed:
            whose += f' {mark("degraded", "factory’s changed since copied")}'
        act = (post_form("template-override", {"project": project_id, "name": t.name}, "Override…", form, css="quiet")
               if form and t.source == "factory" else "")
        problems = (f'<p class="note">{mark("failed", "Broken")} {e("; ".join(t.problems))}</p>' if t.problems else "")
        rows.append([f"<strong>{link(template_url(project_id, t.name), t.name)}</strong>", e(t.purpose) + problems,
                     str(len(t.sections)), whose, act])
    own = sum(t.source != "factory" for t in found)
    finding = (f"{plural(len(found), 'template')}; {own} of them this project’s own file." if own else
               f"{plural(len(found), 'template')}, all the factory’s.")
    explain = info("A template says what a document must contain; where the document goes is a step’s business. "
                   "A project overrides one by keeping a file of the same name in its templates folder "
                   "(<code>.factory/templates/</code>), or adds its own there. Override opens that copy as a PR.")
    body = note + lede(f"{e(finding)} {explain}") + table(
        [Col("Template", phone=False), Col("For"), Col("Sections", num=True), Col("Whose"), Col("", phone=False)], rows)
    return layout("Templates", "/projects", settings, None, body, project=project_id,
                  back=tab_back(project_id, "setup"))


def template_url(project_id: str, name: str) -> str:
    return "/template?" + urlencode({"project": project_id, "name": name})


def template_page(settings: EngineSettings, project_id: str, t: Any) -> str:
    """One template: what it is for, its sections (optional ones marked), its boxes, and the file as it is."""
    sections = "".join(f'<li><strong>{e(x.title)}</strong>{" <span class=note>(optional)</span>" if x.optional else ""}'
                       f'<br><span class="note">{e(x.guidance)}</span></li>' for x in t.sections)
    boxes = part("Boxes for the person who decides", ui_detail.plain_list(f"☐ {e(b)}" for b in t.boxes)) if t.boxes else ""
    body = (lede(e(t.purpose)) + facts([("Whose", e(TEMPLATE_SOURCE.get(t.source, t.source))),
                                        ("Name in a step", f'<code>{{"template": "{e(t.name)}"}}</code>')])
            + part("Sections", f"<ol>{sections}</ol>") + boxes + part("The file", ui_detail.codeblock(t.text, tall=True)))
    return layout(f"Template · {t.name}", "/projects", settings, None, body, project=project_id,
                  back=("Templates", templates_url(project_id)))


def confirm_template_override(settings: EngineSettings, project_id: str, name: str, form: str) -> str:
    body = (f"<p>Open a PR in <strong>{e(project_id)}</strong> that copies the factory’s <code>{e(name)}</code> "
            "template into its templates folder? Once merged, its flows use that copy, and you change it there.</p>")
    return confirm_page(settings, f"Override {name} for {project_label(project_id)}?", body, "template-override",
                        {"project": project_id, "name": name}, "Open the PR", form, templates_url(project_id))


def template_notice(args: dict[str, str]) -> str:
    return change_started(args.get("name", ""), args.get("workflow", ""))


def project_card(repo: ops.RepoView, gh: RepoGitHub | None, pins: tuple[str, ...] | None, full: bool,
                 settings: EngineSettings, form: str = "", departments: tuple[tuple[str, str], ...] = ()) -> str:
    # What is wrong first, then what the principal uses; the plumbing (pin, path) last.
    rows = [("Can’t be read", problem_html(repo.problem))] if repo.problem is not None else []
    rows.append(("Flows", processes_html(repo, departments)))
    if gh is not None:
        rows += [("Main branch CI", ci_mark(gh.ci, quiet=False)), ("Open factory PRs", prs_html(gh.prs, quiet=False))]
    rows.append(("Schedules", schedules_html(repo, settings)))
    more = ""
    if full and form:
        more = actions("", confirm_button("remove-repo", {"entry": repo.entry}, "Remove this repo…", quiet=True))
    plumbing = mechanics([("Factory pin", pins_html(pins)), ("Checkout", f"<code>{e(repo.entry)}</code>")])
    return part(repo.label, facts(rows) + plumbing + more, anchor=anchor(repo.key))


OUTCOME_LABELS = {"approved": "Approve", "revise": "Revise", "changes": "Ask for changes", "rejected": "Reject",
                  "timeout": "Let it lapse", "answered": "Send the answer", "continue": "Continue", "stop": "Stop"}


def subject_html(project: str, target: str, subject: str, title: str = "") -> str:
    """What a run is on, as a page names it: a task by its title (else "#12" while it isn't read), linked to the task
    on its Backlog; anything else by its target's display."""
    tgt = factory_targets.BY_KEY.get(target)
    words = title or (str(tgt.display(subject)) if tgt else subject)
    if target == "task" and subject:
        return link("/backlog?" + urlencode({"project": project, "task": subject}), words)
    return e(words)


def note_field(key: str, label: str = "What to change", name: str = "note", value: str = "") -> str:
    """The person's words with their answer: what to change, for the step that changes it, or (`name` approve_note) a
    note for later steps. `value`: the words as typed, when an answer was refused."""
    return (f'<label class="help" for="note-{e(key)}">{e(label)}</label>'
            f'<textarea id="note-{e(key)}" name="{e(name)}" rows="3">{e(value)}</textarea>')


INBOX = "/inbox"


def changed_url(run_id: str, path: str) -> str:
    return "/changed?" + urlencode({"run": run_id, "path": path})


def doc_url(run_id: str, item: dict[str, Any]) -> str:
    """Where a document the run left opens: a kept file by its record, a file of the change by its path."""
    return kept_url(run_id, item["seq"], item["name"]) if "seq" in item else changed_url(run_id, item["path"])


def answered_html(answered: list[dict[str, Any]], settings: EngineSettings, days: int | None = None) -> str:
    """The decisions answered from the Desk, the CLI or the API (every one, or in the last `days`), newest first: when,
    which, the answer, who."""
    rows = []
    for a in answered:
        step = a["step"].replace("-", " ").capitalize()
        name = a.get("title") or step
        under = " · ".join([*([step] if a.get("title") else []), a["process"], project_label(a["project"])])
        rows.append([when(datetime.fromisoformat(a["time"]), settings),
                     f'{link(run_url_of(a["project"], a["process"], a["run"]), name)}<div class="note">{e(under)}</div>',
                     e(OUTCOME_LABELS.get(a["outcome"], a["outcome"])), e(a["who"])])
    return table([Col("When", phone=False), Col("Decision"), Col("Answer"), Col("From")], rows,
                 empty_text=f"Nothing answered here {ui_list.window_words(days)}.")


def decide_url(run_id: str, step: str) -> str:
    return "/decide?" + urlencode({"run": run_id, "step": step})


def report_url(project_id: str, kind: str, key: str) -> str:
    """The page of a piece of work's report (engine/reports.py): the engine's facts about it."""
    return "/report?" + urlencode({"project": project_id, "subject": f"{kind}-{key}"})


def has_report(project_id: str, kind: str, key: str) -> bool:
    """Whether the engine has written that report: a link is shown only where there is a page behind it (a run in a developer's
    own session never passes through the engine, so it has none; a file of an older schema is not shown)."""
    try:
        return report_model.read(report_model.path_of(project_id, kind, key)) is not None
    except report_model.ReportError:
        return False


def untrust_notice(step: str) -> str:
    return notice("paused", "Asks again", f"{step} asks you again from its next run. Trust it again once your "
                                          "approvals have built the streak back.")


def trust_words(lost: dict[str, Any] | None) -> str:
    """Why a trusted step asks again (D-8), or ""."""
    if not lost:
        return ""
    return f'Asks again since {e(str(lost["at"])[:10])}: {e(lost["reason"])}.'


def answer_notice(args: dict[str, str], recorded: bool = True) -> str:
    said = f"{args.get('step', '')}: {OUTCOME_LABELS.get(args.get('outcome', ''), '')}"
    if not recorded:  # sent, and no worker has written it yet: said, never shown as done
        return notice("queued", "Sent", f"{said} — the engine has not recorded it yet, so it still shows below.")
    return notice("running", "Answered", f"{said} — the run goes on.")


def discuss_notice(opened: bool, machine: str, command: str) -> str:
    """What pressing Discuss did: the session opened on the engine's machine, or the command to run there (in a code of
    its own, selected in one press and wrapped on a phone; `notice` escapes its text, so it is not used here)."""
    if opened:
        return notice("running", "Opened", f"Opened on {machine}: talk to the agent, then exit.")
    return str(ui_detail.callout("degraded", f'Cannot be opened from here. On {e(machine)}, run:'
                                 f'<code class="cmd">{e(command)}</code>', "Not opened", live=True))


def unread(reason: str) -> str:
    """A read that failed: unknown, with why."""
    return f'{mark("unknown")} <span class="note">could not be read: {e(reason)}</span>'


FIRST_READ = "its first read is under way"  # the one wording for a part whose first read hasn't come back


def reading_mark() -> str:
    """The mark of a part whose first read hasn't come back: neither a value, nor zero, nor a state it doesn't know."""
    return mark("reading", "Reading…")


def being_read(what: str = "") -> str:
    """A part whose first read hasn't come back, as its mark and a note naming what is read (`what`, plain text)."""
    return f'{reading_mark()} <span class="note">{e(what) + ": " if what else ""}{FIRST_READ}</span>'


def add_repo_form(form: str, machine: str) -> str:
    field = ui_form.field(f"Path of its checkout on {machine}",
                          '<input type="text" id="repo-path" name="path" required placeholder="~/Dev/project" '
                          'autocomplete="off">', for_id="repo-path")
    return part("Add a repo", '<p class="note">Its default branch must have a .factory.toml. Its flows\' schedules '
                'start paused until each has run once by hand.</p>' + post_form("add-repo", {}, "Add the repo", form, field))


NO_REPOSITORY = "No repository"


def project_band(repo: ops.RepoView) -> ui_list.Band:
    """What needs you about a project first: it can't be read, then a schedule of it is paused, then neither."""
    if repo.problem is not None:
        return ui_list.Band(0, "broken", "Can’t be read")
    if any(f.schedule.paused for f in repo.flows):
        return ui_list.Band(1, "paused", "A schedule paused")
    return ui_list.Band(2, "fine", "No schedule paused")


def owner_band(repo: ops.RepoView) -> ui_list.Band:
    """Whose repository it is: its id but the last part (`acme` of `acme/shop`); none while its checkout is gone."""
    owner = repo.project.rpartition("/")[0]
    return ui_list.Band(0, owner, owner) if owner else ui_list.Band(1, "none", NO_REPOSITORY)


def projects_list(departments: tuple[tuple[str, str], ...]) -> ui_list.Spec[ops.RepoView]:
    """The Projects list's registry: found by its name, id, checkout, flows, their departments and what is wrong;
    grouped by what needs you or by owner; one list by name by default."""
    names = dict(departments)

    def words(repo: ops.RepoView) -> list[str]:
        problem = [repo.problem.what, repo.problem.detail] if repo.problem is not None else []
        return [repo.project, repo.entry, *repo.processes.values(),
                *dict.fromkeys(names.get(d, d) for d in repo.departments.values() if d), *problem]

    return ui_list.Spec(
        "/projects", name=lambda r: r.label, words=words,
        groupings=(ui_list.ONE_LIST, ui_list.Grouping("state", "What needs you", project_band),
                   ui_list.Grouping("owner", "Owner", owner_band)),
        sorts=(ui_list.Sort("name", "Name"),
               ui_list.Sort("flows", "Most flows", lambda r: float(len(r.processes)))))


def projects(settings: EngineSettings, live: Live, github: dict[str, RepoGitHub],
             pins: dict[str, tuple[str, ...] | None], form: str = "", notice: str = "", only: str = "",
             args: Mapping[str, str] | None = None) -> str:
    """Every repo of the engine with what is set up in it, found and grouped through the list's toolbar (`args`: the
    address's choices); `only`: one project's (its Setup tab), without the list's controls or the form that adds a
    repo."""
    snap = live.snap
    title = f"{project_label(only)} setup" if only else "All projects"
    adding = add_repo_form(form, ops.here(settings).label) if form and not only else ""
    if snap is None:
        rows = ui_detail.plain_list(f"<code>{e(r)}</code>" for r in settings.repos)
        body = notice + unreachable(live) + ("" if only else part("Repos in engine.toml", rows))
        return layout(title, "/projects", settings, live, body, project=only, tab="setup")
    repos = [r for r in snap.repos if not only or r.project == only]
    unreadable = [r.label for r in repos if r.problem is not None]
    paused = sum(1 for r in repos for f in r.flows if f.schedule.paused)
    lead = (plural(sum(len(r.processes) for r in repos), "flow") if only else
            f"{plural(len(repos), 'project')} on this engine")
    finding = (lead + (f"; {e(', '.join(unreadable))} can't be read" if unreadable else "")
               + (f"; {plural(paused, 'schedule')} paused" if paused else "") + ".")
    body = notice + (lede(finding) + (as_of(live.read) if live.read else "") + (f'<p class="note">Schedules are in the engine\'s time zone, '
                                      f'{e(settings.time_zone)}; each flow sets its own in <code>.factory/processes</code>.</p>')
                     if repos or not only else empty(f"{e(only)} is not one of the engine's repos."))

    def card(repo: ops.RepoView) -> str:
        return project_card(repo, github.get(repo.root), pins.get(repo.root), full=True, settings=settings, form=form,
                            departments=snap.department_names)

    if only:
        body += "".join(card(repo) for repo in repos)
    elif repos:
        state = ui_list.State.read(projects_list(snap.department_names), args or {})
        body += str(ui.toolbar(state, repos, "project", "Search projects or flows"))
        bands = state.arranged(repos)
        body += (str(ui.list_cards(state, bands, lambda found: str(ui.list_blocks(
            [(card(r), state.spec.words(r)) for r in found])), "project")) if bands
            else empty("No project matches.", link(state.cleared_url(), "Show all")))
    if not snap.repos and not only:
        body += '<p class="note">No repos yet: add one below, or <code>factory engine repo add PATH</code>.</p>'
    return layout(title, "/projects", settings, live, body + adding, project=only, tab="setup")


def runlog_holds(held: str, data: dict[str, str] | None = None) -> str:
    """What holds a run, as a status label: "Waits for the spend switch"; a wait for an event names it and since
    when, with the run's `data` (runlog.holds_words)."""
    said = str(runlog.holds_words(held, data))
    return said[:1].upper() + said[1:]


RUN_OUTCOME_WORDS = {"open": "Still open", "didnt_finish": "Didn’t finish", "didnt_start": "Didn’t start",
                     "finished": "Finished"}  # a heading per RUN_OUTCOMES, in the order a reader looks


def run_took(r: Any) -> float | None:
    """How long an ended run took, in seconds; None while it is open."""
    return ((datetime.fromisoformat(r.ended) - datetime.fromisoformat(r.started)).total_seconds()
            if r.ended else None)


def logged_run_state(r: Any) -> str:
    """A logged run's state as the Runs list says it: how it ended, else what holds it, waits for or runs."""
    return result_mark(r.result) if r.ended else (
        mark("paused", runlog_holds(r.held, r.data)) if r.held else
        mark("paused", "Waiting") if r.open_step is None else mark("running", "Running"))


def runs_list(runs: list[Any]) -> ui_list.Spec[Any]:
    """The Runs list's registry: narrowed by flow, project and how it counts (run_outcome), grouped by any of them;
    newest first. A new filter is one more `Facet`."""
    order = list(RUN_OUTCOME_WORDS)
    flows = sorted({r.process for r in runs})
    projects_ = sorted({r.project for r in runs})

    def words(r: Any) -> list[str]:
        return [w for w in (r.id, r.project, project_label(r.project), r.process, r.target, r.who, r.event,
                            RUN_OUTCOME_WORDS[run_outcome(r)]) if w]

    return ui_list.Spec(
        "/runs", name=lambda r: r.subject or r.id, words=words, per=50,
        facets=(ui_list.Facet("flow", "Flow", [ui_list.Choice(f, f) for f in flows], lambda r: (r.process,)),
                ui_list.Facet("project", "Project", [ui_list.Choice(p, project_label(p)) for p in projects_],
                              lambda r: (r.project,)),
                ui_list.Facet("state", "State", [ui_list.Choice(k, w) for k, w in RUN_OUTCOME_WORDS.items()],
                              lambda r: (run_outcome(r),))),
        groupings=(ui_list.ONE_LIST,
                   ui_list.Grouping("flow", "Flow", lambda r: ui_list.Band(0, r.process, r.process)),
                   ui_list.Grouping("project", "Project",
                                    lambda r: ui_list.Band(0, r.project, project_label(r.project))),
                   ui_list.Grouping("state", "State", lambda r: ui_list.Band(
                       order.index(run_outcome(r)), run_outcome(r), RUN_OUTCOME_WORDS[run_outcome(r)]))),
        sorts=(ui_list.Sort("started", "Newest first", lambda r: datetime.fromisoformat(r.started).timestamp()),
               ui_list.Sort("took", "Took longest", run_took)))


def runs_columns(settings: EngineSettings, step: str = "",
                 reasons: Mapping[str, str] | None = None) -> list[ui.ListCol[Any]]:
    """The Runs list's columns; `step`: each run links to that step's latest attempt; `reasons` (run id → words): a
    Reason column."""
    def on(r: Any) -> str:
        url = "/run?" + urlencode({"project": r.project, "process": r.process, "id": r.id})
        seq = next((x.seq for x in reversed(r.steps) if x.step == step), None) if step else None
        url += f"#step-{seq}" if seq else ""
        about = " · ".join(x for x in (r.target if r.subject else "", f"by {r.who}" if r.who else "") if x)
        return link(url, r.subject or r.id) + (f' <span class="note">{e(about)}</span>' if about else "")

    def took_cell(r: Any) -> str:
        return took(s) if (s := run_took(r)) else "—"

    cols = [ui.ListCol("On", on),
            ui.ListCol("Flow", lambda r: f"{e(r.project)} · {e(r.process)}"),
            ui.ListCol("Started", lambda r: f'{when(datetime.fromisoformat(r.started), settings)} '
                                            f'<span class="note">{since_words(r.started)}</span>', sort="started"),
            ui.ListCol("Result", logged_run_state),
            ui.ListCol("Ran in", lambda r: e("engine" if r.executor == "engine" else "session")
                       + (f" · {e(r.event)}" if r.event else "")),
            ui.ListCol("Took", took_cell, num=True, sort="took")]
    if reasons is not None:
        cols.append(ui.ListCol("Reason", lambda r: ui.clamp(reasons[r.id]) if reasons.get(r.id) else "—"))
    return cols


def flow_runs_html(runs: list[Any], settings: EngineSettings, project: str = "",
                   args: Mapping[str, str] | None = None, step: str = "", reasons: Mapping[str, str] | None = None,
                   none: str = "", behind: bool = False) -> str:
    """The latest flow runs (`project`: whose), from the run log: in a session or in the engine, newest first; narrowed,
    grouped and sorted through the list's toolbar (`args`: the address's choices). `step`: each run links to that step's
    latest attempt on its page; `reasons`: run id → the words kept with that step's bad attempt, a Reason column when
    given; `none`: what an empty list says instead of how to start a run; `behind`: a figure's runs, no toolbar."""
    if not runs:
        if none:
            return f'<p class="note">{e(none)}</p>'
        on = f" on {e(project_label(project))}" if project else ""
        return (f'<p class="note">No flow has run{on} yet. Start one with <code>/factory:run</code> in a session, or '
                '<code>factory engine flow run</code>.</p>')
    state = ui_list.State.read(runs_list(runs), {**({"project": project} if project else {}), **(args or {})})
    out = "" if behind else str(ui.toolbar(state, runs, "run", "Search runs"))
    page = state.paged(runs)
    if not page.bands:
        return out + empty("No run matches.", link(state.cleared_url(), "Show all"))
    return out + str(ui.list_table(state, page.bands, runs_columns(settings, step, reasons), "run", page))


def runs_page(settings: EngineSettings, flow_runs: list[Any], project: str = "", args: Mapping[str, str] | None = None,
              behind: tuple[Any, Any, str, str, str] | None = None) -> str:
    """The latest flow runs, from the run log: every project's, or one's (its Runs tab). With `behind` (the figure's
    `flowstats.Metric`, its own times, its step, the step's name, the URL of every run of the flow), `flow_runs` are
    the runs that figure counts (`ops.runs_behind`), said in words first, each linked to its step and with the words
    kept with it."""
    if behind is not None:
        metric, times, step, step_name, all_runs = behind
        whys = getattr(times, "whys", ())
        reasons = {w.run: w.text or "no reason recorded" for w in reversed(whys)} if whys else None  # the latest wins
        body = figures.behind_body(metric, step_name, flow_runs, times, all_runs)
        body += part("Runs", flow_runs_html(flow_runs, settings, project, None, step, reasons,
                                            "No run counts in this figure.", True))
        return layout(f"Runs behind {metric.label.lower()}", "/runs", settings, None, body, project=project, tab="runs")
    older = info("Every run, newest first, a page at a time. Each run's steps, spend and log are on its page.")
    said = tally_words(run_tally(flow_runs))
    finding = ((f"{plural(len(flow_runs), 'run')}: " + ", ".join(said) if said
                else f"{plural(len(flow_runs), 'run')}, all finished well") if flow_runs else "")
    body = ((lede(e(finding.rstrip(": ")) + ".") if finding else "")
            + part("Flow runs", flow_runs_html(flow_runs, settings, project, args), older))
    return layout(f"{project_label(project)} runs" if project else "Runs", "/runs", settings, None, body,
                  project=project, tab="runs")


def build_rows(live: Live) -> str:
    snap = live.snap
    if live.reading:  # not read yet: no build is known, which is not "none installed"
        return f'<p>{being_read("the builds")}</p>'
    if snap is None or not snap.builds:
        return '<p class="note">No build is installed.</p>'
    items = []
    for b in snap.builds:
        server = b.server
        if b.current:
            state = mark("current") + ' <span class="note">new runs go here</span>'
        elif server is None:
            state = mark("unknown") + ' <span class="note">the server could not say</span>'
        elif server.may_stop:
            state = mark("drained") + ' <span class="note">nothing open on it; retired at the next upgrade</span>'
        elif server.settling:
            state = mark("draining") + (' <span class="note">replaced; retired at an upgrade once the server calls it '
                                        'drained</span>')
        elif server.held_by_upkeep:
            state = mark("draining") + (' <span class="note">only the engine\'s upkeep is on it; it moves off at the '
                                        'next upgrade</span>')
        else:
            state = mark("draining") + (f' <span class="note">{e(plural(server.pinned, "open run"))} pinned to it finish '
                                        'on it, then it is retired</span>')
        if live.pollers is None:
            worker = f"worker: {unread(live.pollers_error)}"
        else:
            polled = live.pollers.get(b.build_id)
            worker = e(f"worker polling (last {ago(time.time() - polled.timestamp())})" if polled else "no worker polling")
        items.append(f"<code>{e(b.build_id)}</code> {state}<div class=\"note\">from commit "
                     f"<code>{e(short(b.commit))}</code> · {worker}</div>")
    kept = ops.kept_words(snap.builds)
    return (f"<p>{e(kept)}</p>" if kept else "") + str(ui_detail.plain_list(items))


DEPLOY_WORDS = {"running": ("running", "Deploying"), "done": ("done", "Deployed"), "failed": ("failed", "Failed"),
                "unknown": ("unknown", "Ended without an exit status")}


def deploy_mark(run: ops.DeployRun) -> str:
    key, word = DEPLOY_WORDS[run.state]
    return mark(key, f"{word} (exit {run.exit_code})" if run.state == "failed" else word)


def deploy_url(deploy_id: str) -> str:
    return "/deploy?" + urlencode({"id": deploy_id})


def source_section(plan: ops.DeployPlan | None, deploys: list[ops.DeployRun], form: str,
                   glance: int | None = None) -> str:
    if plan is None:
        return ('<p class="note">No deploy source to read yet: for a checkout, the next <code>factory engine upgrade</code> '
                'records it; otherwise see <code>factory engine deploy-source</code>.</p>')
    rows = [("Deploy source", f"<code>{e(plan.source)}</code> at <code>{e(short(plan.head))}</code> "
                                f"(branch {e(plan.branch or 'detached')})")]  # the running build: under Builds
    out = facts(rows)
    if plan.busy:
        out += f'<p>{mark("running", "Busy")} {e(plan.busy)} is running.</p>'
    elif plan.head is not None and plan.head == plan.commit:
        out += '<p class="note">The running build is the deploy source\'s newest commit: nothing to deploy.</p>'
    elif plan.refusal:
        out += f'<p>{mark("unknown", "Cannot deploy")} {e(plan.refusal)}</p>'
    elif form:
        out += ('<p class="note">The deploy source has newer code than the running build. Deploy runs '
                '<code>factory engine upgrade</code> on it, exactly as the CLI would (a deploy-only clone is fetched '
                'first; a checkout of yours is never pulled or switched).</p>'
                + actions(confirm_button("deploy", {}, "Deploy the newest commit…")))
    if deploys:  # newest first: one still running, or the newest when it failed, needs you; then a glance of the rest
        shown, rest = ui_list.fold(deploys, lambda d: d.state == "running" or (d is deploys[0] and d.state == "failed"),
                                   display_mod.glance() if glance is None else glance)

        def lines(of: list[ops.DeployRun]) -> str:
            return str(ui_detail.plain_list(f"{deploy_mark(d)} {link(deploy_url(d.deploy_id), d.deploy_id)}" for d in of))

        out += "<h3>Deploys from the desk</h3>" + lines(shown) + (
            ui.details(f"{plural(len(rest), 'more deploy', 'more deploys')}", lines(rest)) if rest else "")
    return out


def sweeps_html(sweeps: ops.TestServerSweeps, settings: EngineSettings) -> str:
    """What the engine's sweeps of leftover Temporal test servers did: every one stopped, and what the latest could not
    stop (activities/upkeep.py)."""
    why = info("A test run killed midway can't stop the Temporal test server it started. Every 10 minutes the engine "
               "stops the ones whose test run has ended, and only those.")
    if sweeps.failed:
        return (mark("failed", f"Could not stop {len(sweeps.failed)}") + why
                + "".join(f'<div class="note">{e(f)}</div>' for f in sweeps.failed))
    if sweeps.stopped:
        last = when(datetime.fromisoformat(sweeps.last), settings) if sweeps.last else ""
        return (f"Stopped {e(plural(sweeps.stopped, 'test server'))}, left behind by test runs that "
                f"ended{f' (latest {last})' if last else ''}" + why)  # `when` is markup, escaped already
    return "None left behind so far" + why


def feeds_html(views: list[Any]) -> str:
    """Every running feed (engine/feeds.py): what it keeps current, how it learns of change (push and pull, or pull only
    with the reason), its intervals and what it last read. Changed with the form below it (feed_form), `factory engine
    feeds set`, or the API's `feed-set`, from any machine."""
    if not views:
        return '<p class="note">No feed is running yet: `factory engine reconcile` starts them.</p>'
    rows = []
    for v in views:
        how = (mark("active", "Push and pull") if v.push
               else mark("paused", "Pull only") + f'<div class="note">{e(v.why_not_push)}</div>')
        if v.ok is None:
            last = '<span class="note">not read yet</span>'
        else:
            last = (mark("done", "Read") if v.ok else mark("failed", "Failed")) + (
                f' <span class="note">{ago(time.time() - v.read_at)} ago</span>' if v.read_at else "")
            last += f'<div class="note">{e(v.message)}</div>' if v.message else ""
        rows.append([f"<code>{e(v.subject)}/{e(v.kind)}</code><div class=\"note\">{e(v.says)}</div>", how,
                     f"{v.pull_seconds} s · {v.reconcile_seconds} s", last])
    return (table([Col("Feed"), Col("Learns of change"), Col("Pull · full read"), Col("Last read")], rows)
            + '<p class="note">A feed reads when its source says something changed (push, when the control plane has a '
              'public address and a webhook secret: <code>factory engine hooks</code>), on its pull interval, and in full '
              'on the slower one, which catches what the others miss. Change the intervals below, with <code>factory '
              'engine feeds set &lt;subject&gt;/&lt;kind&gt; pull_seconds=N</code>, or the API action '
              '<code>feed-set</code>, from any machine.</p>')


def engine_settings_form(settings: EngineSettings, changeable: tuple[str, ...], form: str) -> str:
    """engine.toml's settings that the engine-set action changes, as one form: each as it is now; reviewed before it
    is written."""
    if not form or not changeable:
        return ""

    def control(key: str) -> str:
        value, fid = getattr(settings, key), f"engine-{key}"
        if isinstance(value, bool):
            options = "".join(f'<option value="{w}"{" selected" if (w == "yes") == value else ""}>{w}</option>'
                              for w in ("yes", "no"))
            box = f'<select id="{fid}" name="{e(key)}">{options}</select>'
        else:
            box = f'<input type="text" id="{fid}" name="{e(key)}" value="{e(str(value))}">'
        return str(ui_form.field(key, box, help="once the engine restarts" if key in settings_mod.AT_START else "",
                                 for_id=fid))
    submit = ui_form.sticky_actions('<button type="submit">Review changes…</button>')
    return (f'<form method="post" action="/act/engine-set" class="settings-form" data-dirty>'
            f'<input type="hidden" name="form" value="{e(form)}">'
            f'{ui_form.form_grid([control(k) for k in changeable])}{submit}</form>')


def feed_form(views: list[Any], form: str) -> str:
    """A feed's intervals, changed by the feed-set action (reviewed before it is written)."""
    if not form or not views:
        return ""
    ids = "".join(f'<option value="{e(f"{v.subject}/{v.kind}")}">{e(f"{v.subject}/{v.kind}")}</option>'
                  for v in views)
    fields = [str(ui_form.field("Feed", f'<select id="feed-id" name="feed">{ids}</select>', for_id="feed-id")),
              str(ui_form.field("Pull every (s)", '<input type="text" id="feed-pull" name="pull_seconds">',
                                for_id="feed-pull")),
              str(ui_form.field("Read all every (s)", '<input type="text" id="feed-full" name="reconcile_seconds">',
                                for_id="feed-full"))]
    submit = ui_form.sticky_actions('<button type="submit">Review the change…</button>')
    return (f'<form method="post" action="/act/feed-set" class="settings-form">'
            f'<input type="hidden" name="form" value="{e(form)}">{ui_form.form_grid(fields)}{submit}</form>')


def readings_html(readers: list[dict[str, Any]], form: str) -> str:
    """Every reading the Desk keeps (Readings.overview): where it reads, how fresh it is kept, changed here (the
    reading-set action; its own when unset), past what age a page calls it stale (that and the liveness bound), and
    its keys kept and failed, with Try again for those."""
    rows = []
    for r in readers:
        own = "" if r["fresh_seconds"] == r["declared_fresh_seconds"] else \
            f'<div class="note">its own: {ui_fmt.duration(r["declared_fresh_seconds"])}</div>'
        fresh = (f'<form class="inline" method="post" action="/act/reading-set"><input type="hidden" name="form" '
                 f'value="{e(form)}"><input type="hidden" name="kind" value="{e(r["kind"])}">'
                 f'<input type="number" name="fresh_seconds" min="1" '
                 f'value="{int(r["fresh_seconds"])}" aria-label="seconds {e(r["kind"])} is kept"> s '
                 f'<button type="submit" class="quiet">Save</button></form>{own}')
        failed = (f'{r["failed"]} failed <button type="submit" class="quiet" form="{READ_AGAIN}" name="kind" '
                  f'value="{e(r["kind"])}">Try again</button>') if r["failed"] else ""
        rows.append([f'<code>{e(r["kind"])}</code><div class="note">{e(r["source"])}</div>', fresh,
                     e(ui_fmt.duration(r["stale_seconds"])), f'{r["kept"]}' + (f" · {failed}" if failed else "")])
    return (table([Col("Reading"), Col("Read again after"), Col("Stale after"), Col("Kept")], rows)
            + '<p class="note">Each is read again behind the pages once it is this old, and a page shows its answer '
              'when the read ends; a failed one is tried again then, or now with Try again. The same through the API '
              'and <code>factory engine do reading-set kind=… fresh_seconds=…</code>.</p>')


def at_once_html(counts: list[Any], form: str) -> str:
    """How many of each kind of work run at once on this machine (sfactory/atonce.py): each count in effect, and the
    default it is derived from unless the person set it; with `form`, a change reviewed before it is made. The same
    counts are `factory engine at-once` and the API's `at-once` and `at-once-set`, from any machine."""
    rows, inputs = [], []
    for s in counts:
        value = "every one planned" if s.value is None else str(s.value)
        how = (mark("active", "Set") if s.chosen
               else f'<span class="note">default: {e(s.count.derived)}</span>')
        rows.append([f"{e(s.count.label)}<div class=\"note\">{e(s.count.means)}</div>", f"<strong>{e(value)}</strong>",
                     how])
        current = str(s.value) if s.chosen and s.value is not None else ""
        control = (f'<input type="number" min="1" step="1" name="{e(s.count.key)}" id="ao-{e(s.count.key)}" '
                   f'value="{e(current)}" placeholder="{e(value if not s.chosen else "")}">')
        inputs.append(ui_form.field(s.count.label, control, help=f"empty: {s.count.derived}", for_id=f"ao-{s.count.key}"))
    shown = table([Col("Kind of work"), Col("At once", num=True), Col("From")], rows)
    change = ""
    if form:
        change = details("Change…", (
            '<form method="get" action="/confirm" class="settings-form">'
            f'{hidden({"action": "at-once-set"})}<div class="settings">{"".join(inputs)}</div>'
            '<div class="actions"><button type="submit" class="secondary">Review the change…</button></div>'
            '<p class="note">Nothing changes here: the next page shows before → after. The engine takes it when it next '
            'starts its worker and Desk. From another machine: <code>factory fleet do at-once-set local=4</code>.</p>'
            '</form>'))
    return shown + change


def engine_page(settings: EngineSettings, live: Live, plan: ops.DeployPlan | None, deploys: list[ops.DeployRun],
                form: str = "", feeds: list[Any] | None = None, feeds_read: Reading[list[Any]] | None = None,
                readers: list[dict[str, Any]] | None = None, changeable: tuple[str, ...] = (),
                notice_html: str = "") -> str:
    """`feeds`: every running feed, or None when there is no table; `feeds_read`: the kept read they came from (its age
    joins the page's "as of"), or the failed one, whose reason the Feeds part says in their place. `readers`: every
    reading the Desk keeps, as it is in force. `changeable`: the engine settings the engine-set action changes
    (api.ENGINE_SET), a form when signed in. `notice_html`: what a change just made said."""
    reachable = (being_read() if live.reading
                 else mark("running", "Reachable") if live.reachable
                 else mark("stopped", "Not answering") + f' <span class="note">{e(live.error)}</span>')
    key, word, why = health(live)
    build = live.snap.current_build if live.snap else install.current_build()
    if plan is not None and plan.busy:
        deploy = f"{e(plan.busy)} is running"
    elif plan is not None and plan.head is not None and plan.head == plan.commit:
        deploy = "nothing new to deploy"
    elif plan is not None and not plan.refusal:
        deploy = "the source checkout has newer code to deploy"
    else:
        deploy = ""
    machine = ops.here(settings).label
    finding = (f"{e(word)}" + (f": {e(why)}" if why else f": {FIRST_READ}" if live.reading
                                else f" on {e(machine)}, build <code>{e(build or 'none')}</code>")
               + (f"; {deploy}" if deploy else "") + ".")
    settings_facts = facts([
        ("Spend switch", mark("active", "On") if settings.unattended else mark("paused", "Off")),
        ("Time zone", e(settings.time_zone)),
        ("Projects", e(plural(len(settings.repos), "project"))),
    ])
    plumbing = mechanics([
        ("Temporal server", f"{reachable} <code>{e(settings.server_host)}:{settings.server_port}</code>"),
        ("Namespace", f"<code>{e(NAMESPACE)}</code>"),
        ("Temporal UI", link(ui_url(settings), "Open it", external=True)
         + f' <span class="note">from {e(machine)} only: it listens on its loopback, port {settings.ui_port}</span>'),
        (f"Checkouts on {e(machine)}", "".join(f"<div><code>{e(r)}</code></div>" for r in settings.repos) or "none"),
        ("Desk", f"<code>{e(settings.desk_url)}</code> (listens on <code>{e(settings.listen)}</code>)"),
        ("Settings file", f"<code>{e(install.home_form(install.SETTINGS))}</code>"),
    ])
    upkeep = facts([("Leftover test servers", sweeps_html(ops.test_server_sweeps(settings), settings))])
    kept = [r for r in (live.read, feeds_read if feeds is not None else None) if r is not None]
    if feeds is not None:
        feeds_part = part("Feeds", feeds_html(feeds) + feed_form(feeds, form))
    elif feeds_read is not None:  # the read failed: why, where the table would be (never an empty list)
        feeds_part = part("Feeds", f"<p>{unread(feeds_read.error or 'the engine did not answer')}</p>")
    else:
        feeds_part = ""
    body = (system_tabs("/engine") + notice_html + lede(finding) + (as_of(*kept) if kept else "") + part("Builds", build_rows(live)) + part("Deploying new code", source_section(plan, deploys, form, settings.glance))
            + feeds_part + (part("Readings", readings_html(readers, form)) if readers else "")
            + part("Upkeep", upkeep) + part("How many at once", at_once_html(ops.at_once(settings), form), anchor="at-once")
            + part("Settings", settings_facts + engine_settings_form(settings, changeable, form) + plumbing))
    return layout("System", "/engine", settings, live, body)


# ---- a process's flow -------------------------------------------------------------------------------------------

HOW_WORDS = {"conversation": "Agent, in your conversation", "subagent": "Agent, on its own context"}
FACE_WORDS = {"agent": "Agent", "script": "Script", "gate": "You decide", "production": "Touches production"}
FACE_ICONS = {"agent": "◆", "script": "▸", "gate": "✋", "production": "⚠"}
RESULT_MARKS = {"ok": ("done", "Done"), "approved": ("done", "Approved"), "failed": ("failed", "Failed"),
                "changes": ("paused", "Changes asked"), "revise": ("paused", "Revision asked"),
                "rejected": ("stopped", "Rejected"), "stopped": ("stopped", "Stopped"), "timeout": ("interrupted", "No answer"),
                "interrupted": ("interrupted", "Interrupted"), "budget": ("stopped", "Cost cap reached"),
                "skipped": ("skipped", "Skipped")}  # a step: its `when` wasn't set
RUN_RESULT_MARKS = {**RESULT_MARKS, "skipped": ("skipped", "Didn’t start")}  # a run: refused at its start, says why
RUN_FINISHED = frozenset({"ok", "approved"})  # a run's results that are a finish; skipped didn't start; the rest didn't finish
RUN_OUTCOMES = ("finished", "didnt_finish", "didnt_start", "open")  # how every page counts runs (run_outcome)


def run_outcome(run: Any) -> str:
    """How a run counts, the one way every page counts it: open (not ended), finished (ok, approved), didnt_start
    (refused at its start, RUN_RESULT_MARKS' "Didn’t start") or didnt_finish (ended any other way: failed, stopped,
    rejected, interrupted, no answer, its cost cap)."""
    if not run.ended:
        return "open"
    if run.result in RUN_FINISHED:
        return "finished"
    return "didnt_start" if run.result == "skipped" else "didnt_finish"


def run_tally(runs: list[Any]) -> dict[str, int]:
    """How many runs of each outcome (RUN_OUTCOMES), every key present."""
    out = dict.fromkeys(RUN_OUTCOMES, 0)
    for r in runs:
        out[run_outcome(r)] += 1
    return out


def tally_words(tally: dict[str, int]) -> list[str]:
    """What a tally says beyond the runs that finished, in the order a reader looks: didn't finish, didn't start, still
    open; empty when every run finished."""
    return [x for x in (f"{tally['didnt_finish']} didn’t finish" if tally["didnt_finish"] else "",
                        f"{tally['didnt_start']} didn’t start" if tally["didnt_start"] else "",
                        f"{tally['open']} still open" if tally["open"] else "") if x]


FACE_KINDS = {"gate": "human"}  # a face that the flowchart draws as another kind's shape (ui.NODE_SHAPES)


def face(entry: dict[str, Any]) -> str:
    """The step's kind as the principal names it: the shape the flowchart gives its kind (ui.node_shape, tinted as
    the box is) and a word, never colour alone."""
    f = entry.get("face", entry["kind"])
    return f'<span>{ui.node_shape(FACE_KINDS.get(f, f))} {e(FACE_WORDS.get(f, f))}</span>'


AUTO_APPROVED = "Approved automatically"


def result_mark(result: str | None, auto: bool = False) -> str:
    """`auto`: a decision nobody was asked for, so a design nobody read never looks like one a person approved."""
    if not result:
        return mark("running", "Running")
    key, word = RESULT_MARKS.get(result, ("unknown", result))
    return mark(key, AUTO_APPROVED if auto and result == "approved" else word)


def since_words(iso: str | None) -> str:
    if not iso:
        return "—"
    moment = datetime.fromisoformat(iso)
    return ago((datetime.now(timezone.utc) - moment).total_seconds())


def took(seconds: float | None) -> str:
    """A duration as HTML (sfactory/ui/fmt.py owns how it reads)."""
    return e(ui_fmt.duration(seconds))
OUTCOME_WORDS = {"approved": "Approve", "revise": "Revise", "changes": "Changes", "rejected": "Reject", "timeout": "No answer",
                 "failure": "If it fails"}


def usd(amount: float) -> str:
    """An amount as HTML at the precision a decision needs (sfactory/ui/fmt.py)."""
    return e(ui_fmt.usd(amount))


def count(n: int) -> str:
    """A token count in K, M or B (sfactory/ui/fmt.py)."""
    return e(ui_fmt.tokens(n))


def model_word(model: str) -> str:
    """`claude-opus-5-5` → Opus 5.5; an alias as is, capitalised."""
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)-(\d+)(?:-\d+)?", model)
    return f"{m.group(1).capitalize()} {m.group(2)}.{m.group(3)}" if m else model.capitalize()


def step_open_prs(read: Reading[tuple[PR, ...]] | None, process: str, step: str) -> list[PR]:
    prefix = f"factory/sdlc-{process}-{step}-"
    return [pr for pr in (read.value or ()) if pr.branch.startswith(prefix)] if read else []


def estimate_words(est: dict[str, Any] | None) -> str:
    if not est or not est.get("tokens"):
        return ""
    return (f'≈ {count(est["tokens"])} tokens a session: ' +
            " · ".join(f'{e(model_word(m))} {usd(v)}' for m, v in est["per_model"].items()))


def plural(n: int, word: str, many: str | None = None) -> str:
    return str(ui_fmt.plural(n, word, many))


def info(text: str) -> str:
    """ⓘ: an explanation kept out of the way until asked for (a disclosure: no script under the desk's CSP)."""
    return str(ui_detail.info(text))


def drawer(anchor_id: str, kicker: str, title: str, body: str) -> str:
    return str(ui.panel(anchor_id, kicker, title, body))


TOOL_GROUPS = (("Files", ("Read", "Edit", "Write", "Glob", "Grep", "NotebookEdit")), ("Web", ("WebFetch", "WebSearch")),
               ("Agents and skills", ("Agent", "Skill", "TodoWrite")))


def tool_groups(tools: tuple[str, ...]) -> list[tuple[str, list[str]]]:
    """Tools by what they reach: files, the web, shell commands, connected services (MCP), agents and skills."""
    groups: dict[str, list[str]] = {}
    for t in tools:
        name = next((g for g, members in TOOL_GROUPS if t in members), "")
        if not name:
            name = ("Shell commands" if t.startswith("Bash") else "Connected services" if t.startswith("mcp__")
                    else "Other")
        groups.setdefault(name, []).append(t)
    order = ["Files", "Shell commands", "Web", "Connected services", "Agents and skills", "Other"]
    return sorted(groups.items(), key=lambda kv: order.index(kv[0]))


def access_html(view: ops.FlowView, entry: dict[str, Any]) -> tuple[str, str]:
    """(the fact, the body) of what an agent step can reach: files, tools by kind, its environment."""
    allowed, denied = view.tools
    groups = ui_detail.plain_list(
        (f'<span class="label">{e(name)}</span> <span class="note">{len(items)}</span>{ui_detail.tags(items)}'
         if len(items) <= 8 else details(name, ui_detail.tags(items), str(len(items))))
        for name, items in tool_groups(allowed))
    kept = details("Kept from", ui_detail.tags(denied), str(len(denied))) if denied else ""
    files = []
    if view.engine:
        files.append(f"In the engine: its own worktree of {e(project_label(view.project_id))}, fresh from the default branch, on a "
                     f"branch of the run (<code>factory/flow-{e(view.process)}/…</code>); it pushes that branch and "
                     "opens PRs through the repo’s landing, never merges.")
    if view.session:
        files.append("In your session: your checkout, with your session’s own permissions"
                     + ("; the tools below are the engine’s." if view.engine else "."))
    env = ("REPO", "WORKTREE", "FACTORY_RUN", "FACTORY_BRANCH", "FACTORY_REPORT", "FACTORY_DEFAULT_BRANCH")
    body = (f'<h3>Files and where it works</h3>{"".join(f"<p>{x}</p>" for x in files)}'
            f'<h3>{"Tools in the engine" if view.engine else "Tools it would have in the engine"}</h3>'
            f'{groups}{kept}'
            f'<h3>Environment</h3><p class="note">The engine’s own, with secrets left out, plus: '
            f'{", ".join(f"<code>{x}</code>" for x in env)}.</p>'
            f'<p class="note">The same for every agent step of {e(project_label(view.project_id))} today (<code>[agent]</code> in its '
            '.factory.toml). Access set per step is F-72.</p>')
    kinds = len(tool_groups(allowed))
    return f"{len(allowed)} tools in {kinds} kinds · {len(denied)} kept from", body


def section(title: str, fact: str, body: str, opened: bool = False) -> str:
    """One part of a panel: its title and the one fact worth seeing closed; the rest opens on demand (ui.details)."""
    return details(title, body, fact, opened)


def step_sentence(view: ops.FlowView, entry: dict[str, Any], names: dict[str, str]) -> str:
    """What the step does, in one sentence a person reads first."""
    kind = entry["kind"]
    if kind == "agent":
        own = entry.get("runs") == "subagent" or not view.session
        where = (f"on {e(model_word(entry['model']))} in its own context" if own and entry.get("model")
                 else "in its own context" if own else "in your conversation, on its model")
        return f'Runs <code>/{e(entry.get("skill", ""))}</code> {where}.'
    if kind == "human":
        exits = {"approved": "next", **(entry.get("exits") or {})}
        routes = ", ".join(f'{OUTCOME_WORDS.get(o, o).lower()} → '
                           f'{"the next step" if t == "next" else "stop" if t == "end" else e(names.get(t, t))}'
                           for o, t in exits.items())
        return f"Asks you to decide: {routes}."
    when = (f' Only when the run was given <code>{e(entry["when"])}</code>; else it is skipped.'
            if entry.get("when") else "")
    if entry.get("production"):
        return (f"It {e(sdlc.PRODUCTION_ACTS.get(entry['production'], entry['production']))}, through its deploy "
                "record, as the Production page does; only in a run a person started, or once a person approved a "
                f"step of it. It touches production.{when}")
    commands = ", ".join(f"<code>{e(c)}</code>" for c in entry.get("commands", []))
    fail = entry.get("on_fail", "stop")
    then = (f"; a failure goes back to {e(names.get(fail['back_to'], fail['back_to']))}, once for each cause (the "
            "same failure again asks you)" if isinstance(fail, dict) else "; a failure is noted and the flow goes on"
            if fail == "continue" else "; a failure stops the flow")
    ways = "".join(f'; {"a pass" if o == "ok" else e(o)} → {"the flow ends" if t == "end" else e(names.get(t, t))}'
                   for o, t in (entry.get("exits") or {}).items() if t != "next")
    touches = f' It touches {e(entry["touches"].replace("deploy: ", ""))}.' if entry.get("touches") else ""
    announce = (f'{" Then a" if commands else "A"}nnounces <code>{e(entry["announce"])}</code>: every flow that starts '
                "on it runs." if entry.get("announce") else "")
    return (f"Runs {commands}{then}{ways}.{touches}{announce}{when}" if commands else (announce or "Runs nothing.") + when)


def field_control(f: ops.Field, value: str, label_for: str) -> str:
    name = f"f.{f.key}"
    if f.widget == "choice":
        options = "".join(f'<option value="{e(v)}"{" selected" if v == value else ""}>{e(w)}</option>'
                          for v, w in f.options)
        return f'<select name="{e(name)}" id="{e(label_for)}">{options}</select>'
    if f.widget in ("longtext", "value"):
        return f'<textarea name="{e(name)}" id="{e(label_for)}" rows="2">{e(value)}</textarea>'
    kind = "number" if f.widget == "number" else "text"
    step = ' step="0.01" min="0"' if f.unit == "$" else ' step="1" min="0"' if kind == "number" else ""
    return (f'<input type="{kind}" name="{e(name)}" id="{e(label_for)}" value="{e(value)}"{step}'
            f'{" placeholder=&quot;default&quot;" if kind == "number" else ""}>')


def field_label(f: ops.Field, default: bool = False) -> str:
    """A setting's label in words: its unit after it ("Time limit (min)"), and "default" when the value is the
    factory's, not set here (form.field escapes it)."""
    return f.label + (f" ({f.unit})" if f.unit else "") + (" · default" if default else "")


def more_settings(view: ops.FlowView, entry: dict[str, Any] | None, form: str) -> str:
    """Every other key of the step or the flow (ops.more_fields), each as the flow file writes it, closed: so a route,
    a condition or a trigger is changed here like any setting (CLAUDE.md rule 12)."""
    fields = ops.more_fields(view, entry)
    if not fields:
        return ""
    set_here = [f.key for f in fields if ops.field_now(view, entry, f)[0] and not ops.field_now(view, entry, f)[1]]
    return details("Every other setting", settings_form(view, entry, form, fields),
                   e(", ".join(set_here) + " set here" if set_here else f"{len(fields)} at their defaults"))


def settings_form(view: ops.FlowView, entry: dict[str, Any] | None, form: str,
                  fields: list[ops.Field] | None = None) -> str:
    """The settings a person controls, as a form that goes to a confirm page (before → after, then one PR); read-only
    without the form token. `fields`: these, not the step's or the flow's own (more_settings)."""
    more = fields is not None  # the note on defaults is said once, by the own fields' form
    if fields is None:
        fields = ops.step_fields(view, entry) if entry is not None else ops.flow_fields(view)
    rows = ""
    tagged = False  # a setting shows the `default` tag
    for f in fields:
        value, source = ops.field_now(view, entry, f)
        fid = f"{entry['id'] if entry else 'flow'}-{f.key}".replace(".", "-")
        tag = bool(source and (value or f.widget == "choice"))
        tagged = tagged or tag
        wide = f.widget in ("longtext", "value")
        if form:
            rows += ui_form.field(field_label(f, tag), field_control(f, value, fid), help=f.help, wide=wide, for_id=fid)
        else:
            shown = dict(f.options).get(value, value) if f.widget == "choice" else (value or "—")
            rows += ui_form.field(field_label(f, tag), f"<span>{e(shown)}</span>", wide=wide)
    if not form:
        note = ('<p class="note">Default: set by the factory. A project may set its own.</p>'
                if entry is not None and view.base and not view.home and tagged and not more else "")
        return str(ui_form.form_grid([rows])) + note
    where = {"project": view.project_id, "process": view.process, "step": entry["id"] if entry else ""}
    return draft_form(where, rows, "Add to the draft", form,
                      note="Nothing is published yet: the draft gathers changes, you review them, one PR opens.")


def settings_fact(view: ops.FlowView, entry: dict[str, Any]) -> str:
    """The settings in a few words, for the closed section."""
    words = []
    for f in ops.step_fields(view, entry):
        if f.key in ("description", "instructions"):
            continue
        value, _ = ops.field_now(view, entry, f)
        if f.widget == "choice":
            word = dict(f.options).get(value, value)
            words.append(word.split(" (")[0] if value else word)
        elif value:
            words.append(f"{value} {f.unit}" if f.unit else f"{f.label.lower()} {value}")
    if ops.field_now(view, entry, ops.Field("instructions", "", "longtext"))[0]:
        words.append("extra instructions")
    return e(" · ".join(words))


def actions_html(view: ops.FlowView, entry: dict[str, Any], form: str) -> str:
    """The deterministic checks around an agent step, each in full, with remove and add (both through a confirm)."""
    where = {"project": view.project_id, "process": view.process, "step": entry["id"]}
    rows = []
    for phase in ("before", "after"):
        for index, action in enumerate(entry.get(phase) or []):
            kind = "script" if "script" in action else "command"
            text = action.get("script") or action.get("run")
            args = " ".join(str(a) for a in action.get("args", []))
            facts_ = [kind, "blocks the step when it fails" if action.get("blocking", True) else "doesn't block",
                      f'{action["timeout_seconds"]} s at most' if action.get("timeout_seconds") else ""]
            remove = (draft_button({**where, "op": "remove-action", "phase": phase, "index": str(index)}, "Remove",
                                   form, danger=True) if form else "")
            rows.append([e(phase.capitalize()),
                         f'<strong>{e(action.get("name") or text)}</strong><br>'
                         f'<code>{e(text)}{(" " + e(args)) if args else ""}</code>'
                         f'<div class="note">{e(" · ".join(x for x in facts_ if x))}</div>', remove])
    cols = [Col("When"), Col("Check", phone=False)] + ([Col("", phone=False)] if form else [])
    listed = (table(cols, [r[:len(cols)] for r in rows]) if rows else '<p class="note">None yet.</p>')
    if not form:
        return listed
    sid = entry["id"]
    fields = [
        ui_form.field("When", f'<select name="phase" id="{e(sid)}-check-phase"><option value="before">Before the agent'
                      '</option><option value="after">After the agent</option></select>', for_id=f"{sid}-check-phase"),
        ui_form.field("Name", f'<input type="text" name="name" id="{e(sid)}-check-name" required '
                      'placeholder="the tests pass">', for_id=f"{sid}-check-name"),
        ui_form.field("Runs", f'<select name="how" id="{e(sid)}-check-how"><option value="run">A command</option>'
                      '<option value="script">A script in the repo</option></select>', for_id=f"{sid}-check-how"),
        ui_form.field("Command or script", f'<input type="text" name="command" id="{e(sid)}-check-command" required '
                      'placeholder="make test">', for_id=f"{sid}-check-command"),
        ui_form.field("If it fails", f'<select name="blocking" id="{e(sid)}-check-blocking"><option value="yes">The '
                      'step fails</option><option value="no">Note it and go on</option></select>',
                      for_id=f"{sid}-check-blocking"),
        ui_form.field("Time limit (s)", f'<input type="number" name="timeout" id="{e(sid)}-check-timeout" min="1" '
                      'step="1" placeholder="default">', for_id=f"{sid}-check-timeout")]
    add = details("Add a check…", draft_form({**where, "op": "add-action"}, "".join(fields), "Add to the draft", form))
    return listed + add


def prompt_html(view: ops.FlowView, entry: dict[str, Any]) -> str:
    asked = f'/{entry.get("skill", "")} <task>'
    if entry.get("instructions"):
        asked += "\n\n" + str(entry["instructions"])
    where = ("In the engine it is the session's whole prompt, with what started the run (an event's PR, branch …) "
             "added." if view.engine else "")
    where += (" On a task, code hands it the task first, as a file: its fields, its design file, the ask and its "
              "comments (the source <code>task</code>).")
    session = ("In your session, <code>/factory:run</code> runs it " +
               ("as a fresh subagent." if entry.get("runs") == "subagent" else "in your conversation.")
               if view.session else "")
    return f'{ui_detail.codeblock(asked, small=True)}<p class="note">{session} {where}</p>'


def skill_html(view: ops.FlowView, entry: dict[str, Any]) -> str:
    source = "the factory, the same in every repo" if entry["block"].startswith("factory:") else (
        project_label(view.home or view.project_id))  # the base of a project's own flow names its home
    read = ("" if view.base else  # /skill reads a project's attached flow
            " · " + link("/skill?" + urlencode({"project": view.project_id, "process": view.process,
                                               "step": entry["id"]}), "Read the whole skill"))
    return f'<p>{e(entry.get("does", "")) or "—"}</p><p class="note">From {e(source)}{read}</p>'


def place_html(view: ops.FlowView, entry: dict[str, Any], form: str, whole: str = "") -> str:
    """Where the step sits, and moving or removing it: each into the draft, undoable there. `whole`: the called flow
    the step stands for, named on the button."""
    where = {"project": view.project_id, "process": view.process, "step": entry["id"]}
    stages = [name for name, ids in view.stages if ids]
    here = next((g for g, (_, ids) in enumerate(view.stages) if entry["id"] in ids), 0)
    ids = view.stages[here][1] if view.stages else ()
    first = here == 0 and ids and ids[0] == entry["id"]
    last = here == len(view.stages) - 1 and ids and ids[-1] == entry["id"]
    moves = "".join(b for b in (
        "" if first else draft_button({**where, "op": "move", "to": "earlier"}, "↑ Earlier", form),
        "" if last else draft_button({**where, "op": "move", "to": "later"}, "↓ Later", form)) if b)
    other = [(str(g), name or f"Stage {g + 1}") for g, name in enumerate(stages) if g != here]
    move_to = ui_form.inline_form(
        "/act/draft-add", hidden({**where, "op": "move", "form": form}),
        '<label><span class="sr">Move to stage</span><select name="to">'
        + "".join(f'<option value="{e(v)}">To {e(w)}</option>' for v, w in other)
        + '</select></label><button type="submit" class="secondary">Move</button>') if other else ""
    sid = entry["id"]
    split = "" if ids and ids[0] == entry["id"] else draft_form(
        {**where, "op": "split-stage"},
        ui_form.field("Start a new stage here, named", f'<input type="text" name="name" id="{e(sid)}-split" required '
                      'placeholder="Review">', for_id=f"{sid}-split"), "Start the stage", form)
    remove = draft_button({**where, "op": "remove"}, f"Remove {f'{whole} ' if whole else ''}from the flow", form, danger=True)
    stage_name = view.stages[here][0] if view.stages else ""
    side = {x["id"] for x in view.plan if x.get("side")}
    normal = [i for i in ids if i not in side]
    body = (ui.actions(moves, move_to) + split
            + ui_form.danger_zone(f'{remove}<span class="note">Into the draft, like every change here: undo it '
                                  'there.</span>'))
    if entry["id"] not in ids:
        place = ""
    elif entry["id"] in side:
        place = f"{stage_name or 'Stage'} · side step, runs only when another step sends work here"
    else:
        place = f"{stage_name or 'Stage'} · {normal.index(entry['id']) + 1} of {len(normal)}"
    return section("Place in the flow", e(place), body)


def step_runs_html(view: ops.FlowView, entry: dict[str, Any], settings: EngineSettings) -> tuple[str, str]:
    """(the fact, the table) of this step in the latest runs."""
    found = [(r, s) for r in view.spend.get("runs", []) for s in r["steps"] if s["step"] == entry["id"]]
    if not found:
        return "none yet", '<p class="note">This step hasn’t run through <code>/factory:run</code> or the engine yet.</p>'
    last = found[0][1]
    fact = f'{plural(len({r["id"] for r, _ in found}), "run")} · last {RESULT_MARKS.get(last["result"] or "", ("", "running"))[1].lower()}'
    rows = [[link(run_url(view, r["id"]), r["subject"] or r["id"]), when(datetime.fromisoformat(s["begun"]), settings),
             result_mark(s["result"]), took(s["seconds"]), e(model_word(s["model"])) if s["model"] else "—",
             usd(s["cost"])] for r, s in found[:5]]
    more = f'<p class="note">The latest 5 of {len(found)}.</p>' if len(found) > 5 else ""
    return fact, table([Col("Task", phone=False), Col("Started"), Col("Result"), Col("Took", num=True), Col("Model"),
                        Col("Cost", num=True)], rows) + more


KIND_WORDS = {"code": "Code", "tests": "Tests", "docs": "Docs", "config": "Config", "schema": "Stored data"}


def last_output(view: ops.FlowView, step: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(run, step attempt) of the latest attempt of `step` that recorded what it left, newest run first."""
    for r in view.spend.get("runs", []):
        for s in reversed(r["steps"]):
            if s["step"] == step and s.get("outputs"):
                return r, s
    return None


def makes_words(view: ops.FlowView, entry: dict[str, Any]) -> str:
    """What a block makes, in a few words: a decision, the files it must make, else what its last run left."""
    if entry["kind"] == "human":
        return "makes a decision"
    if entry.get("makes"):
        return "makes " + ", ".join(f"📄 {m}" for m in entry["makes"])
    found = last_output(view, entry["id"])
    if found:
        o = found[1]["outputs"]
        if o["files"]:
            return "last changed " + str(outputs.tally_words(o["files"]))
        if o["kept"]:
            return "last kept " + ", ".join(f"📄 {k['name']}" for k in o["kept"][:2]) + (" …" if len(o["kept"]) > 2 else "")
        if o["links"]:
            return "makes a link"
    return "makes repo changes" if entry["kind"] == "agent" else "makes a result"


def kept_url(run_id: str, seq: int, name: str) -> str:
    return "/kept?" + urlencode({"run": run_id, "seq": seq, "name": name})


def output_html(run_id: str, step: dict[str, Any]) -> str:
    """What one step attempt left: its summary and links, its commit, its files by kind, its kept files to open."""
    o = step.get("outputs")
    if not o:
        return ""
    parts = []
    if o["summary"]:
        parts.append(f'<p>{e(o["summary"])}</p>')
    if o["links"]:  # a glance of them in the line, the rest one click away
        glance = display_mod.glance()
        shown, rest = o["links"][:glance], o["links"][glance:]
        parts.append("<p>" + " · ".join(link(x["url"], x["label"], external=True) for x in shown) + "</p>"
                     + (ui.details(plural(len(rest), "more link"), "<p>" + " · ".join(
                         link(x["url"], x["label"], external=True) for x in rest) + "</p>") if rest else ""))
    if o["files"]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for f in o["files"]:
            groups.setdefault(f["kind"], []).append(f)
        def line(f: dict[str, Any]) -> str:
            size = (f' <span class="note">+{f["added"]} −{f["removed"]}</span>' if f["added"] is not None
                    else ' <span class="note">binary</span>')
            change = "" if f["change"] == "changed" else f' <span class="note">({e(f["change"])})</span>'
            return f'<code>{e(f["path"])}</code>{change}{size}'
        lists = "".join(details(KIND_WORDS.get(k, k), ui_detail.plain_list(line(f) for f in fs), str(len(fs)))
                        for k, fs in groups.items())
        commit = (f' in commit <code>{e(o["commit_sha"][:10])}</code>' if o["commit_sha"]
                  else " (committed by the step itself)" if o["head"] else "")
        parts.append(f"<p>Changed {e(str(outputs.tally_words(o['files'])))}{commit}.</p>{lists}")
    if o["kept"]:
        parts.append("<p>" + "".join(
            ui_detail.artifact(f'{k["name"]} · {ui_fmt.size(k["bytes"])}', kept_url(run_id, int(step["seq"]), k["name"]))
            for k in o["kept"]) + "</p>")
    if o["note"]:
        parts.append(f'<p class="note">{e(o["note"])}</p>')
    return f'<div>{"".join(parts)}</div>' if parts else '<p class="note">It changed and kept nothing.</p>'


GROUP_WORDS = {"change": "The change", "code": "The code", "judgement": "Judgement and money"}


def review_html(view: ops.FlowView, entry: dict[str, Any], form: str) -> str:
    """What a decision shows: its starting set, views by group, kept files in full, how much and its form; then the
    form to change it (through the draft)."""
    sees = entry.get("sees") or {}
    chosen = set(sees.get("views", []))
    names = {x["id"]: x["name"] for x in view.plan}
    groups: dict[str, list[tuple[str, str, str]]] = {}
    for vid, name, group, does in view.views:
        groups.setdefault(group, []).append((vid, name, does))
    rows = [("Starting set", e(sees.get("set_name", ""))), ("How much", e(sees.get("detail", "")))]
    for group, items in groups.items():
        shown = [n for vid, n, _ in items if vid in chosen]
        rows.append((GROUP_WORDS.get(group, group), e(", ".join(shown)) if shown else '<span class="note">none</span>'))
    files = sees.get("files") or []
    rows.append(("Files in full", e(", ".join(f"{f['file']} from {names.get(f['from'], f['from'])}" for f in files))
                 if files else '<span class="note">none</span>'))
    rows.append(("Form", e(sees["form"]) if sees.get("form") else '<span class="note">none</span>'))
    shown_now = facts(rows)
    if not form:
        return shown_now
    earlier = ops.earlier_steps(view, entry)
    sets = "".join(f'<option value="{e(sid)}"{" selected" if sid == sees.get("set") else ""}>{e(name)}</option>'
                   for sid, name, _, _ in view.review_sets)
    boxes = ""
    for group, items in groups.items():
        boxes += (f'<fieldset class="setting wide"><legend>{e(GROUP_WORDS.get(group, group))}</legend>' + "".join(
            f'<label class="check" title="{e(does)}"><input type="checkbox" name="view-{e(vid)}"'
            f'{" checked" if vid in chosen else ""}> {e(name)}</label>' for vid, name, does in items) + "</fieldset>")
    kept = {(f["from"], f["file"]) for f in files}
    made = "".join(f'<label class="check"><input type="checkbox" name="file-{e(x["id"])}:{e(m)}"'
                   f'{" checked" if (x["id"], m) in kept else ""}> 📄 {e(m)} from {e(x["name"])}</label>'
                   for x in earlier for m in x.get("makes") or [])
    detail = "".join(f'<option value="{d}"{" selected" if d == sees.get("detail") else ""}>{w}</option>'
                     for d, w in (("short", "Short"), ("everything", "Everything")))
    forms = '<option value="">None</option>' + "".join(
        f'<option value="{e(n)}"{" selected" if n == sees.get("form") else ""}>{e(n)}</option>'
        for n, _, _ in view.templates)
    sid = entry["id"]
    inner = (ui_form.field("Starting set", f'<select name="set" id="{e(sid)}-set">{sets}</select>', for_id=f"{sid}-set")
             + ui_form.field("How much", f'<select name="detail" id="{e(sid)}-detail">{detail}</select>',
                             for_id=f"{sid}-detail") + boxes
             + (f'<fieldset class="setting wide"><legend>Files shown in full</legend>{made}</fieldset>' if made else "")
             + ui_form.field("Your form", f'<select name="form" id="{e(sid)}-form">{forms}</select>',
                             for_id=f"{sid}-form"))
    change = draft_form({"project": view.project_id, "process": view.process, "step": entry["id"], "op": "set-review"},
                        inner, "Add to the draft", form,
                        note="Views left as the set has them follow the set; a form’s boxes are ticked before Approve.")
    return shown_now + details("Change what you see…", change)


def revise_now(view: ops.FlowView, entry: dict[str, Any]) -> tuple[str, str]:
    """(who revises, where the run goes on) as a human step has them now; ("", "") when it offers no Revise."""
    side = next((x for x in view.plan if x["id"] == (entry.get("exits") or {}).get("revise")), None)
    if side is None or not side.get("resume"):
        return "", ""
    return str(side["resume"]), str((side.get("exits") or {}).get("ok", ""))


def revise_fact(view: ops.FlowView, entry: dict[str, Any]) -> str:
    """The Revise section closed: on with who revises, off, or nobody to revise."""
    names = {x["id"]: x["name"] for x in view.plan}
    by, _ = revise_now(view, entry)
    if by:
        return e(f"On: {names.get(by, by)} revises")
    return "Off" if factory_flow.revise_defaults(view.plan, entry["id"])[0] else "No agent step before it"


def revise_html(view: ops.FlowView, entry: dict[str, Any], form: str) -> str:
    """A human step's Revise: on or off, who revises (an earlier agent step) and where the run then goes on, into the
    draft as one change (flow.SetRevise); the person never edits the routes. Read only without the form token."""
    names = {x["id"]: x["name"] for x in view.plan}
    by, then = revise_now(view, entry)
    if not by and not factory_flow.revise_defaults(view.plan, entry["id"])[0]:
        return '<p class="note">No agent step comes before this one, so there is nobody to revise.</p>'
    if not form:
        if not by:
            return '<p class="note">Off: a small change goes through Ask for changes.</p>'
        return f'<p>{e(names.get(by, by))} revises, then the run goes on from {e(names.get(then, then))}.</p>'
    on = " checked" if by else ""
    if not by:
        by, then = factory_flow.revise_defaults(view.plan, entry["id"])
    at = next(i for i, x in enumerate(view.plan) if x["id"] == entry["id"])
    own = [x for x in view.plan[:at + 1] if not x.get("side") and not x.get("calls")]
    authors = [x["id"] for x in own if x["kind"] == "agent" and x.get("role") != "report"]
    authors += [] if by in authors else [by]
    steps = [x["id"] for x in own] + ([] if then in {x["id"] for x in own} else [then])

    def options(ids: list[str], chosen: str) -> str:
        return "".join(f'<option value="{e(i)}"{" selected" if i == chosen else ""}>{e(names.get(i, i))}</option>'
                       for i in ids)

    fid = f'{entry["id"]}-revise'
    inner = ('<p class="setting wide note">A small change is made by the agent that wrote the work; you are then asked '
             'again.</p>'
             f'<label class="check setting wide"><input type="checkbox" name="on" value="yes"{on}> Offer Revise</label>'
             '<p class="setting wide note revise-off">A small change goes through Ask for changes.</p>'
             f'<div class="setting revise-choice"><label for="{e(fid)}-by">Who revises</label>'
             f'<select name="by" id="{e(fid)}-by">{options(authors, by)}</select></div>'
             f'<div class="setting revise-choice"><label for="{e(fid)}-then">Then continue from</label>'
             f'<select name="then" id="{e(fid)}-then">{options(steps, then)}</select></div>')
    return draft_form({"project": view.project_id, "process": view.process, "step": entry["id"], "op": "set-revise"},
                      inner, "Add to the draft", form, css="settings-form revise")


def inputs_html(view: ops.FlowView, entry: dict[str, Any], form: str) -> str:
    """A step's inputs, each with what it is and Remove; a form to give one, picked from lists (through the draft)."""
    names = {x["id"]: x["name"] for x in view.plan}
    where = {"project": view.project_id, "process": view.process, "step": entry["id"]}
    given = entry.get("inputs") or {}
    rows = [f'<strong>{e(n)}</strong> <span>{e(ops.input_words(item, names))}</span>'
            + (draft_button({**where, "op": "remove-input", "name": n}, "Remove", form, danger=True) if form else "")
            for n, item in given.items()]
    missing = [t for t in entry.get("takes") or [] if t not in given]
    need = (f'<p class="note">{mark("degraded", "Needs")} its block takes '
            + ", ".join(f"<code>{e(t)}</code>" for t in missing) + ": give each below.</p>" if missing else "")
    listed = (ui_detail.plain_list(rows) if rows else '<p class="note">None.</p>') + need
    if not form:
        return listed
    groups: dict[str, list[tuple[str, str]]] = {}
    for value, words, group in ops.input_choices(view, entry):
        groups.setdefault(group, []).append((value, words))
    options = "".join(f'<optgroup label="{e(g)}">' + "".join(f'<option value="{e(v)}">{e(w)}</option>' for v, w in vs)
                      + "</optgroup>" for g, vs in groups.items())
    first = missing[0] if missing else ""
    sid = entry["id"]
    fields = (ui_form.field("Name", f'<input type="text" name="name" id="{e(sid)}-input-name" required '
                            f'value="{e(first)}" placeholder="notes">', for_id=f"{sid}-input-name")
              + ui_form.field("It is", f'<select name="pick" id="{e(sid)}-input-pick" required>{options}</select>',
                              wide=True, for_id=f"{sid}-input-pick")
              + ui_form.field("Path or text", f'<input type="text" name="value" id="{e(sid)}-input-value" '
                              'placeholder="only for a file in the repo, or text">', wide=True,
                              for_id=f"{sid}-input-value"))
    add = details("Give it an input…", draft_form(
        {**where, "op": "set-input"}, fields, "Add to the draft", form,
        note="A script reads it as $FACTORY_IN_<NAME>; an agent gets it in its prompt."), open_=bool(missing))
    return listed + add


def output_part(view: ops.FlowView, entry: dict[str, Any], settings: EngineSettings) -> str:
    """The panel's Output part: what the step must make and, in a project, what its last run left, with that run."""
    found = None if view.base else last_output(view, entry["id"])
    if not found:
        made = (" It must make " + ", ".join(f"<code>{e(m)}</code>" for m in entry["makes"]) + "."
                if entry.get("makes") else "")
        lead = "" if view.base else "Not run yet. "
        return section("Output", makes_words(view, entry),
                       f'<p class="note">{lead}A step leaves a result, its repo changes (one commit, sorted '
                       f'into code, tests, docs and config) and the files it keeps.{made}</p>')
    run, step = found
    head = (f'<p class="note">Last run: {link(run_url(view, run["id"]), run["subject"] or run["id"])} · '
            f'{when(datetime.fromisoformat(step["begun"]), settings)} · {result_mark(step["result"], bool(step.get("auto")))}</p>')
    return section("Output", makes_words(view, entry), head + output_html(run["id"], step))


def _spend_rows(spend: dict[str, Any], entry: dict[str, Any], est: dict[str, Any] | None,
                days: int | None = None) -> list[tuple[str, str]]:
    models = ", ".join(f"{e(model_word(m))} {count(n)}" for m, n in sorted(spend["models"].items(), key=lambda kv: -kv[1]))
    said = ui_list.window_words(days)
    rows = [(said[:1].upper() + said[1:], f'{usd(spend["cost"]["plan"] + spend["cost"]["billed"])} · {count(spend["tokens"])} tokens · '
                        f'{plural(spend["sessions"], "session")}' + (f' · {plural(spend["runs"], "run")}' if spend["runs"] else "")),
            ("Models used", models)]
    if entry["kind"] == "agent" and estimate_words(est):
        rows.append(("One session on each model", estimate_words(est)))
    rows.append(("Tokens by kind", f'input {count(spend["input"])} · output {count(spend["output"])} · cache write '
                                   f'{count(spend["cache_write"])} · cache read {count(spend["cache_read"])}'))
    return rows


def _panel(view: ops.FlowView, entry: dict[str, Any], spend: dict[str, Any], est: dict[str, Any] | None,
           prs: list[PR], names: dict[str, str], form: str, settings: EngineSettings) -> str:
    """What opens under a block: one sentence, then parts that each show one fact closed and open on demand —
    settings first (what a person changes), then the skill, its prompt, the checks around it, spend and runs. The
    same panel in both scopes: what depends on a project is those parts in a project's, one pointer in the base's."""
    parts = [lede(step_sentence(view, entry, names))]
    if entry.get("calls"):  # a called step is the called flow's: changed there, read only here
        return _called_panel(view, entry, spend, est, names, settings, parts, form)
    if prs:
        parts.append(f'<p class="note">{mark("running", "Change open")} ' +
                     " ".join(link(pr.url, f"PR #{pr.number}", external=True) for pr in prs) +
                     ": it applies once merged.</p>")
    trust = ""
    if (not view.base and entry["kind"] == "human" and entry.get("asks") == "until-trusted"
            and entry.get("trusted_since")):  # trust is a project's run log
        if entry.get("trust_lost"):
            trust = f'<p class="note">{trust_words(entry["trust_lost"])}</p>'
        else:
            stop = (post_form("trust-stop", {"project": view.project_id, "process": view.process, "step": entry["id"]},
                              "Stop trusting", form, css="secondary") if form else "")
            trust = (f'<p class="note">Approves itself since {e(entry["trusted_since"])}.</p>{stop}')
    if not view.base:  # a project's runs: the base has none
        parts.append(time_section(view, entry))
    parts.append(section("Settings", settings_fact(view, entry), settings_form(view, entry, form) + trust
                         + more_settings(view, entry, form), opened=True))
    if entry["kind"] == "agent":
        parts.append(section("The skill", f'<code>/{e(entry.get("skill", ""))}</code>', skill_html(view, entry)))
        parts.append(section("What it’s asked", "", prompt_html(view, entry)))
        n_before, n_after = len(entry.get("before") or []), len(entry.get("after") or []),
        checks = " · ".join(x for x in (f"{n_before} before" if n_before else "", f"{n_after} after" if n_after else "")
                            if x) or "none"
        parts.append(section("Checks around it", e(checks), actions_html(view, entry, form)))
        if not view.base:
            reach, reach_body = access_html(view, entry)
            parts.append(section("Access", e(reach), reach_body))
            parts.append(_spend_section(view, entry, spend, est))
    if entry["kind"] == "human":
        sees = entry.get("sees") or {}
        parts.append(section("What you see", e(f"{sees.get('set_name', 'Quick look')}, {len(sees.get('views', []))} "
                                               "views" + (f", form {sees['form']}" if sees.get("form") else "")),
                             review_html(view, entry, form)))
        parts.append(section("Revise", revise_fact(view, entry), revise_html(view, entry, form)))
    if entry["kind"] != "human":
        given = entry.get("inputs") or {}
        missing = [t for t in entry.get("takes") or [] if t not in given]
        fact = (f"needs {', '.join(missing)}" if missing else ", ".join(given) if given else "none")
        parts.append(section("Inputs", e(fact), inputs_html(view, entry, form), opened=bool(missing)))
        parts.append(output_part(view, entry, settings))
    parts.append(_depends_section(view, entry) if view.base else _runs_section(view, entry, settings))
    if form and not entry.get("group"):
        parts.append(place_html(view, entry, form))
    return f'<div class="panel">{"".join(parts)}</div>'


def time_section(view: ops.FlowView, entry: dict[str, Any]) -> str:
    """The step's "Time and rework": its figures, each linked to the runs behind it, and the settings that move them."""
    times = next((s.get("times") for s in view.spend.get("steps", []) if s["id"] == entry["id"]), None)
    return figures.step_section(
        entry, times or flowstats.StepTimes(), ops.step_fields(view, entry),
        href=lambda key: figures.behind_url(view.process, key, entry["id"], project=view.project_id, days=view.days),
        run_href=lambda w: run_url_of(w.project, view.process, w.run) + f"#step-{w.seq}",
        window=view.days)


def _spend_section(view: ops.FlowView, entry: dict[str, Any], spend: dict[str, Any], est: dict[str, Any] | None) -> str:
    """The Spend part of an agent step (also used by `_called_panel`)."""
    cost = spend["cost"]["plan"] + spend["cost"]["billed"]
    whole = view.spend["total"]["cost"]["plan"] + view.spend["total"]["cost"]["billed"] if view.spend else 0
    share = f"{ui_fmt.share(cost, whole)} of the flow’s" if whole else ""
    bar = f" {ui_detail.meter(cost, whole, share)}" if cost and whole else ""
    said = ui_list.window_words(view.days)
    return section("Spend", f"{usd(cost)} {said}{bar}" if spend["tokens"] else f"none {said}",
                   facts(_spend_rows(spend, entry, est, view.days)) if spend["tokens"]
                   else f'<p class="note">No session counted for this step {said}.</p>')


def _runs_section(view: ops.FlowView, entry: dict[str, Any], settings: EngineSettings) -> str:
    fact, table = step_runs_html(view, entry, settings)
    return section("Recent runs", e(fact), table)


def _depends_section(view: ops.FlowView, entry: dict[str, Any]) -> str:
    return section("Depends on the project", e(", ".join(DEPENDS[entry["kind"]])), depends_html(view, entry),
                   opened=True)


def _called_panel(view: ops.FlowView, entry: dict[str, Any], spend: dict[str, Any], est: dict[str, Any] | None,
                  names: dict[str, str], settings: EngineSettings, parts: list[str], form: str) -> str:
    """A called step's panel: its sentence, access, spend, output and runs; where its settings were, the flow it is
    part of, to change it there (in the base scope: to read it there, with what depends on a project pointed to). The
    first step's panel moves and removes the whole call, which is this flow's own step."""
    owner = entry["calls"][-1][1]
    verb = "read" if view.base else "change"
    parts.append(f'<p>Part of {e(view.title_of(owner))}. '
                 f'{link(scope_flow_url(view, owner), f"Open it to {verb} this step")}</p>')
    if entry["kind"] == "agent" and not view.base:
        reach, reach_body = access_html(view, entry)
        parts.append(section("Access", e(reach), reach_body))
        parts.append(_spend_section(view, entry, spend, est))
    if entry["kind"] != "human":
        parts.append(output_part(view, entry, settings))
    parts.append(_depends_section(view, entry) if view.base else _runs_section(view, entry, settings))
    call, flow_id = entry["calls"][0]  # the call that is this flow's own step
    held = [x["id"] for x in view.plan if x.get("calls") and x["calls"][0][0] == call]
    if form and not view.base and held[0] == entry["id"]:
        folded = replace(view, stages=tuple((name, tuple(dict.fromkeys(i.split(".", 1)[0] for i in ids)))
                                            for name, ids in view.stages))
        whole = view.title_of(flow_id) + (f" (all {len(held)} steps)" if len(held) > 1 else "")
        parts.append(place_html(folded, {**entry, "id": call}, form, whole))
    return f'<div class="panel">{"".join(parts)}</div>'


def trigger_words(view: ops.FlowView) -> str:
    """What starts the flow and where it runs, in a few words."""
    words = []
    for t in view.triggers:
        if "manual" in t:
            words.append("by hand")
        elif "schedule" in t:
            words.append(e(cron_words(str(t["schedule"]))))
        elif "event" in t:
            words.append(f'on <code>{e(t["event"])}</code>')
    where = ("the engine or your session" if view.engine and view.session else "the engine" if view.engine
             else "your session")
    return f'Starts {", ".join(words) or "by hand"} · runs in {where}'


def trigger_read_html(view: ops.FlowView) -> str:
    """A flow that decides at its trigger (sdlc.trigger_read): what that means, and what its reads found in the window.
    Not a setting: it follows from the flow's first step, changed by changing that step."""
    if not view.trigger_read:
        return ""
    said = (f"<p><strong>Decides at its trigger.</strong> Its step <code>{e(view.trigger_read)}</code> reads first when "
            "a schedule or an event starts it; when it finds nothing to do, no run starts. A person's start always "
            "runs.")
    got = view.trigger_reads
    if got is not None:
        said += (f" {e(ui_list.window_words(view.days).capitalize())} it looked {e(plural(got.looked, 'time'))}: "
                 f"{e(plural(got.started, 'started a run', 'started runs'))}, {got.idle} found nothing to do")
        said += (f" (last {since_words(got.last_at)}: {e(got.last_said)})." if got.last_at else ".")
    return said + "</p>"


def run_url(view: ops.FlowView, run_id: str) -> str:
    return run_url_of(view.project_id, view.process, run_id)


def run_url_of(project_id: str, process: str, run_id: str) -> str:
    return "/run?" + urlencode({"project": project_id, "process": process, "id": run_id})


def run_state(view: ops.FlowView, run: dict[str, Any]) -> str:
    last = run["steps"][-1] if run["steps"] else None
    kinds = {x["id"]: x["kind"] for x in view.plan}
    if run["result"] is None and last and last["ended"] is None and kinds.get(last["step"]) == "human":
        return mark("paused", "Waiting for you")
    return result_mark(run["result"])


def runs_html(view: ops.FlowView, runs: list[dict[str, Any]], settings: EngineSettings) -> str:
    if not runs:
        return part("Runs", empty(f"No run yet. A run through <code>/factory:run {e(view.process)} --task ID</code> "
                                  "records each step exactly: its time, model, tokens and cost."))
    total_steps = len(view.plan)
    rows = [[link(run_url(view, r["id"]), r["subject"] or r["id"]),
             f'{when(datetime.fromisoformat(r["started"]), settings)} <span class="note">{since_words(r["started"])}</span>',
             run_state(view, r), f'{len({s["step"] for s in r["steps"]})} of {total_steps}',
             took((datetime.fromisoformat(r["ended"]) - datetime.fromisoformat(r["started"])).total_seconds())
             if r["ended"] else "—", count(r["tokens"]), usd(r["cost"])] for r in runs[:10]]
    return part("Runs", table([Col("Task", phone=False), Col("Started"), Col("Result"), Col("Steps", num=True),
                               Col("Took", num=True), Col("Tokens", num=True), Col("Cost", num=True)], rows))


STEP_STATES = {"ok": ("done", "Done"), "approved": ("done", "Approved"), "changes": ("degraded", "Changes asked"),
               "revise": ("degraded", "Revision asked"),
               "rejected": ("stopped", "Rejected"), "failed": ("failed", "Failed"), "skipped": ("skipped", "Skipped")}
CALL_WORDS = {"waiting": "Waiting for you", "running": "Running", "failed": "Failed", "done": "Done"}


def run_picture(plan: ops.EntryPlan, steps: list[dict[str, Any]]) -> str:
    """The run's own plan drawn with each step's state from its latest attempt, one word per state; a call shows the
    state of the steps inside it (flowgraph.call_state), opened when that is live. No key: every box has its word."""
    if not plan.entries:
        return f'<p class="note">{e(plan.problem)}</p>' if plan.problem else ""
    latest: dict[str, dict[str, Any]] = {}
    for st in steps:
        latest[st["step"]] = st
    kinds = {x["id"]: x["kind"] for x in plan.entries}

    def state_of(node: flowgraph.Node) -> tuple[str, str, int]:
        st = latest.get(node.id)
        if st is None:
            return "", "", 0
        if not st["result"]:
            return (("waiting", "Waiting for you", st["attempt"]) if kinds.get(node.id) == "human"
                    else ("running", "Running", st["attempt"]))
        key, word = STEP_STATES.get(st["result"]) or RESULT_MARKS.get(st["result"], ("unknown", st["result"]))
        return key, AUTO_APPROVED if st.get("auto") and st["result"] == "approved" else word, st["attempt"]

    def leaves(node: flowgraph.Node) -> list[str]:
        if node.inside:
            return [x for n in node.inside for x in leaves(n)]
        return [state_of(node)[0]]

    def node_face(node: flowgraph.Node) -> ui.NodeFace:
        if node.kind == "flow":
            state = flowgraph.call_state(leaves(node))
            return ui.NodeFace(state=state, word=CALL_WORDS.get(state, ""), open=state in flowgraph.LIVE)
        state, word, attempts = state_of(node)
        notes = [f"attempt {attempts}"] if attempts > 1 else []
        return ui.NodeFace(state=state, word=word, notes=notes)

    return str(ui.flowchart(flowgraph.nodes(plan.entries, plan.stages, plan.title_of), node_face, OUTCOME_WORDS))


def hook_line(a: dict[str, Any], settings: EngineSettings) -> str:
    """One row of what a step did around its work: a command and its exit, or the event its wait was for, when it
    happened and how long after the engine heard it (ops.run_woke)."""
    if a["phase"] == ops.WOKE:
        return (f'<li>woke: <code>{e(a["name"])}</code> came {when(datetime.fromisoformat(a["ts"]), settings)} · '
                f'heard {took(a["seconds"])} later</li>')
    return f'<li>{e(a["phase"])}: {e(a["name"])} · exit {e(a["code"])} · {took(a["seconds"])}</li>'


def run_page(settings: EngineSettings, view: ops.FlowView, run: dict[str, Any], actions_done: list[dict[str, Any]],
             plan: ops.EntryPlan | None = None, slept: ops.Slept | None = None, heard: ops.Heard | None = None) -> str:
    by_id = {x["id"]: x for x in view.plan}
    acts: dict[int, list[dict[str, Any]]] = {}
    for a in actions_done:
        acts.setdefault(int(a["seq"]), []).append(a)
    rows: list[Any] = []
    for s in run["steps"]:
        entry = by_id.get(s["step"], {"id": s["step"], "name": s["step"], "kind": "agent"})
        did = "".join(hook_line(a, settings) for a in acts.get(int(s["seq"]), []))
        attempt = "" if s["attempt"] == 1 else f' <span class="note">(attempt {s["attempt"]})</span>'
        if lost_here := figures.attempt_lost(run.get("lost"), int(s["seq"])):
            attempt += f'<br><span class="note">{e(lost_here)}</span>'
        did_html = f'<ul class="plain">{did}</ul>' if did else ""
        rows.append([f'<a id="step-{e(s["seq"])}"></a>{e(s["seq"])}', f'<strong>{e(entry["name"])}</strong>{attempt}{did_html}', face(entry),
                     when(datetime.fromisoformat(s["begun"]), settings), took(s["seconds"]),
                     e(model_word(s["model"])) if s["model"] else "—", count(s["tokens"]), usd(s["cost"]),
                     result_mark(s["result"], bool(s.get("auto")))])
        if s.get("result") == "failed" or s.get("result") == flowstats.SENT_BACK and s.get("person"):
            said = (s.get("outputs") or {}).get("note") or ""
            rows.append(ui.Wide(f'<p class="note">Why: {e(said)}</p>' if said
                                else '<p class="note">Why: no reason recorded</p>'))
        if s.get("outputs"):
            rows.append(ui.Wide(output_html(run["id"], s)))
    length = (took((datetime.fromisoformat(run["ended"]) - datetime.fromisoformat(run["started"])).total_seconds())
              if run["ended"] else "still running")
    on = f'{run["target"]} {run["subject"]}' if run["subject"] else "the project"
    if run.get("held") and not run["ended"]:
        state = ui.pill("paused", runlog_holds(run["held"], run.get("data")))
    elif not run["result"]:
        state = ui.pill("running", "Running")
    else:
        state = ui.pill(*RESULT_MARKS.get(run["result"], ("unknown", run["result"])))
    facts_ = [("Flow", e(view.name)), ("On", f"<strong>{e(on)}</strong>"), ("Started by", e(run.get("who") or "—")),
              ("Took", length), ("Cost", f'{usd(run["cost"])} <span class="note">({e(run["billing"])})</span>'),
              ("Tokens", count(run["tokens"]))]
    if slept is not None:  # sleep held it up: said beside how long it took, which it explains
        during = next((x["name"] for x in view.plan if x["id"] == slept.step), slept.step)
        power = f"; {e(slept.power)}" if slept.power else ""
        facts_.append(("Machine slept", f'{took(slept.slept)}{f" during {e(during)}" if during else ""} '
                                        f'<span class="note">(its work waited; awake {took(slept.awake)} of that '
                                        f'step{power})</span>'))
    if heard is not None:  # a session at work: what its own record last said, and when; no bound of ours
        overdue = (' <span class="note">(past the bound its own call declared: you are asked whether to stop it)'
                   '</span>' if heard.overdue else "")
        facts_.append(("Last heard", f'{took(heard.seconds)} ago: {e(heard.what)}{overdue}'))
    why = ui_detail.callout("failed", e(run["why"]), "Why it ended") if run.get("why") else ""
    because = f'<p class="note">Why it started: {e(run["started_because"])}</p>' if run.get("started_because") else ""
    steps = table([Col("#", num=True, phone=False), Col("Step", phone=False), Col("Kind"), Col("Started"),
                   Col("Took", num=True), Col("Model"), Col("Tokens", num=True), Col("Cost", num=True),
                   Col("Result")], rows)
    lost = figures.lost_words(run.get("lost"))
    body = live_region("run", readings.every(), (lede(e(lost)) if lost else "") + ui.facts(facts_, grid=True) + because + why
                       + part("Steps", (run_picture(plan, run["steps"]) if plan else "") + steps,
                              ui_detail.info(RUN_EXPLAINED.format(id=e(run["id"])))))
    menu_items = []
    if run.get("executor") == "engine":  # its agent sessions' output stays where it ran, in the run's log
        menu_items.append(link("/log?" + urlencode({"run": run["id"]}), "The run’s log"))
    if run.get("resumable"):
        menu_items.append(confirm_button("flow-resume", {"run": run["id"]}, "Resume…", quiet=True))
    if not run["ended"]:  # ending a run is never the page's main thing
        menu_items.append(confirm_button("flow-stop", {"run": run["id"]}, "Stop…", quiet=True))
    head = partial(ui_frame.page_head, status=state, more=menu_items)
    return layout(f"Run · {run['subject'] or run['id']}", "/runs", settings, None, body, head=head,
                  project=view.project_id, back=tab_back(view.project_id, "runs"))


RUN_EXPLAINED = ("Run <code>{id}</code>. A step's tokens and cost are its session's turns while the step was open. "
                 "An action's output stays with whoever ran the step; the run keeps its exit code and time. Under each "
                 "step, what it left: its commit (one per step, its files sorted by kind) and the files it kept.")


def schedule_words(scheduled: list[ops.FlowSchedule], settings: EngineSettings, form: str) -> str:
    """A flow's schedules in the engine: paused (with its note and Resume) or the next run (with Pause), and when it
    last started a run, as Temporal recorded it."""
    out = []
    for fs in scheduled:
        s = fs.schedule
        last = f" · last ran {when(s.last_run, settings)}" if s.last_run else " · never run"
        if s.paused:
            act = ("" if not form else confirm_button("resume", {"schedule": s.schedule_id}, "Turn on…") if s.coalesce
                   else post_form("resume", {"schedule": s.schedule_id}, "Resume", form))
            out.append(f'{mark("paused", "Schedule paused")} <span class="note">{e(s.note)}{last}</span> {act}')
        else:
            nxt = f"next {when(s.next_run, settings)}" if s.next_run else "no next run"
            act = post_form("pause", {"schedule": s.schedule_id}, "Pause", form) if form else ""
            out.append(f'{mark("active", "Scheduled")} <span class="note">{nxt}{last}</span> {act}')
    return "".join(f"<div>{x}</div>" for x in out)


def schedule_state(scheduled: list[ops.FlowSchedule], settings: EngineSettings) -> str:
    """A flow's schedules in the engine in a few words for its page's head line: paused, or the next run."""
    return " · ".join(mark("paused", "Schedule paused") if fs.schedule.paused
                      else f"next run {when(fs.schedule.next_run, settings)}" if fs.schedule.next_run
                      else "no next run" for fs in scheduled)


def flow_settings_html(view: ops.FlowView, scheduled: list[ops.FlowSchedule], settings: EngineSettings,
                       form: str) -> str:
    """The flow's own settings, closed to one line: when it runs, its limits, where it runs."""
    facts_ = [cron_words(str(t["schedule"])) for t in view.triggers if "schedule" in t]
    if view.engine and view.limits.get("budget_usd"):
        facts_.append(f"cost cap ${float(view.limits['budget_usd']):g}")
    facts_.append("engine or session" if view.engine and view.session else "engine only" if view.engine
                  else "session only")
    reasons = "".join(f'<p class="note">{e(cron_words(str(t["schedule"])))}: why a person chooses it: {e(t["chosen"])}</p>'
                      for t in view.triggers if "schedule" in t and t.get("chosen"))  # sdlc.CHOSEN
    body = (reasons + schedule_words(scheduled, settings, form) + settings_form(view, None, form)
            + more_settings(view, None, form))
    return details("Flow settings", body, e(" · ".join(facts_)))


def add_url(view: ops.FlowView, stage: str) -> str:
    return "/add-step?" + urlencode({"project": view.project_id, "process": view.process, "stage": stage})


def stage_tools(view: ops.FlowView, g: int, name: str, form: str) -> str:
    """Renaming a stage and joining it to the one before (into the draft); "" without the form token."""
    if not form:
        return ""
    where = {"project": view.project_id, "process": view.process, "step": "", "index": str(g)}
    rename = draft_form({**where, "op": "rename-stage"},
                        ui_form.field("Name", f'<input type="text" name="name" id="stage-{g}-name" required '
                                      f'value="{e(name)}">', for_id=f"stage-{g}-name"), "Rename", form)
    merge = draft_button({**where, "op": "merge-stage"}, "Join the stage before", form) if g > 0 else ""
    return details("Change this stage" if name else "Name this stage", rename + merge)


def draft_bar(view: ops.FlowView, form: str) -> str:
    """The flow's unpublished changes: each in words with undo; review them, then one PR; or discard them."""
    where = {"project": view.project_id, "process": view.process}
    if view.draft_error:
        return str(ui_detail.callout("degraded", f"The draft no longer applies to what is merged: {e(view.draft_error)}"
                                     + post_form("draft-discard", where, "Discard the draft", form), "Draft out of date"))
    if not view.draft:
        return ""
    shown = ops.change_preview(view, list(view.draft))
    items = [f'<li><span>{e(what)}</span> <span class="note">{e(before)} → </span><strong>{e(after)}</strong> '
             f'{post_form("draft-undo", {**where, "index": str(i)}, "Undo", form, css="secondary")}</li>'
             for i, (what, before, after) in enumerate(shown.rows)]
    lands = "settings only" if shown.light else "changes what runs: reviewed as code"
    review = confirm_button("draft-publish", where, "Review and open the PR…")
    head = (f'<strong>{plural(len(shown.rows), "change")} not published</strong> '
            f'<span class="note">{e(lands)}</span>')
    return str(ui_form.pending_changes(head, items,
                                       review + post_form("draft-discard", where, "Discard", form, css="secondary")))


def add_step_page(settings: EngineSettings, view: ops.FlowView, stage: str,
                  choices: list[tuple[str, list[ops.Choice]]], form: str) -> str:
    """Add a step: what it does (grouped as a person looks for it, each with its one line), where, its name."""
    stages = [(str(g), name or f"Stage {g + 1}") for g, (name, ids) in enumerate(view.stages)]
    picked = stage if stage in {v for v, _ in stages} | {"new"} else str(len(stages) - 1)
    def label(c: ops.Choice) -> str:  # a skill by its command, exactly as it is invoked
        return f'/{c.ref.split(":", 1)[1]}' if c.ref.startswith("skill:") else c.name

    total = sum(len(found) for _, found in choices)
    options = "".join(  # one choice in many groups; the first carries the filter, which narrows them all (desk.js)
        ui_form.choice_grid("block", f"{title} ({len(found)})", [ui_form.Choice(c.ref, label(c), c.does) for c in found],
                            find=f"Filter by name or what it does ({total})" if n == 0 else "", required=True)
        for n, (title, found) in enumerate(choices))
    where_opts = "".join(f'<option value="{e(v)}"{" selected" if v == picked else ""}>{e(w)}</option>' for v, w in stages)
    where_opts += f'<option value="new"{" selected" if picked == "new" else ""}>A new stage after the last</option>'
    after_opts = '<option value="">At the end</option><option value="-">At the start</option>' + "".join(
        f'<option value="{e(i)}">After {e(next((x["name"] for x in view.plan if x["id"] == i), i))}</option>'
        for _, ids in view.stages for i in ids)
    models = '<option value="">Its default (your conversation in a session)</option>' + "".join(
        f'<option value="{e(m)}">{e(m.capitalize())}</option>' for m in view.models)
    where = [ui_form.field("Stage", f'<select name="stage" id="add-stage">{where_opts}</select>', for_id="add-stage"),
             ui_form.field("New stage’s name", '<input type="text" name="new_stage" id="add-new-stage" '
                           'placeholder="only for a new stage">', for_id="add-new-stage"),
             ui_form.field("Where in the stage", f'<select name="after" id="add-after">{after_opts}</select>',
                           for_id="add-after"),
             ui_form.field("Name", '<input type="text" name="name" id="add-name" placeholder="its own name">',
                           for_id="add-name"),
             ui_form.field("Runs on (an agent)", f'<select name="model" id="add-model">{models}</select>',
                           for_id="add-model"),
             ui_form.field("Announces (a script)", '<input type="text" name="announce" id="add-announce" '
                           'placeholder="design.ready">', for_id="add-announce")]
    fields = {"project": view.project_id, "process": view.process, "step": "", "op": "insert"}
    back = flow_url(view.project_id, view.process)
    submit = ui_form.sticky_actions('<button type="submit">Add to the draft</button>', link(back, "Cancel"),
                                    '<span class="note">Nothing is published until you review the draft.</span>')
    body = (f'<form method="post" action="/act/draft-add" class="settings-form">{hidden({**fields, "form": form})}'
            + part("What it does", options) + part("Where it goes", ui_form.form_grid(where)) + submit + "</form>")
    return layout("Add a step", "/flows", settings, None, body, project=view.project_id, back=(view.name, back))


def draft_strip(view: ops.FlowView, form: str, just_added: bool, refused: str = "") -> str:
    """Inside an open panel: what was just added here, or why it wasn't, and the draft's count with Review (the
    panel's one main action), so a change made here is seen here, not only in the bar behind the panel."""
    if not form or not (view.draft or refused):
        return ""
    lines = ""
    if refused:
        lines += ui_detail.callout("failed", e(refused), "Not added", live=True)
    if view.draft and just_added:
        shown_last = ops.change_preview(view, [view.draft[-1]]).rows[-1]
        what, before, after = shown_last
        lines += ui_detail.callout("active", f"{e(what)}: {e(before)} → <strong>{e(after)}</strong>",
                                   "Added to the draft", live=True)
    head = ""
    if view.draft:
        review = confirm_button("draft-publish", {"project": view.project_id, "process": view.process},
                                "Review and open the PR…")
        head = ui_form.sticky_actions(f'<span>{plural(len(view.draft), "change")} not published</span>', review)
    return lines + head


def step_spends(view: ops.FlowView) -> tuple[dict[str, Any], dict[str, Any]]:
    """(spend by step id, its estimate by step id): empty in the base scope, which has no spend."""
    steps = view.spend.get("steps", [])
    return {s["id"]: s["spend"] for s in steps}, {s["id"]: s.get("estimate") for s in steps}


def flow_body(settings: EngineSettings, view: ops.FlowView, prs: Reading[tuple[PR, ...]] | None, form: str,
              scheduled: list[ops.FlowSchedule], just_added: str = "",
              refused: tuple[str, str] | None = None) -> str:
    """One flow's page body, in either scope: its flow settings, the picture, a step's panel for every box, and what
    sits under them (a project's runs, or where they are for the base flow). `form` is blanked unless `can_edit`."""
    form = form if can_edit(view) else ""
    spends, estimates = step_spends(view)
    names = {x["id"]: x["name"] for x in view.plan}
    by_id = {x["id"]: x for x in view.plan}
    numbers = {x["id"]: i for i, x in enumerate(view.plan, 1)}
    step_prs = {i: step_open_prs(prs, view.process, i) for i in by_id}
    drawers = ""
    for i, entry in by_id.items():
        drawers += drawer(f"step-{i}", f'{numbers[i]} · {face(entry)}', entry["name"],
                          draft_strip(view, form, i == just_added, refused[1] if refused and refused[0] == i else "")
                          + _panel(view, entry, spends.get(i, {}), estimates.get(i), step_prs[i], names, form,
                                   settings))
    first_of = {ids[0]: g for g, (_, ids) in enumerate(view.stages) if ids}

    def node_face(node: flowgraph.Node) -> ui.NodeFace:
        if node.kind == "flow":
            return ui.NodeFace(href=scope_flow_url(view, node.flow))
        entry = by_id.get(node.id, {})
        sub = ""
        if entry.get("kind") == "agent":
            own = entry.get("runs") == "subagent" or not view.session  # in the engine every step is its own session
            sub = e(model_word(entry["model"])) if own else "your conversation"
        notes = [mark("running", "change open")] if step_prs.get(node.id) else []
        if view.marks.get(node.id):
            notes.append(ui.pill("draft", view.marks[node.id]))
        return ui.NodeFace(href=f"#step-{node.id}", sub=sub, notes=notes)

    def stage_of(node: flowgraph.Node) -> str:
        g = first_of.get(node.id.removeprefix("stage-"), 0)
        add = f" {ui_form.add_link(add_url(view, str(g)), f'Add a step to {node.title}')}" if form else ""
        return f'<h3 class="fc-stage">{e(node.title)}{add}</h3>' + stage_tools(view, g, node.title, form)

    blocks = str(ui.flow_key()) + str(ui.flowchart(flowgraph.nodes(view.plan, view.stages, view.title_of), node_face,
                                          OUTCOME_WORDS, stage_of=stage_of))
    if form and not (view.stages and view.stages[0][0]):  # the steps before any named stage: added to the first
        blocks += f'<p>{ui_form.add_link(add_url(view, "0"), "Add a step")}</p>'
    hint = (BASE_HINT if view.base else "Open a step for how it runs, what it costs and what you can change.")
    under = "" if view.base else runs_html(view, view.spend.get("runs", []), settings)  # the base: Projects says where
    lost = draft_strip(view, form, False, refused[1]) if refused and refused[0] and refused[0] not in by_id else ""
    return (f'{lost}{flow_settings_html(view, scheduled, settings, form)}'
            f'<p class="note">{hint}</p>{blocks}'
            + (f'<p>{ui_form.add_link(add_url(view, "new"), "Add a step in a new stage")}</p>'
               if form else "") + under + drawers)


BASE_HINT = ("Open a step for how it runs and what it asks. What it costs and its runs are in each project’s flow: "
             "see Projects.")


def checked(view: ops.FlowView) -> str:
    """What `factory sdlc check` says of the flow as merged, where the flow is managed: nothing when it says nothing."""
    lines = [("Problem", x) for x in view.findings.get("errors", [])] + [("Warning", x) for x in
                                                                          view.findings.get("warnings", [])]
    if not lines:
        return ""
    items = ui_detail.plain_list(f"<strong>{word}:</strong> {e(text)}" for word, text in lines)
    state = "failed" if view.findings.get("errors") else "degraded"
    return str(ui_detail.callout(state, f"<code>factory sdlc check</code> says of this flow, as merged:{items}",
                                 plural(len(lines), "finding")))


def flow_page(settings: EngineSettings, view: ops.FlowView, prs: Reading[tuple[PR, ...]] | None, form: str = "",
              notice: str = "", scheduled: list[ops.FlowSchedule] | None = None, just_added: str = "",
              refused: tuple[str, str] | None = None, spend_read: Reading[Any] | None = None,
              goals: tuple[tuple[ops.GoalView, ...], tuple[str, ...]] = ((), ())) -> str:
    """The process as its building blocks, stage by stage; a block opens into its panel (a disclosure). Above them
    one sentence and one line of numbers; every explanation behind an ⓘ; then "Time and rework" (where the time
    goes, the flow's figures, the tasks tracking them: `goals`, `ops.flow_goals`). The body is `flow_body`, the same
    as the base flow's on the Flows page."""
    spends, _ = step_spends(view)
    runs = view.spend.get("runs", [])
    total, outside = view.spend["total"], view.spend["outside"]
    whole = total["cost"]["plan"] + total["cost"]["billed"]

    def cost_of(i: str) -> float:
        return float(spends[i]["cost"]["plan"] + spends[i]["cost"]["billed"])

    costly = max(view.plan, key=lambda x: cost_of(x["id"]))
    first, last_step = view.plan[0]["name"], view.plan[-1]["name"]
    shape = (f"One step, {e(first)}" if len(view.plan) == 1 else
             f"{plural(len(view.plan), 'step')}, from {e(first)} to {e(last_step)}")
    if whole and len(view.plan) > 1:
        finding = (f"{shape}; <strong>{e(costly['name'])}</strong> takes the most, "
                   f"{e(ui_fmt.share(cost_of(costly['id']), whole))} of {usd(whole)} {ui_list.window_words(view.days)}.")
    elif whole:
        finding = f"{shape}: {usd(whole)} {ui_list.window_words(view.days)}."
    else:
        finding = f"{shape}."
    last = f"last run {since_words(runs[0]['started'])}" if runs else "no run yet"
    billed = f" · {usd(total['cost']['billed'])} billed" if total["cost"]["billed"] else ""
    explain = (f"<p><strong>Cost</strong> is what the sessions would cost at API list rates: on your subscription it "
               f"is plan usage, not a bill{'; billed is charged per call' if billed else ''}. A session counts for a "
               "step from the moment its skill starts; a run through <code>/factory:run</code> or the engine records "
               f"each step exactly. {usd(outside['cost']['plan'] + outside['cost']['billed'])} went to turns outside any "
               "step (before a step's skill started, after /clear, or in a step the flow has since dropped).</p><p>Read from "
               f"<code>{e(view.ref)}</code>, what runs use. A change opens a PR in {e(project_label(view.project_id))}; it applies once "
               "you merge it.</p>")
    timing = schedule_state(scheduled or [], settings)
    meta = (f'{trigger_words(view)}{" · " + timing if timing else ""} · {e(view.department or "No department")}'
            f' · {count(total["tokens"])} tokens · {e(plural(total["sessions"], "session"))}{billed} · {last}')
    kinds = {x["id"]: x["kind"] for x in view.plan}
    times = figures.flow_section(view.spend.get("times") or flowstats.FlowTimes(), kinds,
                                 {x["id"]: x["name"] for x in view.plan}, goals[0], goals[1],
                                 lambda key: figures.behind_url(view.process, key, project=view.project_id,
                                                                days=view.days),
                                 view.days, view.spend.get("lost"))
    pick = ui.windows("/flow", {"project": view.project_id, "process": view.process}, view.days) if view.project_id else ""
    body = (notice + lede(f"{finding} {info(explain)}") + pick + checked(view) + (as_of(spend_read) if spend_read else "")
            + trigger_read_html(view) + times
            + flow_body(settings, view, prs, form, scheduled or [], just_added, refused))
    if form:
        body = draft_bar(view, form) + body
    return layout(view.name, "/flows", settings, None, body, head=partial(ui_frame.page_head, meta=meta),
                  project=view.project_id, back=tab_back(view.project_id, "flows"))


STEPS_EXAMPLE = "design-task, review-design:opus, approve, implement-feature:opus, verify"


def setup_page(settings: EngineSettings, project_id: str, skills: dict[str, str], scripts: dict[str, str], form: str,
               values: dict[str, str] | None = None) -> str:
    """Set up a flow from the repo's own skills and the scripts it can run: pick the order; the next page shows what
    it makes. What code can do is a script step, never an agent's (engineering rules §7)."""
    v = {"process": "feature-delivery", "name": "Feature delivery", "steps": "", **(values or {})}
    rows = [[f"<code>{e(name)}</code>", e(does)] for name, does in skills.items()]
    rows += [["<code>approve</code>", "You decide: approve, ask for changes (back to the first step) or reject."],
             ["<code>verify</code>", "The repo’s own checks ([verify] in .factory.toml); a failure goes back to the "
                                      "agent step before it."],
             ["<code>open-pr</code>", "Pushes the run’s branch and opens its PR; added at the end when the list leaves "
                                       "it out."]]
    rows += [[f"<code>{e(ref)}</code>", e(does)] for ref, does in scripts.items()
             if ref not in factory_flow.SPECIAL_BLOCKS.values()]  # named above by their words
    fields = [ui_form.field("Flow id", f'<input type="text" name="process" id="setup-process" value="{e(v["process"])}" '
                            'required pattern="[a-z][a-z0-9-]*">', for_id="setup-process"),
              ui_form.field("Name", f'<input type="text" name="name" id="setup-name" value="{e(v["name"])}" required>',
                            for_id="setup-name"),
              ui_form.field("Steps, in order", f'<input type="text" name="steps" id="setup-steps" value="{e(v["steps"])}" '
                            f'placeholder="{e(STEPS_EXAMPLE)}" required>', for_id="setup-steps", wide=True,
                            help="A skill, or skill:model to run it on its own context with that model; a script by "
                                 "its name (factory:skillcheck). A step code can do is a script: a skill is for "
                                 "judgment.")]
    flow_form = ui_form.form_grid(fields, "/act/sdlc-init", hidden({"project": project_id, "form": form}),
                                  ui.actions('<button type="submit">Preview…</button>'))
    body = (lede(f"A flow is the order {e(project_id)}’s work goes through, from its own skills and scripts. You choose the steps; "
                 "the next page shows what it makes, and confirming opens a PR in the repo.")
            + part("Your flow", flow_form)
            + part("What it can use", table([Col("Step", phone=False), Col("What it does")], rows)))
    return layout("Add a flow", "/flows", settings, None, body, project=project_id, back=tab_back(project_id, "flows"))


def confirm_setup(settings: EngineSettings, project_id: str, values: dict[str, str], process: dict[str, Any],
                  form: str) -> str:
    rows, blocks = [], sdlc.factory_blocks()
    for i, step in enumerate(process["steps"], 1):
        block = blocks.get(step["block"])  # a step is named by its block's kind and name; a skill is an agent step as is
        if block is None or block.kind == "agent":
            how = (f'Agent, on its own context · {e(model_word(step["model"]))}' if step.get("model")
                   else "Agent, in your conversation")
        elif block.kind == "human":
            how = e(block.name)
        else:
            how = f"Code: {e(block.name)}"
        rows.append([str(i), f'<strong>{e(step["id"])}</strong>', how])
    body = (f'<p>Set up <strong>{e(values["name"])}</strong> (<code>{e(values["process"])}</code>) in '
            f'<strong>{e(project_id)}</strong>:</p>'
            + table([Col("#", num=True, phone=False), Col("Step", phone=False), Col("How it runs")], rows)
            + f'<p class="note">This opens a PR in {e(project_id)} with the flow, '
            f'<code>.factory/processes/{e(values["process"])}.json</code>; its steps are the skills as they are. '
            'You merge it.</p>')
    return confirm_page(settings, "Open a PR for this flow?", body, "sdlc-init", {"project": project_id, **values},
                        "Open the PR", form, "/setup?" + urlencode({"project": project_id, **values}))


def setup_notice(args: dict[str, str]) -> str:
    return notice("running", "PR opened", f"{args.get('repo', '')}: the flow {args.get('process', '')} is opened as "
                  f"{args.get('pr', '')}; it shows here once you merge it.")


def flow_notice(made_url: str, step: str, prs: Reading[tuple[PR, ...]] | None, process: str) -> str:
    """After a change: the PR as GitHub lists it now, or the link the change returned while GitHub catches up."""
    found = step_open_prs(prs, process, step)
    if found:
        return notice("running", "PR open", f"{step}: the change is PR #{found[0].number}; it applies once merged.")
    return notice("running", "PR opened", f"{step}: the change is opened as {made_url}; it applies once merged.")


def confirm_flow_change(settings: EngineSettings, view: ops.FlowView, step: str, shown: ops.ChangePreview,
                        fields: dict[str, str], form: str, action: str = "flow-change") -> str:
    """Before and after, what it costs where a model changes, and how the project lands it; then one PR."""
    changes = table([Col("", phone=False), Col("Now"), Col("After")],
                    [[f"<strong>{e(what)}</strong>", e(now), f"<strong>{e(after)}</strong>"]
                     for what, now, after in shown.rows])
    compare = ""
    est = next((x.get("estimate") for x in view.spend["steps"] if x["id"] == step), None)
    model = next((c for c in shown.changes if getattr(c, "key", "") == "model" and c.value), None)
    entry = next((x for x in view.plan if x["id"] == step), None)
    if model and est and est.get("per_model") and entry is not None:
        before, after = est["per_model"].get(str(entry.get("model"))), est["per_model"].get(str(model.value))
        if before is not None and after is not None:
            direction = "less" if after < before else "more" if after > before else "the same"
            compare = (f'<p>At this step’s recent size (≈ {count(est["tokens"])} tokens a session) one session costs '
                       f'about <strong>{usd(before)}</strong> now and <strong>{usd(after)}</strong> after: '
                       f'{usd(abs(after - before))} {direction}.</p>')
    trust = ("<p>Trusting it means it approves itself from now on; a run that goes wrong after it, or Stop trusting, "
             "makes it ask again (D-7, D-8).</p>" if any(getattr(c, "key", "") == "trusted_since" for c in shown.changes) else "")
    lands = (f'<p>{mark("done", "Settings only")} The project’s SDLC check is enough to land it.</p>' if shown.light
             else f'<p>{mark("paused", "Changes what runs")} {e(project_label(view.project_id))} reviews it as code before it '
                  'lands.</p>')
    body = (f'<p><strong>{e(project_label(view.project_id))} · {e(view.name)}</strong></p>{changes}{compare}{trust}{lands}'
            f'<p class="note">This opens one PR that changes only <code>.factory/processes/{e(view.process)}.json'
            '</code>. Runs read the default branch, so the next run uses it once you merge it.</p>')
    back = flow_url(view.project_id, view.process) + (f"#step-{step}" if step else "")
    title = "Open a PR for this change?" if len(shown.rows) == 1 else f"Open a PR for these {len(shown.rows)} changes?"
    return confirm_page(settings, title, body, action, fields, "Open the PR", form, back)


def skill_page(settings: EngineSettings, view: ops.FlowView, step: str, skill: str, source: str, text: str) -> str:
    """A step's skill as its repo or the factory has it: what it says, escaped, as it is."""
    back = flow_url(view.project_id, view.process) + f"#step-{step}"
    body = (f'<p class="note">From {e(source)}, as {e(view.ref)} has it. A change to it is a change to the skill, '
            f'made in its repo.</p>{ui_detail.codeblock(text)}')
    return layout(f"/{skill}", "/flows", settings, None, body, project=view.project_id, back=(view.name, back))


# What scripts add where they run: Esc closes an open panel, and focus moves into it and back. Every page works
# without it (panels open and close through the URL); it is served from the desk itself, so the CSP allows it.
SCRIPT = r"""// a change being made says so, and can't be sent twice (a second click would, say, open a second PR)
document.addEventListener("submit", (ev) => {
  const f = ev.target;
  if (!(f instanceof HTMLFormElement)) return;
  const post = f.method.toLowerCase() === "post";
  if (f.dataset.sent) { ev.preventDefault(); return; }
  f.dataset.sent = "yes";
  const b = ev.submitter || f.querySelector('button[type="submit"]');
  if (!b) return;
  b.setAttribute("aria-busy", "true");
  b.textContent = b.dataset.busy || (post ? "Working…" : "Opening…");
  setTimeout(() => { b.disabled = true; }, 0);  // after the browser has read the button into the request
});
window.addEventListener("pageshow", (ev) => { if (ev.persisted) location.reload(); });
document.querySelectorAll("form[data-dirty]").forEach((f) => {
  const save = f.querySelector('button[type="submit"]');
  if (!save) return;
  const start = new FormData(f);
  const changed = () => [...new FormData(f).entries()].some(([k, v]) => start.get(k) !== v) ||
    [...start.keys()].some((k) => !new FormData(f).has(k));
  save.disabled = true;
  f.addEventListener("input", () => { save.disabled = !changed(); });
  f.addEventListener("change", () => { save.disabled = !changed(); });
});
// live regions (ui.live): read-only parts of a page, read again while the page is visible; each region's new HTML is
// put in place. A region holding the focus is left alone (and the page is asked for again next time, not as
// unchanged), unless the focus is on a group's fold, which gets it back;
// disclosures, folded groups, ticks and folded rows (data-keep) stay; a region with an open row menu waits; each region's new interval applies, and
// "factory:updated" tells the other scripts. A region whose value is being read (data-every 0) is asked for again
// when a read ends (/settled answers then), not on a timer; one marked data-reload that the page no longer has (a
// page that was being read) brings the whole page back. One refresh at a time; it backs off when the Desk doesn't answer.
(() => {
  const regions = () => [...document.querySelectorAll("[data-live]")];
  if (!regions().length) return;
  const reading = () => regions().some((r) => r.dataset.every === "0");
  const interval = () => Math.max(5, Math.min(...regions().map((r) => +r.dataset.every || 60))) * 1000;
  let wait = interval(), tag = null, timer = 0, busy = false;
  const schedule = (ms) => { clearTimeout(timer); timer = setTimeout(tick, ms); };
  const settled = async () => {  // the Desk answers once a read ends: then the page is asked for again
    try {
      const res = await fetch("/settled", {credentials: "same-origin"});
      schedule(res.ok ? 0 : wait);
    } catch { schedule(wait); }
  };
  const tick = async () => {
    if (busy) return;
    if (document.hidden) { schedule(interval()); return; }
    busy = true;
    try {
      const res = await fetch(location.href, {credentials: "same-origin", headers: tag ? {"If-None-Match": tag} : {}});
      if (res.status === 200) {
        const fresh = new DOMParser().parseFromString(await res.text(), "text/html");
        let all = true;
        for (const region of regions()) {
          const next = fresh.getElementById(region.id);
          if (!next && "reload" in region.dataset) { location.reload(); return; }  // a page whose read came back
          if (!next) continue;
          const at = region.contains(document.activeElement) ? document.activeElement : null;
          if (at && !at.dataset.band) { all = false; continue; }
          const was = new Map([...region.querySelectorAll("details > summary")].map((s) => [s.textContent, s.parentElement.open]));
          const folded = [...region.querySelectorAll("input[data-band]")].filter((b) => !b.checked).map((b) => b.dataset.band);
          if (region.querySelector(":popover-open")) { all = false; continue; }  // a row's menu is being used
          const ticked = new Map([...region.querySelectorAll("input[data-keep]")].map((b) => [b.dataset.keep, b.checked]));
          region.innerHTML = next.innerHTML;
          region.dataset.every = next.dataset.every;
          region.querySelectorAll("details > summary").forEach((s) => {
            if (was.has(s.textContent)) s.parentElement.open = was.get(s.textContent);
          });
          region.querySelectorAll("input[data-band]").forEach((b) => { if (folded.includes(b.dataset.band)) b.checked = false; });
          region.querySelectorAll("input[data-keep]").forEach((b) => {
            if (ticked.has(b.dataset.keep)) b.checked = ticked.get(b.dataset.keep);
          });
          if (at) [...region.querySelectorAll("input[data-band]")].find((b) => b.dataset.band === at.dataset.band)?.focus({preventScroll: true});
        }
        tag = all ? res.headers.get("ETag") : null;
        document.dispatchEvent(new Event("factory:updated"));
      }
      wait = res.ok || res.status === 304 ? interval() : Math.min(wait * 2, 600000);
    } catch { wait = Math.min(wait * 2, 600000); }
    busy = false;
    if (wait === interval() && reading()) settled(); else schedule(wait);
  };
  if (reading()) settled(); else schedule(wait);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) schedule(0); });
})();
"""


# ---- costs ---------------------------------------------------------------------------------------------------------

def day_chart(by_day: list[tuple[str, float]]) -> str:
    """Spend per day as bars on one scale (ui.bars), today last in the heaviest ink; its first and last day and the
    most in a day said under it."""
    if not by_day:
        return ""
    values = [float(v) for _, v in by_day]
    first, last, top = by_day[0][0], by_day[-1][0], max(values)
    return (str(ui.bars(values, f"Spend per day, {first} to {last}, the most {usd(top)}", wide=True,
                        last=f"{first[5:]} to {last[5:]} · most in a day: {usd(top)}"))
            + str(ui.legend(("now", "today"), ("", "the days before"))))


@dataclass(frozen=True)
class CostLine:
    """One row of the costs list: what the spend is counted by (a COST_KINDS key), the name it goes by, its totals."""
    by: str
    name: str
    totals: Mapping[str, Any]


COST_KINDS = (("department", "Department", "By department"), ("project", "Project", "By project"),
              ("model", "Model", "By model"), ("task", "Task", "Top tasks"))  # (key, word, the group's heading)


def cost_lines(view: ops.CostsView) -> list[CostLine]:
    return ([CostLine("department", name, t) for name, t in view.by_department]
            + [CostLine("project", view.project_names.get(p, p), t) for p, t in view.by_project]
            + [CostLine("model", model_word(n), t) for n, t in view.by_model]
            + [CostLine("task", name, t) for name, t in view.by_task])


def costs_list(days: int | None = None) -> ui_list.Spec[CostLine]:
    """The costs list's registry: grouped by what the spend is counted by (each group one of the old tables), or one
    list; narrowed to one kind; the most spent first. A new way to count is one more COST_KINDS entry. `days`: the
    window the person picked, which the list's own choices keep."""
    keys = [k for k, _, _ in COST_KINDS]
    words = {k: w for k, w, _ in COST_KINDS}
    heads = {k: h for k, _, h in COST_KINDS}

    def figure(key: str) -> Callable[[CostLine], float]:
        return lambda x: float(x.totals[key])

    return ui_list.Spec(
        f"/costs?days={days}" if days else "/costs", name=lambda x: x.name, words=lambda x: (words[x.by],),
        facets=(ui_list.Facet("by", "Counted by", [ui_list.Choice(k, words[k]) for k in keys], lambda x: (x.by,)),),
        groupings=(ui_list.Grouping("by", "Counted by", lambda x: ui_list.Band(keys.index(x.by), x.by, heads[x.by])),
                   ui_list.ONE_LIST),
        sorts=(ui_list.Sort("cost", "Cost", figure("cost")), ui_list.Sort("tokens", "Tokens", figure("tokens")),
               ui_list.Sort("sessions", "Sessions", figure("sessions")), ui_list.Sort("name", "Name")))


def costs_columns(whole: float) -> list[ui.ListCol[CostLine]]:
    words = {k: w for k, w, _ in COST_KINDS}
    return [ui.ListCol("Name", lambda x: e(x.name), sort="name"),
            ui.ListCol("Counted by", lambda x: e(words[x.by]), band="by"),
            ui.ListCol("Cost", lambda x: usd(x.totals["cost"]), num=True, sort="cost"),
            ui.ListCol("Share", lambda x: ui_detail.meter(float(x.totals["cost"]), whole,
                                                          str(ui_fmt.share(float(x.totals["cost"]), whole)))),
            ui.ListCol("Tokens", lambda x: count(x.totals["tokens"]), num=True, sort="tokens"),
            ui.ListCol("Sessions", lambda x: f'{x.totals["sessions"]:,}', num=True, sort="sessions")]


def budget_line(m: Mapping[str, Any]) -> str:
    """A budget's meter: its name, its state's shape and word (a status key), how full, and its figures in words."""
    said = f'{m["window"]}: {m["used"]} of {m["limit"]}{" · stops runs" if m["hard"] else ""}'
    state = m["state"] if m["state"] in ui_detail.BUDGET_STATES else ""
    sign = "" if state else mark(m["state"], m["word"]) + " "
    return (f'<strong>{e(m["label"])}</strong> {sign}'
            + str(ui_detail.meter(min(float(m["pct"]), 100.0), 100.0, said, state, m["word"])))


def costs_page(settings: EngineSettings, view: ops.CostsView, read: Reading[Any] | None = None,
               args: Mapping[str, str] | None = None, yours: str = "") -> str:
    """Agent spend over the window: the finding, the figures, per day, the budgets, then where it went as one list,
    grouped and sorted through its toolbar (`args`: the address's choices)."""
    total = view.total
    whole = float(total.get("cost") or 0)
    top = view.by_department[0] if view.by_department else None
    period = (ui_list.window_words(view.days) if view.days or not view.by_day
              else f"since {view.by_day[0][0]}")  # every day: from the first one anything was spent
    if whole and top:
        finding = (f"{e(period[:1].upper() + period[1:])} agents used <strong>{usd(whole)}</strong> across "
                   f"{e(plural(total['sessions'], 'session'))}; <strong>{e(top[0])}</strong> took the most, "
                   f"{e(ui_fmt.share(float(top[1]['cost']), whole))}.")
    else:
        finding = f"No agent spend {e(period)}."
    models = view.by_model[0][0] if view.by_model else "—"
    stat_items = (
        (e(period[:1].upper() + period[1:]), usd(whole), "at API list rates"),
        ("Today", usd(view.today), e(ui_fmt.share(view.today, whole)) + " of the period" if whole else ""),
        ("Tokens", count(int(total["tokens"])), f'cache read {100 * float(total["cache_hit"] or 0):.0f}% of the prompt'),
        ("Most used model", e(model_word(models)), ""),
    )
    if view.meters:
        meters = part("Budgets", ui_detail.plain_list(budget_line(m) for m in view.meters))
    else:
        meters = part("Budgets", empty("No budgets set. They live in <code>[[budgets]]</code> of a repo's "
                                       ".factory.toml or the user file (factory cost budgets)."))
    explain = info(f"Every agent session on {e(ops.here(settings).label)}, priced at API list rates (on a subscription that is plan "
                   "usage, not a bill), attributed to departments by the org model. The same numbers as "
                   "<code>factory cost</code>.")
    state = ui_list.State.read(costs_list(view.days), args or {})
    body = (lede(f"{finding} {explain}") + ui.windows("/costs", state.query(), view.days)
            + (as_of(read) if read else "") + strip(stat_items)
            + part("Per day", day_chart(view.by_day)) + meters)
    if lines := cost_lines(view):
        page = state.paged(lines)
        body += part("Where it went", str(ui.toolbar(state, lines, "row", "Search departments, projects, models or tasks",
                                                     headings_sort=True))
                     + (str(ui.list_table(state, page.bands, costs_columns(whole), "row", page)) if page.bands
                        else empty("Nothing matches.", link(state.cleared_url(), "Show all"))))
    return layout("Costs", "/costs", settings, None, body + yours)


def text_page(settings: EngineSettings, title: str, back: str, text: str, note: str = "",
              markdown: bool = False) -> str:
    """A file of a run as text: a document (`markdown`) set to be read, anything else escaped as it is."""
    body = (f'<p>{link(back, "Back to the run")}</p>' + (f'<p class="note">{e(note)}</p>' if note else "")
            + (str(ui.prose(text)) if markdown else ui_detail.codeblock(text)))
    here, project = place_of(back)
    return layout(title, here, settings, None, body, project=project)


def message_page(settings: EngineSettings, title: str, text: str, back: str = "") -> str:
    """One sentence. `back`: the page it answers, whose place it is; a page that is not there has none."""
    here, project = place_of(back) if back else ("", "")
    return layout(title, here, settings, None, f"<p>{e(text)}</p>", project=project)


def reading_page(settings: EngineSettings, title: str, what: str, back: str = "") -> str:
    """A page whose slow read has not come back yet: it says what is read and asks again when a read ends (a live
    region being read, data-every 0), never waits for it."""
    here, project = place_of(back) if back else ("", "")
    region = f'<div class="live" id="live-reading" data-live data-every="0" data-reload><p>{being_read(what)}</p></div>'
    return layout(title, here, settings, None, region, project=project)  # once read, the page itself comes back


def error_page(settings: EngineSettings, what: str, reason: str, back: str = "/") -> str:
    """An action that did not happen, and why (never a traceback)."""
    body = alert("failed", "Not done", e(reason)) + f'<p>{link(back, "Back")}</p>'
    here, project = place_of(back)
    return layout(what, here, settings, None, body, project=project)


# ---- what an action changed (read back after the redirect, never echoed from the form) ---------------------------

def spend_notice(settings: EngineSettings) -> str:
    if settings.unattended:
        return notice("active", "On", "Unattended agent runs are on: flows may start agent sessions; a run that "
                                      "waited for the switch goes on.")
    return notice("paused", "Off", "Unattended agent runs are off: a run waits at its next agent step until the "
                                   "switch is on.")


def repo_notice(done: str, args: dict[str, str], settings: EngineSettings, live: Live) -> str:
    snap = live.snap
    if done == "add-repo":
        repo = next((r for r in snap.repos if r.project == args.get("about")), None) if snap else None
        if repo is None:
            return notice("unknown", "Unknown", "The repo could not be read back from the engine.")
        return notice("done", "Added", f"{repo.label} is one of the engine's repos; its flows' new schedules are "
                                       "paused until each flow has run once by hand.")
    entry = args.get("entry", "")
    if any(install.same_repo(entry, r) for r in settings.repos):
        return notice("unknown", "Still there", f"{entry} is still one of the engine's repos.")
    name = args.get("about", "")
    left = [r for r in runlog.open_runs() if r.project == name]
    runs = f" {len(left)} of its runs are still open: they finish, nothing new starts." if left else ""
    return notice("done", "Removed", f"{entry} is no longer one of the engine's repos; its schedules are deleted.{runs}")


# ---- confirm pages -----------------------------------------------------------------------------------------------

def confirm_page(settings: EngineSettings, title: str, body: str, action: str, fields: dict[str, str], label: str,
                 form: str, back: str, inputs: str = "") -> str:
    """A change shown before it is made, as the one dialog (a card): what it does, then the yes and Cancel; `inputs`:
    what the person gives with their yes (HTML fields, `form.field`)."""
    busy = "Opening the PR…" if label == "Open the PR" else ""
    go = post_form(action, {**fields, "confirmed": "yes"}, label, form, inputs=inputs, busy=busy)
    here, project = place_of(back)
    return layout(title, here, settings, None,
                  f'<section class="card confirm">{body}{ui.actions(go, link(back, "Cancel"))}</section>',
                  project=project)


def confirm_spend_on(settings: EngineSettings, form: str) -> str:
    held = [r for r in runlog.open_runs() if r.held == "spend"]
    body = ("<p>Flows may then start agent sessions on every project, on their schedules and on events: this spends "
            "money.</p>" + (f"<p>{plural(len(held), 'run')} waiting at an agent step for the switch "
                            f"{'goes' if len(held) == 1 else 'go'} on at once.</p>" if held else ""))
    return confirm_page(settings, "Turn unattended agent runs on?", body, "spend-on", {}, "Turn on", form, "/")


def confirm_turn_on(settings: EngineSettings, project_id: str, schedule_id: str, form: str) -> str:
    """Turning on a flow that runs one at a time, on its events and its schedule."""
    flow = schedule_id[len(f"schedule/{project_id}/flow-"):].rpartition("-")[0]
    body = (f"<p>{e(flow)} runs now, and again whenever what it listens to happens. If it runs agents, this spends "
            "money.</p>")
    return confirm_page(settings, "Turn it on?", body, "resume", {"schedule": schedule_id}, "Turn on", form,
                        flow_url(project_id, flow))


def confirm_stop_run(settings: EngineSettings, said: dict[str, Any], form: str, back: str) -> str:
    body = (f"<p>Stop the run <strong>{e(said['flow'])}</strong> on {e(said['on'])} in {e(project_label(said['project']))}"
            f", now at <strong>{e(said['at'])}</strong>. Then {e(said['then'])}.</p>")
    return confirm_page(settings, f"Stop run {said['run']}?", body, "flow-stop", {"run": said["run"]}, "Stop the run",
                        form, back)


def confirm_resume_run(settings: EngineSettings, said: dict[str, Any], form: str, back: str) -> str:
    body = (f"<p>Resume the run <strong>{e(said['flow'])}</strong> on {e(said['on'])} in "
            f"{e(project_label(said['project']))}, after <strong>{e(said['after'])}</strong>. Then {e(said['then'])}.</p>"
            f'<p class="note">{e(said["why"])}</p>')
    return confirm_page(settings, f"Resume run {said['run']}?", body, "flow-resume", {"run": said["run"]},
                        "Resume the run", form, back)


def confirm_flow_run(settings: EngineSettings, project_id: str, process: str, form: str,
                     schedule: str = "") -> str:
    body = (f"<p>Run the flow <strong>{e(project_id)} · {e(process)}</strong> now in the engine, past its schedule's "
            "pause. Its agent steps start sessions: this spends money.</p>")
    if not settings.unattended:
        body += alert("paused", "Spend switch off", "The run starts, and its agent steps wait until the spend switch "
                      "is on (the Engine page).")
    if schedule:
        body += "<p>It runs as its schedule would: on what that schedule names.</p>"
    return confirm_page(settings, f"Run {project_label(project_id)} · {process} now?", body, "flow-run",
                        {"project": project_id, "process": process, **({"schedule": schedule} if schedule else {})},
                        "Run now", form, flow_url(project_id, process))


def confirm_remove_repo(settings: EngineSettings, live: Live, entry: str, form: str) -> str:
    snap = live.snap
    if snap is None:
        said = ("The engine’s state is still being read, so the schedules this would delete and the runs still open "
                "can’t be listed yet. Try again in a moment." if live.reading else
                f"The engine’s state could not be read ({e(live.error)}), so the schedules this would delete and the "
                "runs still open can’t be listed. Try again when it answers.")
        body = alert("reading" if live.reading else "unknown", "Reading…" if live.reading else "Unknown", said)
        return layout(f"Remove {entry}?", place_of("/projects")[0], settings, live,
                      body + f'<p>{link("/projects", "Back")}</p>')
    repo = next((r for r in snap.repos if r.entry == entry), None)
    project = repo.project if repo else ""
    name = repo.label if repo else Path(entry).name
    gone = [f.schedule for f in repo.flows] if repo else []
    open_ = [r for r in runlog.open_runs() if project and r.project == project]
    scheds = ui_detail.plain_list([f"<code>{e(s.schedule_id)}</code>" for s in gone] or ["none"])
    runs = ui_detail.plain_list([f"{e(r.process)} · {e(r.subject or r.id)}" for r in open_] or ["none"])
    body = (f"<p>Remove <code>{e(entry)}</code> from the engine's repos. Its checkout and its history stay as they "
            f"are.</p><h3>Schedules that will be deleted</h3>{scheds}"
            f'<h3>Runs still open</h3><p class="note">They finish; nothing new starts.</p>{runs}')
    return confirm_page(settings, f"Remove {name}?", body, "remove-repo", {"entry": entry, "project": project},
                        "Remove the repo", form, "/projects")


def confirm_deploy(settings: EngineSettings, plan: ops.DeployPlan, form: str) -> str:
    body = (f"<p>Deploy <code>{e(plan.source)}</code> at <code>{e(short(plan.head))}</code> "
            f"(branch {e(plan.branch or 'detached')}) over build <code>{e(plan.build or 'none')}</code> from "
            f"<code>{e(short(plan.commit))}</code>.</p><p>This runs <code>factory engine upgrade</code> on that "
            "code: a new build and its worker, new runs go to it, drained builds are retired. The desk restarts "
            "on the new build, so a page may not load for a few seconds. Open runs finish on the build they "
            "started on.</p>")
    return confirm_page(settings, "Deploy the engine’s newest code?", body, "deploy", {}, "Deploy", form, "/engine")


def deploy_page(settings: EngineSettings, run: ops.DeployRun) -> str:
    meta = run.meta
    rows = [("State", deploy_mark(run)),
            ("Source", f"<code>{e(meta.get('source', '?'))}</code> at <code>{e(short(meta.get('head')))}</code> "
                       f"(branch {e(meta.get('branch') or 'detached')})"),
            ("Over", f"build <code>{e(meta.get('build') or 'none')}</code> from commit "
                     f"<code>{e(short(meta.get('commit')))}</code>")]
    note = ""
    if run.state == "running":
        note = ('<p class="note">Reload to follow it. The desk restarts on the new build during the deploy, so a '
                "reload may fail for a few seconds.</p>")
    elif run.state == "unknown":
        note = '<p class="note">The upgrade is gone without its exit status: it was stopped. Its log is below.</p>'
    body = f'{facts(rows)}{note}{ui_detail.codeblock(run.log)}<p>{link("/engine", "Back to the engine")}</p>'
    return layout(f"Deploy {run.deploy_id}", "/engine", settings, None, body, back=("Engine", "/engine"))


# ---- the fleet: the machines the factory runs on (docs/designs/fleet.md) ------------------------------------------

def machine_report(m: Any, now: float) -> Reading[dict[str, Any]]:
    """A machine's last report as a reading: its own time, stale past the reader's limit (silent)."""
    at = datetime.fromisoformat(m.reported_at).timestamp() if m.reported_at else None
    return Reading(m.report if at else None, at, "" if at else "it has never reported", now,
                   readings.READERS["machine.report"])


def overloaded(report: dict[str, Any]) -> bool:
    """Its load (the last minute's average of runnable work) past its cores: work waits; a deploy or a test may fail
    for no fault of its own. The one owner of the rule."""
    cores, load = report.get("cores"), report.get("load")
    return isinstance(load, (int, float)) and isinstance(cores, (int, float)) and cores > 0 and load > cores


def machine_state(m: Any, now: float) -> tuple[str, str, int]:
    """A machine's state in one word, as Fleet and the Production page say it: (status key, word, how bad, 0 best):
    Never reported, Silent for 5 min, Overloaded, or OK."""
    r = machine_report(m, now)
    if r.read_at is None:
        return "unknown", "Never reported", 3
    if r.stale(now):
        return "degraded", f"Silent for {ui_fmt.ago(r.age(now)).removesuffix(' ago')}", 2
    if overloaded(r.value or {}):
        return "degraded", "Overloaded", 1
    return "done", "OK", 0


def machine_load(report: dict[str, Any]) -> str:
    """Its load (the last minute's average of runnable work) against its cores: past them it is overloaded, which a
    page says in a word and a shape (work waits; a deploy or a test may fail for no fault of its own)."""
    cores, load, memory = report.get("cores"), report.get("load"), report.get("memory_bytes")
    size = " · ".join(x for x in (f"{cores} cores" if cores else "", f"{memory / 2**30:.0f} GB memory" if memory else "")
                      if x)
    if not isinstance(load, (int, float)):
        return f'—<div class="note">{e(size or "size not reported")}</div>'
    said = ui_fmt.figures(load)
    over = f' {mark("degraded", "Overloaded")}' if overloaded(report) else ""
    return f'{e(said)}{over}<div class="note">{e(size or "size not reported")}</div>'


def change_machine(m: Any, form: str) -> str:
    """Its label and roles, as they are now, to change in place (the only facts about a machine that are chosen)."""
    boxes = "".join(f'<label class="check"><input type="checkbox" name="role-{e(role)}" value="1"'
                    f'{" checked" if role in m.roles else ""}> {e(role)} <span class="note">{e(says)}</span></label>'
                    for role, says in registry.ROLES.items() if role != registry.CONTROL_PLANE)
    ident = "label-" + re.sub(r"[^A-Za-z0-9_-]", "-", m.id)
    fields = (ui_form.field("Label", f'<input type="text" id="{e(ident)}" name="label" maxlength="60" '
                                     f'value="{e(m.label)}">', for_id=ident)
              + f'<fieldset class="checks"><legend>Roles</legend>{boxes}</fieldset>')
    return details("Change…", post_form("fleet-set", {"machine": m.id, "roles-given": "1"}, "Save", form, fields,
                                         css="secondary"))


def fleet_page(settings: EngineSettings, machines: list[Any], form: str, now: float, code: dict[str, Any] | None = None,
               notice_html: str = "", yours: str = "") -> str:
    """Every machine: what it is for (its roles), what it says about itself and how long ago; silent ones say so."""
    rows, silent = [], []
    for m in machines:
        r = machine_report(m, now)
        unheard = r.read_at is None or r.stale(now)  # never reported, or silent: the state says so, not when
        if unheard:
            silent.append(m)
        here = ' <span class="note">· the Desk runs here</span>' if m.id == settings.machine else ""
        roles = "".join(f'<div>{e(role.replace("-", " "))} <span class="note">{e(registry.ROLES[role])}</span></div>'
                        for role in m.roles) or '<span class="note">no role yet</span>'
        roles += change_machine(m, form) if form else ""
        key, word, _ = machine_state(m, now)
        reported = mark(key, word) if unheard else mark("done", ui_fmt.ago(r.age(now)))
        remove = (confirm_button("fleet-remove", {"machine": m.id}, "Remove…", quiet=True)
                  if form and not m.control_plane else "")
        report = r.value or {}
        rows.append([f"<strong>{e(m.label)}</strong>{here}<div class=\"note\"><code>{e(m.id)}</code>"
                     f"{' · ' + e(report['system']) if report.get('system') else ''}</div>",
                     roles, machine_load(report),
                     f"<code>{e(ui_fmt.commit(report.get('factory')) if report.get('factory') else '—')}</code>",
                     reported, remove])
    n = len(machines)
    finding = (f"{plural(n, 'machine')}, all reporting." if not silent else
               f"{plural(n, 'machine')}; {len(silent)} silent: " + ", ".join(m.label for m in silent) + ".")
    table_html = table([Col("Machine", phone=False), Col("Roles"), Col("Load (last minute)"), Col("Factory version"),
                        Col("Reported"),
                        Col("")], rows)
    every = readings.READERS["machine.report"].fresh
    body = system_tabs("/fleet") + notice_html + live_region("fleet-now", every, lede(e(finding))) + part("Machines", table_html)
    if code:
        body += part("Join a machine", f'<p>On the new machine, within {code["valid_minutes"]} minutes:</p>'
                                       + ui_detail.codeblock(code["command"]) +
                                       '<p class="note">The code works once. The machine keeps its own token; its '
                                       'roles are chosen here.</p>')
    elif form:
        body += part("Join a machine", '<p class="note">A new machine joins with a one-time code. How it reaches '
                     f'this control plane ({e(settings.desk_url)}) is your network\'s business: a LAN, Tailscale, a '
                     'VPN or a Cloudflare private network.</p>' + actions(post_form("fleet-code", {}, "New join code",
                                                                                  form, css="secondary")))
    body += mechanics([("Registry", f"<code>{e(install.home_form(settings.state / 'registry.db'))}</code>"),
                       ("Machines report", f"every {ui_fmt.duration(settings.heartbeat_timeout_seconds * factory_agent.THROTTLE)}; "
                                          f"silent after {ui_fmt.duration(readings.READERS['machine.report'].stale)}")])
    return layout("System", "/engine", settings, None, body + yours)


# ---- production: every product's environments, instances, releases and health (docs/designs/deployments.md) -------

ROLLOUT_MARK = {"deployed": ("done", "Deployed"), "running": ("running", "Deploying"), "failed": ("failed", "Failed"),
                "superseded": ("drained", "Replaced"), "rolled-back": ("drained", "Rolled back")}
HEALTH_MARK = {"healthy": ("done", "Healthy"), "degraded": ("degraded", "Degraded"), "down": ("stopped", "Down"),
               "unknown": ("unknown", "Unknown")}


def production_url(project: str) -> str:
    return project_url(project, "production")


def place_words(inst: Any, machines: dict[str, str]) -> str:
    """Where an instance runs, by the fleet's names: "Home MacBook Pro", or a cluster or cloud service in words."""
    out = []
    for p in inst.places:
        name = machines.get(p.machine, p.machine) if p.kind == "machine" else p.words()
        unknown = p.kind == "machine" and p.machine not in machines
        out.append(e(name) + (f' {mark("unknown", "not in the fleet")}' if unknown else "")
                   + ("" if p.serving else ' <span class="note">(warming, not serving)</span>'))
    return "<br>".join(out)


def health_html(view: Any, quiet: bool = True) -> str:
    if view.health is None:
        return '<span class="note">no health check in [deploy]</span>'
    h = view.health.value
    if h is None:
        return shown(view.health, "")
    key, word = HEALTH_MARK.get(h.state, HEALTH_MARK["unknown"])
    said = mark(key, word) + (f' <span class="note">{e(h.says)}</span>' if h.says else "")
    return shown(view.health, said, quiet)


COMMIT = re.compile(r"\b[0-9a-f]{7,40}\b")  # a commit as a deployer's words quote it
Labels = dict[str, tuple[str, str]]  # commit → (its name, its title): delivery.names, the one owner


def release_link(project: str, version: str, labels: Labels) -> str:
    """A release by its short name (delivery.names: its PR, else its short commit), linked to its PR, else to its
    commit, on the project's forge: the commit is only ever a link's target (and its tooltip), never the name shown.
    A project with no forge page shows the short commit as code."""
    label, _ = labels.get(version) or (version[:7], "")
    pr = int(label[1:]) if label.startswith("#") and label[1:].isdigit() else None
    href = identity.web(project, pr=pr) if pr else identity.web(project, commit=version)
    text = f"<strong>{e(label)}</strong>" if pr else f"<code>{e(label)}</code>"
    if not href:
        return text
    return f'<a href="{e(href)}" title="commit {e(version[:7])}">{text}</a>'


def release_title(version: str, labels: Labels, chars: int = 70) -> str:
    """A release's title, clipped, with the whole of it as its tooltip; "" when its title isn't known."""
    title = (labels.get(version) or ("", ""))[1]
    return f'<span title="{e(title)}">{e(ui_fmt.clip(title, chars))}</span>' if title else ""


def release_named(project: str, version: str, labels: Labels, chars: int = 70) -> str:
    """A release in words: its title first, then its PR as a small link; its PR alone when its title isn't known."""
    title = release_title(version, labels, chars)
    link_html = release_link(project, version, labels)
    return f'{title}<div class="note">{link_html}</div>' if title else link_html


def said(text: str, project: str, labels: Labels) -> str:
    """A deployer's or delivery's own words (HTML-escaped), each release's commit they quote named as the release
    (release_link). Other hex (a build's id) stays as said."""
    known = list(labels)
    out, at = [], 0
    for m in COMMIT.finditer(text):
        version = next((v for v in known if v.startswith(m.group())), None)
        if version is None:
            continue
        out += [e(text[at:m.start()]), release_link(project, version, labels)]
        at = m.end()
    return "".join(out) + e(text[at:])


RESTATES = {"already", "running", "runs", "deployed", "verified", "live", "healthy", "ok", "done", "and", "it", "is"}


def deployer_note(r: Any, project: str, labels: Labels) -> str:
    """A rollout's own last words as a quiet second line; nothing when they only restate its outcome ("already
    running 34ac5a3; verified") or name a step its progress already shows."""
    if not r.says or r.says.strip().lower() in {s.name.lower() for s in r.steps}:
        return ""
    words = re.findall(r"[a-z]+", COMMIT.sub(" ", r.says.lower()))
    if all(w in RESTATES for w in words):
        return ""
    return f'<div class="note">{said(r.says, project, labels)}</div>'


def since_html(r: Any) -> str:
    if not r.ended:
        return ""
    return f'<span class="note">since {e(ui_fmt.ago(time.time() - datetime.fromisoformat(r.ended).timestamp()))}</span>'


def release_html(view: Any, project: str, labels: Labels) -> str:
    """What an instance runs: its release in words (release_named) and since when."""
    if view.rollouts.value is None:
        return shown(view.rollouts, "")  # the record can't be read: said, never "nothing deployed"
    r = view.running
    if r is None:
        return '<span class="note">nothing deployed yet</span>'
    return f"{release_named(project, r.version, labels)} {since_html(r)}"


def rollout_progress(r: Any, project: str, labels: Labels, replaced_by: str = "") -> str:
    """A rollout's outcome first (a replaced one says by what, linked), then its steps as the deployer reported them,
    and its own words when they say more than its outcome."""
    key, word = ROLLOUT_MARK.get(r.outcome, ("unknown", r.outcome))
    head = mark(key, word)
    if r.outcome == "superseded" and replaced_by:
        head += (" by a later rollout" if replaced_by == r.version
                 else f" by {release_link(project, replaced_by, labels)}")
    if r.steps:
        head += "<div>" + str(ui.progress([(s.name, s.state if s.state in ("passed", "running", "failed")
                                             else "unknown", False) for s in r.steps])) + "</div>"
    return head + deployer_note(r, project, labels)


def production_page(settings: EngineSettings, prod: Any, machines: dict[str, str]) -> str:
    """Every product's production in one table: where each instance runs, what it runs, and whether it is healthy."""
    rows: list[Any] = []
    reads: list[Any] = []
    seen: dict[str, list[str]] = {"down": [], "unknown": [], "healthy": [], "unchecked": []}  # each product's states
    for p in prod.products:
        name = link(production_url(p.project), p.label)
        if p.problem:
            rows.append([name, "—", "—", f'{mark("unknown", "Can’t be read")} <span class="note">{e(p.problem)}</span>',
                         "", ""])
            continue
        labels = delivery.names(p)
        for v in p.instances:
            reads += [v.rollouts] + ([v.health] if v.health else [])
            state = ("unchecked" if v.health is None else v.health.value.state if v.health.value else "unknown")
            seen["down" if state == "down" else "unknown" if state == "unknown" else
                 "unchecked" if state == "unchecked" else "healthy"].append(p.label)
            env = v.instance.environment + ("" if len(p.environment(v.instance.environment)) == 1
                                            else f" · {v.instance.name}")
            first = p.environment(v.instance.environment)[0] is v  # the environment's next, once
            rows.append([name, e(env), place_words(v.instance, machines), release_html(v, p.project, labels),
                         health_html(v), next_html(next_of(p, v.instance.environment), p.project, labels)
                         if first else ""])
    n, broken = len(prod.products), [p.label for p in prod.products if p.problem]
    def each(state: str) -> list[str]:
        """The products in this state and no worse one (a product with a down instance is down), once each."""
        worse = {"down": [], "unknown": ["down"], "healthy": ["down", "unknown"],
                 "unchecked": ["down", "unknown", "healthy"]}[state]
        return list(dict.fromkeys(x for x in seen[state] if not any(x in seen[w] for w in worse)))
    healthy, unchecked = each("healthy"), each("unchecked")
    finding_parts = ([f"{x} is down" for x in each("down")] + [f"{x}'s health can't be read" for x in each("unknown")]
                     + [f"{x}'s settings can't be read" for x in broken]
                     + ([f"{', '.join(healthy)} healthy"] if healthy else [])
                     + [f"{x}'s health isn't checked" for x in unchecked])
    finding = ("No product declares its production yet." if not n else
               f"{plural(n, 'product')}: " + ("all healthy." if healthy and len(finding_parts) == 1 and not unchecked
                                              and len(healthy) == n else "; ".join(finding_parts) + "."))
    tbl = table([Col("Product", phone=False), Col("Environment"), Col("Runs on"), Col("Release"), Col("Health"),
                 Col("Next release")], rows, empty_text="No product declares [deploy] yet.")
    body = live_region("production", readings.every(*reads), lede(e(finding)) + (as_of(*reads) if reads else "") + tbl)
    if prod.undeclared:
        body += part("Not declared yet", empty(", ".join(e(identity.label(x)) for x in prod.undeclared)
                                           + " have no <code>[deploy]</code> in .factory.toml, so their production "
                                             "isn't shown.", "docs/factory-toml.md (Production) has the shape."))
    return layout("Production", "/production", settings, None, body)


# ---- one product's production: a console per environment ----------------------------------------------------------

HEALTH_ORDER = ("down", "degraded", "unknown", "healthy")  # worst first: an environment is as healthy as its worst


def serving_state(views: Any) -> str:
    """The health of an environment or a product, as its worst instance's: a reading that failed or is stale is
    unknown; "unchecked" when none has a health check. The Production pages and the Overview read it this one way."""
    states = ["unknown" if v.health.value is None or v.health.error or v.health.stale() else v.health.value.state
              for v in views if v.health is not None]
    if not states:
        return "unchecked"
    return min(states, key=lambda s: HEALTH_ORDER.index(s) if s in HEALTH_ORDER else 2)


def serving_cell(views: list[Any]) -> tuple[str, str]:
    """Whether the environment serves: its worst instance's health as a word and a shape, then what says so (the
    services that aren't healthy, or that all are), when it was read, and the app's address. A failed or stale read
    is Unknown, with the last value and its age. Down or degraded points at the machine too (its load can cause it)."""
    checked = [v for v in views if v.health is not None]
    if not checked:
        return mark("drained", "Not checked"), "no health check in [deploy]"
    worst = serving_state(views)
    key, word = HEALTH_MARK.get(worst, HEALTH_MARK["unknown"])
    notes = []
    if len(views) > 1:
        healthy = sum(1 for v in checked if serving_state([v]) == "healthy")
        notes.append(f"{healthy} of {len(views)} instances healthy")
    for v in checked:
        h = v.health.value
        if h is None or v.health.error or v.health.stale():
            last = mark(*HEALTH_MARK.get(h.state, HEALTH_MARK["unknown"])) if h else ""
            notes.append(("last: " if h else "") + shown(v.health, last))
            continue
        sick = {k: s for k, s in h.parts.items() if s != "healthy"}
        if sick:
            notes.append(" · ".join(f"{e(k)} {e(HEALTH_MARK.get(s, HEALTH_MARK['unknown'])[1].lower())}"
                                    for k, s in sick.items()))
        elif h.parts and len(views) == 1:
            notes.append(f"all {len(h.parts)} services healthy" if len(h.parts) > 1 else
                         f"{e(next(iter(h.parts)))} healthy")
        if h.says and h.state != "healthy":
            notes.append(e(h.says))
    fine = [v.health for v in checked if v.health.value is not None and not v.health.error and not v.health.stale()]
    if fine:
        notes.append(f"read {e(ago(max(r.age() or 0.0 for r in fine)))}")
    if worst in ("down", "degraded"):
        notes.append(f'its machine may be the cause: {link("/fleet", "Fleet")}')
    if len(views) == 1 and views[0].instance.url:
        notes.append(link(views[0].instance.url, "open it", external=True))
    return mark(key, word), " · ".join(notes)


def releases_cell(p: Any, env: Any, views: list[Any], labels: Labels) -> tuple[str, str]:
    """Where releases into the environment stand, apart from whether it serves (so "Rolling out" never hides
    "Degraded"): a rollout going through (its wave), then what delivery says ships next, in its own words. Pausing
    holds releases; the app keeps serving."""
    run_r = p.rollouts.get(env.name)
    run = run_r.value if run_r else None
    if run is not None and run.outcome == "running":
        wave = f"wave {run.wave} of {run.waves}" if run.waves else "planning its waves"
        name = release_link(p.project, run.version, labels) + " · " if run.version else ""
        if run.doing == "waiting":
            return mark("waiting", "Waits for you"), f"{name}{e(wave)} waits for your yes"
        return mark("running", "Rolling out"), f"{name}{e(wave)}"
    paused = [(v.instance.name, v.paused.value) for v in views if v.paused is not None and v.paused.value]
    if paused:
        why = "; ".join(f"{e(n)}: {e(r)}" if len(views) > 1 else e(r) for n, r in paused)
        return mark("paused", "Releases paused"), f"{why} · the app keeps serving"
    n = next_of(p, env.name)
    if n is None:
        return mark("unknown", "Unknown"), "not decided yet"
    key, word = NEXT_MARK.get(n.state, NEXT_MARK["unknown"])
    return mark(key, word), said(n.says[0].upper() + n.says[1:], p.project, labels)


def running_cell(p: Any, views: list[Any], labels: Labels) -> tuple[str, str]:
    """The release the environment runs, in words: its title (the whole of it as a tooltip), then its PR as a small
    link and since when; its PR alone when its title isn't known. With several instances, the newest and how many
    run it."""
    if any(v.rollouts.value is None for v in views):
        bad = next(v for v in views if v.rollouts.value is None)
        return "—", shown(bad.rollouts, "")
    running = [v.running for v in views if v.running]
    if not running:
        return "—", "nothing deployed yet"
    newest = max(running, key=lambda r: r.started)
    title = release_title(newest.version, labels, 48)
    notes = [release_link(p.project, newest.version, labels)] if title else []
    if len(views) > 1:
        notes.append(f"on {sum(r.version == newest.version for r in running)} of {len(views)} instances")
    if newest.ended:
        notes.append(f"since {e(ui_fmt.ago(time.time() - datetime.fromisoformat(newest.ended).timestamp()))}")
    return (f'<span class="words">{title}</span>' if title else release_link(p.project, newest.version,
                                                                                      labels)), " · ".join(notes)


def machine_cell(views: list[Any], fleet: Iterable[Any], now: float) -> tuple[str, str] | None:
    """The fleet machine the environment runs on: one word and a shape on it (machine_state), then its name, linked
    to Fleet, which owns its numbers. None when it runs on no machine of the fleet (a cloud service)."""
    by_id = {m.id: m for m in fleet}
    ids = list(dict.fromkeys(pl.machine for v in views for pl in v.instance.places if pl.kind == "machine"))
    if not ids:
        return None
    states = {i: machine_state(by_id[i], now) if i in by_id else ("unknown", "Not in the fleet", 3) for i in ids}
    worst = max(ids, key=lambda i: states[i][2])
    key, word, rank = states[worst]
    note = " and ".join(link("/fleet", by_id[i].label if i in by_id else i) for i in ids)
    if word == "Overloaded":
        note += " · work waits there"
    if len(ids) > 1 and rank:
        note += f" · {e(by_id[worst].label if worst in by_id else worst)} is the one"
    return mark(key, word), note


def spend_cell(project: str, spend: Reading[Any]) -> tuple[str, str]:
    """The factory's agent spend on the project over the last 7×24 hours, against the 7×24 hours before: what its
    flows and sessions cost, never its hosting."""
    if spend.value is None:
        return "—", shown(spend, "")
    this, before = spend.value.weeks.get(project, (0.0, 0.0))
    if not this and not before:
        against = "none the 7 days before either"
    elif not before:
        against = "▲ up from none the 7 days before"
    else:
        change = (this - before) / before
        moved = f"{abs(change):.0%}"  # the change as it is shown: the same when it shows as none
        if moved == f"{0:.0%}":
            against = f"≈ about the same as the 7 days before ({ui_fmt.usd(before)})"
        else:
            against = (f"{'▲' if change > 0 else '▼'} {moved} {'more' if change > 0 else 'less'} than the "
                       f"7 days before ({ui_fmt.usd(before)})")
    return f"<span>{e(ui_fmt.usd(this))}</span>", e(against) + " · agents, not hosting"


def env_strip(p: Any, env: Any, views: list[Any], labels: Labels, fleet: Iterable[Any],
              spend: Reading[Any] | None, now: float) -> str:
    cells: list[tuple[str, str, str] | tuple[str, str, str, str]] = [
        ("Serving", *serving_cell(views)), ("Releases", *releases_cell(p, env, views, labels)),
        ("Running", *running_cell(p, views, labels))]
    machine = machine_cell(views, fleet, now)
    if machine is not None:
        cells.append(("Machine", *machine))
    if spend is not None:
        cells.append(("Agent spend, last 7 days", *spend_cell(p.project, spend), "/costs"))
    return str(ui.strip(cells))


def recent(v: Any, env: Any, now: float) -> bool:
    """Whether the instance's release went live within the environment's bake time: a likely cause of trouble."""
    r = v.running
    return bool(r and r.ended and now - datetime.fromisoformat(r.ended).timestamp() < env.soak_minutes * 60)


def env_actions(p: Any, env: Any, views: list[Any], form: str, now: float) -> str:
    """The environment's actions in one bar, one primary by its state: resume when releases are paused (the whole
    environment); roll back when it serves badly and its release went live within the bake time; release the next
    release when it waits for a yes; else none. The rest stay quiet. With several instances, each instance's pause and
    roll back are on its row."""
    if not form or p.releases is None:
        return ""
    n = next_of(p, env.name)
    paused = [v for v in views if v.paused is not None and v.paused.value]
    one = views[0] if len(views) == 1 else None
    primary, quiet = "", []
    if paused:
        fields = ({"instance": one.instance.key} if one is not None else {"environment": env.name})
        primary = confirm_button("production-resume", {"project": p.project, **fields}, "Resume…")
    elif (one is not None and one.previous is not None and serving_state(views) in ("down", "degraded")
          and recent(one, env, now)):
        primary = confirm_button("production-rollback", {"project": p.project, "instance": one.instance.key},
                                 f"Roll back to {one.previous.release}…")
    if not paused and n is not None and n.state in ("waits", "held") and n.version:
        button = confirm_button("production-deploy", {"project": p.project, "environment": env.name,
                                                      "version": n.version},
                                f"Release {n.label}{' again' if n.tried else ''}…", quiet=bool(primary or n.tried))
        if primary or n.tried:
            quiet.append(button)
        else:
            primary = button
    if one is not None:
        if one.paused is not None and one.paused.value is not None and not one.paused.value:
            quiet.append(confirm_button("production-pause", {"project": p.project, "instance": one.instance.key},
                                        "Pause…", quiet=True))
        if one.previous is not None and "production-rollback" not in primary:
            quiet.append(confirm_button("production-rollback", {"project": p.project, "instance": one.instance.key},
                                        f"Roll back to {one.previous.release}…", quiet=True))
    return actions(primary, *quiet) if primary or quiet else ""


def instance_actions(project: str, v: Any, form: str) -> str:
    """An instance's row in a table of several: its pause state, then its pause or resume and roll back, quiet."""
    if not form or v.paused is None:
        return ""
    out = []
    if v.paused.value:
        out.append(f'<div>{mark("paused", "Releases paused")} <span class="note">{e(v.paused.value)}</span></div>')
        out.append(confirm_button("production-resume", {"project": project, "instance": v.instance.key}, "Resume…",
                                  quiet=True))
    elif v.paused.value is not None:
        out.append(confirm_button("production-pause", {"project": project, "instance": v.instance.key}, "Pause…",
                                  quiet=True))
    if v.previous is not None:
        out.append(confirm_button("production-rollback", {"project": project, "instance": v.instance.key},
                                  f"Roll back to {v.previous.release}…", quiet=True))
    return "".join(out)


def support_case_words(case: int) -> str:
    """A run whose wait support's case asks the person about (ops.Waits.mark, the same words)."""
    return f"Support case {case}" if case else "With support"


def flow_runs_now_html(project: str, runs: Reading[Any]) -> str:
    """The flow runs open on the project, each in words: its flow (linked to its run), the step it is at, and
    whether it waits for you; since when. A run log that can't be read says so."""
    if runs.value is None:
        return f'<p>Open flow runs: {shown(runs, "—")}</p>' if runs.error else ""
    rows = []
    for r in runs.value:
        state = (mark("waiting", "Waits for you") if r.waits_for_you else mark("waiting", support_case_words(
            r.support_case)) if r.support_case is not None else mark("paused", runlog_holds(r.held)) if r.held
                 else mark("running", "Running"))
        on = f'<div class="note">{e(r.target)} {e(r.subject)}</div>' if r.subject else ""
        rows.append([link(run_url_of(project, r.process, r.id), r.flow) + on, e(r.step) if r.step else
                     '<span class="note">between steps</span>', state, since_words(r.since)])
    return table([Col("Flow", phone=False), Col("At step"), Col("State"), Col("Since")], rows) if rows else ""


def running_now_html(p: Any, env: Any, settings: EngineSettings, form: str, labels: Labels,
                     runs: Reading[Any] | None) -> str:
    """What runs in the environment now: its rollout (where it is, with the yes a waiting wave needs) and the flow
    runs open on the project. Nothing at all when nothing runs: no empty section."""
    run = p.rollouts.get(env.name)
    rolling = run is not None and run.value is not None and run.value.outcome == "running"  # unread: the strip says
    line = rollout_run_html(run, settings, p.project, env.name, form, labels) if rolling and run else ""
    flows = flow_runs_now_html(p.project, runs) if runs is not None else ""
    if not (line or flows):
        return ""
    return f'<h3>Running now</h3>{line}{flows}'


def flows_on_html(project: str, environment: str, flows: Reading[Any] | None, form: str) -> str:
    """The flows a person may run on the environment (production.environment_flows), each a row: its name and what
    it does, how its last run here ended and when, whether it runs agents and touches production, and Start… (quiet:
    one per row) to its action's confirm page, which shows its inputs and what it will do; or why it can't start
    now, in its place. Read behind the page: while it is read it says so, and a read that failed is unknown, with
    why. Nothing when no flow runs on an environment. Without a form (read only) nothing is offered to start."""
    if flows is None:
        return ""
    head = "<h3>Flows on this environment</h3>"
    if flows.value is None:
        return head + (f'<p>{mark("unknown", "Unknown")} {e(flows.error)}</p>' if flows.error
                       else '<p class="note">Being read…</p>')
    rows = []
    back = production_url(project) + f"#env-{environment}"
    for f in flows.value:
        if not f.last_run:
            last = '<span class="note">never run</span>'
        else:
            key, word = (("running", "Running") if not f.last_result
                         else RUN_RESULT_MARKS.get(f.last_result, ("unknown", f.last_result.capitalize())))
            when_ = ("since " if not f.last_result else "") + since_words(f.last_at) + (
                f": {f.last_says}" if f.last_result == "skipped" and f.last_says else "")
            last = (f'<a href="{e(run_url_of(project, f.flow, f.last_run))}">{mark(key, word)}</a>'
                    f'<div class="note">{e(when_)}</div>')
        if f.running_run:  # one at a time: the run that keeps it back, linked, by its flow's name
            start = (f'{mark("running", "Running here")}<div class="note">'
                     f'{link(run_url_of(project, f.running_flow, f.running_run), f.running_name)} started '
                     f'{e(since_words(f.running_since))}; it finishes first</div>')
        elif f.refused:
            start = f'{mark("stopped", "Can’t start")}<div class="note">{e(f.refused)}</div>'
        elif not form:
            start = ""
        else:
            start = confirm_button("act", {"project": project, "act": f.action, "environment": environment,
                                           "flow": f.flow, "back": back}, "Start…", quiet=True)
            if f.waits_for_spend:
                start += f'<div class="note">{mark("paused", "Agents wait")} for the spend switch</div>'
        agents = (f'<span aria-hidden="true">{FACE_ICONS["agent"]}</span> Runs agents' if f.runs_agents
                  else '<span class="note">No agents</span>')
        prod = face({"kind": "script", "face": "production"}) if f.touches_production else '<span class="note">—</span>'
        rows.append([f'<strong>{e(f.name)}</strong><div class="note">{e(f.does)}</div>', last, agents, prod, start])
    if not rows:
        return ""
    return head + table([Col("Flow", phone=False), Col("Last run"), Col("Agents"), Col("Production"), Col("")],
                        rows) + as_of(flows)


def instances_html(p: Any, views: list[Any], machines: dict[str, str], form: str, labels: Labels) -> str:
    """The environment's instances, when it has several (one is folded into the strip)."""
    rows = []
    for v in views:
        addr = link(v.instance.url, "open it", external=True) if v.instance.url else "—"
        parts = ""
        if v.health and v.health.value and v.health.value.parts:
            parts = '<div class="note">' + " · ".join(
                f"{e(k)} {e(HEALTH_MARK.get(s, HEALTH_MARK['unknown'])[1].lower())}"
                for k, s in v.health.value.parts.items()) + "</div>"
        held = (f'<div class="note">held since {e(v.instance.since[:10])}'
                + (f" · {e(', '.join(v.instance.labels))}" if v.instance.labels else "") + "</div>"
                if v.instance.since else "")
        rows.append([e(v.instance.name), place_words(v.instance, machines) + held, addr, release_html(v, p.project, labels),
                     health_html(v, quiet=True) + parts, instance_actions(p.project, v, form)])
    return '<h3>Instances</h3>' + table([Col("Instance", phone=False), Col("Runs on"), Col("Address"),
                                         Col("Release"), Col("Health"), Col("")], rows)


def silent_html(p: Any, environment: str, machines: dict[str, str]) -> str:
    """The environment's silent instances (not seen within silent_after_minutes): releases skip them, and each
    offers Retire… for a machine that is gone. Nothing is retired by itself: a machine briefly away keeps its place."""
    rows = [[e(i.name), place_words(i, machines),
             f'{mark("unknown", "Silent")} <span class="note">since {e((i.seen or i.since)[:16].replace("T", " "))} '
             "UTC</span>",
             actions(confirm_button("production-retire", {"project": p.project, "instance": i.key}, "Retire…",
                                    quiet=True))]
            for i in p.silent if i.environment == environment]
    if not rows:
        return ""
    return ('<h3>Silent</h3><p class="note">Not seen lately: releases skip them. Retire one whose machine is gone; '
            "one that comes back is used again.</p>"
            + table([Col("Instance", phone=False), Col("Runs on"), Col("Seen"), Col("")], rows))


def lede_release(project: str, version: str, labels: Labels) -> str:
    """A release in the lede: “its title” (#N), else #N."""
    title = (labels.get(version) or ("", ""))[1]
    link_html = release_link(project, version, labels)
    return f'“{e(ui_fmt.clip(title, 60))}” ({link_html})' if title else link_html


def product_finding(p: Any, machines: dict[str, str], labels: Labels) -> str:
    """The lede: each environment in a sentence, what it runs where and whether it serves, then what ships next."""
    finding = ""
    for env in p.deploy.environments:
        views = p.environment(env.name)
        if not views:
            pass  # nothing runs or serves it: what the next release says is the sentence
        elif len(views) == 1:
            v = views[0]
            where = place_words(v.instance, machines).replace("<br>", " and ")
            rel = ("— its record can't be read" if v.rollouts.value is None else
                   lede_release(p.project, v.running.version, labels) if v.running else "nothing yet")
            state = serving_state(views)
            h = (" its health isn't checked" if state == "unchecked" else
                 f" {HEALTH_MARK.get(state, HEALTH_MARK['unknown'])[1].lower()}")
            finding += f"{e(env.name.capitalize())} runs {rel} on {where},{e(h)}. "
        else:
            newest = max((v.running for v in views if v.running), key=lambda r: r.started, default=None)
            on_newest = sum(1 for v in views if newest and v.running and v.running.version == newest.version)
            healthy = sum(1 for v in views if serving_state([v]) == "healthy")
            finding += (f"{e(env.name.capitalize())}: {on_newest} of {len(views)} instances on "
                        f"{lede_release(p.project, newest.version, labels) if newest else 'no release'}; "
                        f"{healthy} of {len(views)} healthy. ")
        n = next_of(p, env.name)
        if n is not None and n.state not in ("current", "elsewhere"):
            finding += said(n.says[0].upper() + n.says[1:], p.project, labels) + ". "
    return finding


def replacements(rollouts: list[Any]) -> dict[int, str]:
    """Each replaced rollout (by its place, newest first) → the release that replaced it: the next one after it."""
    return {i: rollouts[i - 1].version for i, r in enumerate(rollouts) if r.outcome == "superseded" and i > 0}


def product_production_page(settings: EngineSettings, p: Any, machines: dict[str, str], control_plane: str,
                            form: str, notice_html: str, fleet: Iterable[Any], spend: Reading[Any] | None,
                            runs_now: Reading[Any] | None, now: float | None = None) -> str:
    """One product's production as a console, an environment at a time: the finding; a strip of where it stands
    (serving, releases, running, machine, agent spend); its actions, one primary by its state; what runs now; the
    flows that run on it; its instances when it has several. Then the rollouts, how releases reach each environment,
    the findings, and the mechanics folded."""
    reads = [x for v in p.instances for x in ([v.rollouts] + ([v.health] if v.health else []))]
    if not p.instances:
        why = p.problem or (f"its instances can't be read from the record: {p.inventory.error}"
                            if p.inventory is not None and p.inventory.error and p.inventory.value is None else
                            "no instance has joined yet: run factory machine setup "
                            f"{p.project}:{p.deploy.environments[0].name if p.deploy.environments else 'production'} "
                            "on the machine that should run it")
        return layout(f"{p.label} · Production", "/production", settings, None, empty(e(why)),
                      project=p.project, tab="production")
    at = time.time() if now is None else now
    fleet = list(fleet)
    labels = delivery.names(p)  # how each release is named, once for the page
    body = notice_html + live_region("product-now", readings.every(*reads),
                                     lede(product_finding(p, machines, labels)) + as_of(*reads))
    for i, env in enumerate(p.deploy.environments):
        views = p.environment(env.name)
        first = i == 0  # the project's own facts (its agent spend, its flow runs) show once, with its first environment
        run = p.rollouts.get(env.name)
        last = ""  # a rollout that ended badly stays in view until the next one; one that went well is in the history
        if run is not None and run.value is not None and run.value.outcome in ("failed", "stopped"):
            last = rollout_run_html(run, settings, p.project, env.name, form, labels)
        now_html = (env_strip(p, env, views, labels, fleet, spend if first else None, at)
                    + env_actions(p, env, views, form, at) + last
                    + running_now_html(p, env, settings, form, labels, runs_now if first else None))
        every = readings.every(*[x for v in views for x in ([v.rollouts] + ([v.health] if v.health else []))],
                               *([run] if run is not None else []))
        other = ""  # a form being filled: outside the live part, which is redrawn
        n = next_of(p, env.name)
        if form and p.releases is not None and not (n is not None and n.state == "rolling"):
            field_html = ui_form.field("Commit or tag", f'<input type="text" id="version-{e(env.name)}" name="version" '
                                       'required placeholder="e.g. a1b2c3d">', for_id=f"version-{env.name}")
            other = details("Release another version…", '<p class="note">Any merged release, rolled out through '
                            f'{e(env.name)} wave by wave; its deployer still checks it is merged and passed CI.</p>'
                            + actions(confirm_button("production-deploy", {"project": p.project,
                                                                           "environment": env.name},
                                                     "Review the release…", quiet=True, inputs=field_html)))
        body += part(env.name.capitalize(), live_region(f"env-{env.name}", every, now_html) + other
                     + flows_on_html(p.project, env.name, p.flows.get(env.name), form)
                     + (instances_html(p, views, machines, form, labels) if len(views) > 1 else "")
                     + silent_html(p, env.name, machines),
                     anchor=f"env-{env.name}")
    history = []
    for v in p.instances:
        rollouts = v.rollouts.value or []
        replaced = replacements(rollouts)
        for j, r in enumerate(rollouts):
            history.append([when(datetime.fromisoformat(r.started), settings), release_named(p.project, r.version, labels),
                            *([e(v.instance.key)] if len(p.instances) > 1 else []),
                            rollout_progress(r, p.project, labels, replaced.get(j, "")), took(r.took())])
    cols = [Col("Started"), Col("Release", phone=False)] + ([Col("Instance")] if len(p.instances) > 1 else []) + \
        [Col("Outcome"), Col("Took", num=True)]
    body += part("Rollouts", live_region("rollouts", readings.every(*reads),
                                         table(cols, history, empty_text="The record has no rollout yet.")))
    for i, env in enumerate(p.deploy.environments):
        before = p.deploy.environments[i - 1] if i else None
        body += part(f"How releases reach {env.name}", (releases_html(p, form) if i == 0 else "")
                     + delivery_html(p, env, before, form, labels), anchor=f"delivery-{env.name}")
    findings = list(p.short) + [
        f"{i.key} is silent: not seen since {(i.seen or i.since)[:16].replace('T', ' ')} UTC, so releases skip it. "
        "Retire it if its machine is gone." for i in p.silent]
    if p.inventory is not None and p.inventory.error:
        findings.append(f"The instances can't be read from the record ({p.inventory.error}): the last read is shown.")
    for v in p.instances:
        if v.instance.health and urlsplit(v.instance.health.url).hostname in ("localhost", "127.0.0.1"):
            findings.append(f"{v.instance.key}'s health answers only on its own machine "
                            f"({v.instance.health.url}): give it an address the control plane can reach from "
                            "anywhere.")
        if p.deploy.record != "factory-engine" and any(pl.machine == control_plane for pl in v.instance.places):
            findings.append(f"{v.instance.key} shares its machine with the factory's control plane and its agent "
                            "sessions: a heavy session load can slow or fail a deploy there (Fleet shows the load).")
    from engine import watch
    findings += watch.findings(settings, p.project)
    if findings:
        body += part("Findings", ui_detail.plain_list(f'{mark("degraded", "Note")} {e(f)}' for f in findings))
    commits = [(f"Runs, {v.instance.key}", f"<code>{e(v.running.version)}</code>") for v in p.instances if v.running]
    body += mechanics(commits + [
        ("Record", e(p.deploy.record)),
        ("Delivery control", "every minute on the engine (<code>delivery/control</code>): it starts each release that "
                             "ships by itself"),
        ("Record names", ", ".join(f"<code>{e(v.instance.record_name)}</code>" for v in p.instances)),
        ("Addresses", ", ".join(f"<code>{e(v.instance.url)}</code>" for v in p.instances if v.instance.url) or "none"),
        ("Health checks", ", ".join(f"<code>{e(v.instance.health.url)}</code>" for v in p.instances
                                     if v.instance.health) or "none")])
    return layout(f"{p.label} · Production", "/production", settings, None, body, project=p.project,
                  tab="production")


def unreadable_page(settings: EngineSettings, project: str, tab: str) -> str:
    """A tab of a project whose merged setup can't be read: its Setup says why and what to do."""
    return layout(f"{project_label(project)} can’t be read", "/projects", settings, None,
                  empty("Its setup on the default branch can’t be read, so this page has nothing to show.",
                        link(project_url(project, "setup"), "See what is wrong and how to fix it")),
                  project=project, tab=tab)


def no_production_page(settings: EngineSettings, project: str) -> str:
    """A project that deploys nothing: its Production tab says so."""
    return layout(f"{project_label(project)} · Production", "/production", settings, None, empty(
        "This project declares no [deploy], so nothing of it runs in production."), project=project, tab="production")


PREVIEW_WORDS = {"now": "Runs now", "back_to": "Goes back to", "release": "Release", "environment": "Environment",
                 "instance": "Instance", "waves": "Waves, in order", "soak_minutes": "Each wave stays healthy for",
                 "yes_within_days": "A wave waits for your yes for",
                 "asks_again": "Asks you again before", "paused": "Paused because", "until": "Until",
                 "resumes": "Then", "then": "Then", "wave": "Wave"}
PREVIEW_UNITS = {"soak_minutes": " min", "yes_within_days": " days"}
PREVIEW_HIDDEN = {"commit"}  # mechanics the API answers with; the page names the release instead


def preview_rows(preview: dict[str, Any]) -> str:
    """Any action's preview (api.py), as rows a person reads before it is made: each name in words (PREVIEW_WORDS,
    else the key made readable), each value as text: a mapping as its pairs, a list of lists numbered (waves), a
    list joined; nothing is a dash."""
    def words(v: Any) -> str:
        if isinstance(v, dict):
            return "; ".join(f"{k}: {words(x)}" for k, x in v.items()) or "—"
        if isinstance(v, (list, tuple)) and v and all(isinstance(x, (list, tuple)) for x in v):
            return " · ".join(f"{i}: {words(x)}" for i, x in enumerate(v, 1))
        if isinstance(v, (list, tuple)):
            return ", ".join(words(x) for x in v) or "—"
        return str(v) if v not in (None, "") else "—"
    return facts([(e(PREVIEW_WORDS.get(k, k.replace("_", " ").capitalize())), e(words(v) + PREVIEW_UNITS.get(k, "")))
                  for k, v in preview.items() if k not in PREVIEW_HIDDEN])


CONFIRM_INPUTS = {  # what a person gives with their yes, on the confirm page
    "production-pause": ui_form.field("Why (whoever resumes it reads this)",
                                      '<input type="text" id="reason" name="reason" required maxlength="200" '
                                      'placeholder="e.g. a migration is being checked">', wide=True, for_id="reason"),
}
CONFIRM_TITLES = {  # the question a confirm page asks, from its fields; the action's own words below it
    "production-deploy": "Release {version:.7} into {environment}?",
    "production-approve": "Go on to wave {wave} in {environment}?",
    "production-rollback": "Roll {instance} back?",
    "production-pause": "Pause {instance}?",
    "production-retire": "Retire {instance}?",
    "production-resume": "Resume releases into {where}?",
    "production-settings": "Open a PR for this change?",
    "at-once-set": "Change how many run at once?",
    "deploy-source-set": "Change where the engine deploys from?",
    "flow-projects": "Change which projects have {flow_name}?",
    "settings-set": "Open a PR for this change?",
    "engine-set": "Change this machine's engine settings?",
    "feed-set": "Change {feed}'s intervals?",
    "user-set": "Change your settings?",
    "practice-set": "Open a PR for this change to {name}?",
}
CONFIRM_LABELS = {"production-settings": "Open the PR", "settings-set": "Open the PR", "user-set": "Change them",
                  "practice-set": "Open the PR", "deploy-source-set": "Change it", "at-once-set": "Change it",
                  "engine-set": "Change it", "feed-set": "Change it",
                  "flow-projects": "Open the PRs"}  # the yes button, when "Yes, do it" says too little


def confirm_preview(settings: EngineSettings, says: str, action: str, preview: dict[str, Any], fields: dict[str, str],
                    form: str, back: str) -> str:
    """A change shown before it is made, from its own preview: what it does, then what it would change, then what the
    person gives with their yes (CONFIRM_INPUTS)."""
    changes = preview.get("changes")
    if isinstance(changes, list) and changes and all(isinstance(c, dict) and "after" in c for c in changes):
        preview = {k: v for k, v in preview.items() if k != "changes"}
        body = f"<p>{e(says[0].upper() + says[1:])}.</p>" + changes_html(changes) + preview_rows(preview)
    else:
        body = f"<p>{e(says[0].upper() + says[1:])}.</p>" + preview_rows(preview)
    try:
        title = CONFIRM_TITLES[action].format(**{"where": fields.get("instance") or fields.get("environment", ""),
                                                  **fields})
    except (KeyError, IndexError, ValueError):
        title = says[0].upper() + says[1:] + "?"
    return confirm_page(settings, title, body, action, fields, CONFIRM_LABELS.get(action, "Yes, do it"), form, back,
                        CONFIRM_INPUTS.get(action, ""))


def changes_html(changes: list[dict[str, str]]) -> str:
    """Setting changes before → after, each with what it will mean (a delivery policy change, deploy/write.py). The
    Setting column only when a change names one."""
    named = any(c.get("setting") for c in changes)
    return table([Col("Where"), *([Col("Setting")] if named else []), Col("Now"), Col("After")],
                 [[e(c.get("where", "")), *([e(c.get("setting", ""))] if named else []), e(c.get("before", "—")),
                   f"<strong>{e(c['after'])}</strong>" + (f'<div class="note">{e(c["means"])}</div>'
                                                         if c.get("means") else "")] for c in changes])


ROLLOUT_RUN_MARK = {"running": ("running", "Rolling out"), "waiting": ("waiting", "Waits for you"),
                    "done": ("done", "Rolled out"), "failed": ("failed", "Failed"), "stopped": ("stopped", "Stopped")}


def rollout_run_html(run: Any, settings: EngineSettings, project: str, environment: str, form: str,
                     labels: Labels) -> str:
    """An environment's rollout as a line: where a running one is (its wave, what it does, since when), or how the
    last one ended; with `form`, the yes a waiting wave needs. The release is named as every page names it (`labels`:
    delivery.names: commit → its PR), else by its short commit. A reading; "" when it never had one."""
    if run.error and run.value is None:
        why = run.error.split(" (")[0]  # the words, not the transport's details
        return f'<p class="note">{mark("unknown", "Unknown")} its rollout can\'t be read: {e(why)}</p>'
    r = run.value
    if r is None:
        return ""
    waiting = r.outcome == "running" and r.doing == "waiting"
    icon, word = ROLLOUT_RUN_MARK["waiting" if waiting else r.outcome if r.outcome in ROLLOUT_RUN_MARK else "stopped"]
    release = lede_release(project, r.version, labels) if r.version else ""
    if r.outcome == "running":
        wave = f"wave {r.wave} of {r.waves}" if r.waves else ""
        doing = {"planning": "planning its waves", "asking": "asking its instances",
                 "deploying": "its instances are deploying",
                 "soaking": f"each instance must stay healthy for {r.soak_minutes} min",
                 "waiting": "waits for your yes"}.get(r.doing, r.doing)
        since = f", since {ago(time.time() - datetime.fromisoformat(r.since).timestamp())}" if r.since else ""
        line = f"{mark(icon, word)} {release} — {e(', '.join(x for x in (wave, doing) if x))}{e(since)}"
    else:
        line = f"Last rollout: {mark(icon, word)} {release} — {said(r.says, project, labels)}"
    yes = (actions(confirm_button("production-approve", {"project": project, "environment": environment,
                                                         "wave": str(r.wave)}, f"Yes to wave {r.wave}…"))
           if waiting and form else "")
    return f"<p>{line}</p>{yes}"


# ---- delivery: how releases reach each environment, and what ships next (engine/delivery.py, deploy/policy.py) -----

NEXT_MARK = {"ships": ("running", "Ships next"), "waits": ("waiting", "Waits for you"), "rolling": ("running", "Rolling out"),
             "current": ("done", "Up to date"), "held": ("stopped", "Held"), "paused": ("paused", "Releases paused"),
             "nothing": ("drained", "Nothing to ship"), "empty": ("stopped", "No instance"), "unknown": ("unknown", "Unknown"),
             "elsewhere": ("drained", "Deploys itself")}


def next_of(p: Any, environment: str) -> Any:
    return next((n for n in p.next if n.environment == environment), None)


def next_html(n: Any, project: str, labels: Labels) -> str:
    """An environment's next release: a word and a shape, then why (delivery.Next), each release it names by its
    name (said); a dash before it is decided."""
    if n is None:
        return "—"
    key, word = NEXT_MARK.get(n.state, NEXT_MARK["unknown"])
    return f'{mark(key, word)} <span class="note">{said(n.says, project, labels)}</span>'


def setting_input(s: Any, name: str, value: Any, follows: str = "") -> str:
    """One delivery setting as a form field, from its registry entry: a choice is a list of its options, a number a
    number box; `follows` names what a group's setting follows when it has none of its own."""
    fid = "set-" + re.sub(r"[^a-z0-9-]", "-", name)
    if s.options:
        opts = ([f'<option value="">Same as {e(follows)}</option>'] if follows else []) + [
            f'<option value="{e(o.value)}"{" selected" if o.value == value else ""}>{e(o.label)}</option>'
            for o in s.options]
        control = f'<select name="{e(name)}" id="{fid}">{"".join(opts)}</select>'
    else:
        control = (f'<input type="number" name="{e(name)}" id="{fid}" min="{s.least}" step="1" inputmode="numeric" '
                   f'value="{e(str(value))}">')
    unit = f" ({s.unit})" if s.unit else ""
    return str(ui_form.field(f"{s.label}{unit}", control, help=s.question, for_id=fid))


def policy_form(project: str, inputs: str) -> str:
    """A change to the delivery policy: the fields, then its before → after on the confirm page, then a PR."""
    body = (f'<form method="get" action="/confirm" class="settings-form">'
            f'{hidden({"action": "production-settings", "project": project})}<div class="settings">{inputs}</div>'
            '<div class="actions"><button type="submit" class="secondary">Review the change…</button></div>'
            '<p class="note">Nothing changes here: the next page shows before → after, then opens a PR. It applies '
            'once the PR merges.</p></form>')
    return details("Change…", body)


def releases_html(p: Any, form: str) -> str:
    """What becomes a release, once for the product (a project-level setting), with CI's gate by name."""
    if p.releases is None:
        return ""
    s = deploy_policy.RELEASE
    gate = f" (CI's gate: “{e(p.ci_gate)}”)" if p.ci_gate else " (every check on the commit)"
    said_html = (f"<strong>{e(s.words(p.deploy.release))}</strong>{gate}"
                 f"<div class=\"note\">{e(s.means(p.deploy.release))}</div>")
    change = (policy_form(p.project, setting_input(s, "release", p.deploy.release))
              if form and len(s.options) > 1 else "")
    return facts([(e(s.label), said_html)]) + change


def deploy_source_html(cfg: Any, form: str) -> str:
    """Where the engine's code comes from (sfactory/enginesource.py): each setting in words from its registry, and with
    `form` a change that is reviewed before it is made. Which release ships, and when, is the gate above, like any
    product's. The same settings are `factory engine deploy-source` and the API action `deploy-source-set`, from any
    machine."""
    rows: list[tuple[str, str]] = []
    inputs = []
    for st in enginesource.SETTINGS:
        value = getattr(cfg, st.field)
        if st.options:
            got = st.option(value)
            rows.append((e(st.label), f"<strong>{e(got.label if got else value)}</strong>"
                         + (f'<div class="note">{e(got.means)}</div>' if got else "")))
            opts = "".join(f'<option value="{e(o.value)}"{" selected" if o.value == value else ""}>{e(o.label)}</option>'
                           for o in st.options)
            control = f'<select name="{e(st.key)}" id="ds-{st.key}">{opts}</select>'
        else:
            rows.append((e(st.label), f"<code>{e(value)}</code>" if value else '<span class="note">the default</span>'))
            control = f'<input type="text" name="{e(st.key)}" id="ds-{st.key}" value="{e(value)}" maxlength="300">'
        inputs.append(ui_form.field(st.label, control, help=st.question, for_id=f"ds-{st.key}"))
    change = ""
    if form:
        change = details("Change…", (
            '<form method="get" action="/confirm" class="settings-form">'
            f'{hidden({"action": "deploy-source-set"})}<div class="settings">{"".join(inputs)}</div>'
            '<div class="actions"><button type="submit" class="secondary">Review the change…</button></div>'
            '<p class="note">Nothing changes here: the next page shows before → after. It applies at once, on this '
            'machine\'s engine. From another machine: <code>factory fleet do deploy-source-set from=checkout</code>.</p></form>'))
    return facts(rows) + change


def delivery_html(p: Any, env: Any, before: Any, form: str, labels: Labels) -> str:
    """How releases reach an environment, as its settings say (each from the registry, with what it means) and where
    they come from; with `form`, a change to the settings. What ships next is the environment's strip's."""
    if p.releases is None:  # its record takes no requests: delivered another way, as delivery says
        return f"<p>{next_html(next_of(p, env.name), p.project, labels)}</p>"
    rows = [("Comes from", (f"<strong>{e(before.name.capitalize())}</strong><div class=\"note\">the release it runs on "
                            f"every instance, healthy, past its bake time</div>") if before else
             "<strong>Releases</strong><div class=\"note\">the newest one that passed CI</div>")]
    inputs = []
    for s in deploy_policy.at(deploy_policy.ENVIRONMENT):
        value = getattr(env, s.key)
        own = [g for g in env.groups if s.key in g.values and g.values[s.key] != value]
        rows.append((e(s.label), f"<strong>{e(s.words(value))}</strong>"
                     + (f'<div class="note">{e(s.means(value))}</div>' if s.means(value) else "")
                     + "".join(f'<div class="note">instances labelled {e(g.label)}: {e(s.words(g.values[s.key]))}</div>'
                               for g in own)))
        inputs.append(setting_input(s, f"{env.name}.{s.key}", value))
        if deploy_policy.GROUP in s.levels:
            inputs += [setting_input(s, f"{env.name}/{g.label}.{s.key}", g.values.get(s.key, ""), follows=env.name)
                       for g in env.groups]
    rows.append(("Waves", " · ".join(f"{n}: {e(', '.join(w))}" for n, w in enumerate(env.waves, 1))))
    engine = p.deploy.record == "factory-engine"
    rows.append(("Instances", "the engine, on the machine it is installed on" if engine else "any number join from "
                 + e(", ".join(p_.kind + "".join(f" {v}" for v in p_.where.values()) for p_ in env.places))
                 + (f", at least {env.min_instances}" if env.min_instances else "")
                 + (f", at most {env.max_instances}" if env.max_instances else "")
                 + '<div class="note">a machine joins one with <code>factory machine setup</code> and retires it with '
                   "<code>teardown</code>: never a PR</div>"))
    change = policy_form(p.project, "".join(inputs)) if form else ""
    out = (facts(rows) + '<p class="note">These settings live in .factory.toml: a change is a PR, reviewed like code. '
           'Pause, resume and roll back act at once, from the environment above.</p>' + change)
    if engine:  # where the build comes from is a machine's setting, not the repo's: shown and changed here all the same
        try:
            out += "<h3>Where the engine's code comes from</h3>" + deploy_source_html(install.deploy_source_config(), form)
        except enginesource.SourceError as err:
            out += f'<p>{mark("failed", "Refused")} {e(str(err))}</p>'
    return out

"""The desk's pages as HTML strings, from what the server read (docs/designs/desk.md, "What it shows and does").

Pure: no I/O, so a test renders any state without a server. Every state is a word and a shape (`status.mark`), never
colour alone, and every string that isn't the desk's own (agent-written summaries and notes, PR titles, repo
config, file contents) goes through `e()`. No inline style or script: the desk serves CSP `default-src 'self'`, so
the look is one stylesheet, `/desk.css` (STYLE, built on status.CSS). A page shows its action forms only when given
the form token (`form`); the notice after a change is built from what the engine says now, never from the form.
"""

from __future__ import annotations

import html
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from engine import ops, schedules
from engine.desk.repos import CI, PR, Read, RepoGitHub
from engine.factory import install, outputs, runlog, status
from engine.settings import NAMESPACE, EngineSettings

RECENT = 5  # flow runs on the overview
RECENT_RUNS = 20  # on the runs page
TEXT_CHARS = 512 * 1024  # a deploy's log shows its last this many characters
NAV = (("/", "Overview"), ("/projects", "Projects"), ("/runs", "Runs"), ("/ci", "CI"), ("/costs", "Costs"),
       ("/engine", "Engine"))
DAYS = ("Sundays", "Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays")


@dataclass(frozen=True)
class Live:
    """What the engine's Temporal said for one page, or why it could not be read."""

    snap: ops.EngineSnapshot | None
    error: str = ""  # why there is no snapshot
    reachable: bool = True  # False: the server did not answer at all
    # build → when its worker last polled; None when that read failed (pollers_error says why)
    pollers: dict[str, datetime] | None = field(default_factory=dict)
    pollers_error: str = ""


def e(value: object) -> str:
    """Escape for HTML text and quoted attributes."""
    return html.escape(str(value), quote=True)


def mark(key: str, word: str | None = None) -> str:
    """A state as icon and word (status.mark, the one owner of states' shapes)."""
    return str(status.mark(key, word))


# ---- small pieces -------------------------------------------------------------------------------------------------

def zone(settings: EngineSettings) -> ZoneInfo:
    try:
        return ZoneInfo(settings.time_zone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def when(dt: datetime | None, settings: EngineSettings) -> str:
    """A moment in the engine's time zone, e.g. `Mon 16 Nov 06:00`; `—` for none."""
    if dt is None:
        return "—"
    local = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(zone(settings))
    return f'<time datetime="{e(local.isoformat())}">{e(local.strftime("%a %d %b %H:%M"))}</time>'


def ago(seconds: float | None) -> str:
    if seconds is None:
        return "never"
    minutes = int(seconds // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    return f"{hours} h ago" if hours < 48 else f"{hours // 24} days ago"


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


def facts(rows: Iterable[tuple[str, str]]) -> str:
    """A definition list; the values are HTML already escaped by the caller."""
    return '<dl class="facts">' + "".join(f"<dt>{e(k)}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"


def health(live: Live) -> tuple[str, str, str]:
    """(status key, word, why) for the whole engine: running, degraded or stopped, with the reason in words."""
    snap = live.snap
    if not live.reachable:
        return "stopped", "Engine stopped", f"its Temporal server is not answering ({live.error})"
    if snap is None:
        return "degraded", "Engine degraded", f"the engine's state could not be read ({live.error})"
    build = snap.current_build
    if build is None:
        return "degraded", "Engine degraded", "no build is deployed on this machine (factory engine install)"
    view = next((b for b in snap.builds if b.build_id == build), None)
    if view is None or view.server is None or not view.server.current:
        return "degraded", "Engine degraded", f"build {build} is not the server's current build"
    if live.pollers is None:
        return "degraded", "Engine degraded", f"whether a worker is polling could not be read ({live.pollers_error})"
    if build not in live.pollers:
        return "degraded", "Engine degraded", f"no worker of build {build} is polling (factory engine start)"
    return "running", "Engine running", ""


def ci_mark(read: Read[CI]) -> str:
    value = read.value
    words = {"passing": ("done", "Passing"), "failing": ("failed", "Failing"), "running": ("running", "Running"),
             "none": ("unknown", "No runs")}
    if read.error:
        last = ""
        if value is not None:
            last = f" — last: {words[value.state][1].lower()}, {ago(read.age())}"
        return f'{mark("unknown")} <span class="note">{e(read.error)}{e(last)}</span>'
    if value is None:
        return mark("unknown")
    key, word = words[value.state]
    out = mark(key, word)
    if value.failing:
        out += f' <span class="note">{e(", ".join(value.failing))}</span>'
    if value.url:
        out += " " + link(value.url, "run", external=True)
    return out


def prs_html(read: Read[tuple[PR, ...]]) -> str:
    value = read.value
    if read.error:
        last = f" — last: {len(value)} open, {ago(read.age())}" if value is not None else ""
        return f'{mark("unknown")} <span class="note">{e(read.error)}{e(last)}</span>'
    if value is None:
        return mark("unknown")
    if not value:
        return "none open"
    items = "".join(f"<li>{link(p.url, f'#{p.number}', external=True)} {e(p.title)}"
                    f'{" (draft)" if p.draft else ""} <span class="note">{e(p.branch)}</span></li>' for p in value)
    return f'{len(value)} open<ul class="plain">{items}</ul>'


def pins_html(pins: tuple[str, ...] | None) -> str:
    if pins is None:
        return mark("unknown") + ' <span class="note">its default branch could not be read</span>'
    if not pins:
        return "no pin"
    out = ", ".join(f"<code>{e(p[:12])}</code>" for p in pins)
    return out + (' <span class="note">(its pins differ)</span>' if len(pins) > 1 else "")


ACTIONS = ("spend-on", "spend-off", "pause", "resume", "add-repo", "remove-repo", "deploy", "flow-change",
           "draft-add", "draft-undo", "draft-discard", "draft-publish",
           "sdlc-init", "answer", "trust-stop", "flow-run", "template-override", "ci-use", "ci-tick")
CONFIRM = ("spend-on", "remove-repo", "deploy", "flow-change", "sdlc-init", "flow-run", "draft-publish",
           "template-override", "ci-use")


def hidden(fields: dict[str, str]) -> str:
    return "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in fields.items())


def draft_form(fields: dict[str, str], inner: str, label: str, form: str, css: str = "settings",
               note: str = "") -> str:
    """A form whose answer goes into the flow's draft (nothing is published until the draft is reviewed)."""
    note_html = f'<span class="help">{e(note)}</span>' if note else ""
    return (f'<form method="post" action="/act/draft-add" class="{css}" data-dirty>{hidden({**fields, "form": form})}'
            f'{inner}<div class="setting wide submit"><button type="submit" class="secondary">{e(label)}</button>'
            f'{note_html}</div></form>')


def draft_button(fields: dict[str, str], label: str, form: str, danger: bool = False) -> str:
    """One click into the draft (moves and removals: undoable there, reviewed before anything is published). A
    removal says so with its shape and word, never its colour alone."""
    css, text = ("danger", f'<span aria-hidden="true">✕</span> {e(label)}') if danger else ("secondary", e(label))
    return (f'<form method="post" action="/act/draft-add" class="act">{hidden({**fields, "form": form})}'
            f'<button type="submit" class="{css}">{text}</button></form>')


def post_form(action: str, fields: dict[str, str], label: str, form: str, inputs: str = "", css: str = "",
              busy: str = "") -> str:
    """A button that makes the change (`inputs`: the form's own fields, HTML); `css` "secondary" for one that isn't
    the page's main action; `busy` what it says while the change is made (desk.js; "Working…" by default)."""
    cls = f' class="{e(css)}"' if css else ""
    says = f' data-busy="{e(busy)}"' if busy else ""
    return (f'<form method="post" action="/act/{e(action)}" class="act">{hidden({**fields, "form": form})}{inputs}'
            f'<button type="submit"{cls}{says}>{e(label)}</button></form>')


def confirm_url(action: str, fields: dict[str, str]) -> str:
    return "/confirm?" + urlencode({"action": action, **fields})


def confirm_button(action: str, fields: dict[str, str], label: str, quiet: bool = False) -> str:
    """A button that opens the action's confirm page (nothing changes yet); `quiet` for one that isn't the page's
    main action (removing something must never be the most prominent thing on a page)."""
    return (f'<form method="get" action="/confirm" class="act">{hidden({"action": action, **fields})}'
            f'<button type="submit"{" class=quiet" if quiet else ""}>{e(label)}</button></form>')


def actions(*forms: str) -> str:
    return f'<div class="actions">{"".join(forms)}</div>'


def notice(key: str, word: str, text: str) -> str:
    """What an action changed, read back from the engine after the redirect: a word and a shape, then the words."""
    return f'<p class="notice" role="status">{mark(key, word)} {e(text)}</p>'


# ---- page frame ---------------------------------------------------------------------------------------------------

def layout(title: str, here: str, settings: EngineSettings, live: Live | None, body: str, crumbs: str = "") -> str:
    current = ' aria-current="page"'
    nav = "".join(f'<a href="{href}"{current if href == here else ""}>{e(name)}</a>' for href, name in NAV)
    top = ""
    if live is not None:
        key, word, why = health(live)
        build = live.snap.current_build if live.snap else install.current_build()
        top = (f'<div class="health">{mark(key, word)}'
               f'<span>build {e(build or "none")}</span>{link(ui_url(settings), "Temporal UI", external=True)}</div>')
        if why:
            body = f'<p class="alert">{mark(key, word)} {e(why)}</p>' + body
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{e(title)} · Factory Desk</title><link rel="stylesheet" href="/desk.css">'
        '<script src="/desk.js" defer></script></head><body>'
        f'<header class="top"><div class="wrap"><a class="brand" href="/">Factory Desk</a><nav>{nav}</nav>{top}'
        f'</div></header><main class="wrap">{crumbs}<h1>{e(title)}</h1>{body}</main></body></html>'
    )


def unreachable(live: Live) -> str:
    """What a page shows instead of schedules when there is no snapshot (the header says why)."""
    if not live.reachable:
        return ('<p class="card">Schedules show once the server answers again; '
                '<code>factory engine start</code> starts it.</p>')
    return '<p class="card">Schedules show once the engine\'s state can be read again.</p>'


def spend_card(settings: EngineSettings, form: str = "") -> str:
    if settings.unattended:
        state = mark("active", "On")
        say = "Flows may start agent sessions on every project."
        button = post_form("spend-off", {}, "Turn off", form)
    else:
        state = mark("paused", "Off")
        say = "No flow starts a new agent session, on any project."
        button = confirm_button("spend-on", {}, "Turn on…")
    why = info("The spend switch. Turning it off stops runs that have not started their session yet; a session "
               "already running finishes. Also <code>factory engine spend on|off</code>.")
    return (f'<section class="card"><h2>Unattended agent runs {state} {why}</h2><p>{say}</p>'
            f'{actions(button) if form else ""}</section>')


def problem_html(problem: schedules.Problem) -> str:
    """A repo the engine can't read: what is wrong (a shape and words), the reader's own words, and what to do."""
    return (f'{mark("failed", problem.what[0].upper() + problem.what[1:])}'
            f'<div class="note">{e(problem.detail)}</div><div><strong>What to do:</strong> {e(problem.fix)}</div>')


def needs_you(snap: ops.EngineSnapshot, form: str = "") -> str:
    items = [f'<li><strong>{link("/projects#" + anchor(r.name), r.name)}</strong> {problem_html(r.problem)}</li>'
             for r in snap.repos if r.problem is not None]  # a repo the engine can't read: nothing of it runs right
    for repo in snap.repos:  # a flow's paused schedule: new (run it once by hand first) or after failures
        for fs in repo.flows:
            if not fs.schedule.paused:
                continue
            new = fs.schedule.note == schedules.NEW_FLOW_NOTE
            title = "is paused until its first run by hand" if new else "has its schedule paused"
            buttons = actions(confirm_button("flow-run", {"repo": repo.name, "process": fs.process}, "Run once now…"),
                              post_form("resume", {"schedule": fs.schedule.schedule_id}, "Resume its schedule", form)
                              ) if form else ""
            items.append(f'<li>{mark("paused")} <strong>{link(flow_url(repo.name, fs.process), f"{repo.name} · {fs.process}")}'
                         f'</strong> {e(title)}<div class="note">Its note: {e(fs.schedule.note or "none")}</div>'
                         f'{buttons}</li>')
    body = f'<ul class="plain needs">{"".join(items)}</ul>' if items else '<p class="note">Nothing needs you right now.</p>'
    return f'<section><h2>Needs you</h2>{body}</section>'


def schedules_html(repo: ops.RepoView, settings: EngineSettings) -> str:
    """Each of the repo's flow schedules in a few words: paused, or when it next runs. A repo that can't be read
    keeps the schedules it had, untouched, and says so."""
    if not repo.flows:
        if repo.problem is not None:
            return '<span class="note">none in the engine</span>'
        return '<span class="note">none: flows start by hand or on events</span>'
    parts = []
    for fs in repo.flows:
        s = fs.schedule
        state = mark("paused") if s.paused else (f'next {when(s.next_run, settings)}' if s.next_run else "—")
        name = e(fs.process) if repo.problem is not None else link(flow_url(repo.name, fs.process), fs.process)
        parts.append(f'{name} {state}')
    kept = ('<div class="note">As they were before it broke: left alone until it can be read again.</div>'
            if repo.problem is not None else "")
    return " · ".join(parts) + kept


def anchor(name: str) -> str:
    return "repo-" + re.sub(r"[^A-Za-z0-9_-]", "-", name)


def flow_url(repo_name: str, process: str) -> str:
    return "/flow?" + urlencode({"repo": repo_name, "process": process})


def processes_html(repo: ops.RepoView) -> str:
    """Links to each of the repo's flows as merged; none yet; or why they are not read."""
    if repo.problem is not None:
        return f'<span class="note">not read while {e(repo.problem.what)} (above)</span>'
    add = link("/setup?" + urlencode({"repo": repo.name}), "Add a flow…")
    kept = link(templates_url(repo.name), "Templates")
    if not repo.processes:
        return f'<span class="note">none yet</span> · {add} · {kept}'
    return (", ".join(link(flow_url(repo.name, pid), name) for pid, name in repo.processes.items())
            + f" · {add} · {kept}")


def templates_url(repo_name: str) -> str:
    return "/templates?" + urlencode({"repo": repo_name})


TEMPLATE_SOURCE = {"factory": "Factory", "overridden": "Overridden here", "project": "This project only"}


def templates_page(settings: EngineSettings, repo_name: str, found: list[Any], form: str, note: str = "") -> str:
    """Every document template the repo's flows can use, whose file is used, and Preview and Override."""
    rows = ""
    for t in found:
        whose = TEMPLATE_SOURCE.get(t.source, t.source)
        if t.factory_changed:
            whose += f' {mark("degraded", "factory’s changed since copied")}'
        act = (post_form("template-override", {"repo": repo_name, "name": t.name}, "Override for this project", form,
                         css="secondary") if form and t.source == "factory" else "")
        problems = (f'<p class="note">{mark("failed", "Broken")} {e("; ".join(t.problems))}</p>' if t.problems else "")
        rows += (f'<tr><td><strong>{link(template_url(repo_name, t.name), t.name)}</strong></td>'
                 f'<td>{e(t.purpose)}{problems}</td><td class="num">{len(t.sections)}</td><td>{whose}</td>'
                 f'<td>{act}</td></tr>')
    head = "".join(f'<th scope="col"{c}>{h}</th>' for h, c in (("Template", ""), ("For", ""),
                                                               ("Sections", ' class="num"'), ("Whose", ""), ("", "")))
    own = sum(t.source != "factory" for t in found)
    lede = (f"{len(found)} templates; {own} of them this project’s own file." if own else
            f"{len(found)} templates, all the factory’s.")
    explain = info("A template says what a document must contain; where the document goes is a step’s business. "
                   "A project overrides one by keeping a file of the same name in its templates folder "
                   "(<code>.factory/templates/</code>), or adds its own there. Override opens that copy as a PR.")
    body = (note + f'<p class="lede">{e(lede)} {explain}</p><div class="scroll"><table class="flowt plain-table">'
            f'<thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>')
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › '
              f'{link("/projects#" + anchor(repo_name), repo_name)} › Templates</p>')
    return layout("Templates", "/projects", settings, None, body, crumbs)


def template_url(repo_name: str, name: str) -> str:
    return "/template?" + urlencode({"repo": repo_name, "name": name})


def template_page(settings: EngineSettings, repo_name: str, t: Any) -> str:
    """One template: what it is for, its sections (optional ones marked), its boxes, and the file as it is."""
    sections = "".join(f'<li><strong>{e(x.title)}</strong>{" <span class=note>(optional)</span>" if x.optional else ""}'
                       f'<br><span class="note">{e(x.guidance)}</span></li>' for x in t.sections)
    boxes = ("<h2>Boxes for the person who decides</h2><ul class=\"plain\">" + "".join(
        f"<li>☐ {e(b)}</li>" for b in t.boxes) + "</ul>") if t.boxes else ""
    body = (f'<p class="lede">{e(t.purpose)}</p>' + facts([("Whose", e(TEMPLATE_SOURCE.get(t.source, t.source))),
                                                          ("Name in a step", f'<code>{{"template": "{e(t.name)}"}}</code>')])
            + f'<h2>Sections</h2><ol>{sections}</ol>{boxes}<h2>The file</h2><pre class="text">{e(t.text)}</pre>')
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › {link("/projects#" + anchor(repo_name), repo_name)}'
              f' › {link(templates_url(repo_name), "Templates")} › {e(t.name)}</p>')
    return layout(f"Template · {t.name}", "/projects", settings, None, body, crumbs)


def confirm_template_override(settings: EngineSettings, repo_name: str, name: str, form: str) -> str:
    body = (f"<p>Open a PR in <strong>{e(repo_name)}</strong> that copies the factory’s <code>{e(name)}</code> "
            "template into its templates folder? Once merged, its flows use that copy, and you change it there.</p>")
    return confirm_page(settings, f"Override {name} for {repo_name}?", body, "template-override",
                        {"repo": repo_name, "name": name}, "Open the PR", form, templates_url(repo_name))


def template_notice(args: dict[str, str]) -> str:
    return notice("running", "PR opened", f"{args.get('name', '')}: the override is opened as {args.get('pr', '')}; "
                  "it applies once merged.")


def project_card(repo: ops.RepoView, gh: RepoGitHub | None, pins: tuple[str, ...] | None, full: bool,
                 settings: EngineSettings, form: str = "") -> str:
    # What is wrong first, then what the principal uses; the plumbing (pin, path) last.
    rows = [("Can’t be read", problem_html(repo.problem))] if repo.problem is not None else []
    rows.append(("Flows", processes_html(repo)))
    if gh is not None:
        rows += [("Main branch CI", ci_mark(gh.ci)), ("Open factory PRs", prs_html(gh.prs))]
    rows.append(("Schedules", schedules_html(repo, settings)))
    more = ""
    if full and form:
        more = actions(confirm_button("remove-repo", {"entry": repo.entry}, "Remove this repo…", quiet=True))
    plumbing = info(f"Factory pin: {pins_html(pins)}<br>Checkout: <code>{e(repo.entry)}</code>")
    return (f'<section class="card" id="{e(anchor(repo.name))}"><h2>{e(repo.name)} {plumbing}</h2>{facts(rows)}{more}'
            '</section>')


OUTCOME_LABELS = {"approved": "Approve", "changes": "Ask for changes", "rejected": "Reject", "timeout": "Let it lapse"}


def inbox_html(items: list[dict[str, Any]], settings: EngineSettings, form: str = "") -> str:
    """Waiting for you: every decision a flow run waits for, oldest first, each with what it takes to decide and its
    answers as buttons (one click; the run goes on at once). A run in a developer's session is answered there."""
    if not items:
        return ('<section class="inbox"><h2>Waiting for you</h2><p class="calm">Nothing waits for you.</p></section>')
    rows = ""
    for i in items:
        since = since_words(i.get("since"))
        head = (f'<div class="row"><strong>{e(i["step_name"])}</strong> <span class="note">· {e(i["name"])} · '
                f'{e(i["project"])}{" · " + e(i["task"]) if i.get("task") else ""} · waiting {e(since)}</span></div>')
        shows = f'<p class="note">{e(i["shows"])}</p>' if i.get("shows") else ""
        brief_link = link(decide_url(i["run"], i["step"]), "Review and approve…" if i.get("boxes") else "Open the brief")
        if i.get("executor") != "engine":
            act = f'<p class="note">This run is in a developer’s session: answer it there. {brief_link}</p>'
        elif form:
            outcomes = [o for o in ("approved", "changes", "rejected") if o in i.get("outcomes", [])
                        and not (o == "approved" and i.get("boxes"))]  # a form's boxes are ticked on its page
            act = actions(*(post_form("answer", {"run": i["run"], "step": i["step"], "outcome": o},
                                      OUTCOME_LABELS.get(o, o), form) for o in outcomes), brief_link)
        else:
            act = f'<p class="note">{brief_link}</p>'
        link_html = link(f'/run?repo={quote(i["project"])}&process={quote(i["process"])}&id={quote(i["run"])}',
                         "Open the run")
        trust = f'<p class="note">{trust_words(i.get("trust_lost"))}</p>' if i.get("trust_lost") else ""
        if i.get("asks") == "until-trusted":
            streak, after = int(i.get("streak") or 0), int(i.get("trust_after") or 10)
            trust += f'<p class="note">Approved as is {streak} time{"" if streak == 1 else "s"} in a row'
            if streak >= after and form:
                today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                trust += (": it can stop asking (D-7). "
                          + confirm_button("flow-change", {"repo": i["project"], "process": i["process"],
                                                           "step": i["step"], "f.trusted_since": today}, "Trust it…",
                                           quiet=True))
            else:
                trust += f" (it offers to stop asking after {after})"
            trust += "</p>"
        rows += f'<li>{head}{shows}{act}{trust}<p class="note">{link_html}</p></li>'
    return (f'<section class="inbox"><h2>Waiting for you <span class="count">{len(items)}</span></h2>'
            f'<ul class="plain needs">{rows}</ul></section>')


def decide_url(run_id: str, step: str) -> str:
    return "/decide?" + urlencode({"run": run_id, "step": step})


def _brief_text(text: str) -> str:
    """A view's Markdown as plain text: a page never runs what an agent wrote; fenced blocks keep their lines."""
    return f'<pre class="text brief">{e(text.strip())}</pre>' if text.strip() else ""


def decide_page(settings: EngineSettings, b: dict[str, Any], form: str, waiting: bool) -> str:
    """A decision, as `factory brief` prints it: the views by group, the kept files in full, the form's answers and
    boxes, then the answers. Approve needs every box ticked (checked again on the server)."""
    parts, group = [], ""
    for v in b["views"]:
        if v["group_name"] != group:
            group = v["group_name"]
            parts.append(f"<h2>{e(group)}</h2>")
        if v.get("pending"):
            body = f'<p class="note">Not written yet: {e(v["pending"])}</p>'
        elif not v["applies"]:
            body = '<p class="note">Doesn’t apply to this run.</p>'
        else:
            body = _brief_text(v["text"]) + ("<p>" + " · ".join(
                link(kept_url(b["run"], i["seq"], i["name"]), f'{i["name"]} from {i["from"]}') for i in v["items"])
                + "</p>" if v.get("items") else "")
        parts.append(f'<section class="card view"><h3>{e(v["name"])}</h3>{body}</section>')
    for f in b["files"]:
        if f["missing"]:
            body = '<p class="note">Not kept in this run.</p>'
        elif f["text"] is not None:
            body = _brief_text(f["text"])
        else:
            body = f'<p>{link(kept_url(b["run"], f["seq"], f["name"]), "Open " + f["name"])}</p>'
        parts.append(f'<section class="card view"><h3>📄 {e(f["name"])} <span class="note">from {e(f["from"])}</span>'
                     f'</h3>{body}</section>')
    boxes = ""
    if b["form"]:
        answers = "".join(f'<h3>{e(s["title"])}</h3>' + (_brief_text(s["answer"]) or '<p class="note">Not answered.</p>')
                          for s in b["form"]["sections"])
        parts.append(f'<section class="card view"><h2>Form: {e(b["form"]["template"])}</h2>{answers}</section>')
        boxes = "".join(f'<label class="check"><input type="checkbox" name="box-{i}"> {e(x)}</label>'
                        for i, x in enumerate(b["form"]["boxes"]))
    if not waiting:
        act = '<p class="note">This decision is no longer waiting.</p>'
    elif b["executor"] != "engine":
        act = (f'<p class="note">This run is in a developer’s session: answer it there with '
               f'<code>{e(b["answer"])}</code>.</p>')
    elif form:
        buttons = "".join(f'<button type="submit" name="outcome" value="{o}"{"" if o == "approved" else " class=secondary"}>'
                          f'{e(OUTCOME_LABELS.get(o, o))}</button>'
                          for o in ("approved", "changes", "rejected") if o in b["outcomes"])
        tick = (f'<fieldset class="boxes"><legend>Before you approve, tick each</legend>{boxes}</fieldset>'
                if boxes else "")
        act = (f'<form method="post" action="/act/answer" class="decide">'
               f'{hidden({"run": b["run"], "step": b["step"], "form": form})}{tick}'
               f'<div class="actions">{buttons}</div></form>')
    else:
        act = ""
    lede = (f'{e(b["set_name"])} · {e(b["detail"])}' + (f' · {e(b["shows"])}' if b["shows"] else "")
            + (f' · <span class="note">written views: {e(b["written"])}</span>' if b["written"] else ""))
    crumbs = (f'<p class="crumbs">{link("/", "Overview")} › {e(b["name"])} · {e(b["task"] or b["run"])}</p>')
    body = f'<p class="lede">{lede}</p>{"".join(parts)}<section class="card confirm">{act}</section>'
    return layout(f'{b["step_name"]} · {b["name"]}', "", settings, None, body, crumbs)


def untrust_notice(step: str) -> str:
    return notice("paused", "Asks again", f"{step} asks you again from its next run. Trust it again once your "
                                          "approvals have built the streak back.")


def trust_words(lost: dict[str, Any] | None) -> str:
    """Why a trusted step asks again (D-8), or ""."""
    if not lost:
        return ""
    return f'Asks again since {e(str(lost["at"])[:10])}: {e(lost["reason"])}.'


def answer_notice(args: dict[str, str]) -> str:
    return notice("running", "Answered", f"{args.get('step', '')}: {OUTCOME_LABELS.get(args.get('outcome', ''), '')}"
                  " — the run goes on.")


def overview(settings: EngineSettings, live: Live, github: dict[str, RepoGitHub],
             pins: dict[str, tuple[str, ...] | None], form: str = "", notice: str = "",
             waiting: list[dict[str, Any]] | None = None, runs: list[Any] | None = None) -> str:
    body = notice + inbox_html(waiting or [], settings, form) + spend_card(settings, form)
    snap = live.snap
    if snap is None:
        return layout("Overview", "/", settings, live, body + unreachable(live))
    body += needs_you(snap, form)
    cards = "".join(project_card(r, github.get(r.root), pins.get(r.root), full=False, settings=settings)
                    for r in snap.repos)
    body += f'<section><h2>Projects</h2><div class="grid">{cards or "<p class=note>No repos yet.</p>"}</div></section>'
    body += (f'<section><h2>Recent runs</h2>{flow_runs_html(runs or [], settings)}'
             f'<p>{link("/runs", "All recent runs")}</p></section>')
    return layout("Overview", "/", settings, live, body)


def unread(reason: str) -> str:
    """A read that failed: unknown, with why."""
    return f'{mark("unknown")} <span class="note">could not be read: {e(reason)}</span>'


def add_repo_form(form: str) -> str:
    field = ('<label class="field">Path of its checkout on this machine'
             '<input type="text" name="path" required placeholder="~/Dev/project" autocomplete="off"></label>')
    return (f'<section class="card"><h2>Add a repo</h2><p class="note">Its default branch must have a .factory.toml. '
            'Its flows\' schedules start paused until each has run once by hand.</p>'
            f'{post_form("add-repo", {}, "Add the repo", form, field)}</section>')


def projects(settings: EngineSettings, live: Live, github: dict[str, RepoGitHub],
             pins: dict[str, tuple[str, ...] | None], form: str = "", notice: str = "") -> str:
    snap = live.snap
    adding = add_repo_form(form) if form else ""
    if snap is None:
        rows = "".join(f"<li><code>{e(r)}</code></li>" for r in settings.repos)
        body = (notice + unreachable(live) + f'<section><h2>Repos in engine.toml</h2><ul class="plain">{rows}</ul>'
                f'</section>')
        return layout("Projects", "/projects", settings, live, body)
    body = notice + (f'<p class="note">Schedules are in the engine\'s time zone, {e(settings.time_zone)}; each flow '
                     'sets its own in <code>.factory/processes</code>.</p>')
    for repo in snap.repos:
        body += project_card(repo, github.get(repo.root), pins.get(repo.root), full=True, settings=settings, form=form)
    if not snap.repos:
        body += '<p class="note">No repos yet: add one below, or <code>factory engine repo add PATH</code>.</p>'
    return layout("Projects", "/projects", settings, live, body + adding)


def flow_runs_html(runs: list[Any], settings: EngineSettings) -> str:
    """Every project's latest flow runs, from the run log: in a session or in the engine, newest first."""
    if not runs:
        return ('<p class="note">No flow has run yet. Start one with <code>/factory:run</code> in a session, or '
                '<code>factory engine flow run</code>.</p>')
    rows = ""
    for r in runs:
        url = "/run?" + urlencode({"repo": r.project, "process": r.process, "id": r.id})
        took_s = ((datetime.fromisoformat(r.ended) - datetime.fromisoformat(r.started)).total_seconds()
                  if r.ended else None)
        state = result_mark(r.result) if r.ended else (
            mark("paused", "Waiting") if r.open_step is None else mark("running", "Running"))
        rows += (f'<tr><td>{link(url, r.task or r.id)}</td><td>{e(r.project)} · {e(r.process)}</td>'
                 f'<td>{when(datetime.fromisoformat(r.started), settings)} <span class="note">{since_words(r.started)}'
                 f'</span></td><td>{state}</td><td>{e("engine" if r.executor == "engine" else "session")}'
                 f'{" · " + e(r.event) if r.event else ""}</td><td class="num">{took(took_s) if took_s else "—"}</td></tr>')
    head = "".join(f'<th scope="col"{c}>{h}</th>' for h, c in (
        ("Task", ""), ("Flow", ""), ("Started", ""), ("Result", ""), ("Ran in", ""), ("Took", ' class="num"')))
    return (f'<div class="scroll"><table class="flowt plain-table"><thead><tr>{head}</tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')


def runs_page(settings: EngineSettings, flow_runs: list[Any]) -> str:
    """Every project's latest flow runs, from the run log."""
    older = info(f"The latest {RECENT_RUNS}, newest first. Each run's steps, spend and log are on its page.")
    body = f'<section><h2>Flow runs {older}</h2>{flow_runs_html(flow_runs, settings)}</section>'
    return layout("Runs", "/runs", settings, None, body)


def build_rows(live: Live) -> str:
    snap = live.snap
    if snap is None or not snap.builds:
        return '<p class="note">No build is installed.</p>'
    items = []
    for b in snap.builds:
        server = b.server
        if b.current:
            state = mark("current") + ' <span class="note">new runs go here</span>'
        elif server is None:
            state = mark("unknown") + ' <span class="note">the server could not say</span>'
        elif server.drainage == "drained" or (server.never_current and not server.current):
            state = mark("drained") + ' <span class="note">nothing open on it; retired at the next upgrade</span>'
        else:
            state = mark("draining") + ' <span class="note">its open runs finish on it, then it is retired</span>'
        if live.pollers is None:
            worker = f"worker: {unread(live.pollers_error)}"
        else:
            polled = live.pollers.get(b.build_id)
            worker = e(f"worker polling (last {ago(time.time() - polled.timestamp())})" if polled else "no worker polling")
        items.append(f"<li><code>{e(b.build_id)}</code> {state}<div class=\"note\">from commit "
                     f"<code>{e(short(b.commit))}</code> · {worker}</div></li>")
    return f'<ul class="plain">{"".join(items)}</ul>'


DEPLOY_WORDS = {"running": ("running", "Deploying"), "done": ("done", "Deployed"), "failed": ("failed", "Failed"),
                "unknown": ("unknown", "Ended without an exit status")}


def deploy_mark(run: ops.DeployRun) -> str:
    key, word = DEPLOY_WORDS[run.state]
    return mark(key, f"{word} (exit {run.exit_code})" if run.state == "failed" else word)


def deploy_url(deploy_id: str) -> str:
    return "/deploy?" + urlencode({"id": deploy_id})


def source_section(plan: ops.DeployPlan | None, deploys: list[ops.DeployRun], form: str) -> str:
    if plan is None:
        return ('<p class="note">No deploy has recorded its source checkout yet (the next '
                '<code>factory engine upgrade</code> does).</p>')
    rows = [("Source checkout", f"<code>{e(plan.source)}</code> at <code>{e(short(plan.head))}</code> "
                                f"(branch {e(plan.branch or 'detached')})")]  # the running build: under Builds
    out = facts(rows)
    if plan.busy:
        out += f'<p>{mark("running", "Busy")} {e(plan.busy)} is running.</p>'
    elif plan.head is not None and plan.head == plan.commit:
        out += '<p class="note">The running build is the checkout\'s HEAD: nothing to deploy.</p>'
    elif plan.refusal:
        out += f'<p>{mark("unknown", "Cannot deploy")} {e(plan.refusal)}</p>'
    elif form:
        out += ('<p class="note">The checkout differs from the running build. Deploy runs '
                '<code>factory engine upgrade</code> in it, exactly as the CLI would; the desk never pulls or switches '
                'branches.</p>' + actions(confirm_button("deploy", {}, "Deploy the checkout's HEAD…")))
    if deploys:
        items = "".join(f'<li>{deploy_mark(d)} {link(deploy_url(d.deploy_id), d.deploy_id)}</li>' for d in deploys)
        out += f'<h3>Deploys from the desk</h3><ul class="plain">{items}</ul>'
    return out


def sweeps_html(sweeps: ops.TestServerSweeps, settings: EngineSettings) -> str:
    """What the engine's sweep of leftover Temporal test servers did in the last day (activities/upkeep.py)."""
    every = '<div class="note">Test servers whose test run has ended are stopped every 10 minutes.</div>'
    if sweeps.failed:
        return (mark("failed", f"Could not stop {len(sweeps.failed)}")
                + "".join(f'<div class="note">{e(f)}</div>' for f in sweeps.failed) + every)
    if sweeps.stopped:
        last = when(datetime.fromisoformat(sweeps.last), settings) if sweeps.last else ""
        return (f"Stopped {sweeps.stopped} in the last day, left behind by test runs that ended"
                f"{f' (latest {e(last)})' if last else ''}" + every)
    return "None in the last day" + every


def engine_page(settings: EngineSettings, live: Live, plan: ops.DeployPlan | None, deploys: list[ops.DeployRun],
                form: str = "") -> str:
    reachable = (mark("running", "Reachable") if live.reachable
                 else mark("stopped", "Not answering") + f' <span class="note">{e(live.error)}</span>')
    temporal = facts([
        ("Server", f"{reachable} <code>{e(settings.server_host)}:{settings.server_port}</code>"),
        ("Namespace", f"<code>{e(NAMESPACE)}</code>"),
        ("Dashboard", link(ui_url(settings), f"localhost:{settings.ui_port}", external=True)),
    ])
    src = source_section(plan, deploys, form)
    config = facts([
        ("Time zone", e(settings.time_zone)),
        ("Spend switch", mark("active", "On") if settings.unattended else mark("paused", "Off")),
        ("Repos", "".join(f"<div><code>{e(r)}</code></div>" for r in settings.repos) or "none"),
        ("Desk", f"127.0.0.1:{settings.desk_port}"),
        ("Kept in", f"<code>{e(install.home_form(install.SETTINGS))}</code>"),
    ])
    upkeep = facts([("Leftover test servers", sweeps_html(ops.test_server_sweeps(settings), settings))])
    body = (f'<section class="card"><h2>Temporal</h2>{temporal}</section>'
            f'<section class="card"><h2>Builds</h2>{build_rows(live)}</section>'
            f'<section class="card"><h2>Source</h2>{src}</section>'
            f'<section class="card"><h2>Upkeep</h2>{upkeep}</section>'
            f'<section class="card"><h2>Settings</h2>{config}</section>')
    return layout("Engine", "/engine", settings, live, body)


# ---- a process's flow -------------------------------------------------------------------------------------------

HOW_WORDS = {"conversation": "Agent, in your conversation", "subagent": "Agent, on its own context"}
FACE_WORDS = {"agent": "Agent", "script": "Script", "gate": "You decide", "production": "Touches production"}
FACE_ICONS = {"agent": "◆", "script": "▸", "gate": "✋", "production": "⚠"}
RESULT_MARKS = {"ok": ("done", "Done"), "approved": ("done", "Approved"), "failed": ("failed", "Failed"),
                "changes": ("paused", "Changes asked"), "rejected": ("stopped", "Rejected"),
                "stopped": ("stopped", "Stopped"), "timeout": ("interrupted", "No answer"),
                "interrupted": ("interrupted", "Interrupted"), "budget": ("stopped", "Cost cap reached")}


def face(entry: dict[str, Any]) -> str:
    """The step's kind as the principal names it: an icon and a word, never colour alone."""
    f = entry.get("face", entry["kind"])
    return f'<span class="face face-{e(f)}"><span aria-hidden="true">{FACE_ICONS.get(f, "•")}</span> {e(FACE_WORDS.get(f, f))}</span>'


def result_mark(result: str | None) -> str:
    if not result:
        return mark("running", "Running")
    key, word = RESULT_MARKS.get(result, ("unknown", result))
    return mark(key, word)


def since_words(iso: str | None) -> str:
    if not iso:
        return "—"
    moment = datetime.fromisoformat(iso)
    return ago((datetime.now(timezone.utc) - moment).total_seconds())


def took(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    if seconds < 1:
        return "&lt;1 s"
    return f"{seconds:.0f} s" if seconds < 90 else f"{seconds / 60:.0f} min" if seconds < 5400 else f"{seconds / 3600:.1f} h"
OUTCOME_WORDS = {"approved": "Approve", "changes": "Changes", "rejected": "Reject", "timeout": "No answer"}


def usd(amount: float) -> str:
    """Dollars at the precision a decision needs: cents under $10, whole dollars above."""
    if amount == 0:
        return "$0"
    if amount < 0.01:
        return "&lt;$0.01"
    return f"${amount:,.2f}" if amount < 10 else f"${amount:,.0f}"


def count(n: int) -> str:
    """A token count in K, M or B, so columns of very different sizes stay readable."""
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= size:
            v = n / size
            return (f"{v:.2f}" if v < 10 else f"{v:.1f}" if v < 100 else f"{v:.0f}").rstrip("0").rstrip(".") + suffix
    return str(n)


def model_word(model: str) -> str:
    """`claude-opus-5-5` → Opus 5.5; an alias as is, capitalised."""
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)-(\d+)(?:-\d+)?", model)
    return f"{m.group(1).capitalize()} {m.group(2)}.{m.group(3)}" if m else model.capitalize()


def step_open_prs(read: Read[tuple[PR, ...]] | None, process: str, step: str) -> list[PR]:
    prefix = f"factory/sdlc-{process}-{step}-"
    return [pr for pr in (read.value or ()) if pr.branch.startswith(prefix)] if read else []


def estimate_words(est: dict[str, Any] | None) -> str:
    if not est or not est.get("tokens"):
        return ""
    return (f'≈ {count(est["tokens"])} tokens a session: ' +
            " · ".join(f'{e(model_word(m))} {usd(v)}' for m, v in est["per_model"].items()))


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def info(text: str) -> str:
    """ⓘ: an explanation kept out of the way until asked for (a disclosure: no script under the desk's CSP)."""
    return (f'<details class="info"><summary aria-label="More about this"><span aria-hidden="true">ⓘ</span></summary>'
            f'<div class="info-body">{text}</div></details>')


def drawer(anchor_id: str, kicker: str, title: str, body: str) -> str:
    """A panel that slides in from the right over the page while the address is #anchor_id (CSS :target, so no
    script is needed and the URL reopens it); the page behind stays in view on a desk, the panel takes the full width
    on a phone. Closes with ×, the backdrop, or Esc (desk.js, where scripts run)."""
    return (f'<aside class="drawer" id="{e(anchor_id)}" aria-label="{e(title)}"><a class="scrim" href="#" tabindex="-1" '
            f'aria-hidden="true"></a><div class="drawer-panel" role="dialog" aria-labelledby="{e(anchor_id)}-title">'
            f'<header class="drawer-head"><span class="kicker">{kicker}</span><a class="close" href="#" '
            f'aria-label="Close">×</a><h2 id="{e(anchor_id)}-title">{e(title)}</h2></header>{body}</div></aside>')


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

    def chips(items: list[str] | tuple[str, ...]) -> str:
        return f'<ul class="chips">{"".join(f"<li><code>{e(t)}</code></li>" for t in items)}</ul>'

    groups = "".join(
        (f'<li><span class="label">{e(name)}</span> <span class="note">{len(items)}</span>{chips(items)}</li>'
         if len(items) <= 8 else
         f'<li><details class="more"><summary><span class="label">{e(name)}</span> <span class="note">{len(items)}'
         f'</span></summary>{chips(items)}</details></li>') for name, items in tool_groups(allowed))
    kept = (f'<details class="more"><summary><span class="label">Kept from</span> <span class="note">{len(denied)}'
            f'</span></summary>{chips(denied)}</details>' if denied else "")
    files = []
    if view.engine:
        files.append(f"In the engine: its own worktree of {e(view.repo_name)}, fresh from the default branch, on a "
                     f"branch of the run (<code>factory/flow-{e(view.process)}/…</code>); it pushes that branch and "
                     "opens PRs through the repo’s landing, never merges.")
    if view.session:
        files.append("In your session: your checkout, with your session’s own permissions"
                     + ("; the tools below are the engine’s." if view.engine else "."))
    env = ("REPO", "WORKTREE", "FACTORY_RUN", "FACTORY_BRANCH", "FACTORY_REPORT", "FACTORY_DEFAULT_BRANCH")
    body = (f'<h3>Files and where it works</h3>{"".join(f"<p>{x}</p>" for x in files)}'
            f'<h3>{"Tools in the engine" if view.engine else "Tools it would have in the engine"}</h3>'
            f'<ul class="plain tool-groups">{groups}</ul>{kept}'
            f'<h3>Environment</h3><p class="note">The engine’s own, with secrets left out, plus: '
            f'{", ".join(f"<code>{x}</code>" for x in env)}.</p>'
            f'<p class="note">The same for every agent step of {e(view.repo_name)} today (<code>[agent]</code> in its '
            '.factory.toml). Access set per step is F-72.</p>')
    kinds = len(tool_groups(allowed))
    return f"{len(allowed)} tools in {kinds} kinds · {len(denied)} kept from", body


def section(title: str, fact: str, body: str, opened: bool = False) -> str:
    """One part of a panel: its title and the one fact worth seeing closed; the rest opens on demand."""
    return (f'<details class="sub"{" open" if opened else ""}><summary><span class="sub-title">{e(title)}</span>'
            f'<span class="sub-fact">{fact}</span></summary><div class="sub-body">{body}</div></details>')


def step_sentence(view: ops.FlowView, entry: dict[str, Any], names: dict[str, str]) -> str:
    """What the step does, in one sentence a person reads first."""
    kind = entry["kind"]
    if kind == "agent":
        own = entry.get("runs") == "subagent" or not view.session
        where = (f"on {e(model_word(entry['model']))} in its own context" if own and entry.get("model")
                 else "in its own context" if own else "in your conversation, on its model")
        budget = entry["settings"].get("budget_minutes", {}).get("value")
        limit = f", up to {e(budget)} min" if view.engine and budget else ""
        return f'Runs <code>/{e(entry.get("skill", ""))}</code> {where}{limit}.'
    if kind == "human":
        exits = {"approved": "next", **(entry.get("exits") or {})}
        routes = ", ".join(f'{OUTCOME_WORDS.get(o, o).lower()} → '
                           f'{"the next step" if t == "next" else "stop" if t == "end" else e(names.get(t, t))}'
                           for o, t in exits.items())
        return f"Asks you to decide: {routes}."
    commands = ", ".join(f"<code>{e(c)}</code>" for c in entry.get("commands", []))
    fail = entry.get("on_fail", "stop")
    then = (f"; a failure goes back to {e(names.get(fail['back_to'], fail['back_to']))}, up to "
            f"{e(fail.get('retries', 1))}×" if isinstance(fail, dict) else "; a failure is noted and the flow goes on"
            if fail == "continue" else "; a failure stops the flow")
    touches = f' It touches {e(entry["touches"].replace("deploy: ", ""))}.' if entry.get("touches") else ""
    announce = (f'{" Then a" if commands else "A"}nnounces <code>{e(entry["announce"])}</code>: every flow that starts '
                "on it runs." if entry.get("announce") else "")
    return (f"Runs {commands}{then}.{touches}{announce}" if commands else announce or "Runs nothing.")


def field_control(f: ops.Field, value: str, label_for: str) -> str:
    name = f"f.{f.key}"
    if f.widget == "choice":
        options = "".join(f'<option value="{e(v)}"{" selected" if v == value else ""}>{e(w)}</option>'
                          for v, w in f.options)
        return f'<select name="{e(name)}" id="{e(label_for)}">{options}</select>'
    if f.widget == "longtext":
        return f'<textarea name="{e(name)}" id="{e(label_for)}" rows="2">{e(value)}</textarea>'
    kind = "number" if f.widget == "number" else "text"
    step = ' step="0.01" min="0"' if f.unit == "$" else ' step="1" min="0"' if kind == "number" else ""
    unit = f'<span class="unit">{e(f.unit)}</span>' if f.unit else ""
    control = (f'<input type="{kind}" name="{e(name)}" id="{e(label_for)}" value="{e(value)}"{step}'
               f'{" placeholder=&quot;default&quot;" if kind == "number" else ""}>')
    return f'<span class="with-unit">{control}{unit}</span>' if unit else control


def settings_form(view: ops.FlowView, entry: dict[str, Any] | None, form: str) -> str:
    """The settings a person controls, as a form that goes to a confirm page (before → after, then one PR); read-only
    without the form token."""
    fields = ops.step_fields(view, entry) if entry is not None else ops.flow_fields(view)
    rows = ""
    for f in fields:
        value, source = ops.field_now(view, entry, f)
        fid = f"{entry['id'] if entry else 'flow'}-{f.key}".replace(".", "-")
        tag = '<span class="src">default</span>' if source and (value or f.widget == "choice") else ""
        help_line = f'<span class="help">{e(f.help)}</span>' if f.help else ""
        wide = " wide" if f.widget == "longtext" else ""
        if form:
            rows += (f'<div class="setting{wide}"><label for="{e(fid)}">{e(f.label)}{tag}</label>'
                     f'{field_control(f, value, fid)}{help_line}</div>')
        else:
            shown = dict(f.options).get(value, value) if f.widget == "choice" else (value or "—")
            rows += (f'<div class="setting{wide}"><span class="label">{e(f.label)}{tag}</span>'
                     f'<span>{e(shown)}</span></div>')
    if not form:
        return f'<div class="settings">{rows}</div>'
    where = {"repo": view.repo_name, "process": view.process, "step": entry["id"] if entry else ""}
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
    where = {"repo": view.repo_name, "process": view.process, "step": entry["id"]}
    rows = ""
    for phase in ("before", "after"):
        for index, action in enumerate(entry.get(phase) or []):
            kind = "script" if "script" in action else "command"
            text = action.get("script") or action.get("run")
            args = " ".join(str(a) for a in action.get("args", []))
            facts_ = [kind, "blocks the step when it fails" if action.get("blocking", True) else "doesn't block",
                      f'{action["timeout_seconds"]} s at most' if action.get("timeout_seconds") else ""]
            remove = (draft_button({**where, "op": "remove-action", "phase": phase, "index": str(index)}, "Remove",
                                   form, danger=True) if form else "")
            rows += (f'<li><span class="phase">{phase.capitalize()}</span><strong>{e(action.get("name") or text)}</strong>'
                     f'<code>{e(text)}{(" " + e(args)) if args else ""}</code>'
                     f'<span class="note">{e(" · ".join(x for x in facts_ if x))}</span>{remove}</li>')
    listed = f'<ul class="plain actions-list">{rows}</ul>' if rows else '<p class="note">None yet.</p>'
    if not form:
        return listed
    add = ('<details class="add"><summary>Add a check…</summary>' + draft_form(
           {**where, "op": "add-action"},
           '<div class="setting"><label>When</label><select name="phase"><option value="before">Before the agent'
           '</option><option value="after">After the agent</option></select></div>'
           '<div class="setting"><label>Name</label><input type="text" name="name" required '
           'placeholder="the tests pass"></div>'
           '<div class="setting"><label>Runs</label><select name="how"><option value="run">A command</option>'
           '<option value="script">A script in the repo</option></select></div>'
           '<div class="setting"><label>Command or script</label><input type="text" name="command" required '
           'placeholder="make test"></div>'
           '<div class="setting"><label>If it fails</label><select name="blocking"><option value="yes">The step fails'
           '</option><option value="no">Note it and go on</option></select></div>'
           '<div class="setting"><label>Time limit</label><span class="with-unit"><input type="number" name="timeout" '
           'min="1" step="1" placeholder="default"><span class="unit">s</span></span></div>', "Add to the draft", form)
           + '</details>')
    return listed + add


def prompt_html(view: ops.FlowView, entry: dict[str, Any]) -> str:
    asked = f'/{entry.get("skill", "")} <task>'
    if entry.get("instructions"):
        asked += "\n\n" + str(entry["instructions"])
    where = ("In the engine it is the session's whole prompt, with what started the run (an event's PR, branch …) "
             "added." if view.engine else "")
    session = ("In your session, <code>/factory:run</code> runs it " +
               ("as a fresh subagent." if entry.get("runs") == "subagent" else "in your conversation.")
               if view.session else "")
    return f'<pre class="text small">{e(asked)}</pre><p class="note">{session} {where}</p>'


def skill_html(view: ops.FlowView, entry: dict[str, Any]) -> str:
    source = "the factory, the same in every repo" if entry["block"].startswith("factory:") else f"{view.repo_name}"
    url = "/skill?" + urlencode({"repo": view.repo_name, "process": view.process, "step": entry["id"]})
    return (f'<p>{e(entry.get("does", "")) or "—"}</p><p class="note">From {e(source)} · '
            f'{link(url, "Read the whole skill")}</p>')


def place_html(view: ops.FlowView, entry: dict[str, Any], form: str) -> str:
    """Where the step sits, and moving or removing it: each into the draft, undoable there."""
    where = {"repo": view.repo_name, "process": view.process, "step": entry["id"]}
    stages = [name for name, ids in view.stages if ids]
    here = next((g for g, (_, ids) in enumerate(view.stages) if entry["id"] in ids), 0)
    ids = view.stages[here][1] if view.stages else ()
    first = here == 0 and ids and ids[0] == entry["id"]
    last = here == len(view.stages) - 1 and ids and ids[-1] == entry["id"]
    moves = "".join(b for b in (
        "" if first else draft_button({**where, "op": "move", "to": "earlier"}, "↑ Earlier", form),
        "" if last else draft_button({**where, "op": "move", "to": "later"}, "↓ Later", form)) if b)
    other = [(str(g), name or f"Stage {g + 1}") for g, name in enumerate(stages) if g != here]
    move_to = (f'<form method="post" action="/act/draft-add" class="act move-to">'
               f'{hidden({**where, "op": "move", "form": form})}<label><span class="sr">Move to stage</span>'
               '<select name="to">' + "".join(f'<option value="{e(v)}">To {e(w)}</option>' for v, w in other)
               + '</select></label><button type="submit" class="secondary">Move</button></form>') if other else ""
    split = "" if ids and ids[0] == entry["id"] else draft_form(
        {**where, "op": "split-stage"}, '<div class="setting"><label>Start a new stage here, named</label>'
        '<input type="text" name="name" required placeholder="Review"></div>', "Start the stage", form,
        css="settings inline-form")
    remove = draft_button({**where, "op": "remove"}, "Remove from the flow", form, danger=True)
    stage_name = view.stages[here][0] if view.stages else ""
    body = (f'<div class="change place-row">{moves}{move_to}</div>{split}<div class="change danger-zone">{remove}'
            '<span class="note">Into the draft, like every change here: undo it there.</span></div>')
    return section("Place in the flow", e(f"{stage_name or 'Stage'} · {ids.index(entry['id']) + 1} of {len(ids)}"
                                         if entry["id"] in ids else ""), body)


def step_runs_html(view: ops.FlowView, entry: dict[str, Any], settings: EngineSettings) -> tuple[str, str]:
    """(the fact, the table) of this step in the latest runs."""
    found = [(r, s) for r in view.spend.get("runs", []) for s in r["steps"] if s["step"] == entry["id"]]
    if not found:
        return "none yet", '<p class="note">This step hasn’t run through <code>/factory:run</code> or the engine yet.</p>'
    last = found[0][1]
    fact = f'{plural(len({r["id"] for r, _ in found}), "run")} · last {RESULT_MARKS.get(last["result"] or "", ("", "running"))[1].lower()}'
    rows = "".join(
        f'<tr><td>{link(run_url(view, r["id"]), r["task"] or r["id"])}</td>'
        f'<td>{when(datetime.fromisoformat(s["begun"]), settings)}</td><td>{result_mark(s["result"])}</td>'
        f'<td class="num">{took(s["seconds"])}</td><td>{e(model_word(s["model"])) if s["model"] else "—"}</td>'
        f'<td class="num">{usd(s["cost"])}</td></tr>' for r, s in found[:5])
    head = "".join(f'<th scope="col"{c}>{h}</th>' for h, c in (("Task", ""), ("Started", ""), ("Result", ""),
                                                               ("Took", ' class="num"'), ("Model", ""),
                                                               ("Cost", ' class="num"')))
    more = f'<p class="note">The latest 5 of {len(found)}.</p>' if len(found) > 5 else ""
    return fact, (f'<div class="scroll"><table class="flowt plain-table"><thead><tr>{head}</tr></thead><tbody>{rows}'
                  f'</tbody></table></div>{more}')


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
    if o["links"]:
        parts.append("<p>" + " · ".join(link(x["url"], x["label"], external=True) for x in o["links"]) + "</p>")
    if o["files"]:
        groups: dict[str, list[dict[str, Any]]] = {}
        for f in o["files"]:
            groups.setdefault(f["kind"], []).append(f)
        def line(f: dict[str, Any]) -> str:
            size = (f' <span class="note">+{f["added"]} −{f["removed"]}</span>' if f["added"] is not None
                    else ' <span class="note">binary</span>')
            change = "" if f["change"] == "changed" else f' <span class="note">({e(f["change"])})</span>'
            return f'<li><code>{e(f["path"])}</code>{change}{size}</li>'
        lists = "".join(f'<details><summary>{e(KIND_WORDS.get(k, k))} · {len(fs)}</summary><ul class="plain">'
                        + "".join(line(f) for f in fs) + "</ul></details>" for k, fs in groups.items())
        commit = (f' in commit <code>{e(o["commit_sha"][:10])}</code>' if o["commit_sha"]
                  else " (committed by the step itself)" if o["head"] else "")
        parts.append(f"<p>Changed {e(str(outputs.tally_words(o['files'])))}{commit}.</p>{lists}")
    if o["kept"]:
        parts.append('<p class="kept">' + " ".join(
            f'<a class="artifact" href="{e(kept_url(run_id, int(step["seq"]), k["name"]))}">'
            f'<span aria-hidden="true">📄</span> {e(k["name"])} <span class="note">{e(size_words(k["bytes"]))}</span></a>'
            for k in o["kept"]) + "</p>")
    if o["note"]:
        parts.append(f'<p class="note">{e(o["note"])}</p>')
    return f'<div class="output">{"".join(parts)}</div>' if parts else '<p class="note">It changed and kept nothing.</p>'


def size_words(n: int) -> str:
    return f"{n} B" if n < 1024 else f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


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
    ids = [x["id"] for x in view.plan]
    earlier = view.plan[:ids.index(entry["id"])] if entry["id"] in ids else []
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
    inner = (f'<div class="setting"><label>Starting set</label><select name="set">{sets}</select></div>'
             f'<div class="setting"><label>How much</label><select name="detail">{detail}</select></div>{boxes}'
             + (f'<fieldset class="setting wide"><legend>Files shown in full</legend>{made}</fieldset>' if made else "")
             + f'<div class="setting"><label>Your form</label><select name="form">{forms}</select></div>')
    change = draft_form({"repo": view.repo_name, "process": view.process, "step": entry["id"], "op": "set-review"},
                        inner, "Add to the draft", form,
                        note="Views left as the set has them follow the set; a form’s boxes are ticked before Approve.")
    return shown_now + '<details class="add"><summary>Change what you see…</summary>' + change + "</details>"


def inputs_html(view: ops.FlowView, entry: dict[str, Any], form: str) -> str:
    """A step's inputs, each with what it is and Remove; a form to give one, picked from lists (through the draft)."""
    names = {x["id"]: x["name"] for x in view.plan}
    where = {"repo": view.repo_name, "process": view.process, "step": entry["id"]}
    given = entry.get("inputs") or {}
    rows = "".join(
        f'<li><strong>{e(n)}</strong> <span>{e(ops.input_words(item, names))}</span>'
        + (draft_button({**where, "op": "remove-input", "name": n}, "Remove", form, danger=True) if form else "")
        + "</li>" for n, item in given.items())
    missing = [t for t in entry.get("takes") or [] if t not in given]
    need = (f'<p class="note">{mark("degraded", "Needs")} its block takes '
            + ", ".join(f"<code>{e(t)}</code>" for t in missing) + ": give each below.</p>" if missing else "")
    listed = (f'<ul class="plain inputs-list">{rows}</ul>' if rows else '<p class="note">None.</p>') + need
    if not form:
        return listed
    groups: dict[str, list[tuple[str, str]]] = {}
    for value, words, group in ops.input_choices(view, entry):
        groups.setdefault(group, []).append((value, words))
    options = "".join(f'<optgroup label="{e(g)}">' + "".join(f'<option value="{e(v)}">{e(w)}</option>' for v, w in vs)
                      + "</optgroup>" for g, vs in groups.items())
    first = missing[0] if missing else ""
    add = ('<details class="add"' + (" open" if missing else "") + '><summary>Give it an input…</summary>' + draft_form(
           {**where, "op": "set-input"},
           f'<div class="setting"><label>Name</label><input type="text" name="name" required value="{e(first)}" '
           'placeholder="notes"></div>'
           f'<div class="setting wide"><label>It is</label><select name="pick" required>{options}</select></div>'
           '<div class="setting wide"><label>Path or text</label><input type="text" name="value" '
           'placeholder="only for a file in the repo, or text"></div>', "Add to the draft", form,
           note="A script reads it as $FACTORY_IN_<NAME>; an agent gets it in its prompt.") + "</details>")
    return listed + add


def output_part(view: ops.FlowView, entry: dict[str, Any], settings: EngineSettings) -> str:
    """The panel's Output part: what the step's last run left, with that run."""
    found = last_output(view, entry["id"])
    if not found:
        made = (" It must make " + ", ".join(f"<code>{e(m)}</code>" for m in entry["makes"]) + "."
                if entry.get("makes") else "")
        return section("Output", makes_words(view, entry),
                       f'<p class="note">Not run yet. A step leaves a result, its repo changes (one commit, sorted '
                       f'into code, tests, docs and config) and the files it keeps.{made}</p>')
    run, step = found
    head = (f'<p class="note">Last run: {link(run_url(view, run["id"]), run["task"] or run["id"])} · '
            f'{when(datetime.fromisoformat(step["begun"]), settings)} · {result_mark(step["result"])}</p>')
    return section("Output", makes_words(view, entry), head + output_html(run["id"], step))


def _spend_rows(spend: dict[str, Any], entry: dict[str, Any], est: dict[str, Any] | None) -> list[tuple[str, str]]:
    models = ", ".join(f"{e(model_word(m))} {count(n)}" for m, n in sorted(spend["models"].items(), key=lambda kv: -kv[1]))
    rows = [("30 days", f'{usd(spend["cost"]["plan"] + spend["cost"]["billed"])} · {count(spend["tokens"])} tokens · '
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
    settings first (what a person changes), then the skill, its prompt, the checks around it, spend and runs."""
    parts = [f'<p class="sentence">{step_sentence(view, entry, names)}</p>']
    if prs:
        parts.append(f'<p class="note">{mark("running", "Change open")} ' +
                     " ".join(link(pr.url, f"PR #{pr.number}", external=True) for pr in prs) +
                     ": it applies once merged.</p>")
    trust = ""
    if entry["kind"] == "human" and entry.get("asks") == "until-trusted" and entry.get("trusted_since"):
        if entry.get("trust_lost"):
            trust = f'<p class="note">{trust_words(entry["trust_lost"])}</p>'
        else:
            stop = (post_form("trust-stop", {"repo": view.repo_name, "process": view.process, "step": entry["id"]},
                              "Stop trusting", form, css="secondary") if form else "")
            trust = (f'<div class="change"><span class="note">Approves itself since {e(entry["trusted_since"])}.</span>'
                     f'{stop}</div>')
    parts.append(section("Settings", settings_fact(view, entry), settings_form(view, entry, form) + trust,
                         opened=True))
    if entry["kind"] == "agent":
        parts.append(section("The skill", f'<code>/{e(entry.get("skill", ""))}</code>', skill_html(view, entry)))
        parts.append(section("What it’s asked", "", prompt_html(view, entry)))
        n_before, n_after = len(entry.get("before") or []), len(entry.get("after") or []),
        checks = " · ".join(x for x in (f"{n_before} before" if n_before else "", f"{n_after} after" if n_after else "")
                            if x) or "none"
        parts.append(section("Checks around it", e(checks), actions_html(view, entry, form)))
        reach, reach_body = access_html(view, entry)
        parts.append(section("Access", e(reach), reach_body))
        cost = spend["cost"]["plan"] + spend["cost"]["billed"]
        parts.append(section("Spend", f"{usd(cost)} in 30 days" if spend["tokens"] else "none in 30 days",
                             facts(_spend_rows(spend, entry, est)) if spend["tokens"]
                             else '<p class="note">No session counted for this step in 30 days.</p>'))
    if entry["kind"] == "human":
        sees = entry.get("sees") or {}
        parts.append(section("What you see", e(f"{sees.get('set_name', 'Quick look')}, {len(sees.get('views', []))} "
                                               "views" + (f", form {sees['form']}" if sees.get("form") else "")),
                             review_html(view, entry, form)))
    if entry["kind"] != "human":
        given = entry.get("inputs") or {}
        missing = [t for t in entry.get("takes") or [] if t not in given]
        fact = (f"needs {', '.join(missing)}" if missing else ", ".join(given) if given else "none")
        parts.append(section("Inputs", e(fact), inputs_html(view, entry, form), opened=bool(missing)))
        parts.append(output_part(view, entry, settings))
    fact, table = step_runs_html(view, entry, settings)
    parts.append(section("Recent runs", e(fact), table))
    if form and not entry.get("group"):
        parts.append(place_html(view, entry, form))
    return f'<div class="panel">{"".join(parts)}</div>'


def _bar(part: float, whole: float) -> str:
    if not whole or not part:
        return '<span class="note">—</span>'
    pct = 100 * part / whole
    return (f'<span class="share"><svg class="bar" viewBox="0 0 100 8" preserveAspectRatio="none" aria-hidden="true">'
            f'<rect class="track" width="100" height="8"/><rect width="{pct:.1f}" height="8"/></svg>'
            f'<span class="pct">{pct:.0f}%</span></span>')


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


def run_url(view: ops.FlowView, run_id: str) -> str:
    return run_url_of(view.repo_name, view.process, run_id)


def run_url_of(repo_name: str, process: str, run_id: str) -> str:
    return "/run?" + urlencode({"repo": repo_name, "process": process, "id": run_id})


def run_state(view: ops.FlowView, run: dict[str, Any]) -> str:
    last = run["steps"][-1] if run["steps"] else None
    kinds = {x["id"]: x["kind"] for x in view.plan}
    if run["result"] is None and last and last["ended"] is None and kinds.get(last["step"]) == "human":
        return mark("paused", "Waiting for you")
    return result_mark(run["result"])


def runs_html(view: ops.FlowView, runs: list[dict[str, Any]], settings: EngineSettings) -> str:
    if not runs:
        return ('<section><h2>Runs</h2><p class="note">No run yet. A run through <code>/factory:run '
                f'{e(view.process)} --task ID</code> records each step exactly: its time, model, tokens and cost.</p>'
                '</section>')
    total_steps = len(view.plan)
    rows = "".join(
        f'<tr><td>{link(run_url(view, r["id"]), r["task"] or r["id"])}</td>'
        f'<td>{when(datetime.fromisoformat(r["started"]), settings)} <span class="note">{since_words(r["started"])}</span></td>'
        f'<td>{run_state(view, r)}</td><td class="num">{len({s["step"] for s in r["steps"]})} of {total_steps}</td>'
        f'<td class="num">{took((datetime.fromisoformat(r["ended"]) - datetime.fromisoformat(r["started"])).total_seconds()) if r["ended"] else "—"}</td>'
        f'<td class="num">{count(r["tokens"])}</td><td class="num">{usd(r["cost"])}</td></tr>' for r in runs[:10])
    head = "".join(f'<th scope="col"{c}>{h}</th>' for h, c in (("Task", ""), ("Started", ""), ("Result", ""),
                                                               ("Steps", ' class="num"'), ("Took", ' class="num"'),
                                                               ("Tokens", ' class="num"'), ("Cost", ' class="num"')))
    return (f'<section><h2>Runs</h2><div class="scroll"><table class="flowt plain-table"><thead><tr>{head}</tr></thead>'
            f'<tbody>{rows}</tbody></table></div></section>')


def run_page(settings: EngineSettings, view: ops.FlowView, run: dict[str, Any], actions_done: list[dict[str, Any]]) -> str:
    by_id = {x["id"]: x for x in view.plan}
    acts: dict[int, list[dict[str, Any]]] = {}
    for a in actions_done:
        acts.setdefault(int(a["seq"]), []).append(a)
    rows = ""
    for s in run["steps"]:
        entry = by_id.get(s["step"], {"id": s["step"], "name": s["step"], "kind": "agent"})
        did = "".join(f'<li>{e(a["phase"])}: {e(a["name"])} · exit {e(a["code"])} · {took(a["seconds"])}</li>'
                      for a in acts.get(int(s["seq"]), []))
        attempt = "" if s["attempt"] == 1 else f' <span class="note">(attempt {s["attempt"]})</span>'
        did_html = f'<ul class="plain">{did}</ul>' if did else ""
        rows += (f'<tr><td class="num n">{s["seq"]}</td><td><strong>{e(entry["name"])}</strong>'
                 f'{attempt}{did_html}</td><td>{face(entry)}</td>'
                 f'<td>{when(datetime.fromisoformat(s["begun"]), settings)}</td><td class="num">{took(s["seconds"])}</td>'
                 f'<td>{e(model_word(s["model"])) if s["model"] else "—"}</td>'
                 f'<td class="num">{count(s["tokens"])}</td><td class="num">{usd(s["cost"])}</td>'
                 f'<td>{result_mark(s["result"])}</td></tr>')
        if s.get("outputs"):
            rows += f'<tr class="out-row"><td></td><td colspan="8">{output_html(run["id"], s)}</td></tr>'
    head = "".join(f'<th scope="col"{c}>{h}</th>' for h, c in (("#", ' class="num"'), ("Step", ""), ("Kind", ""),
                                                               ("Started", ""), ("Took", ' class="num"'), ("Model", ""),
                                                               ("Tokens", ' class="num"'), ("Cost", ' class="num"'),
                                                               ("Result", "")))
    length = (took((datetime.fromisoformat(run["ended"]) - datetime.fromisoformat(run["started"])).total_seconds())
              if run["ended"] else "still running")
    lede = (f'{e(view.name)} for <strong>{e(run["task"] or "no task")}</strong>: {result_mark(run["result"])} '
            f'{"in " + length if run["ended"] else length} · {usd(run["cost"])} '
            f'<span class="note">({e(run["billing"])})</span> · {count(run["tokens"])} tokens.')
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › {link("/projects#" + anchor(view.repo_name), view.repo_name)}'
              f' › {link(flow_url(view.repo_name, view.process), view.name)} › {e(run["task"] or run["id"])}</p>')
    body = (f'<div class="lede">{lede}</div><section><div class="scroll"><table class="flowt"><thead><tr>{head}</tr></thead>'
            f'<tbody>{rows}</tbody></table></div></section>')
    explain = info(f"Run <code>{e(run['id'])}</code>. A step's tokens and cost are its session's turns while the step "
                   "was open. An action's output stays with whoever ran the step; the run keeps its exit code and time. "
                   "Under each step, what it left: its commit (one per step, its files sorted by kind) and the files "
                   "it kept.")
    body = body.replace("</div><section>", f" {explain}</div><section>", 1)
    if run.get("executor") == "engine":  # its agent sessions' output stays on this machine, in the run's log
        body += f'<p>{link("/log?" + urlencode({"run": run["id"]}), "The run’s log")}</p>'
    return layout(f"Run · {run['task'] or run['id']}", "/projects", settings, None, body, crumbs)


def schedule_words(scheduled: list[ops.FlowSchedule], settings: EngineSettings, form: str) -> str:
    """A flow's schedules in the engine: paused (with its note and Resume) or the next run (with Pause)."""
    out = []
    for fs in scheduled:
        s = fs.schedule
        if s.paused:
            act = post_form("resume", {"schedule": s.schedule_id}, "Resume", form) if form else ""
            out.append(f'{mark("paused", "Schedule paused")} <span class="note">{e(s.note)}</span> {act}')
        else:
            nxt = f"next {when(s.next_run, settings)}" if s.next_run else "no next run"
            act = post_form("pause", {"schedule": s.schedule_id}, "Pause", form) if form else ""
            out.append(f'{mark("active", "Scheduled")} <span class="note">{nxt}</span> {act}')
    return "".join(f'<div class="schedule">{x}</div>' for x in out)


def flow_settings_html(view: ops.FlowView, scheduled: list[ops.FlowSchedule], settings: EngineSettings,
                       form: str) -> str:
    """The flow's own settings, closed to one line: when it runs, its limits, where it runs."""
    facts_ = [cron_words(str(t["schedule"])) for t in view.triggers if "schedule" in t]
    if view.engine and view.limits.get("budget_usd"):
        facts_.append(f"cost cap ${float(view.limits['budget_usd']):g}")
    facts_.append("engine or session" if view.engine and view.session else "engine only" if view.engine
                  else "session only")
    body = schedule_words(scheduled, settings, form) + settings_form(view, None, form)
    return (f'<details class="sub flow-settings"><summary><span class="sub-title">Flow settings</span>'
            f'<span class="sub-fact">{e(" · ".join(facts_))}</span></summary><div class="sub-body">{body}</div>'
            '</details>')


def add_url(view: ops.FlowView, stage: str) -> str:
    return "/add-step?" + urlencode({"repo": view.repo_name, "process": view.process, "stage": stage})


def stage_head(view: ops.FlowView, g: int, name: str, form: str) -> str:
    """A stage's name, with renaming it and joining it to the one before (into the draft)."""
    title = f'<h2 class="stage-name">{e(name)}</h2>' if name else ""
    if not form:
        return title
    where = {"repo": view.repo_name, "process": view.process, "step": "", "index": str(g)}
    rename = draft_form({**where, "op": "rename-stage"},
                        f'<div class="setting"><label>Name</label><input type="text" name="name" required '
                        f'value="{e(name)}"></div>', "Rename", form, css="settings inline-form")
    merge = draft_button({**where, "op": "merge-stage"}, "Join the stage before", form) if g > 0 else ""
    tools = (f'<details class="stage-tools"><summary aria-label="Change this stage">{"Edit" if name else "Name this stage"}'
             f'</summary><div class="stage-tools-body">{rename}{merge}</div></details>')
    return f'<div class="stage-head">{title}{tools}</div>'


def draft_bar(view: ops.FlowView, form: str) -> str:
    """The flow's unpublished changes: each in words with undo; review them, then one PR; or discard them."""
    where = {"repo": view.repo_name, "process": view.process}
    if view.draft_error:
        return (f'<section class="draft-bar">{mark("degraded", "Draft out of date")} <span>The draft no longer applies '
                f'to what is merged: {e(view.draft_error)}</span>'
                f'{post_form("draft-discard", where, "Discard the draft", form)}</section>')
    if not view.draft:
        return ""
    shown = ops.change_preview(view, list(view.draft))
    items = "".join(
        f'<li><span>{e(what)}</span> <span class="note">{e(before)} → </span><strong>{e(after)}</strong>'
        f'{post_form("draft-undo", {**where, "index": str(i)}, "Undo", form, css="secondary")}</li>'
        for i, (what, before, after) in enumerate(shown.rows))
    lands = "settings only" if shown.light else "changes what runs: reviewed as code"
    review = confirm_button("draft-publish", where, "Review and open the PR…")
    return (f'<section class="draft-bar"><div class="draft-head"><strong>{plural(len(shown.rows), "change")} not '
            f'published</strong> <span class="note">{e(lands)}</span>{review}'
            f'{post_form("draft-discard", where, "Discard", form, css="secondary")}</div>'
            f'<details class="more"><summary><span class="label">What changes</span></summary>'
            f'<ul class="plain draft-list">{items}</ul></details></section>')


def add_step_page(settings: EngineSettings, view: ops.FlowView, stage: str,
                  choices: list[tuple[str, list[ops.Choice]]], form: str) -> str:
    """Add a step: what it does (grouped as a person looks for it, each with its one line), where, its name."""
    stages = [(str(g), name or f"Stage {g + 1}") for g, (name, ids) in enumerate(view.stages)]
    picked = stage if stage in {v for v, _ in stages} | {"new"} else str(len(stages) - 1)
    def label(c: ops.Choice) -> str:  # a skill by its command, exactly as it is invoked
        return f'<code>/{e(c.ref.split(":", 1)[1])}</code>' if c.ref.startswith("skill:") else e(c.name)

    options = "".join(
        f'<fieldset class="choices"><legend>{e(title)} <span class="note">{len(found)}</span></legend>'
        '<div class="choice-grid">' + "".join(
            f'<label class="choice" title="{e(c.does)}"><input type="radio" name="block" value="{e(c.ref)}" required>'
            f'<span class="choice-name">{label(c)}</span><span class="choice-does">{e(c.does)}</span></label>'
            for c in found) + "</div></fieldset>" for title, found in choices)
    total = sum(len(found) for _, found in choices)
    filter_box = ('<input type="search" class="filter" data-filter="label.choice" placeholder="Filter by name or what it '
                  f'does ({total})" aria-label="Filter the choices" hidden>')
    where_opts = "".join(f'<option value="{e(v)}"{" selected" if v == picked else ""}>{e(w)}</option>' for v, w in stages)
    where_opts += f'<option value="new"{" selected" if picked == "new" else ""}>A new stage after the last</option>'
    after_opts = '<option value="">At the end</option><option value="-">At the start</option>' + "".join(
        f'<option value="{e(i)}">After {e(next((x["name"] for x in view.plan if x["id"] == i), i))}</option>'
        for _, ids in view.stages for i in ids)
    models = '<option value="">Its default (your conversation in a session)</option>' + "".join(
        f'<option value="{e(m)}">{e(m.capitalize())}</option>' for m in view.models)
    details = ('<div class="setting"><label>Stage</label><select name="stage">' + where_opts + '</select></div>'
               '<div class="setting"><label>New stage’s name</label><input type="text" name="new_stage" '
               'placeholder="only for a new stage"></div>'
               '<div class="setting"><label>Where in the stage</label><select name="after">' + after_opts + '</select>'
               '</div><div class="setting"><label>Name</label><input type="text" name="name" placeholder="its own name">'
               '</div><div class="setting"><label>Runs on (an agent)</label><select name="model">' + models +
               '</select></div><div class="setting"><label>Announces (a script)</label><input type="text" '
               'name="announce" placeholder="design.ready"></div>')
    fields = {"repo": view.repo_name, "process": view.process, "step": "", "op": "insert"}
    back = flow_url(view.repo_name, view.process)
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › {link(back, view.name)} › Add a step</p>')
    body = (f'<form method="post" action="/act/draft-add" class="add-step">{hidden({**fields, "form": form})}'
            f'<section><h2>What it does</h2>{filter_box}{options}</section>'
            f'<section><h2>Where it goes</h2><div class="settings">{details}</div></section>'
            '<div class="sticky-submit"><button type="submit">Add to the draft</button>'
            f'{link(back, "Cancel")}<span class="note">Nothing is published until you review the draft.</span></div>'
            '</form>')
    return layout("Add a step", "/projects", settings, None, body, crumbs)


def draft_strip(view: ops.FlowView, form: str, just_added: bool, refused: str = "") -> str:
    """Inside an open panel: what was just added here, or why it wasn't, and the draft's count with Review (the
    panel's one main action), so a change made here is seen here, not only in the bar behind the panel."""
    if not form or not (view.draft or refused):
        return ""
    lines = ""
    if refused:
        lines += f'<p class="strip-line">{mark("failed", "Not added")}<span>{e(refused)}</span></p>'
    if view.draft and just_added:
        shown_last = ops.change_preview(view, [view.draft[-1]]).rows[-1]
        what, before, after = shown_last
        lines += (f'<p class="strip-line">{mark("active", "Added to the draft")}'
                  f'<span>{e(what)}: {e(before)} → <strong>{e(after)}</strong></span></p>')
    head = ""
    if view.draft:
        review = confirm_button("draft-publish", {"repo": view.repo_name, "process": view.process},
                                "Review and open the PR…")
        head = (f'<div class="draft-head"><span>{plural(len(view.draft), "change")} not published</span>'
                f'{review}</div>')
    return f'<div class="draft-strip">{lines}{head}</div>'


def flow_page(settings: EngineSettings, view: ops.FlowView, prs: Read[tuple[PR, ...]] | None, form: str = "",
              notice: str = "", scheduled: list[ops.FlowSchedule] | None = None, just_added: str = "",
              refused: tuple[str, str] | None = None) -> str:
    """The process as its building blocks, stage by stage; a block opens into its panel (a disclosure). Above them
    one sentence and one line of numbers; every explanation behind an ⓘ."""
    spends = {s["id"]: s["spend"] for s in view.spend["steps"]}
    estimates = {s["id"]: s.get("estimate") for s in view.spend["steps"]}
    runs = view.spend.get("runs", [])
    total, outside = view.spend["total"], view.spend["outside"]
    whole = total["cost"]["plan"] + total["cost"]["billed"]
    names = {x["id"]: x["name"] for x in view.plan}
    by_id = {x["id"]: x for x in view.plan}
    stages = [st for st in view.stages if st[1]] or [("", tuple(by_id))]
    numbers = {x["id"]: i for i, x in enumerate(view.plan, 1)}

    def cost_of(i: str) -> float:
        return float(spends[i]["cost"]["plan"] + spends[i]["cost"]["billed"])

    costly = max(view.plan, key=lambda x: cost_of(x["id"]))
    if whole:
        finding = (f"{len(view.plan)} steps, from {e(view.plan[0]['name'])} to {e(view.plan[-1]['name'])}; "
                   f"<strong>{e(costly['name'])}</strong> takes the most, {100 * cost_of(costly['id']) / whole:.0f}% "
                   f"of {usd(whole)} in 30 days.")
    else:
        finding = f"{len(view.plan)} steps, from {e(view.plan[0]['name'])} to {e(view.plan[-1]['name'])}."
    last = f"last run {since_words(runs[0]['started'])}" if runs else "no run yet"
    billed = f" · {usd(total['cost']['billed'])} billed" if total["cost"]["billed"] else ""
    explain = (f"<p><strong>Cost</strong> is what the sessions would cost at API list rates: on your subscription it "
               f"is plan usage, not a bill{'; billed is charged per call' if billed else ''}. A session counts for a "
               "step from the moment its skill starts; a run through <code>/factory:run</code> or the engine records "
               f"each step exactly. {usd(outside['cost']['plan'] + outside['cost']['billed'])} went to turns outside any "
               "step (before a step's skill started, or after /clear).</p><p>Read from "
               f"<code>{e(view.ref)}</code>, what runs use. A change opens a PR in {e(view.repo_name)}; it applies once "
               "you merge it.</p>")
    meta = (f'<div class="meta">{trigger_words(view)} · {count(total["tokens"])} tokens · {total["sessions"]} sessions'
            f'{billed} · {last} {info(explain)}</div>')
    blocks = drawers = ""
    stage_number = {(name, ids): g for g, (name, ids) in enumerate(view.stages)}
    stage_number[stages[0]] = stage_number.get(stages[0], 0)
    for stage, ids in stages:
        cards = ""
        for i in [x for x in ids if x in by_id]:
            entry = by_id[i]
            step_prs = step_open_prs(prs, view.process, i)
            cost = cost_of(i)
            if entry["kind"] == "agent":
                own = entry.get("runs") == "subagent" or not view.session  # in the engine every step is its own session
                sub = e(model_word(entry["model"])) if own else "your conversation"
            elif entry["kind"] == "human":
                sub = ("asks you again (trust lost)" if entry.get("trust_lost") else "approves itself (trusted)"
                       if entry.get("trusted_since") and entry.get("asks") == "until-trusted" else "asks you")
            else:
                sub = e(", ".join(entry.get("commands", [])) or (f"announces {entry['announce']}"
                                                                 if entry.get("announce") else ""))
            share = _bar(cost, whole) if entry["kind"] == "agent" and cost else ""
            flag = f' <span class="pill">{mark("running", "change open")}</span>' if step_prs else ""
            if view.marks.get(i):
                flag += f' <span class="draft-mark">{e(view.marks[i])}</span>'
            cards += (f'<a class="block kind-{e(entry.get("face", entry["kind"]))}" href="#step-{e(i)}">'
                      f'<span class="top"><span class="n">{numbers[i]}</span>{face(entry)}{flag}</span>'
                      f'<strong class="name">{e(entry["name"])}</strong><span class="sub">{sub}</span>'
                      f'<span class="makes">{e(makes_words(view, entry))}</span>'
                      f'<span class="cost">{usd(cost) if cost else ""}{share}</span></a>')
            drawers += drawer(f"step-{i}", f'{numbers[i]} · {face(entry)}', entry["name"],
                              draft_strip(view, form, i == just_added, refused[1] if refused and refused[0] == i else "")
                              + _panel(view, entry, spends[i], estimates.get(i), step_prs, names, form, settings))
        g = stage_number[stage, ids]
        head = stage_head(view, g, stage, form)
        add = (f'<a class="block add-tile" href="{e(add_url(view, str(g)))}"><span class="plus" aria-hidden="true">+</span>'
               f'Add a step{" to " + e(stage) if stage else ""}</a>' if form else "")
        blocks += f'<section class="stage">{head}<div class="blocks">{cards}{add}</div></section>'
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › '
              f'{link("/projects#" + anchor(view.repo_name), view.repo_name)} › {e(view.name)}</p>')
    body = (notice + f'<p class="lede">{finding}</p>{meta}{flow_settings_html(view, scheduled or [], settings, form)}'
            + f'<p class="note hint">Open a block for how it runs, what it costs and what you can change.</p>{blocks}'
            + (f'<p><a class="add-stage" href="{e(add_url(view, "new"))}">+ Add a step in a new stage</a></p>'
               if form else "")
            + runs_html(view, runs, settings) + drawers)
    if form:
        body = draft_bar(view, form) + body
    return layout(view.name, "/projects", settings, None, body, crumbs)


STEPS_EXAMPLE = "design-task, review-design:opus, approve, implement-feature:opus, verify"


def setup_page(settings: EngineSettings, repo_name: str, skills: dict[str, str], form: str,
               values: dict[str, str] | None = None) -> str:
    """Set up a flow from the repo's own skills: pick the order; the next page shows what it makes."""
    v = {"process": "feature-delivery", "name": "Feature delivery", "steps": "", **(values or {})}
    rows = "".join(f'<tr><td class="nowrap"><code>{e(name)}</code></td><td>{e(does)}</td></tr>'
                   for name, does in skills.items())
    rows += ('<tr><td><code>approve</code></td><td>You decide: approve, ask for changes (back to the first step) or '
             'reject.</td></tr><tr><td><code>verify</code></td><td>The repo’s own checks ([verify] in .factory.toml); '
             'a failure goes back to the agent step before it.</td></tr><tr><td><code>open-pr</code></td><td>Pushes the '
             'run’s branch and opens its PR; added at the end when the list leaves it out.</td></tr>')
    fields = (f'<label class="field">Flow id<input type="text" name="process" value="{e(v["process"])}" required '
              f'pattern="[a-z][a-z0-9-]*"></label>'
              f'<label class="field">Name<input type="text" name="name" value="{e(v["name"])}" required></label>'
              f'<label class="field wide">Steps, in order <span class="note">— a skill, or <code>skill:model</code> to '
              f'run it on its own context with that model</span><input type="text" name="steps" '
              f'value="{e(v["steps"])}" placeholder="{e(STEPS_EXAMPLE)}" required></label>')
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › '
              f'{link("/projects#" + anchor(repo_name), repo_name)} › Add a flow</p>')
    body = (f'<p class="lede">A flow is the order {e(repo_name)}’s work goes through, from its own skills. You choose '
            'the steps; the next page shows what it makes, and confirming opens a PR in the repo.</p>'
            f'<section class="card">{post_form("sdlc-init", {"repo": repo_name}, "Preview…", form, fields)}</section>'
            f'<section><h2>What it can use</h2><div class="scroll"><table class="flowt plain-table"><thead><tr>'
            f'<th scope="col">Step</th><th scope="col">What it does</th></tr></thead><tbody>{rows}</tbody></table>'
            '</div></section>')
    return layout("Add a flow", "/projects", settings, None, body, crumbs)


def confirm_setup(settings: EngineSettings, repo_name: str, values: dict[str, str], process: dict[str, Any],
                  form: str) -> str:
    rows = ""
    for i, step in enumerate(process["steps"], 1):
        if step["block"].startswith("skill:"):
            how = (f'Agent, on its own context · {e(model_word(step["model"]))}' if step.get("model")
                   else "Agent, in your conversation")
        elif step["block"] == "factory:approve":
            how = "You decide"
        else:
            how = "Check: the repo’s [verify] commands"
        rows += f'<tr><td class="num n">{i}</td><td><strong>{e(step["id"])}</strong></td><td>{how}</td></tr>'
    body = (f'<p>Set up <strong>{e(values["name"])}</strong> (<code>{e(values["process"])}</code>) in '
            f'<strong>{e(repo_name)}</strong>:</p><div class="scroll"><table class="flowt plain-table"><tbody>{rows}'
            f'</tbody></table></div><p class="note">This opens a PR in {e(repo_name)} with the flow, '
            f'<code>.factory/processes/{e(values["process"])}.json</code>; its steps are the skills as they are. '
            'You merge it.</p>')
    return confirm_page(settings, "Open a PR for this flow?", body, "sdlc-init", {"repo": repo_name, **values},
                        "Open the PR", form, "/setup?" + urlencode({"repo": repo_name, **values}))


def setup_notice(args: dict[str, str]) -> str:
    return notice("running", "PR opened", f"{args.get('repo', '')}: the flow {args.get('process', '')} is opened as "
                  f"{args.get('pr', '')}; it shows here once you merge it.")


def flow_notice(made_url: str, step: str, prs: Read[tuple[PR, ...]] | None, process: str) -> str:
    """After a change: the PR as GitHub lists it now, or the link the change returned while GitHub catches up."""
    found = step_open_prs(prs, process, step)
    if found:
        return notice("running", "PR open", f"{step}: the change is PR #{found[0].number}; it applies once merged.")
    return notice("running", "PR opened", f"{step}: the change is opened as {made_url}; it applies once merged.")


def confirm_flow_change(settings: EngineSettings, view: ops.FlowView, step: str, shown: ops.ChangePreview,
                        fields: dict[str, str], form: str, action: str = "flow-change") -> str:
    """Before and after, what it costs where a model changes, and how the project lands it; then one PR."""
    rows = "".join(f'<tr><th scope="row">{e(what)}</th><td>{e(now)}</td><td><strong>{e(after)}</strong></td></tr>'
                   for what, now, after in shown.rows)
    table = (f'<div class="scroll"><table class="flowt plain-table"><thead><tr><th scope="col"></th>'
             f'<th scope="col">Now</th><th scope="col">After</th></tr></thead><tbody>{rows}</tbody></table></div>')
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
             else f'<p>{mark("paused", "Changes what runs")} {e(view.repo_name)} reviews it as code before it '
                  'lands.</p>')
    body = (f'<p><strong>{e(view.repo_name)} · {e(view.name)}</strong></p>{table}{compare}{trust}{lands}'
            f'<p class="note">This opens one PR that changes only <code>.factory/processes/{e(view.process)}.json'
            '</code>. Runs read the default branch, so the next run uses it once you merge it.</p>')
    back = flow_url(view.repo_name, view.process) + (f"#step-{step}" if step else "")
    title = "Open a PR for this change?" if len(shown.rows) == 1 else f"Open a PR for these {len(shown.rows)} changes?"
    return confirm_page(settings, title, body, action, fields, "Open the PR", form, back)


def skill_page(settings: EngineSettings, view: ops.FlowView, step: str, skill: str, source: str, text: str) -> str:
    """A step's skill as its repo or the factory has it: what it says, escaped, as it is."""
    back = flow_url(view.repo_name, view.process) + f"#step-{step}"
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › {link(back, view.name)} › /{e(skill)}</p>')
    body = (f'<p class="note">From {e(source)}, as {e(view.ref)} has it. A change to it is a change to the skill, '
            f'made in its repo.</p><pre class="text">{e(text)}</pre>')
    return layout(f"/{skill}", "/projects", settings, None, body, crumbs)


# What scripts add where they run: Esc closes an open panel, and focus moves into it and back. Every page works
# without it (panels open and close through the URL); it is served from the desk itself, so the CSP allows it.
SCRIPT = r"""document.addEventListener("keydown", (ev) => {
  const open = location.hash.length > 1 && document.querySelector(location.hash + ".drawer");
  if (ev.key === "Escape" && open) {
    const id = location.hash.slice(1);
    location.hash = "";
    document.querySelector(`a.block[href="#${id}"]`)?.focus();
  }
});
// a change being made says so, and can't be sent twice (a second click would, say, open a second PR)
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
document.querySelectorAll("input.filter[data-filter]").forEach((box) => {
  box.hidden = false;
  box.addEventListener("input", () => {
    const words = box.value.toLowerCase().split(/\s+/).filter(Boolean);
    document.querySelectorAll(box.dataset.filter).forEach((el) => {
      const text = el.textContent.toLowerCase() + " " + (el.title || "").toLowerCase();
      el.hidden = !words.every((w) => text.includes(w)) && !el.querySelector("input:checked");
    });
  });
});
window.addEventListener("hashchange", () => {
  const open = location.hash.length > 1 && document.querySelector(location.hash + ".drawer");
  if (open) open.querySelector(".close")?.focus({preventScroll: true});
});
"""


# ---- costs ---------------------------------------------------------------------------------------------------------

METER_KEYS = {"within": "done", "approaching": "paused", "near": "degraded", "over": "failed"}


def day_chart(by_day: list[tuple[str, float]]) -> str:
    """Spend per day as bars on one scale (SVG: no inline style under the desk's CSP), the top value labelled."""
    if not by_day:
        return ""
    top = max(v for _, v in by_day) or 1.0
    w, h, gap = 720, 120, 2
    bar = (w - gap * (len(by_day) - 1)) / len(by_day)
    rects = "".join(
        f'<rect x="{i * (bar + gap):.1f}" y="{h - max(v / top * h, 1 if v else 0):.1f}" width="{bar:.1f}" '
        f'height="{max(v / top * h, 1 if v else 0):.1f}"><title>{e(d)}: {usd(v)}</title></rect>'
        for i, (d, v) in enumerate(by_day))
    first, last = by_day[0][0], by_day[-1][0]
    return (f'<figure class="days"><svg viewBox="0 0 {w} {h}" preserveAspectRatio="none" role="img" '
            f'aria-label="Spend per day, {e(first)} to {e(last)}, the most {usd(top)}">{rects}</svg>'
            f'<figcaption><span>{e(first[5:])}</span><span>most in a day: {usd(top)}</span>'
            f'<span>{e(last[5:])}</span></figcaption></figure>')


def costs_table(title: str, rows: list[tuple[str, dict[str, Any]]], whole: float, label: str) -> str:
    if not rows:
        return ""
    body = "".join(
        f'<tr><td>{e(name)}</td><td class="num">{usd(t["cost"])}</td><td>{_bar(t["cost"], whole)}</td>'
        f'<td class="num">{count(t["tokens"])}</td><td class="num">{t["sessions"]}</td></tr>' for name, t in rows)
    head = "".join(f'<th scope="col"{c}>{h}</th>' for h, c in ((label, ""), ("Cost", ' class="num"'), ("Share", ""),
                                                               ("Tokens", ' class="num"'), ("Sessions", ' class="num"')))
    return (f'<section><h2>{e(title)}</h2><div class="scroll"><table class="flowt plain-table"><thead><tr>{head}</tr>'
            f'</thead><tbody>{body}</tbody></table></div></section>')


def costs_page(settings: EngineSettings, view: ops.CostsView) -> str:
    total = view.total
    whole = float(total["cost"])
    top = view.by_department[0] if view.by_department else None
    if whole and top:
        finding = (f"Over the last {view.days} days agents used <strong>{usd(whole)}</strong> across "
                   f"{total['sessions']} sessions; <strong>{e(top[0])}</strong> took the most, "
                   f"{100 * float(top[1]['cost']) / whole:.0f}%.")
    else:
        finding = f"No agent spend in the last {view.days} days."
    models = view.by_model[0][0] if view.by_model else "—"
    stats = "".join(f'<div class="stat"><div class="label">{label}</div><div class="value">{value}</div>'
                    f'<div class="note">{sub}</div></div>' for label, value, sub in (
        (f"Last {view.days} days", usd(whole), "at API list rates"),
        ("Today", usd(view.today), ""),
        ("Tokens", count(int(total["tokens"])), f'cache read {100 * float(total["cache_hit"] or 0):.0f}% of the prompt'),
        ("Most used model", e(model_word(models)), ""),
    ))
    meters = ""
    if view.meters:
        rows = "".join(
            f'<li>{mark(METER_KEYS.get(m["state"], "unknown"), m["word"])} <strong>{e(m["label"])}</strong> '
            f'<span class="note">{e(m["window"])}: {e(m["used"])} of {e(m["limit"])}'
            f'{" · stops runs" if m["hard"] else ""}</span>{_bar(min(m["pct"], 100), 100)}</li>' for m in view.meters)
        meters = f'<section><h2>Budgets</h2><ul class="plain meters">{rows}</ul></section>'
    else:
        meters = ('<section><h2>Budgets</h2><p class="note">No budgets set. They live in <code>[[budgets]]</code> '
                  'of a repo\'s .factory.toml or the user file (factory cost budgets).</p></section>')
    body = (f'<div class="lede">{finding}</div><div class="stats">{stats}</div>'
            f'<section><h2>Per day</h2>{day_chart(view.by_day)}</section>' + meters
            + costs_table("By department", view.by_department, whole, "Department")
            + costs_table("By project", view.by_project, whole, "Project")
            + costs_table("By model", [(model_word(n), t) for n, t in view.by_model], whole, "Model")
            + costs_table("Top tasks", view.by_task, whole, "Task")
            )
    explain = info("Every agent session on this machine, priced at API list rates (on a subscription that is plan "
                   "usage, not a bill), attributed to departments by the org model. The same numbers as "
                   "<code>factory cost</code>.")
    body = body.replace('</div><div class="stats">', f' {explain}</div><div class="stats">', 1)
    return layout("Costs", "/costs", settings, None, body)


def text_page(settings: EngineSettings, title: str, back: str, text: str, note: str = "") -> str:
    """A run's log: the file's text, escaped, as it is."""
    body = (f'<p>{link(back, "Back to the run")}</p>' + (f'<p class="note">{e(note)}</p>' if note else "")
            + f'<pre class="text">{e(text)}</pre>')
    return layout(title, "", settings, None, body)


def message_page(settings: EngineSettings, title: str, text: str) -> str:
    return layout(title, "", settings, None, f"<p>{e(text)}</p>")


def error_page(settings: EngineSettings, what: str, reason: str, back: str = "/") -> str:
    """An action that did not happen, and why (never a traceback)."""
    body = (f'<p class="alert">{mark("failed", "Not done")} {e(reason)}</p>'
            f'<p>{link(back, "Back")}</p>')
    return layout(what, "", settings, None, body)


# ---- what an action changed (read back after the redirect, never echoed from the form) ---------------------------

def spend_notice(settings: EngineSettings) -> str:
    if settings.unattended:
        return notice("active", "On", "Unattended agent runs are on: flows may start agent sessions.")
    return notice("paused", "Off", "Unattended agent runs are off: no flow starts a new agent session.")


def repo_notice(done: str, args: dict[str, str], settings: EngineSettings, live: Live) -> str:
    snap = live.snap
    if done == "add-repo":
        repo = next((r for r in snap.repos if r.name == args.get("repo")), None) if snap else None
        if repo is None:
            return notice("unknown", "Unknown", "The repo could not be read back from the engine.")
        return notice("done", "Added", f"{repo.name} is one of the engine's repos; its flows' new schedules are "
                                       "paused until each flow has run once by hand.")
    entry = args.get("entry", "")
    if any(install.same_repo(entry, r) for r in settings.repos):
        return notice("unknown", "Still there", f"{entry} is still one of the engine's repos.")
    name = args.get("repo", "")
    left = [r for r in runlog.open_runs() if r.project == name]
    runs = f" {len(left)} of its runs are still open: they finish, nothing new starts." if left else ""
    return notice("done", "Removed", f"{entry} is no longer one of the engine's repos; its schedules are deleted.{runs}")


# ---- confirm pages -----------------------------------------------------------------------------------------------

def confirm_page(settings: EngineSettings, title: str, body: str, action: str, fields: dict[str, str], label: str,
                 form: str, back: str) -> str:
    busy = "Opening the PR…" if label == "Open the PR" else ""
    go = post_form(action, {**fields, "confirmed": "yes"}, label, form, busy=busy)
    return layout(title, "", settings, None, f'<section class="card confirm">{body}'
                                             f'{actions(go, link(back, "Cancel"))}</section>')


def confirm_spend_on(settings: EngineSettings, form: str) -> str:
    body = ("<p>Flows may then start agent sessions on every project, on their schedules and on events: this spends "
            "money.</p>")
    return confirm_page(settings, "Turn unattended agent runs on?", body, "spend-on", {}, "Turn on", form, "/")


def confirm_flow_run(settings: EngineSettings, repo_name: str, process: str, form: str) -> str:
    body = (f"<p>Run the flow <strong>{e(repo_name)} · {e(process)}</strong> now in the engine, past its schedule's "
            "pause. Its agent steps start sessions: this spends money.</p>")
    if not settings.unattended:
        body += (f'<p class="alert">{mark("paused", "Spend switch off")} The run would stop at once, before it starts '
                 "a session. Turn the spend switch on first to have it work.</p>")
    return confirm_page(settings, f"Run {repo_name} · {process} now?", body, "flow-run",
                        {"repo": repo_name, "process": process}, "Run now", form, flow_url(repo_name, process))


def confirm_remove_repo(settings: EngineSettings, live: Live, entry: str, form: str) -> str:
    snap = live.snap
    if snap is None:
        body = (f'<p class="alert">{mark("unknown")} The engine\'s state could not be read ({e(live.error)}), so '
                "the schedules this would delete and the runs still open can't be listed. Try again when it "
                "answers.</p>")
        return layout(f"Remove {entry}?", "", settings, live, body + f'<p>{link("/projects", "Back")}</p>')
    repo = next((r for r in snap.repos if r.entry == entry), None)
    name = repo.name if repo else Path(entry).name
    gone = [s for s in snap.schedules if s.repo_name == name]
    open_ = [r for r in runlog.open_runs() if r.project == name]
    scheds = "".join(f"<li><code>{e(s.schedule_id)}</code></li>" for s in gone) or "<li>none</li>"
    runs = "".join(f"<li>{e(r.process)} · {e(r.task or r.id)}</li>" for r in open_) or "<li>none</li>"
    body = (f"<p>Remove <code>{e(entry)}</code> from the engine's repos. Its checkout and its history stay as they "
            f'are.</p><h3>Schedules that will be deleted</h3><ul class="plain">{scheds}</ul>'
            f'<h3>Runs still open</h3><p class="note">They finish; nothing new starts.</p><ul class="plain">{runs}</ul>')
    return confirm_page(settings, f"Remove {name}?", body, "remove-repo", {"entry": entry, "repo": name},
                        "Remove the repo", form, "/projects")


def confirm_deploy(settings: EngineSettings, plan: ops.DeployPlan, form: str) -> str:
    body = (f"<p>Deploy <code>{e(plan.source)}</code> at <code>{e(short(plan.head))}</code> "
            f"(branch {e(plan.branch or 'detached')}) over build <code>{e(plan.build or 'none')}</code> from "
            f"<code>{e(short(plan.commit))}</code>.</p><p>This runs <code>factory engine upgrade</code> in that "
            "checkout: a new build and its worker, new runs go to it, drained builds are retired. The desk restarts "
            "on the new build, so a page may not load for a few seconds. Open runs finish on the build they "
            "started on.</p>")
    return confirm_page(settings, "Deploy the source checkout?", body, "deploy", {}, "Deploy", form, "/engine")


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
    text = run.log[-TEXT_CHARS:]
    cut = f'<p class="note">The last {TEXT_CHARS // 1024} K characters.</p>' if len(run.log) > TEXT_CHARS else ""
    body = (f'<section class="card">{facts(rows)}{note}</section>{cut}<pre class="text">{e(text)}</pre>'
            f'<p>{link("/engine", "Back to the engine")}</p>')
    return layout(f"Deploy {run.deploy_id}", "", settings, None, body)


STYLE: str = status.CSS + """
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 var(--sans)}
a{color:var(--ink)}
code{font:13px ui-monospace,SFMono-Regular,Menlo,monospace;overflow-wrap:anywhere}
.wrap{max-width:1100px;margin:0 auto;padding:12px 16px}
header.top{border-bottom:1px solid var(--border);background:var(--card)}
header.top .wrap{display:flex;flex-wrap:wrap;align-items:center;gap:8px 20px}
.brand{font-family:var(--serif);font-size:20px;font-weight:600;color:var(--fg);text-decoration:none}
header.top nav{display:flex;flex-wrap:wrap;gap:4px}
header.top nav a{display:inline-flex;align-items:center;min-height:44px;padding:0 12px;border-radius:8px;color:var(--fg);
text-decoration:none}
header.top nav a[aria-current=page]{background:var(--fg);color:var(--bg);font-weight:600}
.health{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;margin-left:auto;font-size:14px;color:var(--muted)}
h1{font-family:var(--serif);font-size:26px;font-weight:600;margin:20px 0 8px}
h2{font-size:17px;margin:0 0 8px;display:flex;flex-wrap:wrap;align-items:center;gap:8px}
section{margin:22px 0}
.card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:14px 16px}
.alert{border:1px solid var(--border);border-radius:12px;padding:10px 14px;background:var(--card)}
.note{color:var(--muted);font-size:13px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px}
.grid .card{margin:0}
dl.facts{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0}
dl.facts dt{color:var(--muted);font-size:13px;padding-top:2px}
dl.facts dd{margin:0;min-width:0;overflow-wrap:anywhere}
ul.plain{list-style:none;padding:0;margin:4px 0}
ul.plain li{padding:4px 0}
ul.needs li{padding:10px 0;border-bottom:1px solid var(--border)}
ul.runs{list-style:none;padding:0;margin:0}
ul.runs li{display:grid;gap:3px;padding:10px 0;border-bottom:1px solid var(--border)}
.row{display:flex;flex-wrap:wrap;align-items:center;gap:4px 10px}
.links{display:flex;flex-wrap:wrap;gap:14px;font-size:13px}
.summary{white-space:pre-wrap;overflow-wrap:anywhere}
.scroll{overflow-x:auto;margin-top:12px}
table{width:100%;border-collapse:collapse;font-size:14px}
th{text-align:left;font-size:12px;font-weight:600;color:var(--muted);border-bottom:1px solid var(--border);padding:6px 8px}
td{border-bottom:1px solid var(--border);padding:8px;vertical-align:top}
h3{font-size:14px;margin:14px 0 4px}
.notice{border:1px solid var(--border);border-left:4px solid var(--ink);border-radius:12px;padding:10px 14px;
background:var(--card)}
.actions{display:flex;flex-wrap:wrap;align-items:flex-end;gap:10px 14px;margin-top:12px}
form.act{display:flex;flex-wrap:wrap;align-items:flex-end;gap:8px;margin:0}
.field{display:grid;gap:4px;font-size:13px;color:var(--muted)}
.field.wide{flex:1 1 100%}
.field.wide input{width:100%}
table.plain-table{min-width:0}
td.nowrap code{white-space:nowrap;overflow-wrap:normal}
input[type=text]{font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--border);border-radius:8px;
min-height:44px;padding:0 10px;min-width:min(320px,100%)}
button{font:inherit;font-weight:600;color:var(--bg);background:var(--fg);border:0;border-radius:8px;min-height:44px;
padding:0 16px;cursor:pointer}
.actions a{display:inline-flex;align-items:center;min-height:44px}
.crumbs{font-size:13px;color:var(--muted);margin:18px 0 -14px}
figure.days{margin:8px 0 0}
figure.days svg{width:100%;height:120px;display:block}
figure.days rect{fill:var(--ink)}
figure.days figcaption{display:flex;justify-content:space-between;font-size:12px;color:var(--muted)}
ul.meters li{display:grid;gap:2px;padding:6px 0}
div.schedule{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:-8px 0 14px;font-size:14px}
div.schedule form.act{margin:0}
div.meta{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px;color:var(--muted);font-size:14px;margin:-4px 0 18px}
.hint{margin:0 0 6px}
section.stage{margin:14px 0}
.blocks{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px}
h2.stage-name{font-size:12px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;
margin:0 0 6px}
a.block{display:grid;gap:3px;padding:12px 14px;min-height:44px;background:var(--card);border:1px solid var(--border);
border-radius:12px;color:var(--fg);text-decoration:none}
a.block:hover,a.block:focus-visible{border-color:var(--ink);background:var(--track)}
a.block .name{font-size:15px}
a.block .sub{font-size:13px;color:var(--muted);overflow-wrap:anywhere}
a.block .makes{font-size:12px;border:1px solid var(--border);border-radius:999px;padding:1px 8px;justify-self:start;
overflow-wrap:anywhere}
.output{display:grid;gap:6px}.output p{margin:0}.output details summary{cursor:pointer;font-size:13px}
.artifact{display:inline-flex;gap:4px;align-items:baseline;border:1px solid var(--fg);border-radius:8px;padding:3px 9px;
font-size:13px;text-decoration:none;color:var(--fg);margin:0 6px 6px 0}
tr.out-row td{border-top:0;padding-top:0}
a.block .cost{display:flex;align-items:center;gap:8px;font-variant-numeric:tabular-nums;font-size:13px}
a.block.kind-production{border-color:var(--danger)}
a.block .top{display:flex;align-items:center;gap:8px}
.drawer{position:fixed;inset:0;z-index:50;visibility:hidden;pointer-events:none}
.drawer:target{visibility:visible;pointer-events:auto}
.drawer .scrim{position:absolute;inset:0;background:rgb(0 0 0 / .28);opacity:0;transition:opacity .18s}
.drawer:target .scrim{opacity:1}
.drawer-panel{position:absolute;top:0;right:0;bottom:0;width:min(640px,100vw);box-sizing:border-box;overflow:auto;
background:var(--bg);border-left:1px solid var(--border);box-shadow:-12px 0 32px rgb(0 0 0 / .14);
padding:0 22px 28px;transform:translateX(100%);transition:transform .2s ease-out}
.drawer:target .drawer-panel{transform:none}
.drawer-head{position:sticky;top:0;z-index:1;background:var(--bg);padding:16px 0 10px;border-bottom:1px solid var(--border);
display:grid;grid-template-columns:1fr auto;align-items:center;gap:2px 12px}
.drawer-head h2{grid-column:1;margin:0;font-family:var(--serif);font-size:22px}
.drawer-head .kicker{font-size:13px;color:var(--muted);display:flex;gap:6px;align-items:center}
.drawer-head .close{grid-column:2;grid-row:1/3;display:inline-flex;align-items:center;justify-content:center;
min-width:44px;min-height:44px;font-size:26px;color:var(--fg);text-decoration:none;border-radius:22px}
.drawer-head .close:hover{background:var(--track)}
.panel dl.facts{font-size:13px;margin-top:10px}
.panel .sentence{font-size:15px;margin:14px 0 6px}
.panel h3{font-size:13px;margin:12px 0 4px}
ul.tool-groups li{padding:4px 0}
ul.tool-groups .label,details.more .label{font-size:13px;font-weight:600}
details.more>summary{cursor:pointer;min-height:32px;display:flex;align-items:center;gap:6px;list-style:none}
details.more>summary::-webkit-details-marker{display:none}
details.more>summary::before{content:"▸";color:var(--muted);width:1em}
details.more[open]>summary::before{content:"▾"}
@media (prefers-reduced-motion:reduce){.drawer .scrim,.drawer-panel{transition:none}}
details.sub{border-top:1px solid var(--border)}
details.sub>summary{list-style:none;cursor:pointer;display:flex;align-items:baseline;justify-content:space-between;
gap:12px;padding:10px 0;min-height:44px;box-sizing:border-box}
details.sub>summary::-webkit-details-marker{display:none}
details.sub>summary .sub-title{font-weight:600;font-size:14px}
details.sub>summary .sub-title::before{content:"▸";display:inline-block;width:1.1em;color:var(--muted)}
details.sub[open]>summary .sub-title::before{content:"▾"}
details.sub>summary .sub-fact{font-size:13px;color:var(--muted);text-align:right;overflow-wrap:anywhere}
details.sub>.sub-body{padding:0 0 14px 1.1em;font-size:14px}
details.flow-settings{margin:-6px 0 18px;border-bottom:1px solid var(--border)}
form.settings,div.settings{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px 20px;
margin:2px 0 4px}
.setting{display:flex;flex-direction:column;gap:4px;min-width:0}
.setting.wide{grid-column:1/-1}
.setting.submit{flex-direction:row;flex-wrap:wrap;align-items:center;gap:10px}
.setting>label,.setting>.label{font-size:13px;color:var(--muted)}
.setting select,.setting input[type=text],.setting textarea{width:100%;box-sizing:border-box}
.setting input,.setting textarea{font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--border);
border-radius:8px;min-height:44px;padding:0 10px}
.setting textarea{padding:8px 10px;min-height:56px;resize:vertical;max-width:760px}
.with-unit{display:inline-flex;align-items:center;gap:6px}
.with-unit input{width:110px}
.unit{font-size:13px;color:var(--muted)}
.src{margin-left:6px;font-size:11px;color:var(--muted);border:1px solid var(--border);border-radius:9px;padding:0 6px}
.help{font-size:12px;color:var(--muted);max-width:60ch}
ul.actions-list li{display:grid;grid-template-columns:auto 1fr auto;gap:2px 10px;align-items:baseline;
padding:8px 0;border-bottom:1px solid var(--border)}
ul.actions-list .phase{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
ul.actions-list code,ul.actions-list .note{grid-column:2}
ul.actions-list form{grid-column:3;grid-row:1}
details.add{margin-top:10px}
a.block.add-tile{border-style:dashed;color:var(--ink);align-content:center;justify-items:start;background:transparent}
a.block.add-tile .plus{font-size:22px;line-height:1}
a.add-stage{display:inline-flex;align-items:center;min-height:44px}
.draft-mark{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--ink);
border:1px solid var(--ink);border-radius:9px;padding:0 6px}
.draft-strip{margin:12px 0 4px;padding:10px 12px;border:1px solid var(--ink);border-radius:10px;background:var(--card)}
.draft-strip p{margin:0 0 6px}
.draft-strip form.act{margin:0}
section.draft-bar{position:sticky;top:0;z-index:20;background:var(--card);border:1px solid var(--ink);border-radius:12px;
padding:10px 14px;margin:0 0 16px}
.draft-head{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px}
.draft-head form.act,.draft-list form.act{margin:0}
ul.draft-list li{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px;padding:4px 0;border-bottom:1px solid var(--border)}
ul.draft-list li form{margin-left:auto}
.stage-head{display:flex;align-items:baseline;gap:10px}
details.stage-tools>summary{cursor:pointer;font-size:12px;color:var(--ink);list-style:none;min-height:28px;display:flex;
align-items:center}
details.stage-tools>summary::-webkit-details-marker{display:none}
details.stage-tools[open]{flex:1}
.stage-tools-body{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:end;margin:6px 0}
form.inline-form{grid-template-columns:repeat(auto-fill,minmax(200px,1fr));margin:8px 0}
.danger-zone{margin-top:12px;padding-top:10px;border-top:1px solid var(--border)}
form.add-step fieldset.choices{border:0;padding:0;margin:0 0 14px}
form.add-step legend{font-size:12px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;
margin-bottom:6px}
.choice-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:8px}
label.choice{display:grid;grid-template-columns:auto 1fr;gap:2px 10px;align-items:start;padding:10px 12px;
border:1px solid var(--border);border-radius:10px;cursor:pointer;background:var(--card);min-height:44px;
box-sizing:border-box}
label.choice[hidden]{display:none}
input.filter{font:inherit;width:100%;max-width:520px;min-height:44px;padding:0 12px;margin:0 0 12px;box-sizing:border-box;
border:1px solid var(--border);border-radius:8px;background:var(--bg);color:var(--fg)}
.sticky-submit{position:sticky;bottom:0;display:flex;flex-wrap:wrap;align-items:center;gap:12px;padding:12px 0;
background:var(--bg);border-top:1px solid var(--border)}
label.choice:has(input:checked){border-color:var(--ink)}
label.choice input{margin-top:4px;grid-row:1/3}
.choice-name{font-weight:600}
.choice-does{font-size:13px;color:var(--muted);grid-column:2;display:-webkit-box;-webkit-line-clamp:2;
-webkit-box-orient:vertical;overflow:hidden}
details.add>summary{cursor:pointer;color:var(--ink);font-size:14px;min-height:44px;display:flex;align-items:center}
ul.chips{list-style:none;padding:0;margin:4px 0 10px;display:flex;flex-wrap:wrap;gap:6px}
ul.chips li code{font-size:12px;border:1px solid var(--border);border-radius:6px;padding:2px 6px;display:inline-block}
pre.text.small{font-size:12px;padding:8px 10px;margin:4px 0}
.panel .change{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:10px}
.panel .change .label{font-size:13px;color:var(--muted)}
.pill{font-size:12px}
details.info{display:inline-block;position:relative}
details.info>summary{list-style:none;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;
min-width:28px;min-height:28px;border-radius:14px;color:var(--ink)}
details.info>summary::-webkit-details-marker{display:none}
details.info[open]>.info-body{position:absolute;z-index:5;left:0;top:30px;width:min(520px,80vw);background:var(--card);
border:1px solid var(--border);border-radius:10px;padding:10px 14px;font-size:13px;color:var(--fg);
box-shadow:0 6px 24px rgb(0 0 0 / .12)}
.inbox h2 .count{font-size:13px;font-weight:600;border:1px solid var(--border);border-radius:10px;padding:0 8px}
.inbox .calm{color:var(--muted)}
.inbox li{display:grid;gap:4px}
div.lede,.lede{font-family:var(--serif);font-size:19px;line-height:1.45;max-width:62ch;margin:4px 0 18px}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));border-top:1px solid var(--border);
border-bottom:1px solid var(--border)}
.stat{padding:12px 16px 12px 0}
.stat+.stat{padding-left:16px;border-left:1px solid var(--border)}
.stat .label{font-size:12px;color:var(--muted)}
.stat .value{font-family:var(--serif);font-size:26px;font-variant-numeric:tabular-nums;line-height:1.2}
.stage-name{font-size:12px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;margin:0 0 6px}
.n{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}
.face{font-size:13px;font-weight:600;white-space:nowrap}
.face-agent{color:var(--ink)}.face-gate{color:var(--warn)}.face-production{color:var(--danger)}
.face-script,.face-event{color:var(--muted)}
table.flowt{font-size:14px;min-width:980px}
table.flowt th,table.flowt td{padding:10px 10px 10px 0;vertical-align:top}
table.flowt td.num,table.flowt th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
table.flowt td.n{padding-right:12px;padding-top:12px}
.share{display:inline-flex;align-items:center;gap:6px}
svg.bar{width:90px;height:8px;display:block}
svg.bar rect{fill:var(--ink)}
svg.bar rect.track{fill:var(--track)}
.pct{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums;min-width:30px}
form.inline{display:flex;flex-wrap:nowrap;align-items:center;gap:6px;margin:0}
form.inline select{min-height:36px}
button.secondary{background:transparent;color:var(--ink);border:1px solid var(--ink);font-weight:600}
button[aria-busy="true"]{cursor:progress;opacity:.75}
button[aria-busy="true"]::before{content:"";display:inline-block;width:.8em;height:.8em;margin-right:.45em;
vertical-align:-.1em;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;
animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){button[aria-busy="true"]::before{animation:none;border-right-color:currentColor}}
button.secondary:disabled{color:var(--muted);border-color:var(--border);cursor:default}
button.danger{background:transparent;color:var(--danger);border:1px solid var(--danger);font-weight:600}
.place-row{gap:8px}
form.move-to{display:inline-flex;gap:6px;align-items:center;margin:0}
form.move-to select{min-height:44px}
.strip-line{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 8px}
button.quiet{background:transparent;color:var(--ink);border:1px solid var(--border);min-height:36px;padding:0 10px;
font-weight:500}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
select{font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--border);border-radius:8px;
min-height:44px;padding:0 10px}
pre.text{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;
background:var(--card);border:1px solid var(--border);border-radius:8px;padding:12px}
pre.text.brief{max-height:60vh;overflow:auto}
section.view h3{margin:0 0 6px}
label.check{display:flex;gap:8px;align-items:center;min-height:44px}
label.check input{width:20px;height:20px}
fieldset.boxes,fieldset.setting{border:1px solid var(--border);border-radius:8px;padding:8px 12px;margin:8px 0}
form.decide .actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
@media (max-width:640px){
form.settings,div.settings{grid-template-columns:1fr}
ul.actions-list li{grid-template-columns:1fr}
ul.actions-list code,ul.actions-list .note,ul.actions-list form{grid-column:1;grid-row:auto}
.health{margin-left:0}
dl.facts{grid-template-columns:1fr;gap:0}
dl.facts dd{margin-bottom:8px}
.stats{grid-template-columns:1fr 1fr}
.stat,.stat+.stat{padding:10px 8px 10px 0;border-left:0}
.lede{font-size:17px}
table.flowt{min-width:0}
table.flowt thead{display:none}
table.flowt tr{display:block;padding:10px 0;border-bottom:1px solid var(--border)}
table.flowt td,table.flowt th{display:block;border:0;padding:2px 0;text-align:left}
table.flowt td.num{text-align:left}
table.flowt td.n{display:none}
table.flowt td[data-label]::before{content:attr(data-label) ": ";color:var(--muted);font-size:12px}
}
p.finding{font-family:var(--serif);font-size:18px;max-width:72ch;margin:6px 0 14px}
.mini{display:inline-flex;gap:3px;align-items:center;font-size:12px;white-space:nowrap}
.mini .ms{display:inline-grid;place-items:center;min-width:22px;height:22px;padding:0 4px;border:1px solid var(--border);
border-radius:999px;color:var(--fg)}
.mini .ms.gate{border-radius:5px;border:2px solid var(--ink);color:var(--ink)}
.mini .ms[data-state=failed]{border:2px solid var(--danger);color:var(--danger);font-weight:700}
.mini .ms[data-state=running],.mini .ms[data-state=queued]{border-color:var(--ink);color:var(--ink)}
.mini .ms[data-state=skipped],.mini .ms[data-state=cancelled]{border-style:dashed;color:var(--muted)}
table.pipes td{vertical-align:middle}
td.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.chosen{display:inline-flex;align-items:center;min-height:36px;padding:0 10px;border:2px solid var(--fg);border-radius:8px}
.pgraph{display:flex;align-items:flex-start;min-width:max-content;padding:4px 0 8px}
.pstage{display:grid;gap:8px;width:220px}
.pstage h3{margin:0;font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted)}
.pstage.pgate{width:170px}
.pstage.pgate h3{color:var(--ink)}
.pstage.pgate h3::before{content:"◆ "}
.pconn{align-self:center;padding:0 8px;color:var(--muted);font-size:18px}
.pjob{display:grid;gap:2px;min-width:0;padding:8px 10px;background:var(--card);border:1px solid var(--border);
border-radius:10px}
.pjob[data-state=skipped],.pjob[data-state=cancelled]{border-style:dashed}
.pjob[data-state=failed]{border:2px solid var(--danger)}
.pgate .pjob{border:2px solid var(--ink)}
.pname{font-size:14px;font-weight:600;overflow-wrap:anywhere}
.timeline{display:grid;gap:6px}
.trow{display:grid;grid-template-columns:minmax(90px,220px) 1fr 76px;gap:10px;align-items:center;font-size:13px}
.trow .tname{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.trow svg{display:block;width:100%;height:14px}
.trow .track{fill:var(--track)}
.trow .run{fill:var(--fg);opacity:.75}
.trow .wait{stroke:var(--warn);stroke-width:3;stroke-dasharray:6 5}
.trow .num{text-align:right;font-variant-numeric:tabular-nums}
"""

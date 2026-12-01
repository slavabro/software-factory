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
from engine.activities.flows import PAUSE_AFTER_FAILURES
from engine.desk.repos import CI, PR, Read, RepoGitHub
from engine.factory import install, status
from engine.settings import NAMESPACE, EngineSettings

RECENT = 10  # finished runs on the overview (each costs a result read)
RECENT_RUNS = 20  # on the runs page
TEAM_RUNS = 10  # on a team's page
SUMMARY_CHARS = 400  # in a list; a team's own page shows the whole summary
TEXT_CHARS = 512 * 1024  # a deploy's log shows its last this many characters
NAV = (("/", "Overview"), ("/projects", "Projects"), ("/runs", "Runs"), ("/costs", "Costs"), ("/engine", "Engine"))
REASON_WORDS = {
    "schedule": "its schedule", "manual": "hand", "ci_red": "red CI", "deploy_failed": "a failed deploy",
    "incident": "an incident", "merged": "a merge", "decision": "a decision",
}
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
    team_runs: dict[str, tuple[ops.RunView, ...]] = field(default_factory=dict)  # team ID → its latest finished runs
    team_runs_errors: dict[str, str] = field(default_factory=dict)  # team ID → why its runs could not be read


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
    """A team's cron in words where it is a plain daily or weekly time (`Mondays 06:00`), else the cron itself."""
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


def history_url(settings: EngineSettings, run: ops.RunView) -> str:
    return ui_url(settings, "workflows", run.workflow_id, run.run_id, "history")


def team_url(workflow_id: str) -> str:
    return "/team?" + urlencode({"id": workflow_id})


def link(href: str, text: str, external: bool = False) -> str:
    return f'<a href="{e(href)}">{e(text)}{" ↗" if external else ""}</a>'


def short(commit: str | None) -> str:
    return commit[:12] if commit else "unknown"


def facts(rows: Iterable[tuple[str, str]]) -> str:
    """A definition list; the values are HTML already escaped by the caller."""
    return '<dl class="facts">' + "".join(f"<dt>{e(k)}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"


def reasons(run: ops.RunView) -> str:
    if run.reasons:
        return "woken by " + ", ".join(e(REASON_WORDS.get(r, r)) for r in run.reasons)
    return "running" if run.status == "running" else "who woke it is not recorded"


# ---- engine health ------------------------------------------------------------------------------------------------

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


def run_mark(run: ops.RunView) -> str:
    key, word = run.state
    return mark(key, word)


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


def schedule_mark(team: ops.TeamView) -> str:
    s = team.scheduled
    if s is None:
        return mark("unknown", "No schedule") if team.schedule not in ("", "off") else "events only"
    if not s.paused:
        return mark("active")
    return f'{mark("paused")} <span class="note">{e(s.note or "no note")}</span>'


def team_state(team: ops.TeamView) -> tuple[str, str] | None:
    """Why the team needs the principal: (title, detail), or None."""
    s = team.scheduled
    if s is None or not s.paused:
        return None
    if s.note == schedules.NEW_NOTE:
        return ("is paused until its first run by hand",
                "A new team's schedule stays off until it has run once by hand. Run it once now, look at the run, "
                "then resume its schedule.")
    if team.failures >= PAUSE_AFTER_FAILURES:
        return (f"was paused after {team.failures} failed runs in a row",
                "The engine paused its schedule. Look at the last runs, fix the cause, then resume it.")
    return None


# ---- forms --------------------------------------------------------------------------------------------------------
# A change is a form POSTed to /act/<action> with the form token, then redirected (post-redirect-get). Spending money,
# deploying and removing a repo first open a confirm page (a GET of /confirm, server-rendered: no script needed),
# whose form posts with confirmed=yes.

ACTIONS = ("spend-on", "spend-off", "pause", "resume", "run-now", "add-repo", "remove-repo", "deploy", "sdlc-set",
           "sdlc-init", "answer", "trust-stop", "flow-run")
CONFIRM = ("spend-on", "run-now", "remove-repo", "deploy", "sdlc-set", "sdlc-init", "flow-run")


def hidden(fields: dict[str, str]) -> str:
    return "".join(f'<input type="hidden" name="{e(k)}" value="{e(v)}">' for k, v in fields.items())


def post_form(action: str, fields: dict[str, str], label: str, form: str, inputs: str = "") -> str:
    """A button that makes the change (`inputs`: the form's own fields, HTML)."""
    return (f'<form method="post" action="/act/{e(action)}" class="act">{hidden({**fields, "form": form})}{inputs}'
            f'<button type="submit">{e(label)}</button></form>')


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
        f'<title>{e(title)} · Factory Desk</title><link rel="stylesheet" href="/desk.css"></head><body>'
        f'<header class="top"><div class="wrap"><a class="brand" href="/">Factory Desk</a><nav>{nav}</nav>{top}'
        f'</div></header><main class="wrap">{crumbs}<h1>{e(title)}</h1>{body}</main></body></html>'
    )


def unreachable(live: Live) -> str:
    """What a page shows instead of teams and runs when there is no snapshot (the header says why)."""
    if not live.reachable:
        return ('<p class="card">Teams and runs show once the server answers again; '
                '<code>factory engine start</code> starts it.</p>')
    return '<p class="card">Teams and runs show once the engine\'s state can be read again.</p>'


def run_item(run: ops.RunView, settings: EngineSettings, team_link: bool = True) -> str:
    moment = run.started if run.status == "running" else run.closed
    name = f"{run.repo_name} · {run.team}"
    title = link(team_url(run.workflow_id), name) if team_link else e(name)
    text = run.summary or run.failure or ""
    if team_link and len(text) > SUMMARY_CHARS:
        text = text[:SUMMARY_CHARS] + "…"
    log = "/log?" + urlencode({"team": run.workflow_id, "run": run.run_id})
    links = [link(history_url(settings, run), "History", external=True), link(log, "Log"),
             link("/notebook?" + urlencode({"team": run.workflow_id}), "Notebook")]
    return (f'<li><div class="row">{run_mark(run)} <strong>{title}</strong> <span class="note">{when(moment, settings)}'
            f' · {reasons(run)}</span></div>' + (f'<div class="summary">{e(text)}</div>' if text else "")
            + f'<div class="links">{" ".join(links)}</div></li>')


def run_list(runs: Iterable[ops.RunView], settings: EngineSettings, empty: str, team_link: bool = True) -> str:
    items = "".join(run_item(r, settings, team_link) for r in runs)
    return f'<ul class="runs">{items}</ul>' if items else f'<p class="note">{e(empty)}</p>'


# ---- pages --------------------------------------------------------------------------------------------------------

def spend_card(settings: EngineSettings, form: str = "") -> str:
    if settings.unattended:
        state = mark("active", "On")
        say = "Teams and flows may start agent sessions on every project."
        button = post_form("spend-off", {}, "Turn off", form)
    else:
        state = mark("paused", "Off")
        say = "No team or flow starts a new agent session, on any project."
        button = confirm_button("spend-on", {}, "Turn on…")
    why = info("The spend switch. Turning it off stops runs that have not started their session yet; a session "
               "already running finishes. Also <code>factory engine spend on|off</code>.")
    return (f'<section class="card"><h2>Unattended agent runs {state} {why}</h2><p>{say}</p>'
            f'{actions(button) if form else ""}</section>')


def needs_you(snap: ops.EngineSnapshot, form: str = "") -> str:
    items = []
    for repo in snap.repos:
        for team in repo.teams:
            need = team_state(team)
            if need is None:
                continue
            title, detail = need
            note = team.scheduled.note if team.scheduled else ""
            buttons = actions(confirm_button("run-now", {"team": team.ref.workflow_id}, "Run once now…"),
                              post_form("resume", {"team": team.ref.workflow_id}, "Resume its schedule", form)) if form else ""
            items.append(f'<li>{mark("paused")} <strong>{link(team_url(team.ref.workflow_id), f"{repo.name} · {team.ref.team}")}'
                         f'</strong> {e(title)}<div class="note">{e(detail)}</div>'
                         f'<div class="note">Its note: {e(note or "none")}</div>{buttons}</li>')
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


def team_counts(repo: ops.RepoView) -> str:
    if repo.problem:
        return f'{mark("unknown")} <span class="note">{e(repo.problem)}</span>'
    if not repo.teams:
        return "none"
    paused = sum(1 for t in repo.teams if t.scheduled is not None and t.scheduled.paused)
    active = sum(1 for t in repo.teams if t.scheduled is not None and not t.scheduled.paused)
    other = len(repo.teams) - paused - active
    parts = [f"{active} active"] if active else []
    parts += [f"{paused} paused"] if paused else []
    parts += [f"{other} on events only"] if other else []
    return e(", ".join(parts))


def anchor(name: str) -> str:
    return "repo-" + re.sub(r"[^A-Za-z0-9_-]", "-", name)


def flow_url(repo_name: str, process: str) -> str:
    return "/flow?" + urlencode({"repo": repo_name, "process": process})


def processes_html(repo: ops.RepoView, processes: dict[str, str] | str | None) -> str:
    """Links to each process's flow; why they can't be listed; or none."""
    if processes is None:
        return "—"
    if isinstance(processes, str):
        return unread(processes)
    add = link("/setup?" + urlencode({"repo": repo.name}), "Add a flow…")
    if not processes:
        return f'<span class="note">none yet</span> · {add}'
    return ", ".join(link(flow_url(repo.name, pid), name) for pid, name in processes.items()) + f" · {add}"


def project_card(repo: ops.RepoView, gh: RepoGitHub | None, pins: tuple[str, ...] | None, full: bool,
                 form: str = "", processes: dict[str, str] | str | None = None) -> str:
    # What the principal uses first; the plumbing (pin, path) last.
    rows = [("Flows", processes_html(repo, processes))]
    if gh is not None:
        rows += [("Main branch CI", ci_mark(gh.ci)), ("Open factory PRs", prs_html(gh.prs))]
    rows.append(("Teams", team_counts(repo)))
    more = "" if full else f'<p>{link("/projects#" + anchor(repo.name), "Open its teams")}</p>'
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
        if i.get("executor") != "engine":
            act = '<p class="note">This run is in a developer’s session: answer it there.</p>'
        elif form:
            outcomes = [o for o in ("approved", "changes", "rejected") if o in i.get("outcomes", [])]
            act = actions(*(post_form("answer", {"run": i["run"], "step": i["step"], "outcome": o},
                                      OUTCOME_LABELS.get(o, o), form) for o in outcomes))
        else:
            act = ""
        link_html = link(f'/run?repo={quote(i["project"])}&process={quote(i["process"])}&id={quote(i["run"])}',
                         "Open the run")
        trust = f'<p class="note">{trust_words(i.get("trust_lost"))}</p>' if i.get("trust_lost") else ""
        if i.get("asks") == "until-trusted":
            streak, after = int(i.get("streak") or 0), int(i.get("trust_after") or 10)
            trust += f'<p class="note">Approved as is {streak} time{"" if streak == 1 else "s"} in a row'
            if streak >= after and form:
                today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                trust += (": it can stop asking (D-7). "
                          + confirm_button("sdlc-set", {"repo": i["project"], "process": i["process"], "step": i["step"],
                                                        "key": "trusted_since", "value": today}, "Trust it…", quiet=True))
            else:
                trust += f" (it offers to stop asking after {after})"
            trust += "</p>"
        rows += f'<li>{head}{shows}{act}{trust}<p class="note">{link_html}</p></li>'
    return (f'<section class="inbox"><h2>Waiting for you <span class="count">{len(items)}</span></h2>'
            f'<ul class="plain needs">{rows}</ul></section>')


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
             processes: dict[str, dict[str, str] | str] | None = None,
             waiting: list[dict[str, Any]] | None = None) -> str:
    body = notice + inbox_html(waiting or [], settings, form) + spend_card(settings, form)
    snap = live.snap
    if snap is None:
        return layout("Overview", "/", settings, live, body + unreachable(live))
    body += needs_you(snap, form)
    cards = "".join(project_card(r, github.get(r.root), pins.get(r.root), full=False,
                                processes=(processes or {}).get(r.root)) for r in snap.repos)
    body += f'<section><h2>Projects</h2><div class="grid">{cards or "<p class=note>No repos yet.</p>"}</div></section>'
    runs = (*snap.open_runs, *snap.recent_runs)
    body += (f'<section><h2>Recent runs</h2>{run_list(runs, settings, "No team has run yet.")}'
             f'<p>{link("/runs", "All recent runs")}</p></section>')
    return layout("Overview", "/", settings, live, body)


def unread(reason: str) -> str:
    """A read that failed: unknown, with why."""
    return f'{mark("unknown")} <span class="note">could not be read: {e(reason)}</span>'


def team_row(team: ops.TeamView, live: Live, settings: EngineSettings) -> str:
    runs = live.team_runs.get(team.ref.workflow_id, ())
    running = next((r for r in (live.snap.open_runs if live.snap else ()) if r.workflow_id == team.ref.workflow_id), None)
    last = running or (runs[0] if runs else None)
    error = live.team_runs_errors.get(team.ref.workflow_id)
    if last:
        last_html = f"{run_mark(last)} {when(last.started if last is running else last.closed, settings)}"
    else:
        last_html = unread(error) if error else "never"
    nxt = team.scheduled.next_run if team.scheduled and not team.scheduled.paused else None
    return (f'<tr><td data-label="Team"><strong>{link(team_url(team.ref.workflow_id), team.ref.team)}</strong>'
            f'<div class="note">{e(team.prompt)}</div></td>'
            f'<td data-label="Schedule">{e(cron_words(team.schedule))}</td>'
            f'<td data-label="Next run">{when(nxt, settings) if nxt else ("— (paused)" if team.scheduled else "—")}</td>'
            f'<td data-label="Last run">{last_html}</td>'
            f'<td data-label="Failures in a row">{team.failures}</td>'
            f'<td data-label="State">{schedule_mark(team)}</td></tr>')


def add_repo_form(form: str) -> str:
    field = ('<label class="field">Path of its checkout on this machine'
             '<input type="text" name="path" required placeholder="~/Dev/project" autocomplete="off"></label>')
    return (f'<section class="card"><h2>Add a repo</h2><p class="note">Its default branch must have a .factory.toml. '
            'Its teams\' schedules start paused until each has run once by hand.</p>'
            f'{post_form("add-repo", {}, "Add the repo", form, field)}</section>')


def projects(settings: EngineSettings, live: Live, github: dict[str, RepoGitHub],
             pins: dict[str, tuple[str, ...] | None], form: str = "", notice: str = "",
             processes: dict[str, dict[str, str] | str] | None = None) -> str:
    snap = live.snap
    adding = add_repo_form(form) if form else ""
    if snap is None:
        rows = "".join(f"<li><code>{e(r)}</code></li>" for r in settings.repos)
        body = (notice + unreachable(live) + f'<section><h2>Repos in engine.toml</h2><ul class="plain">{rows}</ul>'
                f'</section>')
        return layout("Projects", "/projects", settings, live, body)
    body = notice + (f'<p class="note">Schedules are in the engine\'s time zone, {e(settings.time_zone)}; each repo '
                     'sets them in its own .factory.toml.</p>')
    for repo in snap.repos:
        card = project_card(repo, github.get(repo.root), pins.get(repo.root), full=True, form=form,
                            processes=(processes or {}).get(repo.root))
        if repo.teams:
            head = "".join(f"<th>{h}</th>" for h in ("Team", "Schedule", "Next run", "Last run", "Failures in a row",
                                                     "State"))
            rows = "".join(team_row(t, live, settings) for t in repo.teams)
            table = (f'<div class="scroll"><table class="teams"><thead><tr>{head}</tr></thead><tbody>{rows}</tbody>'
                     f'</table></div>')
            at = card.rfind('<div class="actions">')  # the card's own actions stay last, below its teams
            card = (card[:at] + table + card[at:]) if at >= 0 else card.removesuffix("</section>") + table + "</section>"
        body += card
    if not snap.repos:
        body += '<p class="note">No repos yet: add one below, or <code>factory engine repo add PATH</code>.</p>'
    return layout("Projects", "/projects", settings, live, body + adding)


def team_actions(team: ops.TeamView, form: str) -> str:
    """Pause or resume its schedule (with an optional note) and run it now; a team on events only can only run."""
    ref, s = team.ref, team.scheduled
    out = ""
    if s is not None:
        verb = "resume" if s.paused else "pause"
        note = ('<label class="field">Note (optional)<input type="text" name="note" maxlength="300" '
                f'placeholder="{"resumed" if s.paused else "paused"} by hand" autocomplete="off"></label>')
        out += post_form(verb, {"team": ref.workflow_id}, "Resume its schedule" if s.paused else "Pause its schedule",
                         form, note)
    out += confirm_button("run-now", {"team": ref.workflow_id}, "Run now…")
    return (f'<section class="card"><h2>Actions</h2>{actions(out)}<p class="note">Run now wakes the team past its '
            "schedule's pause; it starts an agent session.</p></section>")


def team_page(settings: EngineSettings, live: Live, team: ops.TeamView | None, team_id: str, form: str = "",
              notice: str = "") -> str:
    if live.snap is None:
        return layout("Team", "", settings, live, unreachable(live))
    if team is None:
        return layout("Team", "", settings, live, f'<p>No team {e(team_id)} in the engine\'s repos.</p>')
    ref, s = team.ref, team.scheduled
    running = [r for r in live.snap.open_runs if r.workflow_id == ref.workflow_id]
    runs = live.team_runs.get(ref.workflow_id, ())
    error = live.team_runs_errors.get(ref.workflow_id)
    cron = cron_words(team.schedule)
    sched = e(cron) + (f' <span class="note">({e(settings.time_zone)}; cron <code>{e(team.schedule)}</code>)</span>'
                       if team.schedule not in ("", "off") else "")
    rows = [
        ("What it does", f"<code>{e(team.prompt)}</code>" if team.prompt else "—"),
        ("Schedule", sched),
        ("Also wakes on", e(", ".join(REASON_WORDS.get(w, w) for w in team.wake_on)) or "nothing else"),
        ("Budget", f"{team.budget_minutes} min of agent time per run"),
        ("Next run", when(s.next_run, settings) if s and not s.paused else ("— (paused)" if s else "—")),
        ("Last run", (f"{run_mark(runs[0])} {when(runs[0].closed, settings)}" if runs
                      else unread(error) if error else "never")),
        ("Failures in a row", f"{team.failures} <span class=\"note\">(the engine pauses it at {PAUSE_AFTER_FAILURES})</span>"),
        ("State", schedule_mark(team)),
        ("Links", " ".join([link("/notebook?" + urlencode({"team": ref.workflow_id}), "Notebook"),
                            *([link(ui_url(settings, "schedules", ref.schedule_id), "Schedule in Temporal",
                                    external=True)] if s else [])])),
    ]
    body = notice + f'<section class="card">{facts(rows)}</section>' + (team_actions(team, form) if form else "")
    if running:
        body += f'<section><h2>Running now</h2>{run_list(running, settings, "", team_link=False)}</section>'
    recent = f"<p>{unread(error)}</p>" if error else run_list(runs, settings, "This team has not run yet.",
                                                                 team_link=False)
    body += f'<section><h2>Recent runs</h2>{recent}</section>'
    return layout(f"{ref.repo_name} · {ref.team}", "", settings, live, body)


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


def runs_page(settings: EngineSettings, live: Live, flow_runs: list[Any] | None = None) -> str:
    """Flow runs first (what the principal starts and answers), then the standing teams' runs."""
    flows = f'<section><h2>Flow runs</h2>{flow_runs_html(flow_runs or [], settings)}</section>'
    snap = live.snap
    if snap is None:
        return layout("Runs", "/runs", settings, live, flows + unreachable(live))
    older = info(f"The latest {RECENT_RUNS}, newest first; older runs are in "
                 f"{link(ui_url(settings, 'workflows'), 'Temporal UI', external=True)}.")
    body = (flows
            + f'<section><h2>Teams running now</h2>{run_list(snap.open_runs, settings, "No team is running.")}</section>'
            f'<section><h2>Team runs, finished {older}</h2>'
            f'{run_list(snap.recent_runs, settings, "No team has run yet.")}</section>')
    return layout("Runs", "/runs", settings, live, body)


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
    body = (f'<section class="card"><h2>Temporal</h2>{temporal}</section>'
            f'<section class="card"><h2>Builds</h2>{build_rows(live)}</section>'
            f'<section class="card"><h2>Source</h2>{src}</section>'
            f'<section class="card"><h2>Settings</h2>{config}</section>')
    return layout("Engine", "/engine", settings, live, body)


# ---- a process's flow -------------------------------------------------------------------------------------------

HOW_WORDS = {"conversation": "Agent, in your conversation", "subagent": "Agent, on its own context"}
FACE_WORDS = {"agent": "Agent", "script": "Script", "gate": "You decide", "production": "Touches production",
              "event": "Event"}
FACE_ICONS = {"agent": "◆", "script": "▸", "gate": "✋", "production": "⚠", "event": "↯"}
RESULT_MARKS = {"ok": ("done", "Done"), "approved": ("done", "Approved"), "failed": ("failed", "Failed"),
                "changes": ("paused", "Changes asked"), "rejected": ("stopped", "Rejected"),
                "stopped": ("stopped", "Stopped"), "timeout": ("interrupted", "No answer")}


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


def _how(entry: dict[str, Any]) -> str:
    kind = entry["kind"]
    if kind == "agent":
        where = "in your conversation" if entry.get("runs", "conversation") == "conversation" else "on its own context"
        return f'{face(entry)} <span class="note">{where}</span>'
    if kind == "human":
        if entry.get("trusted_since"):
            asks = f' <span class="note">(trusted since {e(entry["trusted_since"])}: approves itself)</span>'
        elif entry.get("asks") == "until-trusted":
            asks = f' <span class="note">(asks until trusted: after {e(entry.get("trust_after", 10))} approvals as is)</span>'
        else:
            asks = "" if entry.get("asks") == "always" else f' <span class="note">(asks {e(entry.get("asks"))})</span>'
        return face(entry) + asks
    commands = ", ".join(f"<code>{e(c)}</code>" for c in entry.get("commands", []))
    touches = f'<div class="note">{e(entry["touches"])}</div>' if entry.get("touches") else ""
    return f"{face(entry)} {commands or '—'}{touches}"


def _around(entry: dict[str, Any], names: dict[str, str]) -> str:
    """The deterministic things around a step, in plain words: its actions, where a failure or an answer leads."""
    items = []
    for phase in ("before", "after"):
        for action in entry.get(phase) or []:
            kind = "script" if "script" in action else "command"
            text = action.get("script") or action.get("run")
            soft = ", doesn't block" if action.get("blocking") is False else ""
            items.append(f'{phase.capitalize()}: <span title="{e(text)}">{e(action.get("name") or text)}</span> '
                         f'<span class="note">({kind}{soft})</span>')
    if entry.get("on_fail"):
        fail = entry["on_fail"]
        items.append(f'On failure: back to {e(names.get(fail["back_to"], fail["back_to"]))}, '
                     f'up to {e(fail.get("retries", 1))}×')
    if entry["kind"] == "human":
        exits = {"approved": "next", **(entry.get("exits") or {})}
        words = [f'{OUTCOME_WORDS.get(o, o)} → {"next step" if t == "next" else "stop" if t == "end" else e(names.get(t, t))}'
                 for o, t in exits.items()]
        items.append(" · ".join(words))
    return "<br>".join(items) if items else '<span class="note">—</span>'


def _model(view: ops.FlowView, entry: dict[str, Any], prs: list[PR], form: str) -> str:
    if entry["kind"] != "agent":
        return '<span class="note">—</span>'
    if entry.get("runs") != "subagent" and view.session:
        return '<span class="note">your conversation’s</span>'
    if prs:
        return (f'{e(model_word(entry["model"]))}<div>{mark("running", "change open")} '
                + " ".join(link(pr.url, f"PR #{pr.number}", external=True) for pr in prs) + "</div>")
    if not form:
        return e(model_word(entry["model"]))
    options = "".join(f'<option value="{e(m)}"{" selected" if m == entry.get("model") else ""}>{e(model_word(m))}</option>'
                      for m in view.models)
    fields = {"repo": view.repo_name, "process": view.process, "step": entry["id"], "key": "model"}
    return (f'<form method="post" action="/act/sdlc-set" class="inline">{hidden({**fields, "form": form})}'
            f'<label><span class="sr">Model for {e(entry["name"])}</span><select name="value">{options}</select></label>'
            f'<button type="submit" class="quiet">Change…</button></form>')


def estimate_words(est: dict[str, Any] | None) -> str:
    if not est or not est.get("tokens"):
        return ""
    return (f'≈ {count(est["tokens"])} tokens a session: ' +
            " · ".join(f'{e(model_word(m))} {usd(v)}' for m, v in est["per_model"].items()))


# Settings that take effect today, as the principal names them; the others stay in the files until an executor
# enforces them (autonomy, tools, outputs), so the Desk never shows a setting that does nothing.
SHOWN_SETTINGS = {"model": "Model", "budget_minutes": "Time budget (min)", "asks": "Asks", "timeout_hours":
                  "Waits up to (h)", "trusted_since": "Trusted since", "instructions": "Extra instructions"}


def plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def info(text: str) -> str:
    """ⓘ: an explanation kept out of the way until asked for (a disclosure: no script under the desk's CSP)."""
    return (f'<details class="info"><summary aria-label="More about this"><span aria-hidden="true">ⓘ</span></summary>'
            f'<div class="info-body">{text}</div></details>')


def _spend_rows(spend: dict[str, Any], entry: dict[str, Any], est: dict[str, Any] | None) -> list[tuple[str, str]]:
    if not spend["tokens"]:
        return [("Spend", '<span class="note">none recorded in 30 days</span>')]
    models = ", ".join(f"{e(model_word(m))} {count(n)}" for m, n in sorted(spend["models"].items(), key=lambda kv: -kv[1]))
    rows = [("Spend, 30 days", f'{usd(spend["cost"]["plan"] + spend["cost"]["billed"])} · {count(spend["tokens"])} tokens · '
                               f'{plural(spend["sessions"], "session")}' + (f' · {plural(spend["runs"], "run")}' if spend["runs"] else "")),
            ("Models used", models)]
    if entry["kind"] == "agent" and estimate_words(est):
        rows.append(("One session on each model", estimate_words(est)))
    rows.append(("Tokens by kind", f'input {count(spend["input"])} · output {count(spend["output"])} · cache write '
                                   f'{count(spend["cache_write"])} · cache read {count(spend["cache_read"])}'))
    return rows


def _panel(view: ops.FlowView, entry: dict[str, Any], spend: dict[str, Any], est: dict[str, Any] | None,
           prs: list[PR], names: dict[str, str], form: str) -> str:
    """What opens under a block: how it runs, the checks around it, its spend, and what can change."""
    rows: list[tuple[str, str]] = [("Does", e(entry.get("does", "")) or "—"), ("How it runs", _how(entry))]
    if entry.get("skill"):
        rows.append(("Skill", f'<code>/{e(entry["skill"])}</code>'))
    around = _around(entry, names)
    if "—" not in around:
        rows.append(("Around it", around))
    if entry["kind"] == "agent":
        rows += _spend_rows(spend, entry, est)
    source = {"step": "set here", "block": "its default", "catalog": "the factory's default"}
    rows += [(label, f'{e(entry["settings"][k]["value"])} '
                     f'<span class="note">({source.get(entry["settings"][k]["from"], entry["settings"][k]["from"])})</span>')
             for k, label in SHOWN_SETTINGS.items()
             if k in entry.get("settings", {}) and entry["settings"][k]["value"] not in ({}, [], "", None)
             and k != "model"  # the model is shown, and changed, below
             and not (k == "budget_minutes" and not view.engine)]  # a time budget binds only in the engine
    change = ""
    if entry["kind"] == "human" and entry.get("asks") == "until-trusted" and entry.get("trusted_since"):
        if entry.get("trust_lost"):
            rows.append(("Trust", trust_words(entry["trust_lost"])))
        else:
            rows.append(("Trust", f'approves itself since {e(entry["trusted_since"])}'))
            if form:
                change = (f'<div class="change">' + post_form("trust-stop", {"repo": view.repo_name,
                          "process": view.process, "step": entry["id"]}, "Stop trusting", form)
                          + '<span class="note">it asks you again from its next run</span></div>')
    if entry["kind"] == "agent" and (entry.get("runs") == "subagent" or not view.session):
        change = f'<div class="change"><span class="label">Model</span> {_model(view, entry, prs, form)}</div>'
    return f'<div class="panel">{facts(rows)}{change}</div>'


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
    return "/run?" + urlencode({"repo": view.repo_name, "process": view.process, "id": run_id})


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
                   "was open. An action's output stays with whoever ran the step; the run keeps its exit code and time.")
    body = body.replace("</div><section>", f" {explain}</div><section>", 1)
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


def flow_page(settings: EngineSettings, view: ops.FlowView, prs: Read[tuple[PR, ...]] | None, form: str = "",
              notice: str = "", scheduled: list[ops.FlowSchedule] | None = None) -> str:
    """The process as its building blocks, stage by stage; a block opens into its panel (a disclosure). Above them
    one sentence and one line of numbers; every explanation behind an ⓘ."""
    spends = {s["id"]: s["spend"] for s in view.spend["steps"]}
    estimates = {s["id"]: s.get("estimate") for s in view.spend["steps"]}
    runs = view.spend.get("runs", [])
    total, outside = view.spend["total"], view.spend["outside"]
    whole = total["cost"]["plan"] + total["cost"]["billed"]
    names = {x["id"]: x["name"] for x in view.plan}
    by_id = {x["id"]: x for x in view.plan}
    stages = [st for st in view.stages if st[1]] or [("Steps", tuple(by_id))]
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
    blocks = ""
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
                sub = e(", ".join(entry.get("commands", [])) or entry.get("event", ""))
            share = _bar(cost, whole) if entry["kind"] == "agent" and cost else ""
            flag = f' <span class="pill">{mark("running", "change open")}</span>' if step_prs else ""
            cards += (f'<details class="block kind-{e(entry.get("face", entry["kind"]))}" id="step-{e(i)}">'
                      f'<summary><span class="top"><span class="n">{numbers[i]}</span>{face(entry)}{flag}</span>'
                      f'<strong class="name">{e(entry["name"])}</strong><span class="sub">{sub}</span>'
                      f'<span class="cost">{usd(cost) if cost else ""}{share}</span></summary>'
                      f'{_panel(view, entry, spends[i], estimates.get(i), step_prs, names, form)}</details>')
        blocks += f'<section class="stage"><h2 class="stage-name">{e(stage)}</h2><div class="blocks">{cards}</div></section>'
    crumbs = (f'<p class="crumbs">{link("/projects", "Projects")} › '
              f'{link("/projects#" + anchor(view.repo_name), view.repo_name)} › {e(view.name)}</p>')
    body = (notice + f'<p class="lede">{finding}</p>{meta}{schedule_words(scheduled or [], settings, form)}'
            + f'<p class="note hint">Open a block for how it runs, what it costs and what you can change.</p>{blocks}'
            + runs_html(view, runs, settings))
    return layout(view.name, "/projects", settings, None, body, crumbs)


STEPS_EXAMPLE = "design-task, review-design:opus, approve, implement-feature:opus, verify, land"


def setup_page(settings: EngineSettings, repo_name: str, skills: dict[str, str], form: str,
               values: dict[str, str] | None = None) -> str:
    """Set up a flow from the repo's own skills: pick the order; the next page shows what it makes."""
    v = {"process": "feature-delivery", "name": "Feature delivery", "steps": "", **(values or {})}
    rows = "".join(f'<tr><td class="nowrap"><code>{e(name)}</code></td><td>{e(does)}</td></tr>'
                   for name, does in skills.items())
    rows += ('<tr><td><code>approve</code></td><td>You decide: approve, ask for changes (back to the first step) or '
             'reject.</td></tr><tr><td><code>verify</code></td><td>The repo’s own checks ([verify] in .factory.toml); '
             'a failure goes back to the agent step before it.</td></tr>')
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
        if step["type"] == "agent":
            how = (f'Agent, on its own context · {e(model_word(step["model"]))}' if step.get("fresh_context")
                   else "Agent, in your conversation")
        elif step["type"] == "human":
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


def confirm_step_setting(settings: EngineSettings, view: ops.FlowView, entry: dict[str, Any], key: str, value: str,
                         form: str) -> str:
    old = entry.get("settings", {}).get(key, {}).get("value")
    est = next((s.get("estimate") for s in view.spend["steps"] if s["id"] == entry["id"]), None)
    compare = ""
    if est and est.get("per_model") and key == "model":
        before, after = est["per_model"].get(str(old)), est["per_model"].get(value)
        if before is not None and after is not None:
            direction = "less" if after < before else "more" if after > before else "the same"
            compare = (f'<p>At this step’s recent size (≈ {count(est["tokens"])} tokens a session), one session costs '
                       f'about <strong>{usd(before)}</strong> on {e(model_word(str(old)))} and <strong>{usd(after)}</strong> '
                       f'on {e(model_word(value))}: {usd(abs(after - before))} {direction}.</p>')
    if key == "trusted_since":
        body = (f"<p><strong>{e(entry['name'])}</strong> in <strong>{e(view.repo_name)} · {e(view.name)}</strong> was "
                "approved as is every time recently. Trusting it means it approves itself from now on; a change, a "
                "revert or a rollback makes it ask again (D-7, D-8).</p>"
                f"<p>This opens a PR in {e(view.repo_name)} that adds <code>trusted_since: {e(value)}</code> to the "
                "step. It changes who is asked, so it is reviewed as code.</p>")
        fields = {"repo": view.repo_name, "process": view.process, "step": entry["id"], "key": key, "value": value}
        return confirm_page(settings, "Stop asking?", body, "sdlc-set", fields, "Open the PR", form,
                            flow_url(view.repo_name, view.process))
    change = (f"<p>Change <strong>{e(entry['name'])}</strong> (<code>{e(entry['id'])}</code>) in "
              f"<strong>{e(view.repo_name)} · {e(view.name)}</strong>: {e(key)} <strong>{e(old)}</strong> → "
              f"<strong>{e(value)}</strong>.</p>")
    body = (change + compare + f"<p>This opens a PR in {e(view.repo_name)} that changes only "
            f"<code>.factory/processes/{e(view.process)}.json</code>. A change to the SDLC folder always asks: "
            "you merge it, and the next run uses it.</p>")
    fields = {"repo": view.repo_name, "process": view.process, "step": entry["id"], "key": key, "value": value}
    return confirm_page(settings, "Open a PR for this change?", body, "sdlc-set", fields, "Open the PR", form,
                        flow_url(view.repo_name, view.process))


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
    """A log or a notebook: the file's text, escaped, as it is."""
    body = (f'<p>{link(back, "Back to the team")}</p>' + (f'<p class="note">{e(note)}</p>' if note else "")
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
        return notice("active", "On", "Unattended agent runs are on: teams may start agent sessions.")
    return notice("paused", "Off", "Unattended agent runs are off: no team starts a new agent session.")


def team_notice(done: str, team: ops.TeamView, live: Live, settings: EngineSettings) -> str:
    name = f"{team.ref.repo_name} · {team.ref.team}"
    if done in ("pause", "resume"):
        s = team.scheduled
        if s is None:
            return notice("unknown", "Unknown", f"{name}: its schedule could not be read back.")
        if s.paused:
            return notice("paused", "Paused", f"{name}: its schedule is paused (note: {s.note or 'none'}).")
        return notice("active", "Active", f"{name}: its schedule is active (note: {s.note or 'none'}).")
    snap = live.snap
    running = next((r for r in snap.open_runs if r.workflow_id == team.ref.workflow_id), None) if snap else None
    spend = "" if settings.unattended else " The spend switch is off: the run stops before it starts a session."
    if running is not None:
        return notice("running", "Running", f"{name} is running now.{spend}")
    runs = live.team_runs.get(team.ref.workflow_id, ())
    if runs:
        key, word = runs[0].state
        return notice(key, word, f"{name}: its latest run has ended.{spend}")
    return notice("unknown", "Not seen yet", f"{name} was woken; reload to see its run.{spend}")


def repo_notice(done: str, args: dict[str, str], settings: EngineSettings, live: Live) -> str:
    snap = live.snap
    if done == "add-repo":
        repo = next((r for r in snap.repos if r.name == args.get("repo")), None) if snap else None
        if repo is None:
            return notice("unknown", "Unknown", "The repo could not be read back from the engine.")
        teams = len(repo.teams)
        return notice("done", "Added", f"{repo.name} is one of the engine's repos, with {teams} "
                                       f"team{'' if teams == 1 else 's'}; new schedules are paused until each team "
                                       "has run once by hand.")
    entry = args.get("entry", "")
    if any(install.same_repo(entry, r) for r in settings.repos):
        return notice("unknown", "Still there", f"{entry} is still one of the engine's repos.")
    name = args.get("repo", "")
    left = [r for r in snap.open_runs if r.repo_name == name] if snap else []
    runs = f" {len(left)} of its runs are still open: they finish, nothing new starts." if left else ""
    return notice("done", "Removed", f"{entry} is no longer one of the engine's repos; its schedules are deleted.{runs}")


# ---- confirm pages -----------------------------------------------------------------------------------------------

def confirm_page(settings: EngineSettings, title: str, body: str, action: str, fields: dict[str, str], label: str,
                 form: str, back: str) -> str:
    go = post_form(action, {**fields, "confirmed": "yes"}, label, form)
    return layout(title, "", settings, None, f'<section class="card confirm">{body}'
                                             f'{actions(go, link(back, "Cancel"))}</section>')


def confirm_spend_on(settings: EngineSettings, form: str) -> str:
    body = ("<p>Teams may then start agent sessions on every project, on their schedules and on events: this spends "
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


def confirm_run_now(settings: EngineSettings, team: ops.TeamView, form: str) -> str:
    ref = team.ref
    body = (f"<p>Run <strong>{e(ref.repo_name)} · {e(ref.team)}</strong> now, past its schedule's pause. It starts "
            f"an agent session of up to {team.budget_minutes} min: this spends money.</p>")
    if not settings.unattended:
        body += (f'<p class="alert">{mark("paused", "Spend switch off")} The run would stop at once, before it starts '
                 "a session. Turn the spend switch on first to have it work.</p>")
    return confirm_page(settings, f"Run {ref.repo_name} · {ref.team} now?", body, "run-now",
                        {"team": ref.workflow_id}, "Run now", form, team_url(ref.workflow_id))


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
    open_ = [r for r in snap.open_runs if r.repo_name == name]
    scheds = "".join(f"<li><code>{e(s.schedule_id)}</code></li>" for s in gone) or "<li>none</li>"
    runs = "".join(f"<li>{run_mark(r)} {e(r.workflow_id)}</li>" for r in open_) or "<li>none</li>"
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
h2.blocks{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px}
details.block{background:var(--card);border:1px solid var(--border);border-radius:12px}
details.block[open]{grid-column:1/-1;border-color:var(--ink)}
details.block>summary{list-style:none;cursor:pointer;display:grid;gap:3px;padding:12px 14px;min-height:44px}
details.block>summary::-webkit-details-marker{display:none}
details.block>summary:hover{background:var(--track);border-radius:12px}
details.block .name{font-size:15px}
details.block .sub{font-size:13px;color:var(--muted);overflow-wrap:anywhere}
details.block .cost{display:flex;align-items:center;gap:8px;font-variant-numeric:tabular-nums;font-size:13px}
details.block.kind-production{border-color:var(--danger)}
details.block .top{display:flex;align-items:center;gap:8px}
details.block .panel dl.facts{font-size:13px;margin-top:10px}
details.block .panel{padding:4px 14px 14px;border-top:1px solid var(--border)}
details.block .change{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-top:10px}
details.block .change .label{font-size:13px;color:var(--muted)}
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
button.quiet{background:transparent;color:var(--ink);border:1px solid var(--border);min-height:36px;padding:0 10px;
font-weight:500}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
select{font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--border);border-radius:8px;
min-height:44px;padding:0 10px}
pre.text{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;
background:var(--card);border:1px solid var(--border);border-radius:8px;padding:12px}
@media (max-width:640px){
.health{margin-left:0}
dl.facts{grid-template-columns:1fr;gap:0}
dl.facts dd{margin-bottom:8px}
table.teams thead{display:none}
table.teams tr{display:block;padding:8px 0;border-bottom:1px solid var(--border)}
table.teams td{display:block;border:0;padding:2px 0}
table.teams td::before{content:attr(data-label) ": ";color:var(--muted);font-size:12px}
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
"""

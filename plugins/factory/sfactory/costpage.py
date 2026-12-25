"""The costs page: one self-contained HTML file (inline CSS and SVG, no script, nothing fetched), mailed and kept.

Drawn by the design system (sfactory/ui): its sheets `ui.CSS + detail.DETAIL_CSS` go into the file whole, and the
page's own sheet holds only its grid (`GRID_CSS`). A strip of four figures with the provenance line under it, the
budgets as meters (`detail.meter`: the state as a word and a shape, the bar, the unclamped figure), daily spend as
bars from zero (`ui.bars`), then the department × project grid, what a landed task costs each department, ranked
tables that state their finding in the title, the costliest sessions, the product's own runtime spend ("Run") and the
cache. A table or the grid shows a glance of its rows (display.glance, the one display setting) and folds the rest,
each by name, under "N more"; nothing is merged into an "Other" row. Red-green safe: no state is shown by colour alone (CLAUDE.md rule 6). Only metrics and names reach the
page, never transcript text.
"""

from __future__ import annotations

import datetime as dt
import html
from collections import Counter
from dataclasses import dataclass, field

from .cost import (
    APPROACHING, LANDED, NEAR, OVER, WITHIN, LandedRow, Meter, Period, Settings, Totals, agent_words, cost_per_landed_task,
    days_in_month, fmt_tokens, fmt_usd, group, local_midnight, month_start, total,
)
from . import display, identity, status
from .engine import machine_id
from .ui import detail, html as ui
from .usage import UsageRecord



def esc(value) -> str:
    return html.escape(str(value), quote=True)


def cost_dp(values) -> int:
    return 2 if max((abs(v) for v in values), default=0) >= 1 else 4


def shares(rows: list[tuple[str, Totals]]) -> list[dict]:
    """Every row of a cut, in its order, each with its share of the total. The page shows a glance of them and folds
    the rest under "N more" (`table`); none is merged into another."""
    all_cost = sum(t.cost for _, t in rows)
    return [{"name": n, "t": t, "pct": t.cost / all_cost * 100 if all_cost else 0} for n, t in rows]


def share_title(rows: list[dict], fallback: str) -> str:
    named = [r for r in rows if r["t"].cost > 0]
    if not named:
        return fallback
    if len([r for r in rows if r["t"].cost > 0]) == 1:
        return f"All spend came from {named[0]['name']}"
    return f"{named[0]['name']} drove {round(named[0]['pct'])}% of spend"


@dataclass
class Model:
    """Everything the page shows, computed once."""

    period: Period
    now: dt.datetime
    spend: Totals
    prior_cost: float | None
    prior_first: dt.datetime | None  # the earliest turn in the prior period: later than its start = partial data
    month_cost: float
    today_cost: float
    projected: float | None
    budget_pace: float | None  # USD/day an all-spend monthly budget allows
    daily: list[tuple[dt.date, float, int, int]]  # day, cost, turns, tokens
    meters: list[Meter]
    dept_names: dict[str, str]
    direct: str
    grid: dict  # {"projects": [...], "rows": [(dept, {project: cost}, total)], "totals": {project: cost}}
    landed: list[LandedRow] | None  # None: not asked
    landed_tasks: int  # distinct tasks that landed and had spend in the period
    breakdowns: list[tuple[str, str, list[dict]]]  # noun, fallback title, rows
    sessions: list[dict]
    runtime: dict | None  # the product's own spend: {"total", "departments", "projects", "configured"}
    cache_saved: float
    cache_premium: float
    unpriced: list[str]
    plan_monthly: float | None
    notes: list[str] = field(default_factory=list)
    glance: int = field(default_factory=display.glance)  # the rows a cut shows before "N more" (the one display setting)

    def dept(self, dept_id: str) -> str:
        return self.dept_names.get(dept_id, dept_id)

    @classmethod
    def build(cls, rows: list[UsageRecord], runtime: list[UsageRecord], found: list[Meter], settings: Settings,
              p: Period, now: dt.datetime, status: dict[tuple[str, str], str] | None = None,
              landed: bool = True, glance: int | None = None) -> "Model":
        cur = [r for r in rows if p.since <= r.ts < p.until]
        prior = [r for r in rows if p.prior_since <= r.ts < p.since]
        month = [r for r in rows if r.ts >= month_start(now)]
        today = [r for r in rows if r.ts >= local_midnight(now)]
        month_cost = sum(r.cost_usd for r in month)
        days = days_in_month(now)
        pace_budget = next((m for m in found if not m.scope and not m.runtime and m.unit == "usd"
                            and m.window == "this month"), None)
        daily: dict[dt.date, list] = {}
        day = p.since.astimezone(now.tzinfo).date()
        while day <= now.date():
            daily[day] = [0.0, 0, 0]
            day += dt.timedelta(days=1)  # source: the next calendar date
        for r in cur:
            d = daily.setdefault(r.ts.astimezone(now.tzinfo).date(), [0.0, 0, 0])
            d[0] += r.cost_usd
            d[1] += 1
            d[2] += r.tokens
        saved = premium = 0.0
        for r in cur:
            price = settings.prices(r.project).price(r.model)
            if price:
                saved += r.cache_read_tokens * (price.input - price.cache_read) / 1e6
                premium += ((r.cache_write_tokens - r.cache_write_1h) * (price.cache_write_5m - price.input)
                            + r.cache_write_1h * (price.cache_write_1h - price.input)) / 1e6
        org = settings.org
        names = {d.id: d.name or d.id for d in org.departments}
        # Department × project: departments in the org's order, projects by spend (the page folds past a glance).
        cols = [name for name, _ in group(cur, "project")]
        cells: dict[str, dict[str, float]] = {}
        for r in cur:
            cells.setdefault(r.department, {}).setdefault(r.project, 0.0)
            cells[r.department][r.project] += r.cost_usd
        order = [d.id for d in org.departments] + sorted(set(cells) - {d.id for d in org.departments})
        grid_rows = [(dept, cells[dept], sum(cells[dept].values())) for dept in order if dept in cells]
        col_totals = {c: sum(row[1].get(c, 0.0) for row in grid_rows) for c in cols}
        sessions = []
        of_session: dict[str, list[UsageRecord]] = {}
        for r in cur:
            of_session.setdefault(r.session_id, []).append(r)
        for sid, t in group(cur, "session"):  # every session, costliest first: the page folds past a glance
            mine = of_session.get(sid, [])
            main = [r for r in mine if not r.is_subagent] or mine
            sub_cost = sum(r.cost_usd for r in mine if r.is_subagent)
            top = lambda f, pool=main: Counter(f(r) for r in pool).most_common(1)[0][0]  # noqa: E731
            sessions.append({
                "id": sid, "t": t, "project": top(lambda r: r.project, mine), "branch": top(lambda r: r.branch),
                "agent": top(lambda r: r.agent), "task": top(lambda r: r.task),
                "department": max({r.department for r in mine},
                                  key=lambda d: sum(r.cost_usd for r in mine if r.department == d)),
                "sub_pct": sub_cost / t.cost * 100 if t.cost else 0,
            })
        breakdowns = [
            ("Agent", "Spend by agent", shares(group(cur, lambda r: agent_words(r.agent)))),
            ("Process", "Spend by process", shares(group(cur, lambda r: r.process or "—"))),
            ("Task", "Spend by task", shares(group(cur, "task"))),
            ("Model", "Spend by model", shares(group(cur, "model"))),
        ]
        rt = [r for r in runtime if p.since <= r.ts < p.until]
        configured = sorted(pr for pr, c in settings.projects.items() if c.runtime_usage)
        runtime_view = None
        if configured or rt:
            runtime_view = {
                "total": total(rt), "configured": configured,
                "departments": shares(group(rt, lambda r: r.department or "—")),
                "projects": shares(group(rt, "project")),
            }
        return cls(
            period=p, now=now, spend=total(cur), prior_cost=sum(r.cost_usd for r in prior) if prior else None,
            prior_first=min((r.ts for r in prior), default=None), month_cost=month_cost,
            today_cost=sum(r.cost_usd for r in today),
            projected=month_cost / now.day * days if month else None,
            budget_pace=pace_budget.limit / days if pace_budget else None,
            daily=[(d, v[0], v[1], v[2]) for d, v in sorted(daily.items())], meters=found, dept_names=names,
            direct=org.direct, grid={"projects": cols, "rows": grid_rows, "totals": col_totals},
            landed=cost_per_landed_task(cur, status or {}) if landed else None,
            landed_tasks=len({(r.project, r.task) for r in cur
                              if (status or {}).get((r.project, r.task)) == LANDED}),
            breakdowns=breakdowns, sessions=sessions, runtime=runtime_view, cache_saved=saved, cache_premium=premium,
            unpriced=sorted({r.model for r in cur if not r.priced}), plan_monthly=settings.plan_monthly_usd or None,
            notes=list(settings.notes), glance=display.glance() if glance is None else glance,
        )


# ── Marks ────────────────────────────────────────────────────────────────────────────────────────────────────────

def status_mark(state: str, word: str) -> str:
    """A budget's state as its shape and word (sfactory/status.py owns the shapes: F-33's keys)."""
    return status.mark(state, word)


def meter(m: Meter) -> str:
    """A budget's meter (sfactory/ui/detail.py): its state's shape and word, the bar, and the unclamped figure."""
    return detail.meter(m.used, m.limit, f"{m.label}: {m.pct_text} of limit", m.state, m.word)


def share_cell(part: float, whole: float) -> str:
    """A row's share of the total, as a bar and its figure (the figure says it, the bar only shows it)."""
    return detail.meter(part, whole, f"{part / whole * 100:.0f}%" if whole else "—")


def daily_chart(m: Model) -> str:
    days = m.daily
    if not days or not any(c for _, c, _, _ in days):
        return ui.empty("No spend recorded in this period")
    first, last = days[0][0].strftime("%-d %b"), days[-1][0].strftime("%-d %b")
    top = max(c for _, c, _, _ in days)
    return ui.bars([c for _, c, _, _ in days], f"Daily spend, USD, {first} to {last}, the most {fmt_usd(top)}",
                   last=f"{first} to {last} · most in a day {fmt_usd(top)}", wide=True)


def spend_trend_title(m: Model) -> str:
    if not any(c for _, c, _, _ in m.daily):
        return "Daily spend"
    tot = sum(c for _, c, _, _ in m.daily)
    peak = max(m.daily, key=lambda d: d[1])
    dp = cost_dp([c for _, c, _, _ in m.daily])
    return (f"{fmt_usd(tot, dp)} over {len(m.daily)} days, peaking at {fmt_usd(peak[1], dp)} on "
            f"{peak[0].strftime('%-d %b')}")


# ── Sections ─────────────────────────────────────────────────────────────────────────────────────────────────────


def stats(m: Model) -> str:
    t = m.spend
    vs = ""
    if m.prior_cost is not None:
        change = t.cost - m.prior_cost
        arrow = "▲" if change > 0 else "▼" if change < 0 else "="
        pct = f" ({change / m.prior_cost * 100:+.0f}%)" if m.prior_cost else ""
        partial = ""
        # source: a day, the unit the page's periods are counted in: records that begin a day or more in cover part of it
        if m.prior_first and m.prior_first - m.period.prior_since > dt.timedelta(days=1):
            partial = f" (records start {m.prior_first.astimezone(m.now.tzinfo).strftime('%-d %b')})"
        vs = f"{arrow} {fmt_usd(abs(change))}{pct} vs {esc(m.period.prior)}{partial} · "
    pace = ""
    month_budget = next((x for x in m.meters if not x.scope and not x.runtime and x.unit == "usd"
                         and x.window == "this month"), None)
    if m.projected is not None and month_budget:
        pace = f" · {m.projected / month_budget.limit * 100:.0f}% of the {fmt_usd(month_budget.limit, 0)} budget"
    per_turn = t.cost / t.calls if t.calls else None
    hit = t.cache_hit
    values = [c for _, c, _, _ in m.daily]
    spark = ui.bars(values, f"Daily spend over {len(values)} days") if len(values) >= 2 else ""
    direct = sum(row[2] for row in m.grid["rows"] if row[0] == m.direct)
    direct_text = f" · {direct / t.cost * 100:.0f}% {esc(m.dept(m.direct))}" if t.cost else ""
    rate = f"budget pace {fmt_usd(m.budget_pace)}/day" if m.budget_pace else "no monthly budget set"
    return ui.strip([
        ("Projected this month", fmt_usd(m.projected) if m.projected is not None else "—",
         f"{fmt_usd(m.month_cost)} month to date{pace}"),
        (f"Spend, {m.period.last}", fmt_usd(t.cost) + spark, f"{vs}{t.calls:,} turns · {fmt_tokens(t.tokens)} tokens"),
        ("Daily rate", f"{fmt_usd(t.cost / m.period.days)}/day", f"{fmt_usd(m.today_cost)} today so far · {rate}"),
        ("Cost per turn", fmt_usd(per_turn, 4) if per_turn is not None else "—",
         f"{len(t.sessions):,} sessions{direct_text}{f' · cache hit {hit * 100:.0f}%' if hit else ''}"),
    ])


def budgets_section(m: Model) -> str:
    if not m.meters:
        body = ('<p class="note">No budgets set. Add <code>[[budgets]]</code> to '
                '<code>~/.config/solo/factory.toml</code> or a repo\'s <code>.factory.toml</code>.</p>')
        ticks = "75% and 90% by default"
    else:
        rows = []
        # A glob budget ("every task") shows the values that need attention; the healthy rest fold into one line.
        shown = [x for x in m.meters if not x.each or x.state != WITHIN]
        folded = Counter((", ".join(x.scope), x.window) for x in m.meters if x.each and x.state == WITHIN)
        for x in shown:
            kind = ("hard limit: stops factory runs" if x.hard and not x.runtime and x.window != "latest run"
                    else "hard limit: stops the run" if x.hard and x.window == "latest run"
                    else "hard limit: the product enforces it" if x.hard else "alert only")
            rows.append(f'<strong>{esc(x.label)}</strong> <span class="note">{esc(x.window)} · {kind}</span><br>'
                        f'{meter(x)} <span class="note">{esc(x.figure(x.used))} of {esc(x.figure(x.limit))}</span>')
        for (keys, window), n in sorted(folded.items()):
            rows.append(f'<span class="note">{status_mark(WITHIN, "Within budget")} {n} more '
                        f'{esc(keys)} value{"s" if n != 1 else ""}, {esc(window)}</span>')
        body = detail.plain_list(rows)
        ticks = " · ".join(f"{w:g}% and {d:g}%" for w, d in sorted({(x.warn, x.danger) for x in m.meters}))
    return f"""
<section class="part">
  <h2>Spending budgets</h2>
  <p class="note">The state changes at {ticks} · the figure is not clamped, so over the limit reads as over · department
  budgets steer (alert only); project, factory-run and runtime budgets are hard caps unless set otherwise</p>
  {body}
</section>"""


def more(n: int, noun: str, body: str) -> str:
    """The rows past a glance, by name, one click away (an exported page has no script: plain `<details>`)."""
    return ui.details(f"{n:,} more {noun}{'' if n == 1 else 's'}", body) if n else ""


def table(noun: str, rows: list[dict], dp: int, extra: str = "", calls: str = "Turns", glance: int | None = None) -> str:
    """A cut's rows, largest first: a glance of them, the rest under "N more"; the total is of every row."""
    all_cost = sum(r["t"].cost for r in rows)
    glance = display.glance() if glance is None else glance
    cols = [ui.Col(noun, phone=False), ui.Col(calls, num=True), ui.Col("Tokens", num=True), ui.Col("Cost ($)", num=True),
            ui.Col("Share")]

    def body(of: list[dict]) -> list[list[str]]:
        return [[esc(r["name"]), f'{r["t"].calls:,}', fmt_tokens(r["t"].tokens), fmt_usd(r["t"].cost, dp),
                 share_cell(r["t"].cost, all_cost)] for r in of]

    foot = None
    if len(rows) > 1:
        foot = ["Total", f'{sum(r["t"].calls for r in rows):,}', fmt_tokens(sum(r["t"].tokens for r in rows)),
                fmt_usd(sum(r["t"].cost for r in rows), dp), ""]
    rest = rows[glance:]
    return (ui.table(cols, body(rows[:glance]), foot=foot)
            + more(len(rest), noun.lower(), ui.table(cols, body(rest))) + extra)


def grid_section(m: Model) -> str:
    g = m.grid
    if not g["rows"]:
        return ""
    total_cost = sum(row[2] for row in g["rows"])
    dp = cost_dp([total_cost])
    top = max(g["rows"], key=lambda row: row[2])
    top_project = max(g["totals"].items(), key=lambda kv: kv[1]) if g["totals"] else ("—", 0)
    title = (f"{esc(m.dept(top[0]))} took {top[2] / total_cost * 100:.0f}% of spend; "
             f"{esc(identity.label(top_project[0]))} {top_project[1] / total_cost * 100:.0f}%") if total_cost else "Department × project"
    shown, rest = g["projects"][:m.glance], g["projects"][m.glance:]  # the costliest projects, then "N more"

    def grid(projects: list[str], totals: bool) -> str:
        body = []
        for dept, cells, row_total in g["rows"]:
            inferred = ' <span class="note">inferred</span>' if dept == m.direct else ""
            body.append([f"{esc(m.dept(dept))}{inferred}", *(fmt_usd(cells[c], dp) if cells.get(c) else "—"
                                                              for c in projects),
                         *([fmt_usd(row_total, dp), share_cell(row_total, total_cost)] if totals else [])])
        cols = [ui.Col("Department", phone=False), *(ui.Col(identity.label(c), num=True) for c in projects),
                *([ui.Col("All projects", num=True), ui.Col("Share")] if totals else [])]
        foot = ["Total", *(fmt_usd(g["totals"][c], dp) for c in projects),
                *([fmt_usd(total_cost, dp), ""] if totals else [])]
        return ui.table(cols, body, foot=foot)

    return f"""
<section class="part">
  <h2>{title}</h2>
  <p class="note">Departments are functions, projects are repos: each cell is one department's spend in one
  project · {esc(m.dept(m.direct))} is the principal's own sessions outside any pipeline skill (the only inferred row)</p>
  {grid(shown, True)}{more(len(rest), "project", grid(rest, False))}
</section>"""


def landed_section(m: Model) -> str:
    if m.landed is None or not m.landed:
        return ""
    rows = [r for r in m.landed if r.landed or r.open or r.unchecked]
    landed_all = sum(r.landed_cost for r in m.landed)
    dp = cost_dp([r.landed_cost for r in m.landed] + [r.open_cost for r in m.landed])
    any_unchecked = any(r.unchecked for r in m.landed)
    n = m.landed_tasks
    title = (f"{n} task{'s' if n != 1 else ''} landed, at {fmt_usd(landed_all / n)} each across every department"
             if n else "No task has landed in this period")
    body = []
    for r in rows:
        unchecked = [str(r.unchecked), fmt_usd(r.unchecked_cost, dp)] if any_unchecked else []
        body.append([esc(m.dept(r.department)), str(r.landed), fmt_usd(r.landed_cost, dp),
                     fmt_usd(r.per_landed) if r.per_landed is not None else "—", str(r.open),
                     fmt_usd(r.open_cost, dp), *unchecked, fmt_usd(r.no_task_cost, dp)])
    cols = [ui.Col("Department", phone=False), ui.Col("Landed tasks", num=True), ui.Col("Their spend", num=True),
            ui.Col("Per landed task", num=True), ui.Col("Not landed", num=True), ui.Col("Their spend", num=True),
            *([ui.Col("Not checked", num=True), ui.Col("Their spend", num=True)] if any_unchecked else []),
            ui.Col("No task", num=True)]
    return f"""
<section class="part">
  <h2>{title}</h2>
  <p class="note">A task has landed when a branch it ran on merged as a pull request (asked of GitHub with
  <code>gh</code>) · a task is counted in every department that spent on it · {fmt_usd(landed_all)} went to landed
  tasks{" · not checked: the repo has no main checkout here or gh could not answer" if any_unchecked else ""}</p>
  {ui.table(cols, body)}
</section>"""


def breakdowns(m: Model) -> str:
    cells = []
    for noun, fallback, rows in m.breakdowns:
        if not rows:
            cells.append(f'<section><h3>{fallback}</h3><p class="note">No usage in this period</p></section>')
            continue
        dp = cost_dp([r["t"].cost for r in rows])
        extra = ""
        if noun == "Model" and m.unpriced:
            extra = (f'<p class="note">{status_mark(APPROACHING, "No price")} {esc(", ".join(m.unpriced))}: counted at '
                     "$0 — add them under <code>[cost.prices]</code></p>")
        cells.append(f'<section><h3>{esc(share_title(rows, fallback))}</h3>{table(noun, rows, dp, extra, glance=m.glance)}'
                     '</section>')
    return f"""
<section class="part">
  <h2>Where the spend went</h2>
  <p class="note">Four more cuts of the same total · each sorted by cost · share is of the total · a process is the
  skill, subagent type or factory capability a turn ran in (— = none)</p>
  <div class="cost-grid">{"".join(cells)}</div>
</section>"""


def sessions_section(m: Model) -> str:
    if not m.sessions:
        return ""
    dp = cost_dp([s["t"].cost for s in m.sessions])

    def rows(of: list[dict]) -> list[list[str]]:
        out = []
        for s in of:
            t = s["t"]
            when = t.first.astimezone(m.now.tzinfo).strftime("%-d %b %H:%M") if t.first else "—"
            out.append([f'<code>{esc(s["id"][:8])}</code>', esc(s["project"]), esc(s["branch"] or "—"),
                        esc(m.dept(s["department"])), esc(agent_words(s["agent"])), esc(s["task"]), esc(when),
                        f"{t.calls:,}", fmt_tokens(t.tokens), f'{s["sub_pct"]:.0f}%', fmt_usd(t.cost, dp)])
        return out

    cols = [ui.Col("Session", phone=False), ui.Col("Project"), ui.Col("Branch"), ui.Col("Department"),
            ui.Col("Agent"), ui.Col("Task"), ui.Col("Started", num=True), ui.Col("Turns", num=True),
            ui.Col("Tokens", num=True), ui.Col("Subagents", num=True), ui.Col("Cost ($)", num=True)]
    top, rest = m.sessions[:m.glance], m.sessions[m.glance:]
    share = sum(s["t"].cost for s in top) / m.spend.cost * 100 if m.spend.cost else 0
    return f"""
<section class="part">
  <h2>The {len(top)} costliest sessions took {share:.0f}% of spend</h2>
  <p class="note">A session with its subagents · department: where most of its spend went · ids are Claude Code
  session ids (the transcript's file name)</p>
  {ui.table(cols, rows(top))}{more(len(rest), "session", ui.table(cols, rows(rest)))}
</section>"""


def runtime_section(m: Model) -> str:
    rt = m.runtime
    if rt is None:
        return ""
    t = rt["total"]
    if not t.calls:
        body = '<p class="note">No runtime model calls in this period.</p>'
        title = "Run: the products' own model spend"
    else:
        dp_d = cost_dp([r["t"].cost for r in rt["departments"]])
        dp_p = cost_dp([r["t"].cost for r in rt["projects"]])
        body = (f'<div class="cost-grid"><section><h3>{esc(share_title(rt["departments"], "By the app’s department"))}</h3>'
                f'{table("Department", rt["departments"], dp_d, calls="Calls", glance=m.glance)}</section>'
                f'<section><h3>{esc(share_title(rt["projects"], "By project"))}</h3>'
                f'{table("Project", rt["projects"], dp_p, calls="Calls", glance=m.glance)}</section></div>')
        title = f"Run: the products spent {fmt_usd(t.cost)} on their own model calls"
    return f"""
<section class="part">
  <h2>{title}</h2>
  <p class="note">Runtime usage the product reports itself (<code>[efficiency] runtime_usage</code>), grouped by
  the product's own departments · separate from agent spend above, never added to it · from
  {esc(", ".join(rt["configured"]) or "—")}</p>
  {body}
</section>"""


def cache_section(m: Model) -> str:
    t = m.spend
    prompt = t.input + t.cache_write + t.cache_read
    if not prompt:
        return ""
    hit = t.cache_read / prompt * 100
    return f"""
<section class="part">
  <h2>The cache served {hit:.0f}% of every prompt</h2>
  <p class="note">Share of prompt tokens read from the cache instead of sent fresh · savings at list rates</p>
  {ui.strip([
      ("Cache hit ratio", f"{hit:.0f}%", f"{fmt_tokens(t.cache_read)} read · {fmt_tokens(t.input)} sent fresh"),
      ("Written to cache", fmt_tokens(t.cache_write), f"{fmt_usd(m.cache_premium)} paid above the input price for writing"),
      ("Saved by reading", fmt_usd(m.cache_saved), "what the cached tokens would have cost sent fresh, less their read price"),
      ("Net", fmt_usd(m.cache_saved - m.cache_premium), "saved, after the write premium"),
  ])}
</section>"""


GRID_CSS = """
.cost-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:var(--space-l) var(--space-xl)}
.cost-grid h3{margin-top:0}
@media (max-width:900px){.cost-grid{grid-template-columns:minmax(0,1fr)}}
"""
STYLE_SHEET = ui.CSS + detail.DETAIL_CSS + GRID_CSS  # the export carries the design system's sheets: it is mailed and kept


def render(m: Model) -> str:
    asof = m.now.strftime("%-d %b %Y %H:%M")
    plan = (f" · subscription {fmt_usd(m.plan_monthly, 0)}/month: a flat fee, not comparable with the period and "
            "not added" if m.plan_monthly else "")
    notes = "".join(f'<p class="note">note: {esc(n)}</p>' for n in m.notes)
    pace = f" · the monthly budget allows {fmt_usd(m.budget_pace)}/day" if m.budget_pace else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent costs</title><style>{STYLE_SHEET}</style></head>
<body><main class="wrap">
<h1>Agent costs</h1>
<p class="note">{esc(m.period.last)} · {esc(m.period.since.strftime("%-d %b"))} to {esc(asof)}</p>
{stats(m)}
<p class="note">USD at API list rates · from Claude Code session transcripts on {esc(machine_id())} · interactive
sessions, subagents and factory runs{plan} · another period: <code>factory cost page --since 7d</code></p>
{budgets_section(m)}
<section class="part"><h2>{esc(spend_trend_title(m))}</h2>
<p class="note">Daily agent spend, USD{pace}</p>
{daily_chart(m)}</section>
{grid_section(m)}
{landed_section(m)}
{breakdowns(m)}
{sessions_section(m)}
{runtime_section(m)}
{cache_section(m)}
{notes}
</main></body></html>
"""

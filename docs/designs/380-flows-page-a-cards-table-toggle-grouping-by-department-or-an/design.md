# #380: Flows page: a cards/table toggle, grouping by department or another view, and runs, tokens and cost per flow

**Design:** reviewed

## Description

The Flows page lists every flow as cards under its department and says nothing about how much a flow is used or what it
costs, so nobody can tell which flows earn their keep, which are expensive, or which never run. This change adds a
cards/table toggle, a choice of grouping (department, what starts the flow, who has it), and per flow its runs, tokens
and cost over the last 30 days, read from the same usage records and run log as the costs page and the flow page's
per-step spend, with the usage store read once per page, never once per flow.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/flow.py` | Modify | `Figures` (one flow's runs, tokens, plan and billed cost; sums; averages); `usage_of` (every project's `Usage` from ONE read of the store; `usage` calls it for one project); `flow_figures` (a project's `Figures` per flow from a `Usage`, using `spend` and the run log); `project_spend` takes the project's runs; `spend`'s docstring on showing plan + billed |
| 2 | `tests/test_flow.py` | Modify | Tests 1-4: `Figures`, `usage_of` equals `usage`, one store read, `flow_figures` against hand-worked numbers and the window's edge |
| 3 | `engine/engine/ops.py` | Modify | `FlowsFigures` and `flows_figures(settings, view, now=None)`: the catalogue's figures per flow, summed over the projects that have it; `FIGURES_DAYS` is `FLOW_WINDOW_DAYS` |
| 4 | `engine/engine/api.py` | Modify | `_flows`: the `flows` read returns each entry's `figures` (and the window, as-of time, error and unread projects) from the Desk's kept reading (`ctx.readings.ask("flows.figures", "all", …)`), never a fresh transcript scan; no second read named `flows-figures` |
| 5 | `engine/engine/desk/server.py` | Modify | Ask the kept reading `flows.figures` with `Readings.ask` behind `/flows` (first read in the background, refreshed when old) and in `warm`; the page never waits on it |
| 6 | `plugins/factory/sfactory/ui/html.py` | Modify | `choice(label, options)`: a small "one of" link group for the view, the grouping and the sort (`aria-current` on the chosen one); its CSS (tap-size links; the chosen one by weight and border) |
| 7 | `engine/engine/desk/flows_pages.py` | Modify | `view`, `group`, `sort` in the address; `GROUPS`, `SORTS`, `STARTS`; the table; the figures on a card; the window line; the "no runs", "not read yet", "not counted" and "could not be read" words; the filter box over both views |
| 8 | `engine/tests/test_flows_desk.py` | Modify | Tests 5-16: the page, both views, the groupings, the sort, the figures and their states, agreement, phone, one read |
| 9 | `engine/tests/test_api.py` | Modify | Test 17: the API read carries the same figures |
| 10 | `docs/designs/desk.md` | Modify | The Flows page's views, groupings and figures, in the paragraph that describes the page (one owner of the fact) |
| 11 | `docs/designs/380-flows-page-.../mockup.html`, `REVIEW.md` | Create | The mockup and the plain-language review (this design folder) |

No new module: the figures belong with `spend` (`sfactory/flow.py` owns what a flow cost), their per-catalogue sum with
`flows_view` (`ops.py`), and the page with `flows_pages.py`.

## Technical Design

### Data flow

```
usage store ──► cost.load() + cost.session_records(since, stage_skills={every project: its skills})   ONE read
run log     ──► runlog.runs(project, None, since)                                                       once per project
                         │
   flow.usage_of(projects, since) ──► {project: Usage}            (flow.usage(p, pid, since) = usage_of({p}, since, p's root)[p])
                         │
   flow.flow_figures(project, usage) ──► {process: Figures}       (Figures from spend(...)["total"] + the run count)
                         │
   ops.flows_figures(settings, view) ──► FlowsFigures{since, by_flow[(home, id)]: Figures, unread: ("web: why", …)}
                         │   kept as reading "flows.figures" (Readings.ask): warmed at start; refreshed when old
                         │   ──► api `flows` read (same key, same fetch)
   flows_pages.flows_page(..., figures=reading) ──► cards | table, grouped by department | starts | from
```

The costs page, the flow page and this page count the same turns: every number comes from `cost.session_records` (the
costs page's own call) and `flow.spend` (the flow page's own). A flow's figure is the sum of the flow page's
`spend()["total"]` over the projects that have the flow, so the two agree by construction.

The figures are **per flow, not a share of one bill**: `spend` gives a turn outside any recorded run to every flow that
has a step with its skill, and counts a touched session's other turns as that flow's `outside`. Two flows that share a
skill (both run `design-task`, say) both count those turns. So the page shows no sum over flows and makes no claim
that the flows add up to the costs page; its window line says so ("A turn two flows share counts in each"). A
catalogue-wide split, each turn to exactly one flow, would be a new attribution owned by `flow.py`, not something this
page adds up for itself; it is out of scope (Open Questions).

### The figures

Window: the last `FLOW_WINDOW_DAYS` (30), the window the flow page's spend already states. The page says it once, in the
lede, never a different window in a card and a table: "Runs and spend over the last 30 days. Cost is at API list
rates: plan usage, not a bill, except where billed is named. A turn two flows share counts in each. An average is the
total ÷ runs." (`ui.table` has no caption, so the lede carries it.) The table's Cost
column is headed "Cost at list rates" and its Runs column "Runs, 30 days".

| Figure | Definition |
|---|---|
| Runs | Runs of the flow in the run log that started in the window, in every project that has it (a run with no turn counts) |
| Tokens | `spend()["total"]["tokens"]` summed over those projects |
| Cost | `plan + billed` of `spend()["total"]["cost"]` summed: every turn at API list rates, as the flow page's own 30-day line and total already show it (`desk/pages.py`, the flow page's spend: `plan + billed`, with "· $X billed" beside it). The billed part is named beside the cost the same way ("· $3 billed" on a card; a "Billed" column in the table, shown only when some flow has billed spend). The build rewords `spend`'s docstring to match what its faces do: the result keeps plan and billed apart, and a face that shows their sum as the cost at list rates names the billed part beside it |
| Avg tokens, avg cost | Tokens / runs, cost / runs; "—" when the flow had no runs |
| No runs | A flow with no run in the window, counted in every project that has it, says "No runs in 30 days" (a card) or "None" (a table row) and shows no cost, never "$0" |
| Not read yet | While the reading has never completed, the page says "Spend is being read" once above the groups and draws every flow; a card says "Spend is being read"; a table row says "Being read" under Runs and leaves the other figure cells empty (never "—", which means "no runs" in an average); never zeros |
| Read failed | The reading failing wholly: "Spend could not be read: why" above the groups (`as_of` carries the error), every flow listed, cells as "Not read yet" |
| Unread project | A project whose usage can't be read is named once above the groups ("Spend not counted for web: why"). A flow's `Figures` carries `missing`, the projects of `entry.uses` that were not counted: a flow counted nowhere says "Not counted" (card and table Runs cell), never "No runs"; a flow counted in part shows its figures and "(web not counted)" after them. A flow that can't be planned in a project (its `FlowError`) is missing there the same way |

The card shows three: **runs, cost, average cost per run** ("12 runs · $48 · $4.00 a run", then "· $3 billed" when any
was billed). The table shows all five, then "Billed" when some flow in the page has billed spend, then "Starts". On a
phone `ui.table` stacks each row into labelled lines: the Flow column is the row's title (`phone=False`, so it carries
no "Flow:" label) and every figure column keeps its label (`phone=True`), so no number stands unnamed. No page-wide
horizontal scroll.

### Groupings

| Grouping (`group=`) | Groups | Why it earns a place |
|---|---|---|
| `department` (default) | The org's departments in its order, "No department" last | As today; who owns a flow's cost |
| `starts` | One group per kind in `sdlc.TRIGGER_KINDS`, in its order ("On an event", "On a schedule", "By hand"), then "Only started by another flow" for a flow with no trigger; a flow with several triggers sits under the first kind it has. The kinds come from `sdlc.TRIGGER_KINDS` (their owner); the page owns only their headings | Separates what runs by itself (the cost nobody decides each time) from what a person starts |
| `from` | "Every project", "Library: some projects", "Library: no project", then one group per project "X's own" | Shows what the library carries that nobody uses, and each project's own flows |

Considered and left out: grouping "by how often it runs". The groups would be bands (busy, quiet, never) with
thresholds that move as the window moves; a **sort** gives the answer without inventing a threshold: `sort=name`
(default), `runs`, `tokens`, `cost`, `avg`, descending for the figures, within each group. Both views show a third
link group, `ui.choice("Sort by", SORTS)`; in the table the sorted column's heading also links and carries
`aria-sort="descending"` (or `"ascending"` for name) and a "↓" after its word. Flows with no runs, not counted or not
read yet sort last under a figure sort, by name among themselves. The department chips and the project chips stay as
the filters and apply to both views and every grouping. The page's filter box (`data-filter`) filters the table's rows
in `view=table` as it filters the cards in `view=cards` (its selector names both).

### Address

`/flows?view=table&group=starts&sort=cost&department=build&project=web`: every part is optional; an unknown value is
read as the default (never an error page). The toggle, the grouping and the sort are `ui.choice` link groups, so the page works
with no script and the choice is the address (shareable, back button). Chips keep `view`, `group` and `sort` when they
link (`flows_url` takes all of them).

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where figures are computed | `sfactory/flow.py` beside `spend`; `ops` only sums per catalogue entry | One owner of what a flow cost; the Desk and the API share it (engineering rules: each face has the capability) |
| One read of the store | `usage_of(projects, since)` makes one `session_records` call with `stage_skills` for every project; `usage()` is its one-project case | Today `usage()` reads per project; the catalogue needs every project at once. One function, no copy |
| When it is read | A kept reading (`flows.figures`, key `"all"`), asked with `Readings.ask` as the Overview asks `costs`: returned at once, its first read started behind the page, refreshed when old. The Desk page and the API read ask the same key with the same fetch, so the two faces share one read | The page renders the catalogue at once; transcripts are the slow part (`ops.flow_usage` docstring); a cheap catalogue read never becomes a transcript scan |
| What a flow is summed over | `entry.uses` (the projects that have it, an action flow in every project) | A library flow runs in many projects; a project's own flow in one. A project that detached a flow keeps its old runs out of this figure: they show on that project's flow page only |
| Average | Total over runs in the window, runs from the run log | A run's spend is whatever its turns cost; turns outside a recorded run (a developer's session that matched a step by skill) add cost but no run, so the average can include them: the window line says "An average is the total ÷ runs" |
| Zero | "No runs" in words and "—" in averages | A flow that never ran is a finding, not a $0 bill |
| Colour | None carries a signal; cost is a number, the flow's kinds keep their shapes | Red-green safe by having no good/bad colour here |
| Change of state | None: a read | No flow run needed (CLAUDE.md rule 9: reads come from projections kept current) |
| Stored data | None | No migration |

### Code Examples

```python
# plugins/factory/sfactory/flow.py  (beside Usage; `usage` becomes the one-project case of `usage_of`)
@dataclass(frozen=True)
class Figures:
    """One flow's use over a window, as `spend` counts it: summed over the projects that have the flow."""
    runs: int = 0
    tokens: int = 0
    plan: float = 0.0  # cost at API list rates (the subscription's equivalent)
    billed: float = 0.0  # cost charged per call
    counted: int = 0  # projects whose spend is in these figures
    missing: tuple[str, ...] = ()  # projects that have the flow but could not be counted (unread, or the flow unplannable)

    @property
    def uncounted(self) -> bool:
        """Counted nowhere: say "Not counted", never "No runs"."""
        return bool(self.missing) and not self.counted

    @property
    def cost(self) -> float:
        return self.plan + self.billed

    @property
    def avg_tokens(self) -> float | None:
        return self.tokens / self.runs if self.runs else None

    @property
    def avg_cost(self) -> float | None:
        return self.cost / self.runs if self.runs else None

    def __add__(self, other: "Figures") -> "Figures":
        return Figures(self.runs + other.runs, self.tokens + other.tokens, self.plan + other.plan,
                       self.billed + other.billed, self.counted + other.counted, self.missing + other.missing)


def usage_of(projects: Mapping[str, sdlc.Project], since: dt.datetime, current: Path | None = None) -> dict[str, Usage]:
    """Each project's `Usage` from ONE read of the usage store: the costs page's settings (its prices and org) and one
    `session_records` call that stages every project's turns by its own skills. `current` is a repo whose config must
    load (as `cost.load`); None for the catalogue, where one project's bad config is a note, not the whole read failing."""
    from . import cost

    settings = cost.load(current)
    records = cost.session_records(settings, since, stage_skills={n: stage_skills(p) for n, p in projects.items()})
    by_project: dict[str, list[Any]] = {n: [] for n in projects}
    for r in records:
        if r.project in by_project:
            by_project[r.project].append(r)
    return {n: Usage(since, tuple(rs)) for n, rs in by_project.items()}


def usage(project: sdlc.Project, pid: str, since: dt.datetime) -> Usage:
    return usage_of({project.cfg.project: project}, since, project.cfg.root)[project.cfg.project]  # as today


def flow_figures(project: sdlc.Project, read: Usage) -> dict[str, Figures]:
    """Every flow of the project, as `project_spend` counts it, with the runs the run log holds in the window."""
    runs = runlog.runs(project.cfg.project, None, read.since)  # one query for the project, not one per flow
    out: dict[str, Figures] = {}
    for pid in sorted(project.processes):
        with contextlib.suppress(FlowError):  # a flow that can't be planned has no figure: the catalogue says why
            total = project_spend(project, pid, read.since, read)["total"]
            out[pid] = Figures(sum(r.process == pid for r in runs), int(total["tokens"]),
                               float(total["cost"]["plan"]), float(total["cost"]["billed"]), counted=1)
    return out
```

`project_spend` calls `runlog.runs(project, pid, since)` per flow; the build changes it to take the project's runs
(`runs: list[Run] | None = None`, read when not given) so `flow_figures` reads the run log once per project.

```python
# engine/engine/ops.py  (after flows_view)
FIGURES_DAYS = FLOW_WINDOW_DAYS


@dataclass(frozen=True)
class FlowsFigures:
    """Each catalogue flow's runs and spend over the window, summed over the projects that have it."""
    since: datetime
    by_flow: dict[tuple[str, str], factory_flow.Figures]  # (home, id) → figures; `missing` names what was not counted
    unread: tuple[str, ...]  # "project: why", for a project whose spend could not be counted


def flows_figures(settings: EngineSettings, view: FlowsView, now: datetime | None = None) -> FlowsFigures:
    """The figures behind the Flows page: every readable project opened once at its merged commit, the usage store read
    once for all of them (flow.usage_of), each flow summed over `entry.uses`. `now`: the clock, fixed by tests."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=FIGURES_DAYS)
    loaded: dict[str, Any] = {}
    unread: list[str] = []
    with contextlib.ExitStack() as stack:
        for project, root in sorted(view.roots.items()):
            try:
                cfg = _sdlc_repo(settings, project)[1]
                loaded[project] = stack.enter_context(factory_flow.at_ref(root, f"origin/{cfg.default_branch}"))
            except Exception as e:  # noqa: BLE001 — the factory's own words, shown on the page
                unread.append(f"{factory_identity.label(project)}: {str(e)[:200]}")
        reads = factory_flow.usage_of(loaded, since)
        per_project = {p: factory_flow.flow_figures(loaded[p], reads[p]) for p in loaded}
    def one(project: str, pid: str) -> factory_flow.Figures:  # a project not counted is named, never a zero
        return per_project.get(project, {}).get(pid) or factory_flow.Figures(missing=(project,))

    by_flow = {(x.home, x.id): sum((one(u.project, x.id) for u in x.uses), factory_flow.Figures())
               for x in view.entries}
    return FlowsFigures(since, by_flow, tuple(unread))
```

```python
# plugins/factory/sfactory/ui/html.py  (beside chips)
def choice(label: str, options: Sequence[tuple[str, str, bool]]) -> str:
    """One of a few ways to see the same list: links, each (name, where, is the one in use). CSS: `nav.choice a` is
    `min-height: var(--tap)`; the one in use is marked by weight and an underline border, not by fill colour alone."""
    return (f'<nav class="choice" aria-label="{e(label)}"><span class="note">{e(label)}</span>' + "".join(
        f'<a href="{e(href)}"{" aria-current=" + chr(34) + "true" + chr(34) if on else ""}>{e(name)}</a>'
        for name, href, on in options) + "</nav>")
```

```python
# engine/engine/desk/flows_pages.py  (additions and the changed parts of flows_page)
VIEWS = ("cards", "table")
GROUPS = {"department": "Department", "starts": "What starts it", "from": "Who has it"}
SORTS = {"name": "Name", "runs": "Runs", "tokens": "Tokens", "cost": "Cost", "avg": "Average cost"}
STARTS = {"event": "On an event", "schedule": "On a schedule", "manual": "By hand"}  # a heading per sdlc.TRIGGER_KINDS


def flows_url(**query: str) -> str:
    kept = {k: v for k, v in query.items() if v and v not in ("cards", "department", "name")}  # defaults stay out
    return "/flows" + ("?" + urlencode(kept) if kept else "")


def group_of(entry: flowlib.Entry, how: str, names: dict[str, str], total: int) -> tuple[int, str, str]:
    """(order, id, title) of the group a flow sits in under `how`."""
    if how == "starts":  # the kinds are sdlc.TRIGGER_KINDS'; only their headings are the page's
        kinds = {k for t in entry.triggers for k in sdlc.TRIGGER_KINDS if k in t}
        first = next((i for i, k in enumerate(sdlc.TRIGGER_KINDS) if k in kinds), None)
        if first is None:
            return len(sdlc.TRIGGER_KINDS), "called", "Only started by another flow"
        kind = sdlc.TRIGGER_KINDS[first]
        return first, kind, STARTS[kind]
    if how == "from":
        if entry.home:
            return 4, f"own-{entry.home}", f"{project_label(entry.home)}’s own"
        if entry.everywhere:
            return 0, "all", "Every project"
        return (1, "some", "Library: some projects") if entry.uses else (2, "none", "Library: no project")
    return 0, entry.department or "none", names.get(entry.department, NONE)


def figures_words(f: flow.Figures | None, window: int) -> str:
    """The card's line: what decides, in words; plain text, the caller escapes."""
    if f is None:
        return "Spend is being read"
    if f.uncounted:
        return "Not counted"
    part = f" ({', '.join(map(project_label, f.missing))} not counted)" if f.missing else ""
    if not f.runs:
        return f"No runs in {window} days{part}"
    billed = f" · {ui_fmt.usd(f.billed)} billed" if f.billed else ""  # as the flow page names it
    return f"{plural(f.runs, 'run')} · {ui_fmt.usd(f.cost)} · {ui_fmt.usd(f.avg_cost)} a run{billed}{part}"


def figures_table(rows: list[tuple[flowlib.Entry, str, flow.Figures | None]], window: int, sort: str,
                  billed: bool) -> str:
    """The flows of one group as rows to compare: the title, then runs, tokens, cost, the two averages, billed (when
    any flow on the page has billed spend) and what starts it. Every figure column keeps its phone label; the title is
    the row's title on a phone. Headings link to their sort (`flows_url(sort=…)`); the sorted one says so."""
    head = [ui.Col("Flow", phone=False), ui.Col(f"Runs, {window} days", num=True), ui.Col("Tokens", num=True),
            ui.Col("Cost at list rates", num=True), ui.Col("Avg tokens", num=True), ui.Col("Avg cost", num=True),
            *([ui.Col("Billed", num=True)] if billed else []), ui.Col("Starts")]
    body = []
    for x, starts, f in rows:
        if f is None or f.uncounted:  # words, and empty figure cells: never "—", which means "no runs"
            cells = ["Being read" if f is None else "Not counted", "", "", "", ""]
        elif not f.runs:
            cells = ["None", "—", "—", "—", "—"]
        else:
            cells = [f"{f.runs:,}", ui_fmt.tokens(f.tokens), ui_fmt.usd(f.cost), ui_fmt.tokens(f.avg_tokens),
                     ui_fmt.usd(f.avg_cost)]
        if f is not None and f.missing and not f.uncounted:
            cells[0] += f" ({e(', '.join(map(project_label, f.missing)))} not counted)"
        extra = [ui_fmt.usd(f.billed) if f and f.billed else ""] if billed else []
        body.append([link(entry_url(x), x.name), *cells, *extra, e(starts)])
    return str(ui.table(head, body))
```

`flows_page` gains `figures: Reading[ops.FlowsFigures] | None`: it reads `view`, `group`, `sort` from `args` (an unknown
value falls back to the default), lays the toggle (`ui.choice("View", …)`), the grouping (`ui.choice("Group by", …)`)
and the sort (`ui.choice("Sort by", …)`) above the chips, sorts the filtered flows by `sort` (no runs, not counted and
not read yet last, by name), buckets them with `group_of`, and per group draws `ui.flow_cards` (with `figures_words` as
one more card line) or `figures_table` (`billed` true when any flow on the page has billed spend); the department group
keeps its `dept-<id>` anchors, others use `group-<id>`; the lede gains the window line ("The figures") with
`as_of(figures)` when read; above the groups go "Spend is being read" before the first read, "Spend could not be read:
why" when it failed, and "Spend not counted for …" for unread projects. The filter box's selector covers the cards and
the table's rows. The table's column headings are links (`flows_url(sort=…)`), the sorted one with `aria-sort` and "↓".
The whole function is written out by the build from these helpers; the text above fixes its contract, the tests below
fix its behaviour.

```python
# engine/engine/desk/server.py  (the /flows branch and warm)
        if path in ("/flows", "/flows/one"):
            catalogue = ops.flows_view(settings)
            github = self.github.repos([Path(r) for r in catalogue.roots.values()])
            if path == "/flows":
                # never waits: the first read starts behind the page, an old one refreshes (as the Overview's costs)
                figures = self.readings.ask("flows.figures", "all", partial(ops.flows_figures, settings, catalogue))
                return Response(200, flows_pages.flows_page(settings, catalogue, github, args, form, figures))
```

and in `warm`, beside the other warmed reads: the same `ask("flows.figures", "all", …)` so the first visit finds it read.

```python
# engine/engine/api.py  (the `flows` read)
def _flows(ctx: Ctx, p: dict[str, str]) -> Any:  # READS["flows"] calls it in place of the bare ops.flows_view
    view = ops.flows_view(ctx.settings)
    figures = ctx.readings.ask("flows.figures", "all", partial(ops.flows_figures, ctx.settings, view))  # the Desk's read
    ...  # each entry gains "figures": its Figures as a dict, or None while never read;
         # the read gains "figures_as_of", "figures_since", "figures_error" and "figures_unread"
```

## Constraints & Verification

- Names: `Figures`, `usage_of`, `flow_figures` in `sfactory/flow.py`; `FlowsFigures`, `flows_figures` in `ops.py`;
  `ui.choice`; `GROUPS`, `SORTS`, `group_of`, `figures_words`, `figures_table` in `flows_pages.py`. No second spend
  calculation: the page never sums turns itself.
- The usage store is read once per `flows_figures` (one `session_records` call); a test counts the calls and fails at 2.
- `flow.usage` keeps its signature and result (the flow page's output is unchanged: its tests stay green).
- Errors: a project that can't be opened is in `unread` and the rest are counted; the reading failing wholly shows
  "Spend could not be read: why" with the flows still listed (`as_of` carries the error); no traceback on a page.
- Phone: each table row stacks into labelled lines under the flow's name (`ui.table`'s phone form; only the Flow
  column is `phone=False`); no horizontal scroll of the page; cards keep their one column grid; the `ui.choice` links
  are at least the tap size (`--tap`).
- No colour carries a signal; every state is a word ("Being read", "Not counted", "None"), never a bare mark.
- Do not add a group by run counts, a second window, a per-flow read of the store, or a write of any kind.
- The gate is `factory verify` (`factory verify --list` shows it).

## Testing Approach

Tiers in the testing practice's words: **unit** calls one function with its inputs (`flows_page`, `figures_words` and
`figures_table` take a built `Reading`, so markup checks need no served desk); **integration** goes through the served
desk or the API with the fixture's usage store and run log. The clock is fixed: `flows_figures(..., now=NOW)` and
records and runs seeded relative to `NOW`. No sleep and no polling: the `Served` desk's `Readings(background=False)`
reads inline, so "not read yet" and "could not be read" are tested by calling `flows_page` with an unread `Reading` and
one carrying an error. Money is compared with `assertAlmostEqual(places=6)`, never `==`; rendered strings are checked
against values worked out by hand in the test's comment.

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `Figures` sums and averages | `tests/test_flow.py` | unit | `+` adds each part, `counted` and `missing` included; averages are `None` at 0 runs; `cost` is plan plus billed; `uncounted` only when nothing was counted |
| 2 | `usage_of` equals `usage` | `tests/test_flow.py` | unit | For one project the two give the same records (the flow page's figures are unchanged) |
| 3 | One store read | `tests/test_flow.py` | unit | `usage_of` over three projects calls `session_records` once |
| 4 | `flow_figures` against known numbers | `tests/test_flow.py` | unit | Seeded with fixed tokens at the test settings' prices, `NOW` fixed: 2 runs and 3,000 tokens give the hand-worked plan and billed (comment shows the arithmetic); a run and a turn at `NOW − 31 days` are left out, at `NOW − 29 days` counted; equals `project_spend(...)["total"]`; two flows sharing a skill both count one turn outside any run; a flow raising `FlowError` is absent (so `ops` marks it missing) |
| 5 | Default is cards by department | `engine/tests/test_flows_desk.py` | unit (`flows_page`) | No query: department groups, cards, with the figures line and the window line |
| 6 | The toggle | same | unit (`flows_page`) | `view=table` draws a table of the same flows under the same filters, `view=cards` the cards; `aria-current` on the one in use; an unknown view is cards; the filter box's selector names the table's rows in `view=table` |
| 7 | Both views, same filters | same | unit (`flows_page`) | `department=` and `project=` give the same flow names in both views |
| 8 | Groupings | same | unit (`flows_page`) | `group=starts` and `group=from` put each flow once under the right heading; a flow with no trigger is under "Only started by another flow"; an unknown group is department |
| 9 | Figures as shown | same | unit (`figures_words`, `figures_table`) | Given `Figures(runs=2, tokens=3000, plan=0.16, billed=0.04, counted=1)` (cost $0.20, $0.10 a run, 1,500 tokens a run: no rounding at stake): the card reads "2 runs · $0.20 · $0.10 a run · $0.04 billed"; the row holds 2, the tokens and averages as `ui_fmt.tokens` writes 3,000 and 1,500, "$0.20", "$0.10", "$0.04"; the "Billed" column only when `billed=True` |
| 10 | No runs says so | same | unit (`figures_words`, `figures_table`) | `Figures(counted=1)`: "No runs in 30 days" / "None" and "—" averages; no "$0" anywhere |
| 11 | Not read yet, read failed | same | unit (`flows_page`) | With an unread `Reading`, in both views: every flow listed, "Spend is being read", table rows "Being read" with empty figure cells (no zeros, no "—"); with a `Reading` carrying an error: "Spend could not be read" and its reason |
| 12 | Agreement through the desk | same | integration | Served desk, records and runs seeded whole days inside the window (the served page reads the real clock): a flow in two projects shows the sum of its two flow pages' 30-day totals (`assertAlmostEqual`); a turn two flows share appears in both; the lede holds "A turn two flows share counts in each"; no sum over flows on the page |
| 13 | One read per page | same | integration | Served desk with 30 flows over two projects: `/flows` calls `session_records` once (counted) |
| 14 | Phone | same | unit (`figures_table`) | Every figure cell carries its column's phone label and the Flow cell none (`ui.table`'s stacked form) |
| 15 | Sort | same | unit (`flows_page`) | `sort=cost` orders each group by cost, descending, in both views, with no-run and not-counted flows last by name; name is the default; the sorted heading has `aria-sort` |
| 16 | Projects not counted | same | unit (`ops.flows_figures` with a fake catalogue) and unit (`flows_page`) | An unopenable project is in `unread` and named above the groups; a flow used only by it says "Not counted", never "No runs"; a flow it shares says "(web not counted)" after the other project's figures; a flow raising `FlowError` in one project is missing there the same way |
| 17 | API carries the figures | `engine/tests/test_api.py` | integration | `GET /api/v1/flows` entries have `figures` equal to the page's, from the same kept reading (a page then an API call call `session_records` once); with an unread reading they are `null`, never zeros |

Reuse `Fixture`, `make_project`, `flow_file` and the `Served` desk of `test_flows_desk.py`; seed usage the way
`tests/test_flow.py` seeds records for `spend`.

## Implementation Checklist

1. [x] Add `Figures`, `usage_of` and `flow_figures` to `plugins/factory/sfactory/flow.py`; make `usage` call `usage_of` with its root as `current`; let `project_spend` take the project's runs; reword `spend`'s docstring on showing plan + billed.
2. [x] Add tests 1-4 to `tests/test_flow.py` and make them pass.
3. [x] Add `FlowsFigures` and `flows_figures` (with `now` for tests, and `missing` for every project not counted) to `engine/engine/ops.py`.
4. [x] Add `choice` and its CSS to `plugins/factory/sfactory/ui/html.py`.
5. [x] Rewrite `engine/engine/desk/flows_pages.py`'s `flows_page` with `view`, `group`, `sort`, `GROUPS`, `SORTS`, `STARTS`, `group_of`, `figures_words` and `figures_table`, the window line, the state notes and the filter box over both views.
6. [x] Ask the `flows.figures` reading with `Readings.ask` in `engine/engine/desk/server.py` (the `/flows` branch and `warm`).
7. [x] Add `_flows` to `engine/engine/api.py`: the `flows` read with the figures from the same kept reading.
8. [x] Add tests 5-16 to `engine/tests/test_flows_desk.py` and test 17 to `engine/tests/test_api.py`.
9. [x] Update the Flows page paragraph in `docs/designs/desk.md`.
10. [x] Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [x] `/flows?view=table` shows a table and `/flows?view=cards` the cards, both in the address, both listing the same flows under the same `department` and `project` filters (tests 6, 7).
- [x] `/flows?group=department|starts|from` groups every flow once; `sort=` orders within each group in both views; each choice is a `ui.choice` link group on the page (tests 8, 15).
- [x] A card shows runs, cost and average cost per run (and billed when any); the table shows runs, tokens, cost, average tokens and average cost, and "Billed" when some flow has billed spend; the page names the 30 day window and that cost is at list rates (tests 9, 5).
- [x] A flow with no runs says "No runs in 30 days", never a zero cost; before the reading completes the page says "Spend is being read" in both views; a flow its projects could not count says "Not counted", never "No runs" (tests 10, 11, 16).
- [x] A flow's figures equal `project_spend(...)["total"]` summed over its projects, from the records the costs page counts; the page shows no sum over flows and says a turn two flows share counts in each (tests 4, 12).
- [x] The usage store is read once per page and once per `flows_figures` (tests 3, 13).
- [x] On a phone every figure in a table row is labelled and the flow's name is the row's title; no signal is carried by colour (test 14).
- [x] The `flows` API read carries the same figures from the Desk's kept reading, `null` before the first read (test 17).
- [x] `factory verify` passes.

## Open Questions

- [x] Cost = plan + billed as one figure. Settled at review: yes, with the billed part named beside it ("· $3 billed"; a "Billed" column only when some flow has any), because the flow page already shows its cost that way and `spend`'s docstring is reworded in this change to say so.
- [ ] Grouping by how often a flow runs was left out for a sort. Recommended: keep the sort, because bands need thresholds that move with the window.
- [ ] These criteria cannot be looked at: this project has no [look] serve (no sideways scroll at phone width, readable in both themes). Recommended: add one (docs/factory-toml.md#look in software-factory); a later design or review can then look at these pages.
- [ ] The task store was not readable in this unattended run (sandbox); the ask was read from the GitHub issue (#380). Recommended: confirm the issue body is the current ask.
- [ ] A catalogue-wide split of spend (each turn to exactly one flow, with what no flow claims named) is left out: `spend` gives a shared turn to every flow that has its skill. Recommended: leave it out of this task and file it as its own if a sum over flows is wanted, because it is a new attribution rule that belongs in `flow.py` and changes what the flow page shows.
- [ ] Build: `Readings.ask` needs the kind declared, and the design's file list did not name `engine/engine/readings.py`. Recommended (done): one `Reader("flows.figures", "the session transcripts and the run log", fresh=120, stale=900)` beside `costs`, the same freshness as the costs page's reading.
- [ ] Build: linked, sorted table headings (`aria-sort`, "↓") need `ui.table` to draw a heading as a link, which it could not. Recommended (done): `ui.Col` gains `href` and `sort` (drawn by one `_head` helper in `ui/html.py`), and `figures_table` takes `sort_url` so a heading keeps the page's view, grouping and filters.
- [ ] Build: `FIGURES_DAYS = FLOW_WINDOW_DAYS` sits beside `FLOW_WINDOW_DAYS` (defined later in `ops.py` than `flows_view`), and `group_of` orders departments by the org's order (the design's sketch returned 0 for every department). Recommended: keep both; neither changes the contract.
- [ ] Build: `warm` asks `flows.figures` with the catalogue read inside the fetch, so the Desk's start does not wait on reading every repo. Recommended: keep it; the page's own ask passes the catalogue it already has.
- [ ] Build: the Desk's link crawl (`engine/tests/test_desk_links.py`) reads every distinct address, and view × grouping × sort × the filter chips gave `/flows` some 540 of them, past its 400-page limit. Recommended (done): the crawl reads each `/flows` presentation (view, group, sort) once and the filters in full under the default one; raising the limit instead would add minutes to every gate run.

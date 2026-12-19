# #380: Flows page: a cards/table toggle, grouping by department or another view, and runs, tokens and cost per flow

**Design:** awaiting review

## Description

The Flows page lists every flow as cards under its department and says nothing about how much a flow is used or what it
costs, so nobody can tell which flows earn their keep, which are expensive, or which never run. This change adds a
cards/table toggle, a choice of grouping (department, what starts the flow, who has it), and per flow its runs, tokens
and cost over the last 30 days, read from the same usage records and run log as the costs page and the flow page's
per-step spend, with the usage store read once per page, never once per flow.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/flow.py` | Modify | `Figures` (one flow's runs, tokens, plan and billed cost; sums; averages); `usage_of` (every project's `Usage` from ONE read of the store; `usage` calls it for one project); `flow_figures` (a project's `Figures` per flow from a `Usage`, using `spend` and the run log) |
| 2 | `tests/test_flow.py` | Modify | Tests 1-4: `Figures`, `usage_of` equals `usage`, `flow_figures` equals `spend()["total"]`, one store read |
| 3 | `engine/engine/ops.py` | Modify | `FlowsFigures` and `flows_figures(settings, view)`: the catalogue's figures per flow, summed over the projects that have it; `FIGURES_DAYS` is `FLOW_WINDOW_DAYS` |
| 4 | `engine/engine/api.py` | Modify | `flows` read returns each entry's `figures` (and the window) from the same `ops.flows_figures`; `flows-figures` is not a second read |
| 5 | `engine/engine/desk/server.py` | Modify | Keep the figures as one reading (`flows.figures`), warm it at start, refresh behind `/flows`; the page never waits on it |
| 6 | `plugins/factory/sfactory/ui/html.py` | Modify | `choice(label, options)`: a small "one of" link group for the view and the grouping (`aria-current` on the chosen one); its CSS |
| 7 | `engine/engine/desk/flows_pages.py` | Modify | `view`, `group`, `sort` in the address; `GROUPS`; the table; the figures on a card; the window line; the "no runs" and "not read yet" words |
| 8 | `engine/tests/test_flows_desk.py` | Modify | Tests 5-16: the page, both views, the groupings, the figures, agreement, phone, one read |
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
   flow.usage_of(projects, since) ──► {project: Usage}            (flow.usage(p, pid, since) = usage_of({p}, since)[p])
                         │
   flow.flow_figures(project, usage) ──► {process: Figures}       (Figures from spend(...)["total"] + the run count)
                         │
   ops.flows_figures(settings, view) ──► FlowsFigures{since, by_flow[(home, id)]: Figures, unread: ("web: why", …)}
                         │   kept as reading "flows.figures"; warmed at start; refreshed behind the page
   flows_pages.flows_page(..., figures=reading) ──► cards | table, grouped by department | starts | from
```

The costs page, the flow page and this page count the same turns: every number comes from `cost.session_records` (the
costs page's own call) and `flow.spend` (the flow page's own). A flow's figure is the sum of the flow page's
`spend()["total"]` over the projects that have the flow, so the two agree by construction; the costs page counts the
same records, so the sum of every flow's tokens never exceeds the costs page's tokens for the same window (turns no
flow claims are the difference).

### The figures

Window: the last `FLOW_WINDOW_DAYS` (30), the window the flow page's spend already states. The page says it once, in the
lede, "Runs and spend: the last 30 days", and the table's column group repeats it as a caption, never a different
window in a card and a table.

| Figure | Definition |
|---|---|
| Runs | Runs of the flow in the run log that started in the window, in every project that has it (a run with no turn counts) |
| Tokens | `spend()["total"]["tokens"]` summed over those projects |
| Cost | `plan + billed` of `spend()["total"]["cost"]` summed: every turn at API list rates, as the costs page counts; the table has a "Charged per call" column, shown only when some flow has billed spend, so plan and billed are never one bill |
| Avg tokens, avg cost | Tokens / runs, cost / runs; "—" when the flow had no runs |
| No runs | A flow with no run in the window says "No runs in 30 days" (a card) or "None" (a table row) and shows no cost, never "$0" |
| Not read yet | While the reading has never completed, the page says "Spend is being read" in place of the figures and draws every flow; never zeros |
| Unread project | A project whose usage can't be read is named once above the groups ("Spend not counted for web: why"); its flows say "Not counted" for that part |

The card shows three: **runs, cost, average cost per run** ("12 runs · $48 · $4.00 a run"). The table shows all five
and, on a phone, runs and cost only (the row's title is the flow); the rest is in the row's stacked lines
(`ui.Col(phone=...)`).

### Groupings

| Grouping (`group=`) | Groups | Why it earns a place |
|---|---|---|
| `department` (default) | The org's departments in its order, "No department" last | As today; who owns a flow's cost |
| `starts` | "On an event", "On a schedule", "By hand"; a flow with several triggers sits under the first of those it has | Separates what runs by itself (the cost nobody decides each time) from what a person starts |
| `from` | "Every project", "Library: some projects", "Library: no project", then one group per project "X's own" | Shows what the library carries that nobody uses, and each project's own flows |

Considered and left out: grouping "by how often it runs". The groups would be bands (busy, quiet, never) with
thresholds that move as the window moves; a **sort** gives the answer without inventing a threshold: `sort=name`
(default), `runs`, `tokens`, `cost`, `avg`, descending for the figures, within each group, by the table's column
headings (links; a card list takes the same `sort`). The department chips and the project chips stay as the filters
and apply to both views and every grouping.

### Address

`/flows?view=table&group=starts&sort=cost&department=build&project=web`: every part is optional; an unknown value is
read as the default (never an error page). The toggle and the grouping are `ui.choice` link groups, so the page works
with no script and the choice is the address (shareable, back button). Chips keep `view`, `group` and `sort` when they
link (`flows_url` takes all of them).

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| Where figures are computed | `sfactory/flow.py` beside `spend`; `ops` only sums per catalogue entry | One owner of what a flow cost; the Desk and the API share it (engineering rules: each face has the capability) |
| One read of the store | `usage_of(projects, since)` makes one `session_records` call with `stage_skills` for every project; `usage()` is its one-project case | Today `usage()` reads per project; the catalogue needs every project at once. One function, no copy |
| When it is read | A kept reading (`flows.figures`), warmed and refreshed behind the page like `flow.usage` | The page renders the catalogue at once; transcripts are the slow part (`ops.flow_usage` docstring) |
| What a flow is summed over | `entry.uses` (the projects that have it, an action flow in every project) | A library flow runs in many projects; a project's own flow in one. A project that detached a flow keeps its old runs out of this figure: they show on that project's flow page only |
| Average | Total over runs in the window, runs from the run log | A run's spend is whatever its turns cost; turns outside a recorded run (a developer's session that matched a step by skill) add cost but no run, so the average can include them: the table's header note says "Average = total ÷ runs" |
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
                       self.billed + other.billed)


def usage_of(projects: Mapping[str, sdlc.Project], since: dt.datetime) -> dict[str, Usage]:
    """Each project's `Usage` from ONE read of the usage store: the costs page's settings (its prices and org) and one
    `session_records` call that stages every project's turns by its own skills."""
    from . import cost

    settings = cost.load(next((p.cfg.root for p in projects.values()), None))
    records = cost.session_records(settings, since, stage_skills={n: stage_skills(p) for n, p in projects.items()})
    by_project: dict[str, list[Any]] = {n: [] for n in projects}
    for r in records:
        if r.project in by_project:
            by_project[r.project].append(r)
    return {n: Usage(since, tuple(rs)) for n, rs in by_project.items()}


def usage(project: sdlc.Project, pid: str, since: dt.datetime) -> Usage:
    return usage_of({project.cfg.project: project}, since)[project.cfg.project]


def flow_figures(project: sdlc.Project, read: Usage) -> dict[str, Figures]:
    """Every flow of the project, as `project_spend` counts it, with the runs the run log holds in the window."""
    runs = runlog.runs(project.cfg.project, None, read.since)  # one query for the project, not one per flow
    out: dict[str, Figures] = {}
    for pid in sorted(project.processes):
        with contextlib.suppress(FlowError):  # a flow that can't be planned has no figure: the catalogue says why
            total = project_spend(project, pid, read.since, read)["total"]
            out[pid] = Figures(sum(r.process == pid for r in runs), int(total["tokens"]),
                               float(total["cost"]["plan"]), float(total["cost"]["billed"]))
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
    by_flow: dict[tuple[str, str], factory_flow.Figures]  # (home, id) → figures; a flow with no run is Figures()
    unread: tuple[str, ...]  # "project: why", for a project whose spend could not be counted


def flows_figures(settings: EngineSettings, view: FlowsView) -> FlowsFigures:
    """The figures behind the Flows page: every readable project opened once at its merged commit, the usage store read
    once for all of them (flow.usage_of), each flow summed over `entry.uses`."""
    since = datetime.now(timezone.utc) - timedelta(days=FIGURES_DAYS)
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
    by_flow = {
        (x.home, x.id): sum((per_project.get(u.project, {}).get(x.id, factory_flow.Figures()) for u in x.uses),
                            factory_flow.Figures())
        for x in view.entries}
    return FlowsFigures(since, by_flow, tuple(unread))
```

```python
# plugins/factory/sfactory/ui/html.py  (beside chips)
def choice(label: str, options: Sequence[tuple[str, str, bool]]) -> str:
    """One of a few ways to see the same list: links, each (name, where, is the one in use)."""
    return (f'<nav class="choice" aria-label="{e(label)}"><span class="note">{e(label)}</span>' + "".join(
        f'<a href="{e(href)}"{" aria-current=" + chr(34) + "true" + chr(34) if on else ""}>{e(name)}</a>'
        for name, href, on in options) + "</nav>")
```

```python
# engine/engine/desk/flows_pages.py  (additions and the changed parts of flows_page)
VIEWS = ("cards", "table")
GROUPS = {"department": "Department", "starts": "What starts it", "from": "Who has it"}
SORTS = {"name": "Name", "runs": "Runs", "tokens": "Tokens", "cost": "Cost", "avg": "Average cost"}


def flows_url(**query: str) -> str:
    kept = {k: v for k, v in query.items() if v and v not in ("cards", "department", "name")}  # defaults stay out
    return "/flows" + ("?" + urlencode(kept) if kept else "")


def group_of(entry: flowlib.Entry, how: str, names: dict[str, str], total: int) -> tuple[int, str, str]:
    """(order, id, title) of the group a flow sits in under `how`."""
    if how == "starts":
        kinds = {k for t in entry.triggers for k in ("event", "schedule", "manual") if k in t}
        first = next((i for i, k in enumerate(("event", "schedule", "manual")) if k in kinds), 2)
        return first, ("event", "schedule", "hand")[first], ("On an event", "On a schedule", "By hand")[first]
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
    if not f.runs:
        return f"No runs in {window} days"
    return f"{plural(f.runs, 'run')} · {ui_fmt.usd(f.cost)} · {ui_fmt.usd(f.avg_cost)} a run"


def figures_table(rows: list[tuple[flowlib.Entry, str, flow.Figures | None]], window: int, sort: str, url) -> str:
    """The flows of one group as rows to compare: the title, then runs, tokens, cost and the two averages."""
    head = [ui.Col("Flow"), ui.Col(f"Runs, {window} days", num=True), ui.Col("Tokens", num=True, phone=False),
            ui.Col("Cost", num=True), ui.Col("Avg tokens", num=True, phone=False),
            ui.Col("Avg cost", num=True, phone=False), ui.Col("Starts", phone=False)]
    body = []
    for x, starts, f in rows:
        ran = f is not None and f.runs > 0
        body.append([link(entry_url(x), x.name), "…" if f is None else f"{f.runs:,}" if ran else "None",
                     ui_fmt.tokens(f.tokens) if ran and f else "—", ui_fmt.usd(f.cost) if ran and f else "—",
                     ui_fmt.tokens(f.avg_tokens) if ran and f else "—",
                     ui_fmt.usd(f.avg_cost) if ran and f else "—", e(starts)])
    return str(ui.table(head, body))
```

`flows_page` gains `figures: Reading[ops.FlowsFigures] | None`: it reads `view`, `group`, `sort` from `args` (an unknown
value falls back to the default), lays the toggle (`ui.choice("View", …)`) and the grouping (`ui.choice("Group by", …)`)
above the chips, sorts the filtered flows by `sort`, buckets them with `group_of`, and per group draws `ui.flow_cards`
(with `figures_words` as one more card line) or `figures_table`; the department group keeps its `dept-<id>` anchors,
others use `group-<id>`; the lede gains "Runs and spend: the last 30 days." with `as_of(figures)` when read; an
unreadable project is the "Spend not counted for …" note. The table's column headings are links (`flows_url(sort=…)`).
The whole function is written out by the build from these helpers; the text above fixes its contract, the tests below
fix its behaviour.

```python
# engine/engine/desk/server.py  (the /flows branch and warm)
        if path in ("/flows", "/flows/one"):
            catalogue = ops.flows_view(settings)
            github = self.github.repos([Path(r) for r in catalogue.roots.values()])
            if path == "/flows":
                figures = self.readings.of("flows.figures").peek("all")  # never waits: the page draws without it
                if figures.read_at is None:
                    self.readings.of("flows.figures").refresh("all", partial(ops.flows_figures, settings, catalogue))
                return Response(200, flows_pages.flows_page(settings, catalogue, github, args, form, figures))
```

and in `warm`: `self.readings.of("flows.figures").refresh("all", lambda: ops.flows_figures(settings, ops.flows_view(settings)))`.

## Constraints & Verification

- Names: `Figures`, `usage_of`, `flow_figures` in `sfactory/flow.py`; `FlowsFigures`, `flows_figures` in `ops.py`;
  `ui.choice`; `GROUPS`, `SORTS`, `group_of`, `figures_words`, `figures_table` in `flows_pages.py`. No second spend
  calculation: the page never sums turns itself.
- The usage store is read once per `flows_figures` (one `session_records` call); a test counts the calls and fails at 2.
- `flow.usage` keeps its signature and result (the flow page's output is unchanged: its tests stay green).
- Errors: a project that can't be opened is in `unread` and the rest are counted; the reading failing wholly shows
  "Spend could not be read: why" with the flows still listed (`as_of` carries the error); no traceback on a page.
- Phone: the table has the title, runs and cost on a phone and the other columns in its stacked lines; no horizontal
  scroll of the page; cards keep their one column grid.
- No colour carries a signal; every state is a word.
- Do not add a group by run counts, a second window, a per-flow read of the store, or a write of any kind.
- The gate is `factory verify` (`factory verify --list` shows it).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `Figures` sums and averages | `tests/test_flow.py` | unit | `+` adds each part; averages are `None` at 0 runs; `cost` is plan plus billed |
| 2 | `usage_of` equals `usage` | `tests/test_flow.py` | unit | For one project the two give the same records (the flow page's figures are unchanged) |
| 3 | One store read | `tests/test_flow.py` | unit | `usage_of` over three projects calls `session_records` once |
| 4 | `flow_figures` equals the flow page | `tests/test_flow.py` | unit | For each flow, tokens and cost equal `project_spend(...)["total"]`; runs equal the run log's count in the window |
| 5 | Default is cards by department | `engine/tests/test_flows_desk.py` | desk, in-process | `/flows` as before: department groups, cards, with the new figures line |
| 6 | The toggle | same | desk | `view=table` shows a table of the same flows under the same filters; `view=cards` the cards; the choice is in the links; an unknown view is cards |
| 7 | Both views, same filters | same | desk | `department=` and `project=` give the same flow names in both views |
| 8 | Groupings | same | desk | `group=starts` and `group=from` put each flow once under the right heading; an unknown group is department |
| 9 | Figures per flow | same | desk | Seeded usage and runs: a card says "N runs · $X · $Y a run"; the table row holds the five figures |
| 10 | No runs says so | same | desk | A flow with no run says "No runs in 30 days" / "None", no "$0" |
| 11 | Not read yet | same | desk | Before the reading completes the page lists the flows and says "Spend is being read" (no zeros) |
| 12 | Agreement | same | desk | A flow's figures equal its flow page's total; the sum of every flow's tokens is at most the costs page's for the window |
| 13 | One read per page | same | desk | Rendering 30 flows reads the usage store once (counted) |
| 14 | Phone | same | desk | The table's phone columns are the title, runs and cost; the other columns are marked `phone=False` |
| 15 | Sort | same | desk | `sort=cost` orders each group by cost, descending; name is the default |
| 16 | An unreadable project | same | desk | It is named; the other projects' flows are counted |
| 17 | API carries the figures | `engine/tests/test_api.py` | api | `GET /api/v1/flows` entries have `figures` equal to the page's |

Reuse `Fixture`, `make_project`, `flow_file` and the `Served` desk of `test_flows_desk.py`; seed usage the way
`tests/test_flow.py` seeds records for `spend`.

## Looks

None declared: this project has no `[look] serve` (`factory config` shows `look.serve` empty), so no page can be looked
at. The visual criteria are under Open Questions.

## Implementation Checklist

1. Add `Figures`, `usage_of` and `flow_figures` to `plugins/factory/sfactory/flow.py`; make `usage` call `usage_of`; let `project_spend` take the project's runs.
2. Add tests 1-4 to `tests/test_flow.py` and make them pass.
3. Add `FlowsFigures` and `flows_figures` to `engine/engine/ops.py`.
4. Add `choice` and its CSS to `plugins/factory/sfactory/ui/html.py`.
5. Rewrite `engine/engine/desk/flows_pages.py`'s `flows_page` with `view`, `group`, `sort`, `GROUPS`, `group_of`, `figures_words` and `figures_table`.
6. Wire the `flows.figures` reading into `engine/engine/desk/server.py` (the `/flows` branch and `warm`).
7. Add the figures to the `flows` read in `engine/engine/api.py`.
8. Add tests 5-16 to `engine/tests/test_flows_desk.py` and test 17 to `engine/tests/test_api.py`.
9. Update the Flows page paragraph in `docs/designs/desk.md`.
10. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `/flows?view=table` shows a table and `/flows?view=cards` the cards, both in the address, both listing the same flows under the same `department` and `project` filters (tests 6, 7).
- [ ] `/flows?group=department|starts|from` groups every flow once; the choice is a `ui.choice` link group on the page (test 8).
- [ ] A card shows runs, cost and average cost per run; the table shows runs, tokens, cost, average tokens and average cost; the page names the 30 day window (tests 9, 5).
- [ ] A flow with no runs says "No runs in 30 days", never a zero cost; before the reading completes the page says "Spend is being read" (tests 10, 11).
- [ ] A flow's figures equal `project_spend(...)["total"]` summed over its projects, from the records the costs page counts (tests 4, 12).
- [ ] The usage store is read once per page and once per `flows_figures` (tests 3, 13).
- [ ] The table's phone columns are the title, runs and cost, and no signal is carried by colour (test 14).
- [ ] The `flows` API read carries the same figures (test 17).
- [ ] `factory verify` passes.

## Open Questions

- [ ] Cost = plan + billed as one figure. Recommended: yes, with the "Charged per call" column only when some flow has billed spend, because the costs page counts every turn at list rates and the totals must agree with it; the flow page keeps the two apart.
- [ ] Grouping by how often a flow runs was left out for a sort. Recommended: keep the sort, because bands need thresholds that move with the window.
- [ ] These criteria cannot be looked at: this project has no [look] serve (no sideways scroll at phone width, readable in both themes). Recommended: add one (docs/factory-toml.md#look in software-factory); a later design or review can then look at these pages.
- [ ] The task store was not readable in this unattended run (sandbox); the ask was read from the GitHub issue (#380). Recommended: confirm the issue body is the current ask.

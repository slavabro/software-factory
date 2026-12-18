# #367: The Flows page opens a step's details in the side panel, read only, without picking a project first

**Design:** awaiting review

## Description

A flow's page in the Desk (Flows) draws the flow, but its steps open nothing, and the page says "Read only here: open
it in a project to change a step." The flow there is the **base flow**, the one that applies to every project; a
project may patch it or copy it. Today a person must pick a project to read a step that belongs to the flow. This change
makes the Flows page and a project's flow page **one page, with one step panel and one set of sections, parameterised
by scope**: the base flow, or one project. The base scope is read only, which is only the first state of that scope:
its forms are off, and turning them on later needs no new page, panel or assembler. Sections that depend on a project
(spend, runs, access, last output) show in a project's scope; in the base scope one section says they depend on the
project and links to it.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/ops.py` | Modify | `FlowView`: `used_by` field and `base` property (no project); `flow_view(..., base, used_by)` reads the base definition, with no draft and no spend; add `base_flow_view`; delete `entry_plan` (its one caller moves to `base_flow_view`); `EntryPlan` stays for a run's picture |
| 2 | `engine/engine/desk/pages.py` | Modify | The one page: `flow_body` (picture, step drawers, what sits under them) extracted from `flow_page`, which calls it; `_panel` and `_called_panel` take the scope from `view`; `skill_html`, `output_part`, `settings_form` read the scope; add `can_edit` (the switch), `scope_flow_url` and `depends_html` |
| 3 | `engine/engine/desk/flows_pages.py` | Modify | `flow_entry_page` takes a `FlowView` (base) and puts `pages.flow_body` where the read-only picture was; delete the "Read only here" line; the Projects picker stays |
| 4 | `engine/engine/desk/server.py` | Modify | `/flows/one` reads `ops.base_flow_view` instead of `ops.entry_plan`; an `OpError` becomes the page's problem line |
| 5 | `engine/tests/test_flows_desk.py` | Modify | Base-scope page tests (1-8, 10); `entry_plan` tests move to `base_flow_view` |
| 6 | `engine/tests/test_flow_desk.py` | Modify | Test 9: the project page's output is unchanged; test 11: the switch |
| 7 | `docs/factory-sdlc.md` | Modify | Where the Flows page is described: one flow page in two scopes; how write access plugs in later (section "Write access later" below, one paragraph) |

No new module: the page, the panel and its sections already live in `pages.py`; one scope-aware panel needs no second
assembler, no `step_panel.py`, no `markup.py` and no subject protocol.

## Technical Design

### Shape

```
/flow?project=P&process=F          /flows/one?id=F
  server → ops.flow_view(P, F)       server → ops.base_flow_view(F)
        │  FlowView(project_id=P)          │  FlowView(project_id="", used_by=(P1, P2))   ← "base"
        └──────────────┬───────────────────┘
                 pages.flow_body(view, …)        ONE page body: picture, one drawer per step, what is under them
                       └─► pages._panel(view, entry, …)     ONE step panel: the same sections, in the same order
```

A **scope** is a `FlowView`: the flow's definition plus whose it is. A project's scope is `flow_view(project, flow)`,
as today. The base scope is `flow_view(..., base=True)`: the flow as the library defines it (a project's own flow, as
its home has it), read through one project's checkout and catalog, attributed to no project (`project_id == ""`, so a
leak shows as an empty name, never as a project's value), with no draft and no spend. Both pages, the picture, the
drawers and every section read only a `FlowView`; where a section is about a project it asks `view.base`. The Flows
page keeps what is its own (the description, the department, the Projects picker) around `flow_body`; a project's page
keeps its own (the finding, the cost line, the draft bar) around the same `flow_body`.

| Section of a step's panel | Project scope (as today) | Base scope |
|---|---|---|
| Sentence, Settings, The skill, What it's asked, Checks, What you see, Inputs | the same code | the same code; Settings read only; the "Read the whole skill" link is left out |
| Output | the contract and the last run | the contract only ("It must make …") |
| Access, Spend, Recent runs, Change open | each its own section | one section "Depends on the project": names them and links the step in each project that has the flow |
| Where it sits, forms, trust | with the form token | none (`can_edit` is false) |

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| One page or two | One body (`flow_body`) both pages call; the Flows page and the project page differ only in the furniture around it and in the `FlowView` they pass | The ask: one page, one panel, one set of sections, parameterised by scope |
| What a scope is | The `FlowView` itself: `project_id == ""` is the base (`view.base`) | The view is already the one subject of every section; a second type or a protocol would be a copy of it. The base view is a `FlowView` with the project-only fields empty (`spend={}`, `draft=()`) |
| Removed | `flow_page_panel`, `StepSubject`, `EntryPlan.entries` growth, `step_panel.py`, `markup.py`, `where_read`, `project_section`, `READ_FROM`, `entry_plan` | One scoped panel does the job, so the second assembler and the read-only subject have no reason to exist |
| Which definition the base shows | The library's (`sdlc.shipped(id)`) over whatever a project patched; for a project's own flow, its home's definition | "The base flow that applies to all projects": a project's patch is that project's scope. The panel never says "read from project X" |
| Where read | Through `base_holder` (the flow's home, else the first readable project that has it, else the first readable project); the catalog's models and decision views come from that project's catalog | The factory's catalog is the same in every repo; a project may add models, so the page says nothing about models beyond what the settings list |
| Settings provenance | The project page's `default` tag, unchanged, plus one note line in the base scope: "default = the block’s or the catalog’s; a project may set its own." | Reuse: the tag is the same word in both scopes; the note is the one fact that is true only without a project |
| The switch | `can_edit(view)` returns `not view.base`; `flow_body` blanks the form token when it is false | One named place decides whether forms render; read only is the first state of the base scope, not a different page. Even a caller that passes a token gets no form in the base scope (test 11) |
| Called step | Panel says "Part of X"; the link goes to X's page in the same scope (`scope_flow_url`): X's base page, or X in the project | One behaviour in both scopes |
| Stored data / migrations | None | A read |
| Change of state | None, so no flow run | Reads come from the same projections |

### Write access later (designed here, not built)

Turning editing on for the base scope is a switch and a target, not a rewrite:

1. **The switch.** `can_edit` returns true for the base scope (for a person allowed to change the library). `flow_body`
   then passes the form token on, and every section already renders its form when it has one (settings, checks, inputs,
   review, place, add a step). No page, panel or assembler changes.
2. **Where a change goes.** The forms already post the project and the flow (`hidden` fields) to `/confirm`, whose action
   runs a flow run and previews with `ops.change_preview(view, …)`; that preview already works on a `FlowView`. The
   forms add the scope to those fields: in the **base scope** the action opens a pull request to the **library** (the
   factory repo's shipped flow) and lands through the factory's gate; in a **project scope** it is, as today, a patch to
   that project (`CHANGED`), and a flow a project follows can be made the project's **own copy** (`COPY`) from the same
   panel when the person wants to diverge, not patch.
3. **Drafts.** Today a draft is kept per project and flow (`draft_ops`); the base scope's draft needs its own key. That
   and the library-PR action are the work of the follow-up task; nothing here fixes their shape beyond the scope field.

This is stated in `docs/factory-sdlc.md` in one paragraph so the next task starts from it.

### Code Examples

```python
# engine/engine/ops.py  (FlowView: one field and one property; place `used_by` last, `base` after title_of)
    department: str = ""  # flowlib.department's, by its name ("" none): shown, not set here
    used_by: tuple[str, ...] = ()  # the base scope: the readable projects that have the flow

    @property
    def base(self) -> bool:
        """The base flow, the one that applies to every project: read with no project, so it holds no spend, runs or
        draft, and its project-only parts are not shown."""
        return not self.project_id

    def title_of(self, flow_id: str) -> str:
        return self.calls.get(flow_id, flow_id)
```

```python
# engine/engine/ops.py  (flow_view: the changed lines only are new; shown whole with its docstring)
def flow_view(settings: EngineSettings, project_id: str, process: str, with_draft: bool = True,
              usage: factory_flow.Usage | None = None, with_spend: bool = True, base: bool = False,
              used_by: tuple[str, ...] = ()) -> FlowView:
    """A process as its default branch defines it, with its draft applied when it has one: its steps in order, with
    their settings, and each step's tokens and cost over the last FLOW_WINDOW_DAYS (sfactory/flow.py, the same as
    `factory sdlc show --spend`), worked out from `usage` (read here when not given). `with_spend=False` is the
    flow's shape alone (`spend` empty), for a change that only needs to check it. `base=True` is the base flow: the
    library's definition (a project's own flow, as its home has it) read through `project_id`'s checkout and catalog,
    attributed to no project (`FlowView.project_id` is empty), with no draft and no spend; `used_by` names the
    projects that have it."""
    if base:
        with_draft = with_spend = False
    root, cfg = _sdlc_repo(settings, project_id)
    ref = f"origin/{cfg.default_branch}"
    since = datetime.now(timezone.utc) - timedelta(days=FLOW_WINDOW_DAYS)
    draft_done: tuple[Any, ...] = ()
    draft_error = ""
    names = dict(_departments())  # once per read: the page shows the department by its name
    known = frozenset(names)
    try:
        with factory_flow.at_ref(root, ref) as project:
            library = factory_sdlc.shipped(process) if base else None
            if library is not None:  # the base, whatever this project patched or does not have
                project.processes[process] = dict(library)
            if process not in project.processes:
                raise OpError(f"{project_id} has no process {process} on {ref}")
            # ... every line from `ops = draft_ops(...)` to `review = {...}` is unchanged ...
    except factory_flow.FlowError as e:
        raise OpError(str(e)) from e
    # ... the marks loop is unchanged ...
    return FlowView("" if base else project_id, str(root), process, name, ref, plan, spend, models, stages, triggers,
                    engine_ok, session_ok, limits, tools, settings.time_zone, draft_done, draft_error, marks,
                    templates, tuple((n, src.does) for n, src in factory_sources.SOURCES.items()), views,
                    review_sets, review, calls, department, used_by)


def base_flow_view(settings: EngineSettings, view: FlowsView, entry: factory_flowlib.Entry) -> FlowView:
    """The base flow of a Flows entry, for its page: read at the merged commit of the project that holds it (its
    home, else the first readable project that has it, else the first readable project, with the library definition
    probed in). An unreadable repo or a flow that can't be drawn raises `OpError` in the page's words: never a failed
    page."""
    holder = entry.home or next((u.project for u in entry.uses if u.project in view.roots), "") \
        or next(iter(view.projects), "")
    if not holder or holder not in view.roots:
        raise OpError("no project can be read")
    used_by = tuple(u.project for u in entry.uses if u.project in view.roots)
    try:
        return flow_view(settings, holder, entry.id, base=True, used_by=used_by)
    except OpError:
        raise
    except Exception as e:  # noqa: BLE001 — the factory's own words, shown on the page
        raise OpError(str(e)[:200]) from e
```

(The build deletes `entry_plan` and, in `_drawn`'s callers, nothing else: `run_plan` and `EntryPlan` stay for a run's
picture. `FlowView` is built positionally in tests with defaults after `department`, so `used_by` last keeps them valid.)

```python
# engine/engine/desk/pages.py  (new helpers, placed beside flow_url)
def can_edit(view: ops.FlowView) -> bool:
    """The switch for forms: a project's flow can be changed here; the base flow, which every project follows, is read
    only until its change path (a pull request to the library) exists. The one place that decides."""
    return not view.base


def scope_flow_url(view: ops.FlowView, process: str) -> str:
    """The page of `process` in this view's scope: its base page from the base flow, else its page in the project."""
    return flow_url(view.project_id, process) if view.project_id else "/flows/one?" + urlencode({"id": process})


def depends_html(view: ops.FlowView, step: str = "") -> str:
    """What the base scope can't say: cost, runs, access and a last run are each project's. Links open the same step (or
    the flow) in each project that has it."""
    if view.used_by:
        links = " · ".join(link(flow_url(p, view.process) + (f"#step-{step}" if step else ""), project_label(p))
                           for p in view.used_by)
        where = f"<p>Open {'this step' if step else 'the flow'} in: {links}</p>"
    else:
        where = '<p class="note">No project has this flow yet: attach it to one below to see them.</p>'
    return ("<p>Cost and tokens, recent runs, what an agent step can reach and what its last run left depend on the "
            "project: they are on the project’s flow page.</p>" + where)
```

```python
# engine/engine/desk/pages.py  (skill_html, output_part: the scope changes the link and the last run)
def skill_html(view: ops.FlowView, entry: dict[str, Any]) -> str:
    source = "the factory, the same in every repo" if entry["block"].startswith("factory:") else (
        "this flow’s project" if view.base else project_label(view.project_id))
    read = ("" if view.base else  # /skill reads a project's attached flow
            " · " + link("/skill?" + urlencode({"project": view.project_id, "process": view.process,
                                               "step": entry["id"]}), "Read the whole skill"))
    return f'<p>{e(entry.get("does", "")) or "—"}</p><p class="note">From {e(source)}{read}</p>'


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
            f'{when(datetime.fromisoformat(step["begun"]), settings)} · {result_mark(step["result"])}</p>')
    return section("Output", makes_words(view, entry), head + output_html(run["id"], step))
```

```python
# engine/engine/desk/pages.py  (_panel: the whole function; the project scope's lines are today's, moved only under
# `if not view.base`; its HTML does not change)
def _panel(view: ops.FlowView, entry: dict[str, Any], spend: dict[str, Any], est: dict[str, Any] | None,
           prs: list[PR], names: dict[str, str], form: str, settings: EngineSettings) -> str:
    """What opens under a block: one sentence, then parts that each show one fact closed and open on demand —
    settings first (what a person changes), then the skill, its prompt, the checks around it, spend and runs. The
    same panel in both scopes: what depends on a project is those parts in a project's, one pointer in the base's."""
    parts = [f'<p class="sentence">{step_sentence(view, entry, names)}</p>']
    if entry.get("calls"):  # a called step is the called flow's: changed there, read only here
        return _called_panel(view, entry, spend, est, names, settings, parts)
    if prs:
        parts.append(f'<p class="note">{mark("running", "Change open")} ' +
                     " ".join(link(pr.url, f"PR #{pr.number}", external=True) for pr in prs) +
                     ": it applies once merged.</p>")
    trust = ""
    if entry["kind"] == "human" and entry.get("asks") == "until-trusted" and entry.get("trusted_since"):
        if entry.get("trust_lost"):
            trust = f'<p class="note">{trust_words(entry["trust_lost"])}</p>'
        else:
            stop = (post_form("trust-stop", {"project": view.project_id, "process": view.process, "step": entry["id"]},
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
        if not view.base:
            reach, reach_body = access_html(view, entry)
            parts.append(section("Access", e(reach), reach_body))
            parts.append(_spend_section(view, entry, spend, est))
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
    parts.append(_depends_section(view, entry["id"]) if view.base else _runs_section(view, entry, settings))
    if form and not entry.get("group"):
        parts.append(place_html(view, entry, form))
    return f'<div class="panel">{"".join(parts)}</div>'


def _spend_section(view: ops.FlowView, entry: dict[str, Any], spend: dict[str, Any], est: dict[str, Any] | None) -> str:
    """The Spend part of an agent step: today's lines, moved out of `_panel` unchanged (also used by `_called_panel`)."""
    cost = spend["cost"]["plan"] + spend["cost"]["billed"]
    whole = view.spend["total"]["cost"]["plan"] + view.spend["total"]["cost"]["billed"] if view.spend else 0
    return section("Spend", f"{usd(cost)} in 30 days{_bar(cost, whole) if cost else ''}" if spend["tokens"]
                   else "none in 30 days",
                   facts(_spend_rows(spend, entry, est)) if spend["tokens"]
                   else '<p class="note">No session counted for this step in 30 days.</p>')


def _runs_section(view: ops.FlowView, entry: dict[str, Any], settings: EngineSettings) -> str:
    fact, table = step_runs_html(view, entry, settings)
    return section("Recent runs", e(fact), table)


def _depends_section(view: ops.FlowView, step: str) -> str:
    return section("Depends on the project", "spend, runs, access, last output", depends_html(view, step), opened=True)


def _called_panel(view: ops.FlowView, entry: dict[str, Any], spend: dict[str, Any], est: dict[str, Any] | None,
                  names: dict[str, str], settings: EngineSettings, parts: list[str]) -> str:
    """A called step's panel: its sentence, access, spend, output and runs; where its settings were, the flow it is
    part of, to change it there (in the base scope: to read it there, with what depends on a project pointed to)."""
    owner = entry["calls"][-1][1]
    verb = "read" if view.base else "change"
    parts.append(f'<p>Part of {e(view.title_of(owner))}. {link(scope_flow_url(view, owner), f"Open it to {verb} this step")}</p>')
    if entry["kind"] == "agent" and not view.base:
        reach, reach_body = access_html(view, entry)
        parts.append(section("Access", e(reach), reach_body))
        parts.append(_spend_section(view, entry, spend, est))
    if entry["kind"] != "human":
        parts.append(output_part(view, entry, settings))
    parts.append(_depends_section(view, entry["id"]) if view.base else _runs_section(view, entry, settings))
    return f'<div class="panel">{"".join(parts)}</div>'
```

`settings_form` gets one added line for the base scope (the rest is today's): when `not form and view.base` and the step
has a setting tagged `default`, `rows` is followed by
`<p class="note">default: the block’s or the catalog’s; a project may set its own.</p>`. `settings_form` for the flow
level (`entry is None`) is unchanged. In `_panel` the project scope's `Spend`, `Recent runs` and `Output` keep the
order they have today (access, spend, inputs, output, runs).

```python
# engine/engine/desk/pages.py  (flow_body: the picture, the drawers and what sits under them, extracted from flow_page;
# flow_page now calls it. Shown whole.)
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
            notes.append(f'<span class="draft-mark">{e(view.marks[node.id])}</span>')
        return ui.NodeFace(href=f"#step-{node.id}", sub=sub, notes=notes)

    def stage_of(node: flowgraph.Node) -> str:
        g = first_of.get(node.id.removeprefix("stage-"), 0)
        add = (f' <a class="add-tile" href="{e(add_url(view, str(g)))}">+ Add a step to {e(node.title)}</a>'
               if form else "")
        return f'<h3 class="fc-stage">{e(node.title)}{add}</h3>' + stage_tools(view, g, node.title, form)

    blocks = str(ui.flow_key()) + str(ui.flowchart(flowgraph.nodes(view.plan, view.stages, view.title_of), node_face,
                                          OUTCOME_WORDS, stage_of=stage_of))
    if form and not (view.stages and view.stages[0][0]):  # the steps before any named stage: added to the first
        blocks += (f'<p><a class="add-tile" href="{e(add_url(view, "0"))}">+ Add a step</a></p>')
    under = (part("Runs, spend and access", depends_html(view)) if view.base
             else runs_html(view, view.spend.get("runs", []), settings))
    return (f'{flow_settings_html(view, scheduled, settings, form)}'
            f'<p class="note hint">Open a step for how it runs, what it costs and what you can change.</p>{blocks}'
            + (f'<p><a class="add-stage" href="{e(add_url(view, "new"))}">+ Add a step in a new stage</a></p>'
               if form else "") + under + drawers)
```

In the base scope `spends` is empty, so `_panel` gets `{}` for spend: its agent branch never reads it there
(`if not view.base`). The hint line reads, in the base scope, "Open a step for how it runs and what it asks; what it
costs and what you can change are in a project’s flow." and keeps today's words in a project's: `flow_body` picks by
`view.base`.

```python
# engine/engine/desk/pages.py  (flow_page keeps its header and layout; the rest of its body is flow_body)
    body = (notice + lede(finding) + (as_of(spend_read) if spend_read else "") + meta
            + flow_body(settings, view, prs, form, scheduled or [], just_added, refused))
    if form:
        body = draft_bar(view, form) + body
    return layout(view.name, "/projects", settings, None, body, crumbs)
```

```python
# engine/engine/desk/flows_pages.py  (flow_entry_page: the part "The flow" is the same body; replaces lines 232-239)
def flow_entry_page(settings: EngineSettings, view: ops.FlowsView, entry: flowlib.Entry, flow: ops.FlowView | None,
                    problem: str, schedules: list[ops.FlowSchedule], github: dict[str, RepoGitHub],
                    args: dict[str, str], form: str) -> str:
    here = entry_url(entry)
    names = dict(view.departments)
    paused = {(s.project_id, s.process) for s in schedules if s.schedule.paused}
    body = notices(args, open_changes(view, github, entry.id))
    body += lede(e(f"{entry.description} " if entry.description else "")
                 + e(f"Used by {len(entry.uses)} of {plural(len(view.projects), 'project')}."))
    body += facts([("Department", e(names.get(entry.department, NONE))), ("From", from_words(entry)),
                   ("Starts", e(starts_words(entry))),
                   *([("Based on", e(entry.based_on))] if entry.based_on else [])])
    body += part("The flow", flow_body(settings, flow, None, "", [])  # "" : the base scope is read only
                 if flow else f'<p class="note">{e(problem)}</p>')
    picks = project_picks(view, entry, github, paused)
    ...  # the Projects part and the layout are unchanged
```

`flows_pages` imports `flow_body` from `pages` (it already imports from there). The "Read only here: open it in a
project to change a step." line is deleted. The drawers sit in the `part()` card; if the card's `overflow` clips them,
render them after it (`ui.panel` is `position:fixed`, so normally no clipping).

```python
# engine/engine/desk/server.py  (the /flows/one branch; replaces `plan = ops.entry_plan(...)` and the call)
            try:
                flow, problem = ops.base_flow_view(settings, catalogue, entry), ""
            except ops.OpError as e:
                flow, problem = None, f"Its steps can't be drawn: {e}"
            return Response(200, flows_pages.flow_entry_page(settings, catalogue, entry, flow, problem, scheduled, github,
                                                             args, form))
```

### Flow of a click

1. A person on `/flows/one?id=feature-delivery` clicks box 3: the link is `#step-review`; `:target` opens the drawer.
   No request is made. × and the backdrop link to `#`; Esc clicks `[data-close]` (the shared script in `html.py`).
2. Reload or share the address: `/flows/one?id=…#step-review` opens it again.
3. "Depends on the project" links open `/flow?project=P&process=F#step-review`: the same panel, in P's scope.

## Constraints & Verification

- **Names.** `FlowView.base` (property), `FlowView.used_by`, `ops.base_flow_view`, `pages.flow_body`, `pages.can_edit`,
  `pages.scope_flow_url`, `pages.depends_html`, `pages._depends_section`, `_spend_section`, `_runs_section`,
  `pages.step_spends`. No new module. No other file writes the drawer markup: call `pages.drawer` / `ui.panel`.
- **One owner.** The panel, its sections and the picture exist once, in `pages.py`; `flows_pages.py` holds no panel,
  section, drawer or settings code. A grep for `flow_page_panel`, `StepSubject`, `step_panel`, `entry_plan` and "Read
  only here" in the repo finds nothing.
- **No project, no guess.** In the base scope `project_id` is empty; no spend, run, access, last-run or trust value is
  read or shown. `access_html`, `step_runs_html`, `last_output`, `_spend_section`, `place_html` and the forms are not
  called. Meaning is in words, not colour.
- **The switch is one function.** `can_edit` is the only test of whether forms render; `flow_body` blanks `form` through
  it. Do not add a `read_only` argument to any section, and do not test `view.base` for editing anywhere else (it is
  also true that sections which depend on a project test `view.base`: that is scope, not permission).
- **Project page unchanged.** For a project's `FlowView` every panel and the page body are byte-identical to today
  (test 9). The build captures `_panel` output and the page for the shared fixture before it moves any line, outside
  the repo, and compares after (a build step; test 9 is the committed guard).
- **Errors.** A base flow that can't be read: `base_flow_view` raises `OpError`; the page shows the problem line and no
  picture or drawers. A step whose block has no `does`: "—". A called flow not listed: its box has the link the
  project page gives (`scope_flow_url`); the Flows page of an unknown id answers 404 as today. A flow no project has
  attached: `used_by` is empty and "Depends on the project" says no project has it.
- **Library definition.** `flow_view(base=True)` sets `project.processes[process]` from `sdlc.shipped` before anything
  reads the plan. The build confirms that `factory_flow.plan` and `sdlc.stages` read only `project.processes[process]`
  (a patch applied anywhere else would leak into the base): if a patch is applied elsewhere, drop it there for the base.
- **Delete what is obsolete.** `entry_plan` and its tests, the "Read only here" line. `EntryPlan` and `run_plan` stay:
  a run's picture still uses them. No alias, no re-export.
- **What not to do.** No second panel or assembler, no `StepSubject`, no `read_only` flag, no query parameter for the
  open step, no project picker before the panel, no transcripts or spend read for the base flow.
- **Look.** Checked at 1280 px and 390 px, light and dark: the drawer is full width on the phone, labels do not wrap into
  the next box, the links in "Depends on the project" wrap and keep 44 px targets, nothing rests on colour alone.
- **Documents.** `docs/factory-sdlc.md`: the Flows page is the base scope of the flow page; the "Write access later"
  paragraph.
- **Gate.** `factory verify` (`factory verify --list` shows what it runs).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | Every non-call box opens its panel | `engine/tests/test_flows_desk.py` | integration (served Desk) | on `/flows/one`, each non-call `fc-node` has `href="#step-<id>"` and the page holds one `<aside class="drawer" id="step-<id>">`; × and the scrim link to `#` and carry `data-close` |
| 2 | The base panel shows the flow's facts and none of a project's | `engine/tests/test_flows_desk.py` | integration | an agent step's panel holds its sentence, settings (each with its `default` tag as on the project page and the base note), skill name and what it does, what it's asked, checks, inputs, the output contract; no Spend, Recent runs, Access or "Not run yet" |
| 3 | "Depends on the project" links each project | `engine/tests/test_flows_desk.py` | integration | two readable projects have the flow, one is not in `roots`: the section links exactly `/flow?project=<p>&process=<id>#step-<id>` for the two; an unattached library flow says no project has it |
| 4 | No edit controls, the old line is gone | `engine/tests/test_flows_desk.py` | integration | no `<form`, `/act`, `/confirm` in the drawers; the page does not contain "Read only here: open it in a project to change a step." |
| 5 | A called step and a call box | `engine/tests/test_flows_desk.py` | integration | the panel says "Part of X" with a link to X's `/flows/one`; the call box links there; the same flow in a project scope links to the project's page of X |
| 6 | A flow that can't be drawn | `engine/tests/test_flows_desk.py` | integration | `OpError` from `base_flow_view` shows the problem line; no drawer |
| 7 | The base is the library's definition | `engine/tests/test_flows_desk.py` | integration (fixture project, real loaders) | a project that patched a step: the Flows page shows the library's value, the project's page shows the patch; an unattached library flow and a project's own flow are both drawn |
| 8 | `base_flow_view` | `engine/tests/test_flows_desk.py` | integration | `project_id == ""`, `base` true, `used_by` the projects that have it, `spend == {}`, `draft == ()`, `engine`/`session` per `runs_in`; the holder is the home, else the first user, else the first readable project |
| 9 | The project page is unchanged | `engine/tests/test_flow_desk.py` | integration | for the shared fixture, an agent, a human and a called step's panels (with and without a form token) equal the HTML pinned in the test from before the change, and the existing tests at their lines pass untouched |
| 10 | Direct address reopens | `engine/tests/test_flows_desk.py` | integration | `/flows/one?id=…` serves every drawer with a stable `step-<id>` |
| 11 | The switch | `engine/tests/test_flow_desk.py` | unit | `can_edit` is false for a base view and true for a project's; `flow_body` of a base view given a form token still renders no `<form`; of a project view given one, it does |
| 12 | One component | `engine/tests/test_flow_desk.py` | unit | a source scan: `flows_pages.py` defines no function that builds a `<details`, `<aside` or settings row; `pages.flow_body` is the one place both pages draw the picture from |

Reuse: `Fixture`, `make_project`, `flow_file`, `no_github`, `own` in `test_flows_desk.py`; `Served`; the demo
`FlowView` builder of `test_flow_desk.py` (line ~110) and its `__dict__` replace pattern. No paid calls; time is not
read. The visual check is a manual step of the build, recorded in the PR.

## Implementation Checklist

1. Capture, outside the repo, the project page's panels and body HTML for the shared fixture (agent, human, called step; with and without a form token) before any line moves (`engine/tests/test_flow_desk.py` item 9's pinned HTML).
2. Modify `engine/engine/ops.py`: add `FlowView.used_by` and `base`, the `base`/`used_by` parameters of `flow_view` with the library definition, add `base_flow_view`, delete `entry_plan`.
3. Modify `engine/engine/desk/pages.py`: add `can_edit`, `scope_flow_url`, `depends_html`, `step_spends`; extract `_spend_section`, `_runs_section`, `_depends_section`; make `_panel`, `_called_panel`, `skill_html`, `output_part` and `settings_form` read the scope as shown.
4. Modify `engine/engine/desk/pages.py`: extract `flow_body` from `flow_page` and make `flow_page` call it; check the project page's HTML is identical to item 1's capture.
5. Modify `engine/engine/desk/flows_pages.py`: `flow_entry_page` takes the base `FlowView` and a problem and draws `flow_body`; delete the "Read only here" line.
6. Modify `engine/engine/desk/server.py`: the `/flows/one` branch reads `ops.base_flow_view` and turns an `OpError` into the problem line.
7. Modify `engine/tests/test_flows_desk.py`: replace the `entry_plan` tests with `base_flow_view` tests and add tests 1-8 and 10.
8. Modify `engine/tests/test_flow_desk.py`: add tests 9, 11 and 12, with the HTML pinned from item 1.
9. Modify `docs/factory-sdlc.md`: the Flows page is the base scope of the flow page; add the "Write access later" paragraph.
10. Run the Desk and look at both pages at 1280 px and 390 px, light and dark; record it in the PR.
11. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `/flows/one` draws its picture and its step panels through `pages.flow_body`, the same function the project's `/flow` page uses; `flows_pages.py` holds no panel, section or drawer code (tests 1, 12).
- [ ] `pages._panel` is the only step panel; `flow_page_panel`, `StepSubject`, `step_panel.py`, `markup.py` and `ops.entry_plan` do not exist (grep).
- [ ] Every non-call box of the base page has `href="#step-<id>"` and a drawer with that id; × , the backdrop and Esc close it and the address reopens it (tests 1, 10).
- [ ] The base panel shows the step's sentence, kind, settings with their tags, skill, prompt, checks, inputs and output contract, with no project chosen (test 2).
- [ ] In the base scope Spend, Recent runs, Access and the last run are absent; one section "Depends on the project" says so and links the step in each project that has the flow (tests 2, 3).
- [ ] The base page shows the library's definition, not a project's patch (test 7); `base_flow_view` returns `project_id == ""`, no spend and no draft (test 8).
- [ ] `pages.can_edit` is the one switch: a base view never renders a form, even given a token; a project's does (test 11).
- [ ] A project's flow page is byte-identical to before for panels and body (test 9).
- [ ] A called step's panel and call box link to the called flow's page in the same scope (test 5).
- [ ] "Read only here: open it in a project to change a step." is gone from the repo (test 4).
- [ ] `docs/factory-sdlc.md` says how write access plugs in later: base flow by a pull request to the library, a project by a patch or its own copy.
- [ ] The Desk was viewed at desk and phone width in light and dark and the PR says so.
- [ ] `factory verify` is green.

## Open Questions

- [x] One page or a read-only variant beside it? Decided by the principal: one page, one panel, one set of sections, parameterised by scope; this design does that and removes the second assembler and the protocol.
- [ ] Should "Read the whole skill" work in the base scope? Recommended: not in this task, because `/skill` reads through a project's attached flow; the skill's name and what it does show. A later step can give `/skill` a base scope like the page's.
- [ ] Should a call box open a panel of its own in the base scope? Recommended: link to the called flow's page, as the project page does.
- [ ] Which project's catalog supplies the models and decision views the base panel lists? Recommended: the holder's (home, else first user, else first readable), since the factory's catalog is the same in every repo; revisit when a project may add models and the base should list only the library's.
- [ ] Base drafts and the library pull request (write access, base scope) need a design of their own. Recommended: draft that task after this merges, from the "Write access later" section.
- [ ] `factory task show` could not open the task store in this run (the sandbox blocked its database); the ask was read from the existing design and the principal's note. Recommended: re-read the task before the design review in case it carries fields this design did not see.

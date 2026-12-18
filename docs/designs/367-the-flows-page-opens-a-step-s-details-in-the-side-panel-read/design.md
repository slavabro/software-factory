# #367: The Flows page opens a step's details in the side panel, read only, without picking a project first

**Design:** reviewed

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
| 1 | `plugins/factory/sfactory/flow.py` | Modify | Add `at_library()` beside `at_ref`: the library as an `sdlc.Project` of its own (the factory's catalog, blocks and shipped flows; a default `Config` rooted in an empty folder, `project == ""`); `plan` reads no `trust_lost` when `cfg.project` is empty |
| 2 | `tests/test_flow.py` | Modify | Test 13: `at_library` holds no project's guidance, tools, review defaults, extra models or patch; a call resolves to the library's flow |
| 3 | `engine/engine/ops.py` | Modify | `FlowView`: `home`, `used_by`, `call_homes` and `editable` fields and a `base` property (no project); `flow_view(..., base=True)` reads the base definition (`at_library`, or a project's own flow at its home) with no draft and no spend, and sets `editable` false; add `base_flow_view`; delete `entry_plan` (its one caller moves to `base_flow_view`); `EntryPlan` stays for a run's picture |
| 4 | `engine/engine/api.py` | Modify | Add the read `flow-base` (`GET /api/v1/flows/{id}`, `home` optional): `ops.base_flow_view`, so the API face has what the Desk shows |
| 5 | `engine/tests/test_api.py` | Modify | Test 14: the read answers a library flow's base view, and 404 for an unknown id |
| 6 | `engine/engine/desk/pages.py` | Modify | The one page: `flow_body` (picture, step drawers, what sits under them) extracted from `flow_page`, which calls it; `_panel` and `_called_panel` take the scope from `view`; `skill_html`, `output_part`, `settings_form` read the scope; add `can_edit` (the switch), `base_flow_url` (moved from `flows_pages.entry_url`), `scope_flow_url` and `depends_html` |
| 7 | `engine/engine/desk/flows_pages.py` | Modify | `flow_entry_page` takes a `FlowView` (base) and puts `pages.flow_body` where the read-only picture was; `entry_url` calls `pages.base_flow_url`; delete the "Read only here" line; the Projects picker stays |
| 8 | `engine/engine/desk/server.py` | Modify | `/flows/one` reads `ops.base_flow_view` instead of `ops.entry_plan`; an `OpError` becomes the page's problem line |
| 9 | `engine/tests/test_flows_desk.py` | Modify | Base-scope page tests (1-8, 10); `entry_plan` tests move to `base_flow_view` |
| 10 | `engine/tests/test_flow_desk.py` | Modify | Test 9: the project page's output is unchanged; tests 11 and 12: the switch and one component |
| 11 | `docs/factory-sdlc.md` | Modify | Where the Flows page is described: one flow page in two scopes; the API read; how write access plugs in later (section "Write access later" below, one paragraph) |

No new module: the page, the panel and its sections already live in `pages.py`; one scoped panel needs no second
assembler, no `step_panel.py`, no `markup.py` and no subject protocol. The library's reader (`at_library`) sits beside
a project's (`at_ref`) in `sfactory/flow.py`, which owns both the plan and the reading of a checkout.

## Technical Design

### Shape

```
/flow?project=P&process=F          /flows/one?id=F[&home=H]           GET /api/v1/flows/F[?home=H]
  server → ops.flow_view(P, F)       server → ops.base_flow_view(F)      api → ops.base_flow_view(F)
        │  FlowView(project_id=P)          │  FlowView(project_id="", used_by=((P1, "as-is"), (P2, "changed")))  ← "base"
        └──────────────┬───────────────────┘
                 pages.flow_body(view, …)        ONE page body: picture, one drawer per step, what is under them
                       └─► pages._panel(view, entry, …)     ONE step panel: the same sections, in the same order
```

A **scope** is a `FlowView`: the flow's definition plus whose it is. A project's scope is `flow_view(project, flow)`,
as today. The base scope is `flow_view("", flow, base=True)`: the flow as the library defines it, read from the
library alone (`factory_flow.at_library()`: the factory's catalog, blocks and shipped flows, and nothing of any project:
no guidance, tools, review defaults, extra models, patches or run log), attributed to no project (`project_id == ""`,
so a leak shows as an empty name, never as a project's value), with no draft and no spend. A project's own flow has no
library definition: its base is `flow_view(home, flow, base=True)`, its home's committed definition (`at_ref`), the
only place it exists, still attributed to no project. Both pages, the picture, the drawers and every section read only a
`FlowView`; where a section is about a project it asks `view.base`. The Flows page keeps what is its own (the
description, the department, the Projects picker) around `flow_body`; a project's page keeps its own (the finding, the
cost line, the draft bar) around the same `flow_body`.

| Section of a step's panel | Project scope (as today) | Base scope |
|---|---|---|
| Sentence, Settings, The skill, What it's asked, Checks, What you see, Inputs | the same code | the same code; Settings read only; the "Read the whole skill" link is left out |
| Output | the contract and the last run | the contract only ("It must make …") |
| Access, Spend, Recent runs, Change open | each its own section | one section "Depends on the project": names those the step's kind has and links the step in each project that has the flow |
| Where it sits, forms, trust | with the form token | none (`can_edit` is false; trust is a project's run log) |

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| One page or two | One body (`flow_body`) both pages call; the Flows page and the project page differ only in the furniture around it and in the `FlowView` they pass | The ask: one page, one panel, one set of sections, parameterised by scope |
| What a scope is | The `FlowView` itself: `project_id == ""` is the base (`view.base`) | The view is already the one subject of every section; a second type or a protocol would be a copy of it. The base view is a `FlowView` with the project-only fields empty (`spend={}`, `draft=()`) |
| Removed | `flow_page_panel`, `StepSubject`, `EntryPlan.entries` growth, `step_panel.py`, `markup.py`, `where_read`, `project_section`, `READ_FROM`, `entry_plan` | One scoped panel does the job, so the second assembler and the read-only subject have no reason to exist |
| Which definition the base shows | A library flow: the library's, read by `at_library`, whatever any project patched. A project's own flow: its home's | "The base flow that applies to all projects": a project's patch is that project's scope. The panel never says "read from project X" |
| Where read | A library flow is read from the library alone, with no project's checkout; a project's own flow at its home's merged commit | Reading a library flow through some project's checkout would show that project's guidance in "What it's asked", its review defaults in "What you see", its `extra_models`, its patched called flows and its trust: values of one project on the page of all of them. Without a holder the page also draws when no project is readable |
| Called flows | In the base scope a call resolves as the library does (`at_library` has only the library's flows); from a project's own flow, to the home's own flow of that id, else the library's. `base_flow_view` puts each called flow's home on `FlowView.call_homes` | Two projects' own flows may share an id, so a base link needs `home` as `/flows/one` matches it |
| Settings provenance | The project page's `default` tag, unchanged, plus one note line on a library flow's base: "Default: set by the factory. A project may set its own." | Reuse: the tag is the same word in both scopes; the note is the one fact that is true only without a project |
| The switch | `FlowView.editable`, set by the service (`flow_view`: false for the base); `pages.can_edit(view)` returns it; `flow_body` blanks the form token when it is false | Rights and scope are the service's to decide (engineering rules §3); the face renders the decision in one named place. Read only is the first state of the base scope, not a different page. Even a caller that passes a token gets no form in the base scope (test 11) |
| Called step | Panel says "Part of X"; the link goes to X's page in the same scope (`scope_flow_url`): X's base page (with its home), or X in the project | One behaviour in both scopes |
| Every face | The API gets `GET /api/v1/flows/{id}` (`flow-base`), the same `ops.base_flow_view` | Engineering rules §3: each face has every capability; the Flows catalogue already has its API read |
| Stored data / migrations | None | A read |
| Change of state | None, so no flow run | Reads come from the same projections |

### Write access later (designed here, not built)

Turning editing on for the base scope is a switch and a target, not a rewrite:

1. **The switch.** The service decides: `flow_view` (or the action's check it calls) sets `FlowView.editable` from the
   scope and the caller's right to change the library; `pages.can_edit` only reads it. `flow_body` then passes the
   form token on, and every section already renders its form when it has one (settings, checks, inputs, review, place,
   add a step). No page, panel or assembler changes.
2. **Where a change goes.** The forms already post the project and the flow (`hidden` fields) to `/confirm`, whose action
   runs a flow run and previews with `ops.change_preview(view, …)`; that preview already works on a `FlowView`. The
   forms add the scope to those fields: in the **base scope** the action opens a pull request to the **library** (the
   factory repo's shipped flow) and lands through the factory's gate; in a **project scope** it is, as today, a patch to
   that project (`CHANGED`), and a flow a project follows can be made the project's **own copy** (`COPY`) from the same
   panel when the person wants to diverge, not patch. The action re-checks the right; the face never does.
3. **Drafts.** Today a draft is kept per project and flow (`draft_ops`); the base scope's draft needs its own key. That
   and the library-PR action are the work of the follow-up task; nothing here fixes their shape beyond the scope field.

This is stated in `docs/factory-sdlc.md` in one paragraph so the next task starts from it.

### Code Examples

```python
# plugins/factory/sfactory/flow.py  (beside at_ref)
@contextlib.contextmanager
def at_library() -> Iterator[sdlc.Project]:
    """The factory's library as a project of its own: its catalog, blocks and shipped flows (each `sdlc.shipped`, the
    starters and the action flows), under a default Config rooted in an empty folder and naming no project. So no
    project's guidance, tools, review defaults, extra models, patches or run log is read; a call resolves to the
    library's flow. Every call gets its own Project."""
    with tempfile.TemporaryDirectory() as folder:
        catalog = sdlc.load_catalog()
        ids = {**sdlc.starters(), **sdlc.action_flows()}
        flows = {fid: dict(data) for fid in sorted(ids) if (data := sdlc.shipped(fid)) is not None}
        yield sdlc.Project(config_mod.Config(root=Path(folder)), catalog, sdlc.factory_blocks(catalog), flows,
                           {}, sdlc.Report())

# in plan(): the trust a step lost is in a project's run log; the library has none
        if entry["kind"] == "human" and entry.get("trusted_since") and project.cfg.project:
```

```python
# engine/engine/ops.py  (FlowView: four fields and one property; the fields go last, `base` after title_of)
    department: str = ""  # flowlib.department's, by its name ("" none): shown, not set here
    home: str = ""  # the base scope: the project whose own flow this is ("" a library flow); never a scope
    used_by: tuple[tuple[str, str], ...] = ()  # the base scope: (project, how it has the flow), readable projects only
    call_homes: dict[str, str] = field(default_factory=dict)  # the base scope: each called flow's home ("" library)
    editable: bool = True  # the service's answer: may this scope be changed here (false for the base, for now)

    @property
    def base(self) -> bool:
        """The base flow, the one that applies to every project: read with no project, so it holds no spend, runs or
        draft, and its project-only parts are not shown."""
        return not self.project_id
```

```python
# engine/engine/ops.py  (flow_view: the changed lines only; the rest is today's)
def flow_view(settings: EngineSettings, project_id: str, process: str, with_draft: bool = True,
              usage: factory_flow.Usage | None = None, with_spend: bool = True, base: bool = False) -> FlowView:
    """... (today's words) ... `base=True` is the base flow, attributed to no project, with no draft and no spend:
    with no `project_id` the library's definition (`at_library`); with one, that project's own flow as committed."""
    if base:
        with_draft = with_spend = False
    if base and not project_id:
        root, ref, source = "", "the library", factory_flow.at_library()
    else:
        root, cfg = _sdlc_repo(settings, project_id)
        ref = f"origin/{cfg.default_branch}"
        source = factory_flow.at_ref(root, ref)
    # ...
        with source as project:
            if process not in project.processes:
                raise OpError(f"{project_id} has no process {process} on {ref}" if project_id
                              else f"the library has no flow {process}")
            # ... every line from `ops = draft_ops(...)` to `review = {...}` is unchanged ...
    # ...
    return FlowView("" if base else project_id, str(root), process, ..., calls, department, editable=not base)


def base_flow_view(settings: EngineSettings, view: FlowsView, entry: factory_flowlib.Entry) -> FlowView:
    """The base flow of a Flows entry, for its page and the API: a library flow from the library, a project's own at its
    home. An unreadable home or a flow that can't be drawn raises `OpError` in the page's words: never a failed page."""
    if entry.home and entry.home not in view.roots:
        raise OpError(f"{entry.home} can't be read")
    try:
        flow = flow_view(settings, entry.home, entry.id, base=True)
    except OpError:
        raise
    except Exception as e:  # noqa: BLE001 — the factory's own words, shown on the page
        raise OpError(str(e)[:200]) from e
    known = {(x.home, x.id) for x in view.entries}
    homes = {fid: entry.home if (entry.home, fid) in known else "" for fid in flow.calls}
    return dataclasses.replace(flow, home=entry.home, call_homes=homes,
                               used_by=tuple((u.project, u.how) for u in entry.uses if u.project in view.roots))
```

(The build deletes `entry_plan`; `run_plan` and `EntryPlan` stay for a run's picture. `FlowView` is built positionally
in tests with defaults after `department`, so the new fields last keep them valid.)

```python
# engine/engine/api.py  (a read beside "flows")
def _base_flow(ctx: Ctx, p: dict[str, str]) -> Any:
    catalogue, (fid,) = ops.flows_view(ctx.settings), _need(p, "id")
    entry = next((x for x in catalogue.entries if x.id == fid and x.home == p.get("home", "")), None)
    if entry is None:
        raise Refused("no such flow", 404, "not-found")
    try:
        return ops.base_flow_view(ctx.settings, catalogue, entry)
    except ops.OpError as e:
        raise Refused(str(e)) from None

    Read("flow-base", "/flows/{id}", "one flow as every project starts from it (a project's own: home=): its steps "
         "and the projects that have it", _base_flow),
```

```python
# engine/engine/desk/pages.py  (new helpers, placed beside flow_url)
def can_edit(view: ops.FlowView) -> bool:
    """The face's one reading of whether forms render: the service's answer on the view (`FlowView.editable`)."""
    return view.editable


def base_flow_url(process: str, home: str = "") -> str:
    """A flow's base page on the Flows page (a project's own flow: with its home). Moved from flows_pages.entry_url."""
    return "/flows/one?" + urlencode({"id": process, **({"home": home} if home else {})})


def scope_flow_url(view: ops.FlowView, process: str) -> str:
    """The page of `process` in this view's scope: its base page from the base flow, else its page in the project."""
    return (base_flow_url(process, view.call_homes.get(process, "")) if view.base
            else flow_url(view.project_id, process))


DEPENDS = {"agent": ("spend", "runs", "access", "last output"), "script": ("runs", "last output"),
           "human": ("runs",)}  # what of a step of each kind only a project has
DEPENDS_WORDS = {"spend": "its cost and tokens", "runs": "its recent runs", "access": "what it can reach",
                 "last output": "what its last run left"}


def depends_html(view: ops.FlowView, entry: dict[str, Any]) -> str:
    """What the base scope can't say about this step, by its kind, and where it is said: the same step in each project
    that follows the flow as is; the flow's top in one that patched or copied it, since its steps may differ."""
    def one(project: str, how: str) -> str:
        same = how in (flowlib.AS_IS, flowlib.OWN)
        note = {flowlib.CHANGED: " (patched)", flowlib.COPY: " (its own copy)"}.get(how, "")
        return link(flow_url(project, view.process) + (f"#step-{entry['id']}" if same else ""),
                    project_label(project)) + e(note)
    words = [DEPENDS_WORDS[k] for k in DEPENDS[entry["kind"]]]
    said = (", ".join(words[:-1]) + " and " + words[-1]) if len(words) > 1 else words[0]
    if view.used_by:  # class "actions": the Desk's 44 px tap targets for its links
        where = f'<p class="actions">Open this step in: {" · ".join(one(p, h) for p, h in view.used_by)}</p>'
    else:
        where = ('<p class="note">No project has this flow yet. Attach it to a project under Projects on this page '
                 'to see them.</p>')
    return f"<p>{e(said[0].upper() + said[1:])} depend on the project: they are on the project’s flow page.</p>" + where
```

```python
# engine/engine/desk/pages.py  (skill_html, output_part: the scope changes the link and the last run)
def skill_html(view: ops.FlowView, entry: dict[str, Any]) -> str:
    source = "the factory, the same in every repo" if entry["block"].startswith("factory:") else (
        project_label(view.home or view.project_id))  # the base of a project's own flow names its home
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
    if (not view.base and entry["kind"] == "human" and entry.get("asks") == "until-trusted"
            and entry.get("trusted_since")):  # trust is a project's run log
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
    parts.append(_depends_section(view, entry) if view.base else _runs_section(view, entry, settings))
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


def _depends_section(view: ops.FlowView, entry: dict[str, Any]) -> str:
    return section("Depends on the project", e(", ".join(DEPENDS[entry["kind"]])), depends_html(view, entry),
                   opened=True)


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
    parts.append(_depends_section(view, entry) if view.base else _runs_section(view, entry, settings))
    return f'<div class="panel">{"".join(parts)}</div>'
```

`settings_form` gets one added line for a library flow's base (the rest is today's): when `not form and view.base and
not view.home` and the step has a setting tagged `default`, `rows` is followed by
`<p class="note">Default: set by the factory. A project may set its own.</p>` (inside the Settings section). `settings_form` for the flow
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
    hint = (BASE_HINT if view.base else "Open a step for how it runs, what it costs and what you can change.")
    under = "" if view.base else runs_html(view, view.spend.get("runs", []), settings)  # the base: Projects says where
    return (f'{flow_settings_html(view, scheduled, settings, form)}'
            f'<p class="note hint">{hint}</p>{blocks}'
            + (f'<p><a class="add-stage" href="{e(add_url(view, "new"))}">+ Add a step in a new stage</a></p>'
               if form else "") + under + drawers)


BASE_HINT = ("Open a step for how it runs and what it asks. What it costs and its runs are in each project’s flow: "
             "see Projects.")
```

In the base scope `spends` is empty, so `_panel` gets `{}` for spend: its agent branch never reads it there
(`if not view.base`). The base page has no "Runs, spend and access" part: the hint line and the Flows page's own
Projects part (right after "The flow") say where they are, and each panel's "Depends on the project" links the step.
The project scope's hint keeps today's words.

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
    body += part("The flow", flow_body(settings, flow, None, form, [])  # can_edit blanks it for the base
                 if flow else f'<p class="note">{e(problem)}</p>')
    picks = project_picks(view, entry, github, paused)
    ...  # the Projects part and the layout are unchanged


def entry_url(entry: flowlib.Entry) -> str:
    return pages.base_flow_url(entry.id, entry.home)
```

`flows_pages` imports `flow_body` and `base_flow_url` from `pages` (it already imports from there). The page passes its
own form token: `can_edit` blanks it, so the switch is the only thing standing between the base page and its forms. The
"Read only here: open it in a project to change a step." line is deleted. The drawers sit in the `part()` card; if the
card's `overflow` clips them, render them after it (`ui.panel` is `position:fixed`, so normally no clipping).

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
3. "Depends on the project" links open `/flow?project=P&process=F#step-review` for a project that follows the flow as
   is: the same panel, in P's scope. A project that patched or copied it opens at the flow's top.

## Constraints & Verification

- **Names.** `factory_flow.at_library`, `FlowView.base` (property), `FlowView.used_by`, `FlowView.call_homes`,
  `FlowView.editable`, `FlowView.home`, `ops.base_flow_view`, the API read `flow-base`, `pages.flow_body`, `pages.can_edit`,
  `pages.base_flow_url`, `pages.scope_flow_url`, `pages.depends_html`, `pages._depends_section`, `pages.DEPENDS`, `pages.BASE_HINT`, `_spend_section`,
  `_runs_section`, `pages.step_spends`. No new module. No other file writes the drawer markup: call `pages.drawer` /
  `ui.panel`.
- **One owner.** The panel, its sections and the picture exist once, in `pages.py`; `flows_pages.py` holds no panel,
  section, drawer or settings code. A base flow's address is built in one place (`pages.base_flow_url`). A grep for
  `flow_page_panel`, `StepSubject`, `step_panel`, `entry_plan` and "Read only here" in the repo finds nothing.
- **No project, no guess.** A library flow's base is read with no project's checkout (`at_library`): no guidance,
  tools, review defaults, extra models, patched called flow, trust or run log of any project. In the base scope
  `project_id` is empty; `access_html`, `step_runs_html`, `last_output`, `_spend_section`, `place_html`, the trust part
  and the forms are not called. Meaning is in words, not colour.
- **The switch is one field and one reader.** The service sets `FlowView.editable`; `pages.can_edit` is the only place
  the face reads it; `flow_body` blanks `form` through it. Do not add a `read_only` argument to any section, and do not
  test `view.base` for editing anywhere else (sections which depend on a project test `view.base`: that is scope, not
  permission).
- **Project page unchanged.** For a project's `FlowView` every panel and the page body are byte-identical to today
  (test 9). The build captures `_panel` output and the page for the shared fixture before it moves any line, outside
  the repo, and compares after (a build step; test 9 is the committed guard).
- **Errors.** A base flow that can't be read (a project's own flow whose home is unreadable, or a flow that can't be
  drawn): `base_flow_view` raises `OpError`; the page shows the problem line and no picture or drawers; the API answers
  it as a refusal. A step whose block has no `does`: "—". A called flow not listed: its box has the link
  `scope_flow_url` gives; the Flows page of an unknown id answers 404 as today. A flow no project has attached:
  `used_by` is empty and "Depends on the project" says no project has it.
- **Library definition.** `at_library` builds its flows from `sdlc.shipped` only, and `flow.plan` and `sdlc.stages` read
  only the project they are given, so no patch can leak in. Its `Config` is rooted in an empty folder, so
  `sdlc.guidance_path` finds nothing and `factory_templates.available` lists only the factory's.
- **Delete what is obsolete.** `entry_plan` and its tests, the "Read only here" line, `flows_pages.entry_url`'s own URL
  code. `EntryPlan` and `run_plan` stay: a run's picture still uses them. No alias, no re-export.
- **What not to do.** No second panel or assembler, no `StepSubject`, no `read_only` flag, no rights check in the face,
  no query parameter for the open step, no project picker before the panel, no transcripts or spend read for the base
  flow, no project checkout read for a library flow.
- **Look.** Checked at 1280 px and 390 px, light and dark: the drawer is full width on the phone, labels do not wrap into
  the next box, the links in "Depends on the project" wrap and keep 44 px targets (`<p class="actions">`, the Desk's existing rule), nothing rests on colour alone.
- **Documents.** `docs/factory-sdlc.md`: the Flows page is the base scope of the flow page; the API read; the "Write
  access later" paragraph.
- **Gate.** `factory verify` (`factory verify --list` shows what it runs).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | Every non-call box opens its panel | `engine/tests/test_flows_desk.py` | integration (served Desk) | on `/flows/one`, each non-call `fc-node` has `href="#step-<id>"` and the page holds one `<aside class="drawer" id="step-<id>">`; × and the scrim link to `#` and carry `data-close` |
| 2 | The base panel shows the flow's facts and none of a project's | `engine/tests/test_flows_desk.py` | integration | on a library flow with an agent, a script, a human `until-trusted` step with `trusted_since` (the pattern at `test_flow_desk.py:464`) and a block with no `does`: the agent panel holds its sentence, settings (each `default` tag as on the project page, then exactly "Default: set by the factory. A project may set its own."), skill name and what it does, what it's asked, checks, inputs, the output contract; no Spend, Recent runs, Access or "Not run yet". The human panel has no "Approves itself", "Stop trusting" or trust-lost words, while the same entry in a project view has them. "Depends on the project" lists exactly spend, runs, access, last output (agent), runs, last output (script), runs (human, whose sentence reads "Its recent runs depend on the project"). The block with no `does` shows "—" |
| 3 | "Depends on the project" links each project | `engine/tests/test_flows_desk.py` | integration | three readable projects have the flow (as is, patched, copied), one is not in `roots`: the section links `/flow?project=<p>&process=<id>#step-<id>` for the one as is, the flow without the anchor and the words "(patched)" / "(its own copy)" for the others, and nothing for the unreadable one; an unattached library flow says no project has it |
| 4 | No edit controls, the old line is gone | `engine/tests/test_flows_desk.py` | integration | no `<form`, `/act`, `/confirm` in the drawers although the page had a form token; the page does not contain "Read only here: open it in a project to change a step." |
| 5 | A called step and a call box | `engine/tests/test_flows_desk.py` | integration | the panel says "Part of X" with a link to X's `/flows/one`; the call box links there; two projects each own a flow of the same called id and each own caller's base page links with its own `home=`; a call from an own flow to a library flow links with no `home`; the same flow in a project scope links to the project's page of X |
| 6 | A flow that can't be drawn | `engine/tests/test_flows_desk.py` | integration | served `/flows/one` for a project's own flow whose home is not in `roots` shows "Its steps can't be drawn: …" naming the home, and no drawer |
| 7 | The base is the library's definition, and nothing of a project | `engine/tests/test_flows_desk.py` | integration (fixture projects, real loaders) | a project that patched a step and a called flow and has its own guidance for a block's skill: the Flows page shows the library's value, the library's called flow and no guidance text; the project's page shows its patch and guidance; with no readable project a library flow is still drawn; a project's own flow is drawn from its home, without the "Default: set by the factory" note |
| 8 | `base_flow_view` | `engine/tests/test_flows_desk.py` | integration | `project_id == ""`, `base` true, `editable` false, `home` the entry's, `used_by` the readable projects with how they have it, `call_homes` per called flow, `spend == {}`, `draft == ()`, `engine`/`session` per `runs_in`; an own-flow entry whose home is not in `roots` raises `OpError` naming the home; a loader that raises comes back as an `OpError` cut to 200 characters |
| 9 | The project page is unchanged | `engine/tests/test_flow_desk.py` | integration | the principal's guard: for the shared fixture, an agent, a human and a called step's panels (with and without a form token) equal the HTML pinned from before the change. Beside it, assertions that name the promise: the agent panel has Access, Spend, Recent runs and the last-run Output line; the human `until-trusted` panel has "Approves itself since …" and, given a token, "Stop trusting"; no panel has "Depends on the project". The existing tests pass untouched |
| 10 | Direct address reopens | `engine/tests/test_flows_desk.py` | integration | `/flows/one?id=…` serves every drawer with a stable `step-<id>` |
| 11 | The switch | `engine/tests/test_flow_desk.py` | unit | `can_edit` returns `view.editable`; `flow_body` of a view with `editable=False` given a form token renders no `<form`; of a project view given one, it does |
| 12 | One component | `engine/tests/test_flow_desk.py` | unit | a source scan: `flows_pages.py` defines no function that builds a `<details`, `<aside` or settings row; `pages.flow_body` is the one place both pages draw the picture from; `ops` has no `entry_plan`, `pages` no `flow_page_panel` or `StepSubject`, and `engine.desk.step_panel` / `engine.desk.markup` do not import (`importlib.util.find_spec`) |
| 13 | `at_library` | `tests/test_flow.py` | unit (stdlib) | its project names no project, its folder holds no `.factory`, `guidance_path` is "" for every agent block, `cfg.review` and the agent tools are the defaults, its catalog's models are the factory's; `plan` of a library flow that calls another expands the library's called flow and reads no run log |
| 14 | The API read | `engine/tests/test_api.py` | integration | `GET /api/v1/flows/<id>` answers the base view (`project_id == ""`, its plan); `?home=<p>` answers that project's own flow (`home == p`, `project_id == ""`); an own flow whose home can't be read answers a refusal, not a 500; an unknown id answers 404 `not-found` |

Reuse: `Fixture`, `make_project`, `flow_file`, `no_github`, `own` in `test_flows_desk.py`; `Served`; the demo
`FlowView` builder of `test_flow_desk.py` (line ~110) and its `__dict__` replace pattern; `test_api.py`'s own client.
No paid calls; time is not read. The visual check is a manual step of the build, recorded in the PR.

## Implementation Checklist

1. [x] Capture, outside the repo, the project page's panels and body HTML for the shared fixture (agent, human, called step; with and without a form token) before any line moves (test 9's pinned HTML).
2. [x] Modify `plugins/factory/sfactory/flow.py`: add `at_library()` and the `cfg.project` guard on `trust_lost` in `plan`.
3. [x] Modify `tests/test_flow.py`: add test 13.
4. [x] Modify `engine/engine/ops.py`: add `FlowView.home`, `used_by`, `call_homes`, `editable` and `base`; give `flow_view` its `base` parameter reading `at_library` or the home; add `base_flow_view`; delete `entry_plan`.
5. [x] Modify `engine/engine/desk/pages.py`: add `can_edit`, `base_flow_url`, `scope_flow_url`, `DEPENDS`, `depends_html`, `step_spends`, `BASE_HINT`; extract `_spend_section`, `_runs_section`, `_depends_section`; make `_panel`, `_called_panel`, `skill_html`, `output_part` and `settings_form` read the scope as shown.
6. [x] Modify `engine/engine/desk/pages.py`: extract `flow_body` from `flow_page` and make `flow_page` call it; check the project page's HTML is identical to item 1's capture.
7. [x] Modify `engine/engine/desk/flows_pages.py`: `flow_entry_page` takes the base `FlowView` and a problem and draws `flow_body`; `entry_url` calls `pages.base_flow_url`; delete the "Read only here" line.
8. [x] Modify `engine/engine/desk/server.py`: the `/flows/one` branch reads `ops.base_flow_view` and turns an `OpError` into the problem line.
9. [x] Modify `engine/engine/api.py`: add the `flow-base` read.
10. [x] Modify `engine/tests/test_flows_desk.py`: replace the `entry_plan` tests with `base_flow_view` tests and add tests 1-8 and 10.
11. [x] Modify `engine/tests/test_flow_desk.py`: add tests 9, 11 and 12, with the HTML pinned from item 1.
12. [x] Modify `engine/tests/test_api.py`: add test 14.
13. [x] Modify `docs/factory-sdlc.md`: the Flows page is the base scope of the flow page; the API read; add the "Write access later" paragraph.
14. [x] Run the Desk and look at both pages at 1280 px and 390 px, light and dark; record it in the PR.
15. [x] Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [x] `/flows/one` draws its picture and its step panels through `pages.flow_body`, the same function the project's `/flow` page uses; `flows_pages.py` holds no panel, section or drawer code (tests 1, 12).
- [x] `pages._panel` is the only step panel; `flow_page_panel`, `StepSubject`, `step_panel.py`, `markup.py` and `ops.entry_plan` do not exist (test 12).
- [x] Every non-call box of the base page has `href="#step-<id>"` and a drawer with that id; × , the backdrop and Esc close it and the address reopens it (tests 1, 10).
- [x] The base panel shows the step's sentence, kind, settings with their tags, skill, prompt, checks, inputs and output contract, with no project chosen (test 2).
- [x] In the base scope Spend, Recent runs, Access, trust and the last run are absent; one section "Depends on the project" says so and links the step in each project that follows the flow as is, and the flow in each that patched or copied it (tests 2, 3).
- [x] A library flow's base page shows the library's definition and called flows, and no project's patch or guidance, even with no project readable (tests 7, 13); `base_flow_view` returns `project_id == ""`, `editable` false, no spend and no draft (test 8).
- [x] `FlowView.editable`, set by the service, is the one switch, read by `pages.can_edit` alone: a base view never renders a form, even given a token; a project's does (test 11).
- [x] A project's flow page is byte-identical to before for panels and body, and keeps its project sections (test 9).
- [x] A called step's panel and call box link to the called flow's page in the same scope, with its home when it is a project's own flow (test 5).
- [x] `GET /api/v1/flows/{id}` answers the base flow view (test 14).
- [x] "Read only here: open it in a project to change a step." is gone from the repo (test 4).
- [x] `docs/factory-sdlc.md` says how write access plugs in later: the service sets `editable`; base flow by a pull request to the library, a project by a patch or its own copy.
- [x] The Desk was viewed at desk and phone width in light and dark, by hand outside the sandbox, and the PR says so ("Visual check" below).
- [x] `factory verify` is green.

## Open Questions

- [x] One page or a read-only variant beside it? Decided by the principal: one page, one panel, one set of sections, parameterised by scope; this design does that and removes the second assembler and the protocol.
- [x] Which catalog supplies the models and decision views the base panel lists? Decided in review: the library's own (`at_library`), so no project's `extra_models` or review defaults show on the base flow.
- [ ] Should "Read the whole skill" work in the base scope? Recommended: not in this task, because `/skill` reads through a project's attached flow; the skill's name and what it does show. A later step can give `/skill` a base scope like the page's.
- [ ] Should a call box open a panel of its own in the base scope? Recommended: link to the called flow's page, as the project page does.
- [ ] Base drafts and the library pull request (write access, base scope) need a design of their own. Recommended: draft that task after this merges, from the "Write access later" section.
- [ ] Should test 9 keep a pinned copy of the project page's HTML? The testing lens holds that a golden file breaks on every later legitimate change and says only "different". Recommended: keep it, because the principal asked for a test that the project page's output is unchanged; it sits beside assertions that name each promise, and the change that later alters a project panel re-pins it in the same change.
- [ ] `factory task show` could not open the task store in this run (the sandbox blocked its database); the ask was read from the existing design and the principal's note. Recommended: re-read the task before the build in case it carries fields this design did not see.
- [ ] Test 12 says `flows_pages.py` builds no "settings row", but its `setup_html` (the Projects picker's per-project setup, which this design keeps) writes `<div class="setting">`. Recommended (built): test 12 scans for the step panel's markup (`<details`, `<aside`, `class="sub"`, `class="panel"`, `class="settings"`, `drawer(`), not the picker's field.
- [ ] Test 2 names the agent panel for the "Default: set by the factory" note, but no agent step of a shipped flow has a setting tagged `default` (only scripts do, e.g. feature-delivery's `start`). Recommended (built): the note is checked on `start`; the agent panel is checked to have no note.
- [ ] Test 7 and test 13 ask for "the library's called flow", but no shipped flow calls another. Recommended (built): test 13 adds a caller to the library project in memory and checks the call expands the library's `doctor`; test 5 checks an own flow's call to a library flow links its base page with no `home`.
- [ ] Item 14 (the look at 1280 px and 390 px, light and dark) could not run in the build's sandbox: headless Chrome is refused (it cannot create its socket or profile). Recommended: the person who opens the PR looks at `/flows/one?id=feature-delivery#step-design` at both widths and in both schemes and says so in the PR; the CSS read shows the drawer is `position:fixed` (no clipping by `section.part`) and `.actions a` keeps 44 px targets.

## Visual check

Done by hand on 2026-12-18, outside the agent sandbox (headless Chrome cannot start inside it, so no step of the run
could do this). The branch's Desk was served on its own port and `/flows/one?id=feature-delivery#step-design` was
opened with the Design step's panel, in Chrome with a real viewport and a real colour-scheme setting each time.

| Viewport | Scheme | Seen |
|---|---|---|
| 1280 x 900 | light | Panel opens from the right over the dimmed page; × visible; sentence, then Settings open, the other parts closed with their one fact; "Depends on the project" open with a link to the step in each project. Nothing clipped. |
| 1280 x 900 | dark | Same, with the dark tokens; text and links readable. |
| 390 x 844 | light | Panel takes the full width; the page is 390 px wide on a 390 px viewport, so no sideways scroll; headings wrap, nothing cut off. |
| 390 x 844 | dark | Same. |

Not measured: tap-target sizes (44 px) and the other steps' panels (a script step, a human step, a called flow); the
tests cover their sections, not their look. Pictures are kept with the run's outputs, not in the repo.

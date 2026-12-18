# #367: The Flows page opens a step's details in the side panel, read only, without picking a project first

**Design:** awaiting review

## Description

A flow's page in the Desk (Flows) draws the flow but its steps open nothing, and the page says "Read only here: open it
in a project to change a step." To read what a step does, a person must first pick a project, though the step belongs
to the flow. This change makes every step of the picture open the same side panel as on a project's flow page, read
only, built from the flow's own definition: what the step is for, its kind, its settings and where each comes from;
what only a project can tell (spend, runs, access) is said to depend on the project. The panel body becomes one
module both pages use, so there is one component and no copy. Editing from the flow page is a later task.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `engine/engine/ops.py` | Modify | `EntryPlan`: rename `entries` to `plan`, add `engine`, `session`, `models`, `holder`, `process`; add the `StepSubject` protocol; `step_fields`/`field_now` take a `StepSubject`; `_drawn` fills the new fields |
| 1a | `engine/engine/desk/markup.py` | Create | The small HTML primitives (`e`, `details`, `facts`, `link`, `project_label`) moved out of `pages.py` so `step_panel` and `pages` import them without a cycle |
| 2 | `engine/engine/desk/step_panel.py` | Create | The one step-panel body: the read sections (sentence, settings read-out with sources, skill, what it's asked, checks, inputs, what you see, output contract), `assemble`, and the flow page's "Depends on the project" section |
| 3 | `engine/engine/desk/pages.py` | Modify | Move `step_sentence`, `prompt_html`, `skill_html`, the read branches of `settings_form`, `actions_html`, `inputs_html`, `review_html` and `settings_fact` into `step_panel.py` (they keep one body; the project page's forms wrap them); `_panel` and `_called_panel` compose through `step_panel.assemble`; `run_picture` uses `plan.plan` |
| 4 | `engine/engine/desk/flows_pages.py` | Modify | The picture's boxes link to `#step-<id>`; one drawer per step; a call box links to the called flow's page; the "Read only here" line says what is read only and how to change |
| 5 | `engine/engine/desk/server.py` | Modify | `/skill` also reads a step by `project` + `process` + `step` for a flow not yet attached (no change if the existing query already covers it: see Constraints) |
| 6 | `engine/tests/test_flows_desk.py` | Modify | Flow-page panel tests; `entry()`/`run_picture_view` helpers use `plan=` |
| 7 | `engine/tests/test_step_panel.py` | Create | Unit tests of the shared module: one subject protocol, both subjects |
| 8 | `engine/tests/test_flow_desk.py` | Modify | Project page panels are byte-identical in their shared sections (guard for "unchanged") |
| 9 | `docs/factory-sdlc.md` | Modify | One sentence where the Flows page is described: steps open read only |

## Technical Design

### Shape

```
/flows/one?id=…#step-<id>
  flows_pages.flow_entry_page ──► ui.flowchart(NodeFace(href="#step-<id>"))   (design system: the picture)
                              └─► ui.panel("step-<id>", …)  x one per step       (design system: the drawer)
                                     body = step_panel.assemble(subject=EntryPlan, entry, …)

/flow?project=…#step-<id>
  pages.flow_page             ──► same flowchart, same ui.panel
                                     body = step_panel.assemble(subject=FlowView, entry, …,
                                                                with the project's forms and spend/runs)
```

The drawer shell and the picture are already one design-system component (`ui.panel`, `ui.flowchart`: open by
`:target`, × / backdrop / Esc close, the address reopens it). What is copied today is nothing; what is missing is a
body that can be built without a project. The body is `step_panel`: a fixed order of named sections, each a function
of a **subject** (anything with `plan`, `stages`, `engine`, `session`, `models`, `title_of`: a `FlowView` and, after
this change, an `EntryPlan`) and one plan entry. The project page fills the sections that need a project (editing
forms, access, spend, recent runs, last output, place, trust, open PRs); the flow page fills one section in their
place: "Depends on the project".

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| How the body is shared | One module with named sections in a fixed order; a page overrides or adds sections by name | The two pages differ in what they can know, not in how a step reads; a flag-laden `_panel` or a second copy would drift |
| What the subject is | A `StepSubject` protocol both `FlowView` and `EntryPlan` satisfy (rename `EntryPlan.entries` to `plan`) | `step_fields`/`field_now` already only read these attributes; no adapter, no alias property |
| Settings provenance | Read from `entry["settings"][k]["from"]`: step → "set in this flow"; block → "the block's default"; catalog → "the catalog's default (a project may set its own)" | The flow page has no project, so a catalog default is the one fact that may differ by project, and it says so |
| Project-only facts | One section "Depends on the project": names spend, runs, access and the last output, and links each project that has the flow to its panel (`/flow?project=…&process=…#step-<id>`) | The ask: "where a fact depends on a project, it says so"; links are the way to the facts |
| Which repo's definition is drawn | The one `entry_plan` already reads (`holder`); the panel says "Read from <holder>'s <how>" | A project's patch can change a step; the page already lists "Changed here" per project, so the panel states whose copy it shows |
| A called flow's steps | Same as the project page: panel says "Part of X", links to X's Flows page; the call box links there too | One behaviour on both pages |
| Editing | None; the flow page passes no form token to any section | Out of scope; every section already degrades to read only without it |
| Stored data / migrations | None | Read only, nothing stored |
| Change of state | None, so no flow run is started (rule 9 concerns changes; this is a read) | Reads come from the same projections |

### Code Examples

```python
# engine/engine/ops.py  (the protocol and the changed EntryPlan; place the protocol just above EntryPlan)
from typing import Protocol


class StepSubject(Protocol):
    """What a step's panel and its settings need of the flow it is in: a project's `FlowView` and a Flows page's
    `EntryPlan` both have it."""
    plan: Any
    stages: tuple[tuple[str, tuple[str, ...]], ...]
    engine: bool
    session: bool
    models: tuple[str, ...]

    def title_of(self, flow_id: str) -> str: ...


@dataclass(frozen=True)
class EntryPlan:
    """A flow's steps for a read-only picture (the Flows entry page, a run's page): `flow.plan` of its definition, in
    the project that holds it (its home, else the first project using it, else the first readable project with the
    library definition probed in, as flowlib.unmet does), so an unattached library flow is drawn too."""
    plan: tuple[dict[str, Any], ...] = ()
    stages: tuple[tuple[str, tuple[str, ...]], ...] = ()
    calls: dict[str, str] = field(default_factory=dict)  # called flow id → its name
    problem: str = ""  # why it can't be drawn, in words
    engine: bool = False  # the flow may run in the engine (runs_in)
    session: bool = True  # it may run in a developer's session (runs_in)
    models: tuple[str, ...] = ()  # what a step may run on, as its holder's catalog has it
    holder: str = ""  # the project whose copy was read
    process: str = ""  # the flow's id in that project

    def title_of(self, flow_id: str) -> str:
        return self.calls.get(flow_id, flow_id)


def _drawn(project: Any, pid: str) -> EntryPlan:
    """A flow of a loaded project as the picture needs it: its plan, its stages over expanded ids, the flows it calls,
    where it may run."""
    proc = project.processes[pid]
    entries = tuple(factory_flow.plan(project, pid))
    stages = tuple((name, tuple(ids)) for name, ids in
                   factory_sdlc.stages(factory_sdlc.process_steps(project, pid, proc)["steps"]))
    runs_in = set(proc.get("runs_in", []))
    return EntryPlan(entries, stages, _call_names(project, entries), engine="engine" in runs_in,
                     session="session" in runs_in, models=tuple(project.catalog.models), holder=project.cfg.project,
                     process=pid)
```

`step_fields(view: StepSubject, entry)` and `field_now(view: StepSubject, entry, f)` change only their annotation; the
bodies already use `view.session`, `view.engine`, `view.models` and `view.plan`. (`flow_fields` and the flow-level
branch of `field_now` stay `FlowView`: they read triggers and limits, which the step panel never shows.) `entry_plan`
returns `dataclasses.replace(_drawn(project, entry.id), holder=holder)` so the holder is the project the page chose
(for an attached or probed-in flow `project.cfg.project` is already it; the replace keeps the rule in one place).
Check `project.catalog.models` against the real attribute when building (`FlowView.models` is filled in `flow_view`:
take it from the same place, and from nowhere else).

```python
# engine/engine/desk/step_panel.py
"""A step's panel body: one component for the project's flow page and the Flows page. Sections are named and in a
fixed order; a page gives each name its HTML (or leaves it out). Everything here reads a `StepSubject` and one plan
entry, so it works with no project; what needs a project (forms, spend, runs, access) is the page's to fill."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from engine import ops
from engine.desk.pages import details, e, facts, link, project_label, step_sentence  # see Constraints: move, then re-point

ORDER = ("pr", "settings", "skill", "asked", "checks", "access", "spend", "sees", "inputs", "output", "runs",
         "project", "place")


@dataclass(frozen=True)
class Section:
    title: str
    fact: str  # HTML: the one fact worth seeing closed
    body: str  # HTML
    opened: bool = False


SOURCE_WORDS = {"step": "set in this flow", "block": "the block’s default",
                "catalog": "the catalog’s default; a project may set its own"}


def source_words(entry: dict[str, Any], key: str) -> str:
    """Where one setting of this step comes from, in words; "" when the entry holds no such setting."""
    held = entry["settings"].get(key)
    return SOURCE_WORDS.get(held["from"], held["from"]) if held else ""


def settings_readout(subject: ops.StepSubject, entry: dict[str, Any]) -> str:
    """The settings a step has, read only: each with its value and where it comes from. The project's editable form
    is the project page's; this is what both show without a form token."""
    rows = ""
    for f in ops.step_fields(subject, entry):
        value, _ = ops.field_now(subject, entry, f)
        shown = dict(f.options).get(value, value) if f.widget == "choice" else (value or "—")
        where = source_words(entry, f.key)
        tag = f'<span class="src">{e(where)}</span>' if where else ""
        wide = " wide" if f.widget == "longtext" else ""
        rows += (f'<div class="setting{wide}"><span class="label">{e(f.label)}{tag}</span><span>{e(shown)}</span></div>')
    return f'<div class="settings">{rows}</div>'


def where_read(subject: ops.EntryPlan, how: str) -> str:
    """Which copy of the flow the panel shows."""
    return (f'<p class="note">Read from {e(project_label(subject.holder))}’s {e(how)}. A project that changed a step '
            "shows its own version on its flow page.</p>")


def project_section(subject: ops.EntryPlan, entry: dict[str, Any], uses: tuple[str, ...]) -> Section:
    """What the flow page can't say: spend, recent runs, access and the last output are each project's. Links open
    the same step's panel in each project that has the flow."""
    if uses:
        links = " · ".join(link("/flow?" + urlencode({"project": p, "process": subject.process}) + f"#step-{entry['id']}",
                                project_label(p)) for p in uses)
        where = f'<p>Open this step in: {links}</p>'
    else:
        where = '<p class="note">No project has this flow yet: attach it to one below to see them.</p>'
    body = ("<p>Cost and tokens, recent runs, what an agent step can reach (the repo’s <code>[agent]</code> "
            "setting) and what its last run left belong to a project: they are on the project’s flow page.</p>" + where)
    return Section("Depends on the project", "spend, runs, access, last output", body)


def assemble(parts: dict[str, Section]) -> str:
    """The panel body: the sections the page gave, in `ORDER`. A name not in `ORDER` is a bug, not a section."""
    unknown = set(parts) - set(ORDER)
    if unknown:
        raise ValueError(f"unknown panel sections: {sorted(unknown)}")
    return "".join(details(s.title, s.body, s.fact, s.opened) for k in ORDER if (s := parts.get(k)))
```

```python
# engine/engine/desk/step_panel.py  (continued: the whole read-only panel the Flows page builds)
def flow_page_panel(subject: ops.EntryPlan, entry: dict[str, Any], names: dict[str, str], owner_url: str,
                    uses: tuple[str, ...], how: str) -> str:
    """One step's panel on a Flows entry page. `owner_url`: the called flow's own page for a called step ("" else);
    `uses`: the projects that have the flow; `how`: "own copy", "library definition", … for the read-from line."""
    head = f'<p class="sentence">{step_sentence(subject, entry, names)}</p>'
    if entry.get("calls"):
        owner = entry["calls"][-1][1]
        head += f'<p>Part of {e(subject.title_of(owner))}. {link(owner_url, "Open it to read this step in its flow")}</p>'
        return f'<div class="panel">{head}{where_read(subject, how)}</div>'
    parts: dict[str, Section] = {"settings": Section("Settings", settings_fact(subject, entry), settings_readout(subject, entry), True)}
    if entry["kind"] == "agent":
        parts["skill"] = Section("The skill", f'<code>/{e(entry.get("skill", ""))}</code>', skill_part(subject, entry))
        parts["asked"] = Section("What it’s asked", "", prompt_part(subject, entry))
        parts["checks"] = Section("Checks around it", checks_fact(entry), checks_list(entry))
    if entry["kind"] == "human":
        parts["sees"] = Section("What you see", sees_fact(entry), review_readout(subject, entry))
    if entry["kind"] != "human":
        parts["inputs"] = Section("Inputs", inputs_fact(entry), inputs_list(subject, entry))
        parts["output"] = Section("Output", makes_fact(entry), output_contract(entry))
    parts["project"] = project_section(subject, entry, uses)
    return f'<div class="panel">{head}{assemble(parts)}{where_read(subject, how)}</div>'
```

The names `settings_fact`, `skill_part`, `prompt_part`, `checks_fact`, `checks_list`, `sees_fact`, `review_readout`,
`inputs_fact`, `inputs_list`, `makes_fact`, `output_contract` are the existing `pages.py` functions moved here and
generalised, as the table below says. They keep their markup; a function with a project-only branch (a form, a link
that names a project) keeps the form half in `pages.py`.

| Today in `pages.py` | Becomes in `step_panel.py` | Stays in `pages.py` |
|---|---|---|
| `step_sentence(view, entry, names)` | same name, `subject: StepSubject` | — |
| `settings_form` no-form branch, `settings_fact` | `settings_readout`, `settings_fact` | `settings_form` (form branch; its no-form call becomes `settings_readout`) |
| `prompt_html(view, entry)` | `prompt_part(subject, entry)` | — |
| `skill_html(view, entry)` | `skill_part(subject, entry)`; the "Read the whole skill" link needs a project: it uses `subject.holder` when the subject has one, `view.project_id` on the project page, and the link is left out when neither is readable | — |
| `actions_html` list half | `checks_list(entry)`, `checks_fact(entry)` | `actions_html` (adds Remove / Add forms around `checks_list`) |
| `inputs_html` list half | `inputs_list(subject, entry)`, `inputs_fact(entry)` | `inputs_html` (adds the form) |
| `review_html` facts half | `review_readout(subject, entry)`, `sees_fact(entry)` | `review_html` (adds the form) |
| `makes_words` (the contract half: the files it must make) | `makes_fact(entry)`, `output_contract(entry)` | `makes_words`, `output_part` (last run) |

```python
# engine/engine/desk/pages.py  (_panel after the change: the project page composes the same sections and fills the
# ones only a project can; its output is unchanged)
def _panel(view: ops.FlowView, entry: dict[str, Any], spend: dict[str, Any], est: dict[str, Any] | None,
           prs: list[PR], names: dict[str, str], form: str, settings: EngineSettings) -> str:
    """What opens under a block: one sentence, then parts that each show one fact closed and open on demand."""
    head = f'<p class="sentence">{step_panel.step_sentence(view, entry, names)}</p>'
    if entry.get("calls"):  # a called step is the called flow's: changed there, read only here
        return _called_panel(view, entry, spend, est, names, settings, [head])
    parts: dict[str, step_panel.Section] = {}
    if prs:
        parts["pr"] = step_panel.Section("Change open", "", " ".join(link(pr.url, f"PR #{pr.number}", external=True) for pr in prs) + ": it applies once merged.")
    parts["settings"] = step_panel.Section("Settings", step_panel.settings_fact(view, entry),
                                           settings_form(view, entry, form) + _trust(view, entry, form), True)
    if entry["kind"] == "agent":
        parts["skill"] = step_panel.Section("The skill", f'<code>/{e(entry.get("skill", ""))}</code>', skill_html(view, entry))
        parts["asked"] = step_panel.Section("What it’s asked", "", step_panel.prompt_part(view, entry))
        parts["checks"] = step_panel.Section("Checks around it", step_panel.checks_fact(entry), actions_html(view, entry, form))
        reach, reach_body = access_html(view, entry)
        parts["access"] = step_panel.Section("Access", e(reach), reach_body)
        parts["spend"] = _spend_section(view, entry, spend, est)
    if entry["kind"] == "human":
        parts["sees"] = step_panel.Section("What you see", step_panel.sees_fact(entry), review_html(view, entry, form))
    if entry["kind"] != "human":
        parts["inputs"] = step_panel.Section("Inputs", step_panel.inputs_fact(entry), inputs_html(view, entry, form),
                                             opened=bool([t for t in entry.get("takes") or [] if t not in (entry.get("inputs") or {})]))
        parts["output"] = _output_section(view, entry, settings)
    fact, table = step_runs_html(view, entry, settings)
    parts["runs"] = step_panel.Section("Recent runs", e(fact), table)
    if form and not entry.get("group"):
        parts["place"] = step_panel.Section("Where it sits", "", place_html(view, entry, form))
    return f'<div class="panel">{head}{step_panel.assemble(parts)}</div>'
```

The build moves the existing section-building lines of `_panel` into `_spend_section`, `_output_section` and `_trust`
helpers unchanged, and `_called_panel` likewise composes through `assemble`. The sections' titles, facts, bodies and
order stay exactly as today, except the open-PR note and "Where it sits": today they are a bare `<p class="note">`
and `place_html`'s own body, so they are added to the project page's markup *as they are now* (give `Section` an
`bare: bool = False` so `assemble` emits a bare body for them; the project page's HTML does not change: see
Testing #8).

```python
# engine/engine/desk/flows_pages.py  (flow_entry_page: the picture and the panels; replaces lines 232-239)
def step_href(node: flowgraph.Node, view: ops.FlowsView, plan: ops.EntryPlan) -> str:
    """Where a box leads: a step opens its panel on this page; a call, the called flow's own page."""
    if node.kind == "flow":
        called = next((x for x in view.entries if x.id == node.flow and x.home in ("", plan.holder)), None)
        return entry_url(called) if called else ""
    return f"#step-{node.id}"


def flow_entry_page(...)  # signature unchanged
    ...
    by_id = {x["id"]: x for x in plan.plan}
    names = {x["id"]: x["name"] for x in plan.plan}
    numbers = {x["id"]: i for i, x in enumerate(plan.plan, 1)}
    how = HOW.get(next((u.how for u in entry.uses if u.project == plan.holder), flowlib.AS_IS), "the library’s copy").lower()

    def face(node: flowgraph.Node) -> ui.NodeFace:  # a step opens its panel; a call names what it runs
        return ui.NodeFace(href=step_href(node, view, plan),
                           sub=e(f"flow: {plan.title_of(node.flow)}") if node.flow else "")

    picture = (ui.flowchart(flowgraph.nodes(plan.plan, plan.stages, plan.title_of), face, OUTCOME_WORDS)
               if plan.plan else f'<p class="note">{e(plan.problem)}</p>')
    using = tuple(u.project for u in entry.uses if u.project in view.roots)
    drawers = "".join(
        drawer(f"step-{i}", f'{numbers[i]} · {pages_face(x)}', x["name"],
               step_panel.flow_page_panel(plan, x, names, called_url(x, view, plan), using, how))
        for i, x in by_id.items())
    body += part("The flow", ui.flow_key() + picture
                 + '<p class="note">Open a step to read what it does. Changing a step is done in a project’s flow.</p>'
                 + drawers)
```

`called_url(x, view, plan)` is `entry_url` of the flow `x["calls"][-1][1]` (same lookup as `step_href`), `""` if it is
not listed. `pages_face` is the existing `pages.face(entry)` that gives the kind's word for the kicker (the project
page calls it the same way). The drawers are placed in the page body, not inside the `part()` card, if the card's
`overflow` clips fixed children (check at build; `ui.panel` is `position:fixed`, so normally no).

### Flow of a click

1. A person on `/flows/one?id=feature-delivery` clicks box 3. The link is `#step-review`: `:target` opens the drawer
   from the right; no request is made.
2. × and the backdrop link to `#`; Esc clicks `[data-close]` (the shared script in `html.py`); focus returns to the box.
3. Reload or share the address: `/flows/one?id=…#step-review` opens it again.

## Constraints & Verification

- **Names.** The new module is `engine/engine/desk/step_panel.py`; sections are `Section` values keyed by names in
  `ORDER`; no other file writes the drawer markup (`tests/test_design_system.py` already forbids a hand-written
  `<aside class="drawer`): call `pages.drawer` / `ui.panel`.
- **Import direction.** `step_panel` must not import `flows_pages`. `pages.py` imports `step_panel`; so the helpers
  `step_panel` needs from `pages` (`e`, `details`, `facts`, `link`, `project_label`) cannot be imported back without a
  cycle: move the moved functions *and* have `step_panel` import only from `engine.desk.html` primitives. If
  `e`/`details`/`facts`/`link` live only in `pages.py`, first move those four small primitives to `engine/engine/desk/markup.py`
  (build step 1 of the checklist) and import them from there in both modules. No re-export from `pages.py`: callers
  are changed to the new path.
- **No project, no guess.** A fact that depends on a project is never shown with a project's value. The flow page shows
  step-level facts only (sentence, settings and sources, skill, prompt, checks, inputs, output contract, what a
  decision shows). The catalog default is labelled "a project may set its own".
- **Errors.** `plan.problem` set: no boxes, no drawers, the note stays (today's behaviour). A step whose block has no
  `does`: "—" as the project page. An unreadable skill link target: the link is left out, the rest shows. A called
  flow not listed in the catalogue: its box has no link and its panel says "Part of X." without the link.
- **Read only.** No `<form`, no `/act`, no `/confirm` inside a flow-page drawer. The flow page passes no form token to
  any section.
- **Project page unchanged.** Same ids, order, markup and behaviour of every panel there (Testing #8). Nothing there
  loses an edit control.
- **Delete what is obsolete.** The "Read only here: open it in a project to change a step." line, `EntryPlan.entries`,
  and the moved functions' old definitions in `pages.py`. No alias, no re-export.
- **What not to do.** Do not add a second panel renderer, a `read_only` flag to `_panel`, a query parameter for the
  open step, or a project picker before the panel. Do not read the transcripts/spend on the flow page.
- **Documents.** `docs/factory-sdlc.md` says where each fact is read from; update only the sentence about the Flows page.
- **Look.** Checked at 1280 px and 390 px, light and dark (`prefers-color-scheme`): the drawer is full width on the
  phone, the box labels do not wrap into the next box, the "Depends on the project" links wrap and keep 44 px targets.
  Meaning never rests on colour alone: source words are text, not colour.
- **Gate.** `factory verify` (it runs the unit tests, skillcheck, `os check`, and `engine/` mypy and tests).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | Every step box of the flow page opens its panel | `engine/tests/test_flows_desk.py` | integration (served Desk) | for each `fc-node` of a non-call step on `/flows/one`, an `href="#step-<id>"` exists and an `<aside class="drawer" id="step-<id>">` with that id; × and the scrim link to `#` and carry `data-close` |
| 2 | Panel shows the flow's own facts | `engine/tests/test_flows_desk.py` | integration | an agent step's panel holds its sentence, the skill, what it's asked, a Settings section with a source word per setting, and no Spend/Recent runs/Access section |
| 3 | A project-dependent fact says so | `engine/tests/test_flows_desk.py` | integration | the panel has "Depends on the project" and a link `/flow?project=…&process=…#step-<id>` for each project that has the flow; an unattached library flow says no project has it |
| 4 | A catalog default says a project may set its own | `engine/tests/test_step_panel.py` | unit | `source_words` for from=`step`/`block`/`catalog`, and for a missing setting (`""`) |
| 5 | No edit controls on the flow page | `engine/tests/test_flows_desk.py` | integration | no `<form`, `/act`, `/confirm` between the first and last drawer |
| 6 | A called step and a call box | `engine/tests/test_flows_desk.py` | integration | the called step's panel says "Part of X" with a link to X's `/flows/one`; the call box links there; a called flow not listed has no link |
| 7 | A flow that can't be drawn | `engine/tests/test_flows_desk.py` | integration | `plan.problem` shows, no drawer is rendered |
| 8 | The project page is unchanged | `engine/tests/test_flow_desk.py` | integration | the HTML of every project-page panel for the shared fixture is equal to the stored text from before the refactor (captured in the first commit of the build, before any move) except nothing; plus the existing tests at lines 157-160, 360-373, 604-606, 709-724 pass untouched |
| 9 | One component, not a copy | `engine/tests/test_step_panel.py` | unit | the same entry rendered through a `FlowView` and an `EntryPlan` gives the same sentence, skill, asked and checks sections (the subject protocol), and `assemble` rejects a name outside `ORDER` |
| 10 | `EntryPlan` carries where it runs | `engine/tests/test_step_panel.py` | unit | `_drawn` on a `runs_in: [engine]` flow gives `engine=True, session=False`; both, both |
| 11 | Direct address reopens | `engine/tests/test_flows_desk.py` | integration | `/flows/one?id=…` serves all drawers (CSS `:target` needs them in the page), each with a stable `step-<id>` |

Reuse: `Fixture`, `make_project`, `flow_file`, `no_github` and `own` in `test_flows_desk.py`; `run_picture_view` and
`entry()` (switch to `plan=`); the `Served` helper for the page text. No paid calls. Time is not read.
The visual check (phone/desk, light/dark) is a manual step of the build run through the Desk, recorded in the PR.

## Implementation Checklist

1. Move `e`, `details`, `facts`, `link`, `project_label` (the primitives `step_panel` needs) from `engine/engine/desk/pages.py` into a new `engine/engine/desk/markup.py`, point every importer at it, and keep the project page's HTML as it is (capture its panels' HTML first for test 8).
2. Modify `engine/engine/ops.py`: add `StepSubject`, rename `EntryPlan.entries` to `plan`, add the new fields, fill them in `_drawn` and `entry_plan`, annotate `step_fields` and `field_now` with `StepSubject`.
3. Create `engine/engine/desk/step_panel.py` with `Section`, `ORDER`, `assemble`, `source_words`, `settings_readout`, `where_read`, `project_section`, `flow_page_panel`.
4. Modify `engine/engine/desk/pages.py`: move `step_sentence`, `prompt_html`, the read halves of `skill_html`, `settings_form`, `actions_html`, `inputs_html`, `review_html` and `settings_fact` into `step_panel.py`; rewrite `_panel` and `_called_panel` to compose through `assemble`; update `run_picture` to `plan.plan`.
5. Modify `engine/engine/desk/flows_pages.py`: `step_href`, the faces with links, one drawer per step, the new note under the picture; delete the "Read only here" sentence.
6. Modify `engine/engine/desk/server.py` only if `/skill` cannot already read a step of an unattached flow by `holder` + `process` + `step`; otherwise leave it.
7. Modify `engine/tests/test_flows_desk.py`: switch helpers to `plan=`, add tests 1, 2, 3, 5, 6, 7, 11.
8. Create `engine/tests/test_step_panel.py` with tests 4, 9, 10.
9. Modify `engine/tests/test_flow_desk.py`: add test 8 (project page panels unchanged).
10. Modify `docs/factory-sdlc.md`: the Flows page's steps open read only.
11. Run the Desk and look at the flow page and the project page at 1280 px and 390 px, light and dark; record in the PR.
12. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] On `/flows/one`, every non-call box of `ui.flowchart` has `href="#step-<id>"` and the page holds one `ui.panel` drawer with that id (test 1).
- [ ] × , the backdrop and Esc close a panel as on the project page (same `ui.panel`, `data-close`); `/flows/one?id=…#step-<id>` reopens it (tests 1, 11).
- [ ] The panel shows the step's sentence, kind, and for each setting its value and where it comes from, with no project chosen (test 2).
- [ ] A fact that depends on a project is not shown with a value; "Depends on the project" says so and links the projects that have the flow (test 3).
- [ ] The flow page's drawers contain no form or action link (test 5).
- [ ] `engine/engine/desk/step_panel.py` is the only module that builds a step panel's sections, and both `pages._panel` and `flows_pages` use it (tests 8, 9); no copy of `step_sentence` or the read sections remains in `pages.py`.
- [ ] The project's flow page renders the same panels as before (test 8).
- [ ] `EntryPlan.entries` is gone; `EntryPlan` and `FlowView` both satisfy `ops.StepSubject` and `mypy` passes (tests 9, 10).
- [ ] A called step's panel and call box link to the called flow's Flows page (test 6).
- [ ] The text "Read only here: open it in a project to change a step." no longer appears in the repo.
- [ ] The Desk was viewed at desk and phone width in light and dark and the PR says so.
- [ ] `factory verify` is green.

## Open Questions

- [ ] Should the call box (a step that runs another flow) open a panel of its own instead of linking to the called flow's page? Recommended: link, because the project page does the same and the called flow's steps are each one click away in its own drawer.
- [ ] The Output section on the flow page: show only the contract ("It must make notes.md") and leave the last run to the project. Recommended: yes, because a last run belongs to a project; the "Depends on the project" section names it.
- [ ] Editing from the flow page ("for which project, or for the shared flow?") is the follow-up named in the task; no task exists yet. Recommended: draft it after this one merges, with the answer to which repo the pull request goes to.
- [ ] The task text says "Build after #346 merges". #346 is merged (the branch contains it), so there is no ordering problem. Recommended: proceed.
- [ ] `factory task show` could not open the task store in this run (the sandbox could not write its database); the ask was read with `gh issue view 367`. Recommended: re-run the task read before the design review in case the task carries fields (size, links) this design did not see.

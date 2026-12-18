# #367: The Flows page opens a step's details in the side panel, read only, without picking a project first

**Design:** reviewed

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
| 1 | `engine/engine/ops.py` | Modify | `EntryPlan`: rename `entries` to `plan`, add `engine`, `session`, `models`, `views`, `project_id`, `process`, `attached`; add the `StepSubject` protocol (read-only properties); `step_fields`/`field_now` take a `StepSubject`; `_drawn` fills the new fields |
| 2 | `engine/engine/desk/markup.py` | Create | The HTML primitives and word tables the step sections use (`e`, `mark`, `facts`, `details`, `section`, `link`, `project_label`, `model_word`, `OUTCOME_WORDS`, `GROUP_WORDS`) moved out of `pages.py` so `step_panel` and `pages` import them without a cycle |
| 3 | `engine/engine/desk/step_panel.py` | Create | The shared step-panel parts only: `Section`, `ORDER`, `assemble`, `source_words`, `source_tag`, and the read sections (sentence, settings read-out, skill, what it's asked, checks, inputs, what you see, output contract) |
| 4 | `engine/engine/desk/pages.py` | Modify | Move `step_sentence`, `prompt_html`, the read halves of `skill_html`, `settings_form`, `actions_html`, `inputs_html`, `review_html`, `makes_words` and `settings_fact` into `step_panel.py` (they keep one body; the project page's forms wrap them); `_panel` and `_called_panel` compose through `step_panel.assemble`; `default_tag` keeps today's settings tag; `run_picture` uses `plan.plan` |
| 5 | `engine/engine/desk/flows_pages.py` | Modify | The picture's boxes link to `#step-<id>` (`step_href`, `called_url`); one drawer per step built by `flow_page_panel`, with its page-only parts `READ_FROM`, `where_read` and `project_section`; a call box links to the called flow's page; the "Read only here" line says what is read only and how to change |
| 6 | `engine/tests/test_flows_desk.py` | Modify | Flow-page panel tests and the `entry_plan` fields test (1-3, 5-7, 10-13); `entry()`/`run_picture_view` helpers use `plan=` |
| 7 | `engine/tests/test_step_panel.py` | Create | Tests of the shared module (4, 9): source words, and one subject protocol read the same through a `FlowView` and an `EntryPlan` |
| 8 | `engine/tests/test_flow_desk.py` | Modify | Test 8: the project page's panels keep their sections, forms, bare notes and `default` tag |
| 9 | `docs/factory-sdlc.md` | Modify | One sentence where the Flows page is described: steps open read only |

## Technical Design

### Shape

```
/flows/one?id=…#step-<id>
  flows_pages.flow_entry_page ──► ui.flowchart(NodeFace(href="#step-<id>"))   (design system: the picture)
                              └─► ui.panel("step-<id>", …)  x one per step       (design system: the drawer)
                                     body = flows_pages.flow_page_panel(EntryPlan, entry, …)
                                            └─► step_panel sections + step_panel.assemble

/flow?project=…#step-<id>
  pages.flow_page             ──► same flowchart, same ui.panel
                                     body = pages._panel(FlowView, entry, …)
                                            └─► step_panel sections + the project's forms, spend, runs
                                                + step_panel.assemble
```

The drawer shell and the picture are already one design-system component (`ui.panel`, `ui.flowchart`: open by
`:target`, × / backdrop / Esc close, the address reopens it). What is copied today is nothing; what is missing is a
body that can be built without a project. The body is `step_panel`: a fixed order of named sections, each a function
of a **subject** (anything with `project_id`, `process`, `plan`, `stages`, `engine`, `session`, `models`, `views`,
`title_of`: a `FlowView` and, after this change, an `EntryPlan`) and one plan entry. `step_panel` holds only what both
pages share; each page composes its own panel in its own module. The project page (`pages._panel`) fills the sections
that need a project (editing forms, access, spend, recent runs, last output, place, trust, open PRs); the flow page
(`flows_pages.flow_page_panel`) fills one section in their place: "Depends on the project".

### Decisions

| Decision | Choice | Rationale |
|---|---|---|
| How the body is shared | One module with the shared read sections and named slots in a fixed order (`ORDER`); each page composes its panel in its own module, giving a slot its HTML or leaving it out | The two pages differ in what they can know, not in how a step reads; a flag-laden `_panel` or a second copy would drift |
| What the subject is | A `StepSubject` protocol of read-only properties both `FlowView` and `EntryPlan` satisfy (rename `EntryPlan.entries` to `plan`; its holder field is `project_id`, the name `FlowView` already uses) | `step_fields`/`field_now` and the read sections only read these attributes; both subjects are frozen dataclasses, which mypy strict accepts only against read-only protocol members; no adapter, no alias property, no type check on the subject |
| Settings provenance | One read-out renderer (`settings_readout`) takes the source tag from the page: the flow page tags from `entry["settings"][k]["from"]` (step → "set in this flow"; block → "the block's default"; catalog → "the catalog's default; a project may set its own"); the project page keeps today's `default` tag | The flow page has no project, so a catalog default is the one fact that may differ by project, and it says so; the project page's HTML stays as it is (Testing #8) |
| Project-only facts | One section "Depends on the project": names spend, runs, access and the last output, and links each project that has the flow to its panel (`/flow?project=…&process=…#step-<id>`) | The ask: "where a fact depends on a project, it says so"; links are the way to the facts |
| Which repo's definition is drawn | The one `entry_plan` already reads (its holder, `EntryPlan.project_id`); the panel says "Read from <project>’s <noun>." with the noun from `READ_FROM` (for example "copy of the library flow") | A project's patch can change a step; the page already lists "Changed here" per project, so the panel states whose copy it shows |
| "Read the whole skill" on the flow page | Shown when the flow is attached to the project read (`EntryPlan.attached`), pointing at the existing `/skill?project=…&process=…&step=…`; left out for an unattached library flow; `server.py` does not change | `/skill` reads through `ops.flow_view`, which needs the flow attached; the skill's name and what it does still show, and a second read path for one link is not worth its weight |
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
    `EntryPlan` both have it. Read-only properties, because both are frozen dataclasses."""
    @property
    def project_id(self) -> str: ...
    @property
    def process(self) -> str: ...
    @property
    def plan(self) -> Any: ...  # FlowView.plan's own type; EntryPlan.plan is a tuple of the same entries
    @property
    def stages(self) -> tuple[tuple[str, tuple[str, ...]], ...]: ...
    @property
    def engine(self) -> bool: ...
    @property
    def session(self) -> bool: ...
    @property
    def models(self) -> tuple[str, ...]: ...
    @property
    def views(self) -> tuple[tuple[str, str, str, str], ...]: ...  # what a decision can show: (id, name, group, does)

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
    models: tuple[str, ...] = ()  # what a step may run on, as its project's catalog has it
    views: tuple[tuple[str, str, str, str], ...] = ()  # what a decision can show: (id, name, group, does)
    project_id: str = ""  # the project whose copy was read
    process: str = ""  # the flow's id in that project
    attached: bool = True  # False for a library flow probed into a project that does not have it

    def title_of(self, flow_id: str) -> str:
        return self.calls.get(flow_id, flow_id)


def _drawn(project: Any, pid: str, attached: bool = True) -> EntryPlan:
    """A flow of a loaded project as the picture and the step panels need it: its plan, its stages over expanded ids,
    the flows it calls, where it may run, the catalog's models and decision views."""
    proc = project.processes[pid]
    entries = tuple(factory_flow.plan(project, pid))
    stages = tuple((name, tuple(ids)) for name, ids in
                   factory_sdlc.stages(factory_sdlc.process_steps(project, pid, proc)["steps"]))
    runs_in = set(proc.get("runs_in", []))
    views = tuple((vid, v["name"], v["group"], v["does"]) for vid, v in project.catalog.views.items())
    return EntryPlan(entries, stages, _call_names(project, entries), engine="engine" in runs_in,
                     session="session" in runs_in, models=tuple(project.catalog.models), views=views,
                     project_id=project.cfg.project, process=pid, attached=attached)
```

`step_fields(view: StepSubject, entry)` and `field_now(view: StepSubject, entry, f)` change only their annotation; the
bodies already use `view.session`, `view.engine`, `view.models` and `view.plan`. (`flow_fields` and the flow-level
branch of `field_now` stay `FlowView`: they read triggers and limits, which the step panel never shows; give
`field_now` an overload or split its flow-level branch into `flow_field_now(view: FlowView, f)` so mypy strict sees
`view.triggers` only on a `FlowView`.) The project is set in one place, `_drawn`, from `project.cfg.project`: for
an attached or probed-in flow that is the project `entry_plan` chose. `entry_plan` calls `_drawn(project, entry.id,
attached=False)` on the probed-in branch and `_drawn(project, entry.id)` otherwise. The `views` line is the one
`flow_view` uses today: move it into one helper both call (`_views(project)`), and take `models` from the same place
`flow_view` fills `FlowView.models` (check the real attribute when building), from nowhere else.

```python
# engine/engine/desk/step_panel.py
"""A step's panel body: the parts the project's flow page and the Flows page share. Sections are named and in a
fixed order; a page gives each name its HTML (or leaves it out). Everything here reads a `StepSubject` and one plan
entry, so it works with no project; what needs a project (forms, spend, runs, access) is the page's to fill, and each
page composes its panel in its own module."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from engine import ops
from engine.desk.markup import (GROUP_WORDS, OUTCOME_WORDS, details, e, facts, link, mark, model_word,
                                project_label)  # never from pages: pages imports this module

ORDER = ("pr", "settings", "skill", "asked", "checks", "access", "spend", "sees", "inputs", "output", "runs",
         "project", "place")


@dataclass(frozen=True)
class Section:
    title: str
    fact: str  # HTML: the one fact worth seeing closed
    body: str  # HTML
    opened: bool = False
    bare: bool = False  # emit the body as it is, no <details> (the project page's open-PR note and "Where it sits")


SOURCE_WORDS = {"step": "set in this flow", "block": "the block’s default",
                "catalog": "the catalog’s default; a project may set its own"}


def source_words(entry: dict[str, Any], key: str) -> str:
    """Where one setting of this step comes from, in words; "" when the entry holds no such setting."""
    held = entry["settings"].get(key)
    return SOURCE_WORDS.get(held["from"], held["from"]) if held else ""


Tag = Callable[[dict[str, Any], ops.Field, str, str], str]  # (entry, field, value, field_now's source) → words, "" for none


def settings_readout(subject: ops.StepSubject, entry: dict[str, Any], tag: Tag) -> str:
    """The settings a step has, read only: each with its value and where it comes from, in the words `tag` gives
    (the page knows what it can say: the project page says "default", the flow page names the source). This is the
    one read-only settings renderer; the project page's form branch stays in `settings_form`. Keep the row markup
    of today's no-form branch of `settings_form` exactly (move it, don't retype it)."""
    rows = ""
    for f in ops.step_fields(subject, entry):
        value, source = ops.field_now(subject, entry, f)
        where = tag(entry, f, value, source)
        ...  # today's no-form row, with `where` in the `<span class="src">` (no span when it is "")


def source_tag(entry: dict[str, Any], f: ops.Field, value: str, source: str) -> str:
    """The flow page's tag: where the setting comes from, by the plan's own provenance; like the project page's
    tag, none on an empty value that is not a choice (an empty "Must make" is not "the block's default: nothing")."""
    return source_words(entry, f.key) if (value or f.widget == "choice") else ""


def assemble(parts: dict[str, Section]) -> str:
    """The panel body: the sections the page gave, in `ORDER`. A name not in `ORDER` is a bug, not a section."""
    unknown = set(parts) - set(ORDER)
    if unknown:
        raise ValueError(f"unknown panel sections: {sorted(unknown)}")
    return "".join(s.body if s.bare else details(s.title, s.body, s.fact, s.opened)
                   for k in ORDER if (s := parts.get(k)))
```

The project page's tag is `pages.default_tag(entry, f, value, source)`: today's rule in `settings_form`
(`"default" if source and (value or f.widget == "choice") else ""`) moved into a named function, so the read-out's
markup is unchanged there.

```python
# engine/engine/desk/flows_pages.py  (the Flows page's own panel: composed here, as the project page composes _panel
# in pages.py; step_panel holds only what both share)
READ_FROM = {flowlib.AS_IS: "copy of the library flow", flowlib.CHANGED: "changed copy of the library flow",
             flowlib.COPY: "own copy", flowlib.OWN: "own flow"}  # the noun after "<project>’s"; HOW's words are labels


def where_read(subject: ops.EntryPlan, how: str) -> str:
    """Which copy of the flow the panel shows: "Read from software-factory’s copy of the library flow." `how` is a
    `flowlib` usage kind (AS_IS for a library flow probed into a project that does not have it)."""
    return (f'<p class="note">Read from {e(project_label(subject.project_id))}’s {e(READ_FROM[how])}. A project that '
            "changed a step shows its own version on its flow page.</p>")


def project_section(subject: ops.EntryPlan, entry: dict[str, Any], uses: tuple[str, ...]) -> step_panel.Section:
    """What the flow page can't say: spend, recent runs, access and the last output are each project's. Links open
    the same step's panel in each project that has the flow."""
    if uses:
        links = " · ".join(link("/flow?" + urlencode({"project": p, "process": subject.process}) + f"#step-{entry['id']}",
                                project_label(p)) for p in uses)
        where = f'<p>Open this step in: {links}</p>'
    else:
        where = '<p class="note">No project has this flow yet: attach it to one below to see them.</p>'
    body = ("<p>Cost and tokens, recent runs, what an agent step can reach and what its last run left belong to a "
            "project: they are on the project’s flow page.</p>" + where)
    return step_panel.Section("Depends on the project", "spend, runs, access, last output", body)


def flow_page_panel(subject: ops.EntryPlan, entry: dict[str, Any], names: dict[str, str], owner_url: str,
                    uses: tuple[str, ...], how: str) -> str:
    """One step's panel on a Flows entry page. `owner_url`: the called flow's own page for a called step ("" else);
    `uses`: the projects that have the flow; `how`: the flowlib usage kind of the copy read, for the read-from line."""
    sp = step_panel
    head = f'<p class="sentence">{sp.step_sentence(subject, entry, names)}</p>'
    if entry.get("calls"):
        owner = entry["calls"][-1][1]
        opener = f' {link(owner_url, "Open it to read this step in its flow")}' if owner_url else ""
        head += f'<p>Part of {e(subject.title_of(owner))}.{opener}</p>'
        return f'<div class="panel">{head}{where_read(subject, how)}</div>'
    parts = {"settings": sp.Section("Settings", sp.settings_fact(subject, entry),
                                    sp.settings_readout(subject, entry, sp.source_tag), True)}
    if entry["kind"] == "agent":
        parts["skill"] = sp.Section("The skill", f'<code>/{e(entry.get("skill", ""))}</code>',
                                    sp.skill_part(subject, entry, linked=subject.attached))
        parts["asked"] = sp.Section("What it’s asked", "", sp.prompt_part(subject, entry))
        parts["checks"] = sp.Section("Checks around it", sp.checks_fact(entry), sp.checks_list(entry))
    if entry["kind"] == "human":
        parts["sees"] = sp.Section("What you see", sp.sees_fact(entry), sp.review_readout(subject, entry))
    if entry["kind"] != "human":
        parts["inputs"] = sp.Section("Inputs", sp.inputs_fact(entry), sp.inputs_list(subject, entry))
        parts["output"] = sp.Section("Output", sp.makes_fact(entry), sp.output_contract(entry))
    parts["project"] = project_section(subject, entry, uses)
    return f'<div class="panel">{head}{sp.assemble(parts)}{where_read(subject, how)}</div>'
```

The names `settings_fact`, `skill_part`, `prompt_part`, `checks_fact`, `checks_list`, `sees_fact`, `review_readout`,
`inputs_fact`, `inputs_list`, `makes_fact`, `output_contract` are the existing `pages.py` functions moved to
`step_panel.py` and generalised, as the table below says. They keep their markup; a function with a project-only
branch (a form, a link that names a project) keeps the form half in `pages.py`.

| Today in `pages.py` | Becomes in `step_panel.py` | Stays in `pages.py` |
|---|---|---|
| `step_sentence(view, entry, names)` | same name, `subject: StepSubject` | — |
| `settings_form` no-form branch, `settings_fact` | `settings_readout(subject, entry, tag)`, `settings_fact` | `settings_form` (form branch; its no-form call becomes `settings_readout(view, entry, default_tag)`), `default_tag` |
| `prompt_html(view, entry)` | `prompt_part(subject, entry)` | — |
| `skill_html(view, entry)` | `skill_part(subject, entry, linked: bool)`: "Read the whole skill" points at `/skill?project={subject.project_id}&process={subject.process}&step=…`, left out when `linked` is false (the flow page passes `subject.attached`, the project page `True`) | — |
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
        parts["pr"] = step_panel.Section("Change open", "", " ".join(link(pr.url, f"PR #{pr.number}", external=True) for pr in prs) + ": it applies once merged.", bare=True)  # body wrapped as today's <p class="note">
    parts["settings"] = step_panel.Section("Settings", step_panel.settings_fact(view, entry),
                                           settings_form(view, entry, form) + _trust(view, entry, form), True)
    if entry["kind"] == "agent":
        parts["skill"] = step_panel.Section("The skill", f'<code>/{e(entry.get("skill", ""))}</code>',
                                            step_panel.skill_part(view, entry, linked=True))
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
        parts["place"] = step_panel.Section("Where it sits", "", place_html(view, entry, form), bare=True)
    return f'<div class="panel">{head}{step_panel.assemble(parts)}</div>'
```

The build moves the existing section-building lines of `_panel` into `_spend_section`, `_output_section` and `_trust`
helpers unchanged, and `_called_panel` likewise composes through `assemble`. The sections' titles, facts, bodies and
order stay exactly as today, except the open-PR note and "Where it sits": today they are a bare `<p class="note">`
and `place_html`'s own body, so they are given as `Section(..., bare=True)` and `assemble` emits their body as it is
now; the project page's HTML does not change (Testing #8). In the example above both are written with `bare=True`.

```python
# engine/engine/desk/flows_pages.py  (flow_entry_page: the picture and the panels; replaces lines 232-239)
def step_href(node: flowgraph.Node, view: ops.FlowsView, plan: ops.EntryPlan) -> str:
    """Where a box leads: a step opens its panel on this page; a call, the called flow's own page."""
    if node.kind == "flow":
        called = next((x for x in view.entries if x.id == node.flow and x.home in ("", plan.project_id)), None)
        return entry_url(called) if called else ""
    return f"#step-{node.id}"


def flow_entry_page(...)  # signature unchanged
    ...
    by_id = {x["id"]: x for x in plan.plan}
    names = {x["id"]: x["name"] for x in plan.plan}
    numbers = {x["id"]: i for i, x in enumerate(plan.plan, 1)}
    how = next((u.how for u in entry.uses if u.project == plan.project_id), flowlib.AS_IS)  # a flowlib usage kind

    def face(node: flowgraph.Node) -> ui.NodeFace:  # a step opens its panel; a call names what it runs
        return ui.NodeFace(href=step_href(node, view, plan),
                           sub=e(f"flow: {plan.title_of(node.flow)}") if node.flow else "")

    picture = (ui.flowchart(flowgraph.nodes(plan.plan, plan.stages, plan.title_of), face, OUTCOME_WORDS)
               if plan.plan else f'<p class="note">{e(plan.problem)}</p>')
    using = tuple(u.project for u in entry.uses if u.project in view.roots)
    drawers = "".join(
        drawer(f"step-{i}", f'{numbers[i]} · {pages_face(x)}', x["name"],
               flow_page_panel(plan, x, names, called_url(x, view, plan), using, how))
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
- **Import direction.** `markup` ← `step_panel` ← `pages` ← `flows_pages`; nothing imports upward. `step_panel`
  imports only `engine.ops` and `engine.desk.markup` (never `pages` or `flows_pages`). Every name the moved functions
  use from `pages.py` moves to `markup.py` first (checklist 1): `e`, `mark`, `facts`, `details`, `section`, `link`,
  `project_label`, `model_word`, `OUTCOME_WORDS`, `GROUP_WORDS`; if the build finds another, it moves too (a name that
  only wraps `str(ui.x)` may instead be imported from `engine.factory.ui` directly). No re-export from `pages.py`:
  callers are changed to the new path.
- **No project, no guess.** A fact that depends on a project is never shown with a project's value. The flow page shows
  step-level facts only (sentence, settings and sources, skill, prompt, checks, inputs, output contract, what a
  decision shows). The catalog default is labelled "a project may set its own".
- **Errors.** `plan.problem` set: no boxes, no drawers, the note stays (today's behaviour). A step whose block has no
  `does`: "—" as the project page. An unattached library flow (`EntryPlan.attached` false): "Read the whole skill" is left out, the skill's name and
  what it does show. A called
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
| 2 | Panel shows the flow's own facts, each from the right source | `engine/tests/test_flows_desk.py` | integration | the fixture flow has an agent step with one setting set in the step, one from its block, one from the catalog and one empty non-choice setting; its panel holds the sentence, the kind word, the skill, what it's asked, and per setting row its value and the exact `SOURCE_WORDS` word (catalog: "a project may set its own"), no tag on the empty row; and no Spend, Recent runs or Access section |
| 3 | A project-dependent fact says so | `engine/tests/test_flows_desk.py` | integration | fixture: two readable projects that have the flow and one not in `view.roots`; the panel has "Depends on the project" and exactly the two links `/flow?project=<p>&process=<id>#step-<id>` (the set derived from the fixture); an unattached library flow says no project has it |
| 4 | Where a setting comes from, in words | `engine/tests/test_step_panel.py` | unit | `source_words` for from=`step`/`block`/`catalog`, and for a missing setting (`""`) |
| 5 | No edit controls on the flow page; the old line is gone | `engine/tests/test_flows_desk.py` | integration | no `<form`, `/act`, `/confirm` between the first and last drawer; the served page has the new note "Open a step to read what it does" and not "Read only here: open it in a project to change a step." |
| 6 | A called step and a call box | `engine/tests/test_flows_desk.py` | integration | the called step's panel says "Part of X" with a link to X's `/flows/one`; the call box links there; a called flow not listed has no link on its box and "Part of X." with no link in its panel |
| 7 | A flow that can't be drawn | `engine/tests/test_flows_desk.py` | integration | `plan.problem` shows, no drawer is rendered |
| 8 | The project page keeps its panel | `engine/tests/test_flow_desk.py` | integration | with a form token, an agent, a human and a called step's panels keep their section titles in `ORDER`, their forms (settings, checks, inputs, review, place) and the open-PR note and "Where it sits" as bare bodies (no `<details>` around them); the settings tag is still `default`; and the existing tests at lines 157-160, 360-373, 604-606, 709-724 pass untouched. The byte-for-byte check against the HTML captured before the move is a build step (checklist 1 and 9), not a committed test |
| 9 | One component, not a copy | `engine/tests/test_step_panel.py` | integration (fixture project, real loaders) | on one fixture project, a `FlowView` from `ops.flow_view` and an `EntryPlan` from `ops.entry_plan` give the same `settings_readout` rows (fields and values, tags aside), the same `review_readout` for a human step, and the same sentence, skill, asked and checks sections; `assemble` rejects a name outside `ORDER`; `pages` has none of the moved names (`hasattr(pages, n)` is false for each of `step_sentence`, `prompt_html`, `settings_fact` and the other moved definitions) |
| 10 | `EntryPlan` carries what the panel needs | `engine/tests/test_flows_desk.py` (beside the existing `entry_plan` test) | integration | `entry_plan` on a home flow gives `engine`/`session` per `runs_in` (engine only, session only, both), `project_id` the holder, `process` the flow id, `attached=True`; on a probed-in library flow `attached=False` |
| 11 | Direct address reopens | `engine/tests/test_flows_desk.py` | integration | `/flows/one?id=…` serves all drawers (CSS `:target` needs them in the page), each with a stable `step-<id>` |
| 12 | The read-from line is a sentence | `engine/tests/test_flows_desk.py` | unit | `where_read` for each `flowlib` usage kind (AS_IS, CHANGED, COPY, OWN) gives "Read from <project>’s <noun>." with the `READ_FROM` noun; `source_tag` gives "" for an empty non-choice value |
| 13 | Degraded steps still read | `engine/tests/test_flows_desk.py` | integration | a step whose block has no `does` shows "—"; an agent step of an attached flow links "Read the whole skill" to `/skill?project=<project_id>&process=<process>&step=<id>`; the same step of a probed-in library flow has no such link but shows the skill's name and what it does |

Reuse: `Fixture`, `make_project`, `flow_file`, `no_github` and `own` in `test_flows_desk.py`; `run_picture_view` and
`entry()` (switch to `plan=`); the `Served` helper for the page text. No paid calls. Time is not read.
The visual check (phone/desk, light/dark) is a manual step of the build run through the Desk, recorded in the PR.

## Implementation Checklist

1. Capture the project page's panel HTML for the shared fixture into a scratch file outside the repo, before any code moves (the build's byte-for-byte check in item 9; not a committed test).
2. Create `engine/engine/desk/markup.py` and move into it from `engine/engine/desk/pages.py` every name the step sections use (`e`, `mark`, `facts`, `details`, `section`, `link`, `project_label`, `model_word`, `OUTCOME_WORDS`, `GROUP_WORDS`); point every importer at it, with no re-export.
3. Modify `engine/engine/ops.py`: add `StepSubject` (read-only properties), rename `EntryPlan.entries` to `plan`, add `engine`, `session`, `models`, `views`, `project_id`, `process`, `attached`; fill them in `_drawn` (one `_views(project)` helper shared with `flow_view`) and pass `attached=False` from `entry_plan`'s probed-in branch; annotate `step_fields` and the step branch of `field_now` with `StepSubject`.
4. Create `engine/engine/desk/step_panel.py` with `Section`, `ORDER`, `assemble`, `source_words`, `source_tag`, `settings_readout`, and the moved read sections (`step_sentence`, `settings_fact`, `skill_part`, `prompt_part`, `checks_fact`, `checks_list`, `sees_fact`, `review_readout`, `inputs_fact`, `inputs_list`, `makes_fact`, `output_contract`).
5. Modify `engine/engine/desk/pages.py`: delete the moved definitions, add `default_tag`, have `settings_form`, `skill_html`'s callers, `actions_html`, `inputs_html` and `review_html` wrap the shared read halves, rewrite `_panel` and `_called_panel` to compose through `step_panel.assemble`, and update `run_picture` to `plan.plan`.
6. Modify `engine/engine/desk/flows_pages.py`: add `where_read`, `project_section`, `flow_page_panel`, `step_href` and `called_url`; give the faces their links, render one drawer per step, put the new note under the picture, and delete the "Read only here" sentence.
7. Modify `engine/tests/test_flows_desk.py`: switch helpers to `plan=`, add tests 1, 2, 3, 5, 6, 7, 10, 11, 12, 13.
8. Create `engine/tests/test_step_panel.py` with tests 4 and 9.
9. Modify `engine/tests/test_flow_desk.py`: add test 8, then compare the project page's panels byte for byte with the HTML captured in item 1 and fix any difference; delete the captured file (it is not committed).
10. Modify `docs/factory-sdlc.md`: the Flows page's steps open read only.
11. Run the Desk and look at the flow page and the project page at 1280 px and 390 px, light and dark; record in the PR.
12. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] On `/flows/one`, every non-call box of `ui.flowchart` has `href="#step-<id>"` and the page holds one `ui.panel` drawer with that id (test 1).
- [ ] × , the backdrop and Esc close a panel as on the project page (same `ui.panel`, `data-close`); `/flows/one?id=…#step-<id>` reopens it (tests 1, 11).
- [ ] The panel shows the step's sentence, kind, and for each setting its value and where it comes from, with no project chosen (test 2).
- [ ] A fact that depends on a project is not shown with a value; "Depends on the project" says so and links the projects that have the flow (test 3).
- [ ] The flow page's drawers contain no form or action link (test 5).
- [ ] `engine/engine/desk/step_panel.py` is the only module that builds the read sections both pages show, and both `pages._panel` and `flows_pages.flow_page_panel` compose through its `assemble` (tests 8, 9); no copy of `step_sentence` or the read sections remains in `pages.py` (test 9).
- [ ] The project's flow page renders the same panels as before: byte for byte against the HTML captured before the move (checklist 9), and its sections, forms and bare notes stay (test 8).
- [ ] `EntryPlan.entries` is gone; `EntryPlan` and `FlowView` both satisfy `ops.StepSubject` and `mypy` passes; an `EntryPlan` gives the same settings rows as a `FlowView` of the same flow (tests 9, 10).
- [ ] A called step's panel and call box link to the called flow's Flows page (test 6).
- [ ] The read-from line names whose copy is shown in a sentence; a step with no `does` shows "—"; an unattached library flow shows the skill without the "Read the whole skill" link (tests 12, 13).
- [ ] The text "Read only here: open it in a project to change a step." no longer appears in the repo, and the served page has the new note instead (test 5).
- [ ] The Desk was viewed at desk and phone width in light and dark and the PR says so.
- [ ] `factory verify` is green.

## Open Questions

- [ ] Should the call box (a step that runs another flow) open a panel of its own instead of linking to the called flow's page? Recommended: link, because the project page does the same and the called flow's steps are each one click away in its own drawer.
- [ ] The Output section on the flow page: show only the contract ("It must make notes.md") and leave the last run to the project. Recommended: yes, because a last run belongs to a project; the "Depends on the project" section names it.
- [ ] Editing from the flow page ("for which project, or for the shared flow?") is the follow-up named in the task; no task exists yet. Recommended: draft it after this one merges, with the answer to which repo the pull request goes to.
- [ ] For a library flow no project has attached, should "Read the whole skill" still open the skill (a second read path in `/skill` that does not need `flow_view`)? Recommended: no, leave the link out and show the skill's name and what it does, because `/skill` reads through an attached flow and one link does not justify a second read path; a factory skill's text is one click away from any project that attaches the flow.
- [ ] The task text says "Build after #346 merges". #346 is merged (the branch contains it), so there is no ordering problem. Recommended: proceed.
- [ ] `factory task show` could not open the task store in this run (the sandbox could not write its database); the ask was read with `gh issue view 367`. Recommended: re-run the task read before the design review in case the task carries fields (size, links) this design did not see.

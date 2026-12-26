"""`/design`: every component of the design system with sample data, so a page is built from what is seen here and the
look step has something to open with no engine (desk/preview.py). No figure here is real."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from engine import ops
from engine.desk import figures, inbox_pages, pages
from engine.factory import flowgraph, flowstats, goals, ui, ui_detail as detail, ui_fmt, ui_form as form, ui_frame, ui_list as listview

PLAN: list[dict[str, Any]] = [
    {"id": "build", "kind": "agent", "face": "agent", "name": "Build", "calls": (), "group": ""},
    {"id": "verify", "kind": "script", "face": "script", "name": "Verify", "calls": (), "group": "",
     "on_fail": {"back_to": "build"}},
    {"id": "approve", "kind": "human", "face": "gate", "name": "Approve", "calls": (), "group": ""}]
Row = tuple[str, str, str, str, "float | None"]
ROWS: tuple[Row, ...] = (
    ("Add a health check", "running", "Running", "feature-delivery", 312.0),
    ("Fix the flaky login test", "failed", "Failed", "quick-change", 95.0),
    ("Upgrade every dependency of the shop, the site and the shared library they both use", "done", "Done", "upgrade",
     1240.0),
    ("Approve the merge", "waiting", "Waits for you", "feature-delivery", None),
    ("Nightly cleanup", "paused", "Paused", "doctor", None),
    *((f"Health check {n}", "done", "Done", "doctor", 40.0 + n) for n in range(1, 26)))  # enough for a second page
STATES = {k: w for _, k, w, _, _ in ROWS}
DECISION: dict[str, Any] = {  # a decision that takes every answer, as ops.inbox gives it
    "run": "sample", "step": "approve", "step_name": "Approve the design", "machine": "build-mac",
    "outcomes": ["approved", "revise", "changes", "rejected"], "approve_note": True, "discuss": True,
    "author": "Design", "goes_on": "Report", "goes_to": "Design"}
DISCUSSIONS = ("open", "unrecorded")  # discuss.state: what shows in place of the answers
REVISE_PLAN: list[dict[str, Any]] = [  # a human step with Revise on, as a flow's page reads it
    {"id": "design", "kind": "agent", "name": "Design", "block": "factory:design-task", "face": "agent"},
    {"id": "report", "kind": "agent", "name": "Report", "block": "factory:report", "role": "report", "face": "agent"},
    {"id": "approve", "kind": "human", "name": "Approve", "block": "factory:approve", "face": "gate",
     "exits": {"changes": "design", "revise": "revise-design"}, "sees": {"files": []}},
    {"id": "revise-design", "kind": "agent", "name": "Revise the design", "block": "factory:design-task",
     "face": "agent", "side": True, "resume": "design", "exits": {"ok": "report"}},
    {"id": "build", "kind": "agent", "name": "Build", "block": "factory:implement-feature", "face": "agent"}]

# Sample timing figures (sfactory/flowstats.py), in each state a page shows: plenty of runs, a few, none
HERE = "/design"  # every figure and reason link of a sample answers this page
LONG = ("The tests did not pass: test_checkout_totals expected 41.20 and got 41.19 after the rounding change, and two "
        "more tests in the same file failed for the same reason, so the step stopped before it wrote its notes.")
WHYS = (flowstats.Why("acme/shop", "feature-delivery-1", 3, "failed", "", LONG, "2026-12-20T10:00:00+00:00"),
        flowstats.Why("acme/shop", "feature-delivery-2", 3, "failed", "", "", "2026-12-19T10:00:00+00:00"))
BUILD = flowstats.StepTimes(30, 34, 4, 3, tuple(flowstats.Span(2520.0 + 60 * n, f"r{n}") for n in range(30)), (), {},
                            WHYS)
APPROVE = flowstats.StepTimes(20, 35, 0, 0, (), tuple(flowstats.Span(10800.0 + 600 * n, f"r{n}") for n in range(35)),
                              {"approved": 20, "changes": 13, "rejected": 2},
                              (flowstats.Why("acme/shop", "feature-delivery-3", 2, "changes", "",
                                             "Split the migration out of this change.", "2026-12-18T10:00:00+00:00"),))
KINDS = {"build": "agent", "approve": "human"}
NAMES = {"build": "Build", "approve": "Approve"}
FULL = flowstats.FlowTimes(30, 23, 10, tuple(flowstats.Span(15000.0, f"r{n}") for n in range(10)),
                           {"build": BUILD, "approve": APPROVE}, KINDS)
FEW = flowstats.FlowTimes(3, 2, 2, (flowstats.Span(14000.0, "a"), flowstats.Span(16000.0, "b")),
                          {"approve": flowstats.StepTimes(2, 2, 0, 0, (), (flowstats.Span(900.0, "a"),
                                                                           flowstats.Span(1500.0, "b")),
                                                          {"approved": 1, "changes": 1})}, KINDS)
UNANSWERED = flowstats.FlowTimes(30, 23, 10, FULL.walls, {"build": BUILD}, KINDS)  # no answer: sent back left off
BY_ROW = {ROWS[0][0]: FULL, ROWS[1][0]: flowstats.FlowTimes(), ROWS[2][0]: FEW}  # every other row: FULL


def spec() -> listview.Spec[Row]:
    states = [listview.Choice(k, w) for k, w in STATES.items()]
    return listview.Spec(
        "/design", name=lambda x: x[0], words=lambda x: (x[3],),
        facets=(listview.Facet("state", "State", states, lambda x: (x[1],)),),
        groupings=(listview.ONE_LIST,), sorts=(listview.Sort("name", "Name"),), per=25,
        quick=(listview.Quick("all", "All"), listview.Quick("failed", "Failures", {"state": "failed"}),
               listview.Quick("running", "Running", {"state": "running"})))


def head(title: str, **more: Any) -> str:
    return str(ui_frame.page_head(
        title, count=len(ROWS), refresh="/design", read='<span>read 2 s ago</span>', **more,
        primary=ui.button_link("Start a run", "/design"), more=(ui.button_link("Export", "/design", "quiet"),)))


PARTS: dict[str, Callable[[], str]] = {}  # `/design?part=NAME`: one part alone, so a look can take it whole (filled below)


def body(args: Mapping[str, str]) -> str:
    """The whole page, or the one part `?part=` names: a look keeps at most `look.port.MAX_HEIGHT` of a page, and this
    page is taller."""
    if args.get("part") in PARTS:
        return PARTS[args["part"]]()
    state = listview.State.read(spec(), args)
    page = state.paged(ROWS)
    cols = [ui.ListCol("Run", lambda x: f'<a href="/design">{ui.e(x[0])}</a>', sort="name"),
            ui.ListCol("State", lambda x: ui.pill(x[1], x[2])),
            ui.ListCol("Flow", lambda x: ui.e(x[3])),
            ui.ListCol("Took", lambda x: ui.e(str(ui_fmt.duration(x[4]))), num=True),
            *(ui.ListCol(m.label, lambda x, m=m: figures.cell(m, BY_ROW.get(x[0], FULL), HERE), num=True)
              for m in flowstats.METRICS if not m.step)]
    listed = ui.toolbar(state, ROWS, "run", "Search runs or flows") + ui.list_table(
        state, page.bands, cols, "run", page, actions=lambda x: ['<a href="/design">Open</a>'],
        select=lambda x: x[0], bulk=ui.Bulk("/design", {}, (("✕ Stop", "stop", "danger"),)))
    detail = (ui.tabs("Run", [ui.Tab("Steps", "/design", 3, True), ui.Tab("Outputs", "/design", 2)])
              + ui.facts([("Flow", "feature-delivery"), ("Started", "18:02"), ("Model", "<code>sonnet</code>")],
                         grid=True)
              + ui.table([ui.Col("Step", phone=False), ui.Col("Result"), ui.Col("Took", num=True)],
                         [ui.Fold(["Design", ui.pill("done"), "4 min"], "<p>One commit.</p>", "Design", True),
                          ui.Fold(["Build", ui.pill("running"), "—"], "<p>Still running.</p>", "Build")]))
    controls = ui.actions(
        '<button type="button">Primary</button>', '<button type="button" class="secondary">Secondary</button>',
        '<button type="button" class="quiet">Quiet</button>', '<button type="button" class="danger">✕ Danger</button>',
        ui.menu("More actions", '<ul><li><a href="/design">Export</a></li></ul>', name="sample"),
        '<label>Choose <select><option>One</option></select></label>')
    counts = ui.status_counts([(k, w.lower(), sum(x[1] == k for x in ROWS), f"/design?state={k}", args.get("state") == k)
                               for k, w in STATES.items()])  # what a list with no quick views has in its head
    states = " ".join(ui.pill(k) for k in ("running", "done", "failed", "paused", "waiting", "unknown"))
    return str(ui.lede(f"{ui.mark('failed', '1 sample run failed')} and 1 waits for you.") + listed + ui.section("Pills", f"<p>{states}</p>{counts}")
            + ui.section("Buttons", controls) + ui.section("A detail page", detail)
            + ui.section("A long cell", long_cell())
            + ui.card("The part you act from", "<p>One box on a page.</p>") + kept() + forms() + details() + timing() + answering())


def long_cell() -> str:
    """A table cell with text too long for its column: cut with an ellipsis, all of it on hover, focus and tap."""
    sentence = "A reason that runs on and on, far past what its column holds, so the table keeps its proportions. " * 3
    return (f'<p class="note">The column keeps its width; focus the cell or tap it to read it whole.</p>'
            + ui.table([ui.Col("Run"), ui.Col("Reason"), ui.Col("Took", num=True)],
                       [["Build", ui.e(sentence.strip()), "4 min"], ["Ship", "Short", "1 min"]]))


def timing() -> str:
    """The flow figures in every state the Flows pages show (engine/desk/figures.py, as the pages call it)."""
    def href(_key: str) -> str:
        return HERE

    def run_href(_why: flowstats.Why) -> str:
        return HERE

    view = ops.FlowView("acme/shop", "", "feature-delivery", "Feature delivery", "origin/main", [], {},
                        ("opus", "sonnet"), engine=True)
    build = {"id": "build", "kind": "agent", "settings": {"model": {"value": "sonnet"}}}
    approve = {"id": "approve", "kind": "human"}
    flow = "feature-delivery"
    tracked = (
        ops.GoalView("41", "Make the build faster", HERE, goals.Goal(flow, "build", "took", 5400, 2700), "Build", 4050),
        ops.GoalView("42", "Finish more runs", HERE, goals.Goal(flow, "", "finish", 0.4, 0.8), "", 0.85),
        ops.GoalView("43", "Halve the time a run takes", HERE, goals.Goal(flow, "", "wall", 15000, 7200), "", 15000),
        ops.GoalView("44", "Fewer designs sent back", HERE, goals.Goal(flow, "", "sent-back", 0.37, 0.2), "", 0.45),
        ops.GoalView("45", "Answer approvals sooner", HERE, goals.Goal(flow, "approve", "wait", 10800, 3600), "Approve",
                     None))
    unusable = ("#46 Speed up review: figure.metric is one of " + ", ".join(flowstats.BY_KEY),)
    opened = figures.step_section(build, BUILD, ops.step_fields(view, build), href, run_href, 30)
    opened = opened.replace('<details class="sub">', '<details class="sub" open>', 1)  # a long reason: clamped
    finish = flowstats.BY_KEY["finish"]
    return str(ui.section("Flow figures, cards", "".join(
                   f"<p>{line}</p>" for line in (figures.card_line(FULL, href), figures.card_line(UNANSWERED, href))))
               + figures.flow_section(FULL, KINDS, NAMES, tracked, unusable, href, 30)
               + figures.flow_section(FEW, KINDS, NAMES, (), (), href, 30)
               + ui.section("A step's time and rework", opened
                            + figures.step_section(approve, APPROVE, ops.step_fields(view, approve), href, run_href, 30)
                            + figures.step_section(build, flowstats.StepTimes(), ops.step_fields(view, build), href,
                                                   run_href, 30))
               + ui.section("The runs behind a figure", figures.behind_body(
                   finish, "", tuple(range(FULL.ended - FULL.finished)), FULL, HERE)))


def answering() -> str:
    """A decision's answers (desk/inbox_pages.py): on its panel and on its page, each answer that needs words saying
    what it does; what shows in their place while a discussion needs the person; a human step's Revise on its flow."""
    token = "sample"  # no token the Desk takes: a press here changes nothing
    panel = f'<div class="answers">{inbox_pages._choices(DECISION, token)}</div>'
    page = f'<section class="card confirm">{inbox_pages._decide_answers(DECISION | {"run": "sample-page"}, token, [], False, {})}</section>'
    discussions = "".join(f'<div class="answers">{inbox_pages._choices(DECISION | {"discussion": d}, token)}</div>'
                          for d in DISCUSSIONS)
    view = ops.FlowView("acme/shop", "", "feature-delivery", "Feature delivery", "origin/main", REVISE_PLAN, {}, ())
    gate = REVISE_PLAN[2]
    revise = pages.section("Revise", pages.revise_fact(view, gate), pages.revise_html(view, gate, token), opened=True)
    return str(ui.section("Answering a decision", panel + page) + ui.section("In discussion", discussions)
               + ui.section("A human step's Revise", revise))


def kept() -> str:
    """The components that keep their duty, in the new tokens."""
    drawn = ui.flowchart(flowgraph.nodes(PLAN, [("", [p["id"] for p in PLAN])], str), lambda n: ui.NodeFace(),
                         {"failure": "If it fails"})
    picks = [ui.Pick("acme/shop", "shop", on=True), ui.Pick("acme/site", "site", unset="Needs setup")]
    waits = [ui.QueueRow("Approve the merge", "#sample", "2 h ago", "Ship it?", ("feature-delivery",))]
    side = ui.bars([3, 5, 2, 6], "Runs a day", "6 today")
    shares = ui.shares([("feature-delivery", 8.0, "80%"), ("upgrade", 2.0, "20%")], "Spend by flow")
    return str(ui.section("Nothing, old and failed", ui.empty("No runs yet.") + ui.as_of(40, "GitHub")
                       + ui.as_of(7200, "GitHub", stale=True) + ui.as_of(7200, "GitHub", error="timed out"))
            + ui.section("Figures", ui.strip([("Runs", "16", "this week"), ("Spend", "$42", "of $100")]))
            + ui.section("Windows", ui.tiles(ui.tile("Runs", "/design", side, "6"), ui.tile("Spend", "/design", shares)))
            + ui.section("Work moving", ui.rail([ui.Stage("Backlog", "/design", "9"), ui.Stage("Runs", "/design", "2")],
                                                "Work by stage"))
            + ui.section("A flow", ui.flow_key() + drawn)
            + ui.split(ui.section("What waits", ui.queue(waits)),
                       ui.section("Giving it to projects", ui.picker("Projects", picks, "", {})))
            + ui.panel("sample", "Waits for you", "Approve the merge", "<p>Opened beside the list.</p>")
            + ui.mechanics([("Build", "<code>6a21797</code>")]))


def forms() -> str:
    """How an input, a setting and a form look (sfactory/ui/form.py)."""
    model = '<select id="sample-model"><option>Sonnet</option><option>Opus</option></select>'
    fields = [form.field("Model", model, help="Which model the step runs on.", for_id="sample-model"),
              form.field("Budget", '<input type="text" id="sample-budget" value="$40">', for_id="sample-budget"),
              form.field("Keep", form.checks("keep", "What a run keeps", [("report", "The report", True),
                                                                           ("log", "The log", False)]), wide=True)]
    steps = [form.Choice("design", "Design", "Designs a task and writes its review."),
             form.Choice("build", "Build", "Builds an approved design by its checklist."),
             form.Choice("look", "Look", "Takes screenshots of the pages a design names.")]
    pending = form.pending_changes("<strong>2 changes not published</strong>",
                                   ["<li>Model · Build: Sonnet → Opus</li>", "<li>New step: Look</li>"],
                                   '<button type="button">Review and open the PR…</button>')
    return str(ui.section("A form", form.form_grid(fields, submit=form.sticky_actions(
                   '<button type="button">Save</button>', '<button type="button" class="quiet">Cancel</button>')))
               + ui.section("Pick one", form.choice_grid("sample-step", "Steps", steps, "build", find="Find a step"))
               + ui.section("Changes not published", pending + ui.pill("draft", "changed") + " "
                            + form.add_link("/design", "Add a step")
                            + form.inline_form("/design", "", '<select aria-label="Move to"><option>Build</option>'
                                               '</select><button type="button" class="quiet">Move</button>')
                            + form.danger_zone('<button type="button" class="danger">✕ Remove the step</button>')))


def details() -> str:
    """What a detail page shows beside facts and tables (sfactory/ui/detail.py)."""
    bars = [detail.Bar("lint", 0.0, 0.0, 0.15, "1 min"), detail.Bar("unit tests", 0.0, 0.2, 0.7, "5 min", "2 min"),
            detail.Bar("deploy", 0.7, 0.7, 1.0, "3 min")]
    return str(ui.section("Callouts", detail.callout("failed", "The build's tests failed twice.", "Why it ended")
                          + detail.callout("waiting", "The design waits for your approval.", "Waits for you")
                          + detail.callout("done", "The run started.", "Started", live=True))
               + ui.section("Explained", "<p>Spend this month " + detail.info("<p>Plan and billed, per step.</p>")
                            + "</p>" + detail.tags(["Read", "Edit", "Bash(git *)"])
                            + detail.plain_list(["One line", "Another line"]))
               + ui.section("Budgets", detail.plain_list([detail.meter(30, 40, "$30 of $40", "approaching"),
                                                          detail.meter(5, 4, "$5 of $4", "over"),
                                                          detail.meter(0, 0, "No limit set")]))
               + ui.section("When each job ran", detail.timeline(bars))
               + ui.section("What a step kept", detail.artifact("REVIEW.md", "/design")
                            + detail.codeblock("$ factory verify\nok: 412 tests", small=True)))


PARTS["answering"] = answering

# #283: factory sdlc show names, per step, the guidance and the block replacement in force

**Design:** reviewed

## Description

A project changes what a flow step really runs in two ways: a guidance file (`<sdlc dir>/guidance/<skill>.md`) added to the
stage, and `[sdlc] replace` swapping a block. The block card (`factory sdlc block REF`) says so, but `factory sdlc show
PROCESS`, the one place a flow is read step by step, says nothing, so a project that added guidance to `design-task` cannot
see it on the flow. `show` will print, under each step that has them, `guidance <path>` and `replaced by <block ref>`, and
`--json` will carry `guidance` and `replaced_by` on each step.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/sdlc.py` | Modify | Extract the step rows of `show` into `step_rows(project, proc)`; add `guidance` and `replaced_by`; print the two lines |
| 2 | `tests/test_sdlc.py` | Modify | Test class `ShowSays`: guidance, replacement, both, neither, text and JSON |
| 3 | `docs/factory-sdlc.md` | Modify | Say what `show` lists now: the command summary (line ~27) and the paragraph (line ~345) |

## Technical Design

The facts already have one owner each: `guidance_path(project, block)` (what a stage's agent is also given) and
`project.replaced` (factory block ref → the repo's block). `card()` uses both; `show` only needs to call them per step.
The step's `block` is the ref the flow names (the factory's); `project.blocks[ref]` already is the replacement when one is
set (`sdlc.py` ~line 713), so `guidance_path(project, block)` yields the guidance of the skill that really runs, the same
answer `with_guidance` gives at run time. `replaced_by` is `project.replaced.get(step ref, "")`.

Decisions:

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Where the row is built | A module function `step_rows(project, proc)` in `sdlc.py`, `main` only prints | The row dict is `show`'s JSON contract and was inline in the CLI branch; a function is testable without argv. It is `show`'s listing only: it tolerates an unknown block, which `flow.plan` refuses. The Desk reads `flow.plan` (`flow._entry` already carries `guidance`), never `step_rows`, so a step has one row builder per reader and no second owner |
| Guidance of a replaced step | The replacement's skill's guidance | It is what the run appends (`with_guidance` gets the resolved block) |
| JSON for none | `""`, never absent or null | The acceptance criteria say "path or \"\"" |
| Text for none | No line | "a step with neither prints nothing new" |
| Placement of the lines | Under the step's row, before the `reads` lines, indented like them | Same column as `reads`, so the settings stay in the row |

### Code Examples

```python
# plugins/factory/sfactory/sdlc.py — new function, placed after `reads()` (before `card()`)
def step_rows(project: Project, proc: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows `factory sdlc show` lists: each step's block, its settings and where each came from, the project
    settings it uses, and what the project changed about it (guidance added to the stage, the block it replaced).
    An unknown block gives an empty row (`check` reports it); the runnable plan is `flow.plan`."""
    rows = []
    for step in _all_steps(proc):
        ref = step.get("block", "")
        block = project.blocks.get(ref)
        values = resolve(step, block, project.catalog) if block else {}
        rows.append({"id": step.get("id"), "type": block.kind if block else "", "block": step.get("block"),
                     "settings": {k: {"value": v, "from": src} for k, (v, src) in values.items()},
                     "reads": reads(project, block),
                     "guidance": guidance_path(project, block) if block else "",
                     "replaced_by": project.replaced.get(ref, "")})
    return rows
```

```python
# plugins/factory/sfactory/sdlc.py — in main(), the `if args.action == "show":` branch (replaces the steps loop and print)
    if args.action == "show":
        proc = project.processes.get(args.process)
        if proc is None:
            print(f"no process `{args.process}` in {project.dir / 'processes'}", file=sys.stderr)
            return 1
        steps = step_rows(project, proc)
        if args.json:
            print(json.dumps({"process": args.process, "name": proc.get("name"), "steps": steps}, indent=2))
        else:
            print(f"{proc.get('name')} ({args.process}), runs in {', '.join(proc.get('runs_in', []))}")
            for s in steps:
                settings = ", ".join(f"{k} {v['value']} ({v['from']})" for k, v in s["settings"].items())
                print(f"  {s['id']:<16} {s['type']:<8} {s['block'] or '':<26} {settings}")
                if s["replaced_by"]:
                    print(f"  {'':<16} replaced by {s['replaced_by']}")
                if s["guidance"]:
                    print(f"  {'':<16} guidance {s['guidance']}")
                for r in s["reads"]:
                    shown = r["value"] if r["set"] else "not set" + ("" if r["required"] else ", the default applies")
                    print(f"  {'':<16} reads {r['name']} = {shown}  ({r['where']})")
        return 0
```

```python
# tests/test_sdlc.py — new class, after `Cli`
class ShowSays(Project):
    """`show` names, per step, the guidance a project added and the block it put in the factory's place."""

    def setUp(self):
        super().setUp()
        for name in ("mine", "design-task"):
            self.write(f".claude/skills/{name}/SKILL.md", f"---\nname: {name}\ndescription: Does {name}.\n---\n")

    def steps(self, text=""):
        self.write(".factory.toml", "[verify]\ncommands = ['true']\n" + text)
        self.proc("sample", process(runs_in=["session"], steps=[
            {"id": "design", "block": "skill:design-task"}, {"id": "review", "block": "factory:skills-review"},
            {"id": "verify", "block": "factory:verify"}]))
        code, out, _ = self.run_cli("show", "sample", "--json")
        self.assertEqual(code, 0, out)
        return {s["id"]: s for s in json.loads(out)["steps"]}

    def test_neither_prints_nothing_new(self):
        steps = self.steps()
        self.assertEqual([(s["guidance"], s["replaced_by"]) for s in steps.values()], [("", "")] * 3)
        text = self.run_cli("show", "sample")[1]
        self.assertNotIn("guidance", text)
        self.assertNotIn("replaced by", text)

    def test_guidance_is_named_on_its_step(self):
        self.write(".factory/guidance/design-task.md", "Keep it short.\n")
        steps = self.steps()
        self.assertEqual(steps["design"]["guidance"], ".factory/guidance/design-task.md")
        self.assertEqual((steps["review"]["guidance"], steps["design"]["replaced_by"]), ("", ""))
        self.assertIn("guidance .factory/guidance/design-task.md", self.run_cli("show", "sample")[1])

    def test_a_replacement_is_named_on_the_step_that_names_the_factory_block(self):
        steps = self.steps('[sdlc]\nreplace = { "factory:skills-review" = "skill:mine" }\n')
        self.assertEqual((steps["review"]["replaced_by"], steps["review"]["guidance"]), ("skill:mine", ""))
        self.assertEqual(steps["design"]["replaced_by"], "")
        self.assertIn("replaced by skill:mine", self.run_cli("show", "sample")[1])

    def test_both_name_the_replacements_own_guidance(self):
        self.write(".factory/guidance/mine.md", "Ours.\n")
        self.write(".factory/guidance/skills-review.md", "The factory skill's: not what runs.\n")
        steps = self.steps('[sdlc]\nreplace = { "factory:skills-review" = "skill:mine" }\n')
        self.assertEqual((steps["review"]["replaced_by"], steps["review"]["guidance"]),
                         ("skill:mine", ".factory/guidance/mine.md"))
        text = self.run_cli("show", "sample")[1]
        self.assertLess(text.index("replaced by skill:mine"), text.index("guidance .factory/guidance/mine.md"))
```

## Constraints & Verification

- One owner: `show` calls `guidance_path` and `project.replaced`; it never rebuilds either path or lookup.
- Non-agent steps (script, human) have `guidance` `""` (`guidance_path` returns "" for them).
- A step whose block is unknown prints no new lines (`guidance` and `replaced_by` are `""`); `check` already reports it.
- Do not change `card()`, the `--spend` path (`_flow_main`) or the Desk; the existing `show --json` keys stay as they are. The card's `Replaces:` line and `replaces` key (on the factory block's card, naming the repo block) read the other way from `show`'s `replaced by`; `show` keeps `replaced by`, and the card's wording is a follow-up (Open Questions).
- Doc: `docs/factory-sdlc.md` states what `show` lists and does not restate the guidance or replace rules (they are in the table at line 158).
- Gate: `factory verify` (it runs the unit tests, skillcheck and `os check`).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | `test_neither_prints_nothing_new` | `tests/test_sdlc.py` | unit | `""` in JSON, no new words in text |
| 2 | `test_guidance_is_named_on_its_step` | `tests/test_sdlc.py` | unit | guidance path on the step with a file only |
| 3 | `test_a_replacement_is_named_on_the_step_that_names_the_factory_block` | `tests/test_sdlc.py` | unit | `replaced_by` on the factory block's step only |
| 4 | `test_both_name_the_replacements_own_guidance` | `tests/test_sdlc.py` | unit | both lines, the replacement's guidance, in that order |

Fixtures: `Project` (`write`, `proc`, `run_cli`) and the module's `process()`.

## Implementation Checklist

1. Add `step_rows` to `plugins/factory/sfactory/sdlc.py` and make the `show` branch of `main` use it and print the two lines.
2. Add the `ShowSays` tests to `tests/test_sdlc.py`.
3. Update the `show` command summary (line ~27) and its paragraph (line ~345) in `docs/factory-sdlc.md` to name the guidance and the replacement.
4. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `factory sdlc show PROCESS` prints `guidance <repo path>` and `replaced by <block ref>` under each step that has them, and nothing new for a step with neither (`test_neither_prints_nothing_new`, `test_guidance_is_named_on_its_step`, `test_a_replacement_is_named_on_the_step_that_names_the_factory_block`).
- [ ] `factory sdlc show PROCESS --json` has `guidance` and `replaced_by` (a string, `""` when none) on every step (`ShowSays`).
- [ ] `sdlc.step_rows` builds `show`'s rows (text and JSON from the same rows); `main` only prints.
- [ ] `docs/factory-sdlc.md` mentions the two lines, in the command summary and in the `show` paragraph.

## Open Questions

- [ ] `factory task show 283` failed in this run (the task store could not be opened), so the ask was read from GitHub issue #283 (`gh issue view`). Recommended: confirm nothing in the task differs from the issue body, because the design follows that body.
- [ ] Should the Desk's Flow page show the same two facts? Recommended: no, in a separate task, because #283 names only `show`. The Flow page reads `flow.plan`, which already has `guidance`; that task adds `replaced_by` to `flow._entry` from `project.replaced`, not a read of `step_rows`.
- [ ] The block card (`factory sdlc block factory:skills-review`) says `Replaces: skill:mine` (JSON `replaces`) for the same pair `show` prints as `replaced by skill:mine`: the card reads backwards. Recommended: a follow-up task relabels the card to `Replaced by` / `replaced_by` (keeping `replaces` one release for JSON readers), because #283 is scoped to `show` and changing the card's JSON key is a contract change of its own.

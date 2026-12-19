# #396: Whether looks can be taken is decided by code, not by the design agent

**Design:** awaiting review

## Description

`factory look --check` fails the Design step when a design declares looks and `[look] serve` is empty, so an agent has
to apply that project fact from prose (task 380 failed twice on it). The check will judge only the form of the
declaration; code will record what could not be looked at, list the unverified criteria for the principal, and the
prose and the lint rule (SC024) that policed it are deleted.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/look/spec.py` | Modify | Read the acceptance criteria and which ones cite each look |
| 2 | `plugins/factory/sfactory/look/run.py` | Modify | Write `looks.md` / `looks.json` for looks not taken, or only planned |
| 3 | `plugins/factory/sfactory/look/cli.py` | Modify | `--check` is form only; no `serve` is exit 0 with facts; new `--plan` |
| 4 | `plugins/factory/sdlc/blocks/look-plan.toml` | Create | Script step that states before the design approval what will be looked at |
| 5 | `plugins/factory/sdlc/blocks/look.toml` | Modify | `does` says what happens with no `serve` |
| 6 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | `look-plan` step; design report and approval get its `looks.md`; merge report names unverified criteria |
| 7 | `plugins/factory/skills/complete-feature/SKILL.md` | Modify | A criterion reported "not taken" stays unticked and does not fail the step |
| 8 | `plugins/factory/skills/design-task/SKILL.md` | Modify | Delete the `serve`-is-empty paragraph |
| 9 | `plugins/factory/skillcheck/checks.py` | Modify | Delete SC024, `_stem`, `_step_skill`, `check_step_checks`, unused imports |
| 10 | `plugins/factory/skillcheck/config.py` | Modify | Delete `flows_include` |
| 11 | `plugins/factory/skills/skills-review/references/rules.md` | Modify | Delete the SC024 row |
| 12 | `README.md` | Modify | Delete `[flows] include` from the skillcheck config line |
| 13 | `docs/factory-sdlc.md` | Modify | The look steps' behaviour |
| 14 | `docs/factory-toml.md` | Modify | What an empty `serve` means |
| 15 | `tests/test_look_spec.py` | Modify | Criteria parsing |
| 16 | `tests/test_look_run.py` | Modify | Check, plan and not-taken outcomes |
| 17 | `tests/test_skillcheck.py` | Modify | Delete `StepCheckTests`, `FLOW`, `REPO`, the `_stem` import |
| 18 | `tests/test_sdlc.py` | Modify | Flow wiring |
| 19 | `tests/test_delivery_flow.py` | Modify | Step ids |
| 20 | `engine/tests/test_backlog_engine.py` | Modify | The triage patch also skips `look-plan` |

## Technical Design

```
design (after: factory look --check, form only) -> review -> look-plan (looks.md) -> report -> approve
... verify -> look (looks.md) -> complete ... -> look-again (looks.md) -> report-merge -> approve-merge
```

| Decision | Choice | Rationale |
|---|---|---|
| What `--check` judges | The block and the citations only; neither `serve` nor the browser | Both are facts the agent cannot change. A missing browser still ends the look step with 75 |
| Looks declared, `serve` empty | Exit 0, `looks.md` says not taken and lists each look with the criteria citing it | A fact computed by code, not a failure |
| Facts at design approval | New script step `look-plan` (`factory look --plan`), in `feature-delivery`, so `quality-fix` and `design-to-main` inherit it | No look step has run by then. The approval shows the file itself, so the principal does not depend on the report agent copying it |
| `complete-feature` | "Not taken: no [look] serve" leaves the criterion unticked and does not fail | Without this the run would fail one step later than today |
| `run.serving`'s own `serve` guard | Kept | It is the function's precondition; the CLI just no longer reaches it |
| `sync-docs` running `skillcheck` (added by 392) | Kept | Useful without SC024 |

### Code

```python
# plugins/factory/sfactory/look/spec.py
# add after HEADING:
CRITERIA = re.compile(r"^## Acceptance Criteria\s*$", re.M)
ITEM = re.compile(r"- \[[ xX]\] +")
NOT_A_WRAP = re.compile(r"[-*+] |\d+\. |#|```")


# replace section():
def section(text: str, heading: re.Pattern[str] = HEADING) -> str:
    """The body of a `##` section (`## Looks` unless another heading is given), "" when the design has none."""
    found = heading.search(text)
    if not found:
        return ""
    rest = text[found.end():]
    after = re.search(r"^## ", rest, re.M)
    return rest[:after.start()] if after else rest


def criteria(text: str) -> list[str]:
    """The checkbox items under `## Acceptance Criteria`, each as one line: a wrapped line is joined to its item."""
    items: list[str] = []
    inside = False
    for line in section(text, CRITERIA).splitlines():
        stripped = line.strip()
        if found := ITEM.match(stripped):
            items.append(stripped[found.end():])
            inside = True
        elif inside and stripped and not NOT_A_WRAP.match(stripped):
            items[-1] += " " + stripped
        else:
            inside = False
    return items


def cited_by(text: str, looks: list[Look]) -> list[tuple[Look, list[str]]]:
    """Each declared look with the acceptance criteria that cite it."""
    items = criteria(text)
    return [(look, [item for item in items if look.id in CITE.findall(item)]) for look in looks]
```

```python
# plugins/factory/sfactory/look/run.py
# change the import to: from .spec import Look
# (unchanged) and add before commit():
NOT_TAKEN = "Not taken: no [look] serve"


def write_not_taken(cited: list[tuple[Look, list[str]]], out: Path, commit: str) -> str:
    """`looks.json` and `looks.md` for declared looks this project cannot take; returns the verdict line."""
    unverified = len({item for _, items in cited for item in items})
    said = f"{NOT_TAKEN} (looks declared: {len(cited)}; criteria unverified: {unverified})"
    facts = {"commit": commit, "looks": [], "not_taken": "no [look] serve",
             "unverified": [{"id": look.id, "page": look.page, "criteria": items} for look, items in cited]}
    (out / "looks.json").write_text(json.dumps(facts, indent=2) + "\n")
    lines = ["# Looks", "", f"{said}.", "",
             "No page was looked at, so nothing below is verified (docs/factory-toml.md#look).", ""]
    for look, items in cited:
        what = f"- look:{look.id} ({look.page}): not taken"
        lines += [f"{what}; unverified: {item}" for item in items] or [f"{what}; no criterion cites it"]
    (out / "looks.md").write_text("\n".join(lines) + "\n")
    return said


def write_planned(looks: list[Look], out: Path) -> str:
    """`looks.md` before anything is built, in a project that can be looked at; returns the verdict line."""
    said = f"Looks declared: {len(looks)}; taken after the build"
    lines = ["# Looks", "", f"{said}.", ""] + [f"- look:{look.id} ({look.page}): planned" for look in looks]
    (out / "looks.md").write_text("\n".join(lines) + "\n")
    return said
```

```python
# plugins/factory/sfactory/look/cli.py
"""`factory look DESIGN`: take the looks the design declares (the flow step `factory:look`); `--check` only says the
declaration is well formed; `--plan` writes what will be looked at, or cannot be (`factory:look-plan`); `--browser`
prints the browser this machine would use (the machine's `chrome` tool checks with it). Exit 0: every look ok, none
declared, or none can be taken because `[look] serve` is empty (looks.md lists what is unverified); 1: a look failed or
the design's block is wrong; 75: not looked (no browser, the app never ready, the browser failed)."""

# main(), whole; the imports and `_result` are unchanged
def main(argv: list[str], cfg: config_mod.Config,
         open_driver: Callable[[config_mod.Config], Driver] | None = None) -> int:
    """`open_driver` is the seam a test gives a `MemoryDriver` through; the route passes none (Chrome)."""
    ap = argparse.ArgumentParser(prog="factory look", description=__doc__.split("\n\n")[0])
    ap.add_argument("design", nargs="?", help="the design file (`factory task design-path KEY`)")
    ap.add_argument("--check", action="store_true", help="say whether the `## Looks` block and the `look:ID` citations are "
                                                         "well formed; nothing about this project or machine")
    ap.add_argument("--plan", action="store_true", help="write looks.md saying what will be looked at, or cannot be; "
                                                        "takes nothing")
    ap.add_argument("--ready", action="store_true", help="check a project with a UI says how to serve it ([look] serve); "
                                                         "needs no design; exit 1 when it does not")
    ap.add_argument("--browser", action="store_true", help="print the browser this machine would drive; exit 1 when none")
    ap.add_argument("--out", default=os.environ.get("FACTORY_OUT", ""), help="where the evidence goes (default $FACTORY_OUT)")
    a = ap.parse_args(argv)
    if a.ready:
        found = ready.problems(cfg)
        for problem in found:
            print(f"factory look: {problem}", file=sys.stderr)
        return 1 if found else 0
    if a.browser:
        found = hostos.find_browser(cfg.look.browser)
        print(found or "no browser")
        return 0 if found else 1
    path = Path(a.design) if a.design else None
    if path is None or not path.is_file():
        print("factory look: give the design file (it has none yet?)", file=sys.stderr)
        return 1
    text = path.read_text()
    looks, problems = spec.read(text, cfg.look)
    for problem in problems:
        print(f"factory look: {problem}", file=sys.stderr)
    if problems:
        return 1
    if a.check:
        print(f"factory look: {len(looks)} look{'s' if len(looks) != 1 else ''} declared")
        return 0
    if not a.out:
        print("factory look: no --out and no $FACTORY_OUT", file=sys.stderr)
        return 1
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    if looks and not cfg.look.serve:
        said = run.write_not_taken(spec.cited_by(text, looks), out, run.commit(cfg))
    elif looks and a.plan:
        said = run.write_planned(looks, out)
    else:
        try:
            records = run.take(cfg, looks, out, open_driver) if looks else []
        except (run.NotLooked, DriverError, OSError) as e:  # a setup problem, not the change's: no verdict on any look
            print(f"factory look: {e}", file=sys.stderr)
            _result(f"Not looked: {e}")
            return NOT_LOOKED
        said = run.write(records, out, run.commit(cfg))
    print(f"factory look: {said}")
    _result(said)
    return 1 if any(not r["ok"] for r in records) else 0
```

Add `from typing import Any` to `cli.py`'s imports.

```toml
# plugins/factory/sdlc/blocks/look-plan.toml
kind = "script"
name = "Say what will be looked at"
does = "Before the design is approved, writes to looks.md the looks the design declares, or, when `[look] serve` is empty, that none can be taken and which criteria stay unverified. Takes nothing and starts nothing."
run = ["factory look --plan \"$(factory task design-path \"$FACTORY_SUBJECT\")\""]
runs_in = ["session", "engine"]
reads = ["look.serve"]
```

In `look.toml`'s `does`, after "A design with no looks passes, saying so." add: "With no `[look] serve` it passes too,
listing the criteria left unverified."

```jsonc
// plugins/factory/sdlc/flows/feature-delivery.json
// new step between "review" and "report":
{
  "id": "look-plan",
  "block": "factory:look-plan",
  "description": "Say what will be looked at, and what cannot be",
  "makes": ["looks.md"],
  "on_fail": {"back_to": "design", "retries": 1}
}
// step "report": append to "instructions" the sentence
//   " State what the looks will cover (input `looks`): when they are not taken, say why and name every unverified criterion."
// and add:
"inputs": {"looks": {"from": "look-plan", "file": "looks.md"}}
// step "approve": "review"."files" becomes
[{"from": "report", "file": "brief.md"}, {"from": "look-plan", "file": "looks.md"}]
// step "report-merge": append to "instructions"
//   " When it says they were not taken, say why and name every unverified criterion."
```

```markdown
<!-- plugins/factory/skills/complete-feature/SKILL.md: new paragraph after "A line marked FAILED, or an ID with no line, ..." -->
The one exception is a `looks.md` that opens with "Not taken: no [look] serve": the project cannot be looked at. Leave the
criteria it lists unticked, name them as unverified in your report, and do not fail the step for them. Check whatever
else those criteria say as usual.
```

```markdown
<!-- plugins/factory/skills/design-task/SKILL.md: replaces from "Run `factory look --check DESIGN`" to the end of the Looks paragraph -->
Run `factory look --check DESIGN` before you finish: it validates the block and its message is the contract. A design
with no page to look at has no `## Looks` section.
```

```markdown
<!-- docs/factory-toml.md: replaces the first sentence pair of "A project with a UI sets `serve`: ..." -->
A project with a UI sets `serve`: with it empty no page can be looked at, so the look steps record "not taken: no [look]
serve" and list the criteria left unverified, which the approvals show. `factory look --ready` (a step of the Health check) says so in a line when the
project has a UI (the `frontend` practice applies: a UI framework dependency, or `[[lens]] name = "frontend" enabled =
true` for one its markers cannot see) and no `serve`; it reads settings only and starts nothing.
```

In `docs/factory-sdlc.md` (the look paragraph): remove "no `[look] serve`" from the causes of exit 75; say that an empty
`serve` with declared looks exits 0 with the unverified list; that `look-plan` runs after the design review and its
`looks.md` goes to the design report and approval; and that `--check` judges the block and its citations only.

## Constraints & Verification

- `--check` must not read `cfg.look.serve` or look for a browser.
- A malformed block or an unknown citation is still exit 1 with the checker's message, in `--check`, `--plan` and the take.
- Words, never colour, carry "not taken" and "unverified".
- Keep 392's one form for no looks (section omitted) and `spec.read`'s messages.
- Do not touch engine source (task 393). Start the build from a `main` that has 393 if it has merged.
- Old design documents under `docs/designs/` are history; leave them.
- Gate: `factory verify`.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | criteria parsing | `tests/test_look_spec.py` | unit | Wrapped item joined; other sections' checkboxes ignored; a look with two criteria and one with none |
| 2 | check ignores the machine | `tests/test_look_run.py` | unit | Declared looks, empty `serve`, no browser: `--check` exits 0 |
| 3 | malformed block | `tests/test_look_run.py` | unit | `--check` exits 1 with the checker's message |
| 4 | not taken | `tests/test_look_run.py` | unit | Replaces `test_no_serve_is_not_looked_naming_look`: exit 0, `looks.md` and result say not taken and list the criterion; no driver opened |
| 5 | plan | `tests/test_look_run.py` | unit | With `serve`: "planned" lines, no driver opened; without: the not-taken text; no looks: "No looks declared" |
| 6 | flow wiring | `tests/test_sdlc.py` | unit | `look-plan` follows `review`; report input and approve files name its `looks.md` |
| 7 | step ids | `tests/test_delivery_flow.py` | unit | `look-plan` in `TheShippedFlow.IDS`; add it to the steps quick-change must not have |

Fixtures: `CliTest.main` and `CliTest.BLOCK` (it cites a look from a checkbox; put it under `## Acceptance Criteria`
for test 4), `memory.MemoryDriver`. `CliTest.main` adds `--out` unless `--check` is given, which suits `--plan`.

## Implementation Checklist

1. Add `criteria` and `cited_by` to `plugins/factory/sfactory/look/spec.py`.
2. Add `write_not_taken` and `write_planned` to `plugins/factory/sfactory/look/run.py`.
3. Change `plugins/factory/sfactory/look/cli.py` as shown.
4. Create `plugins/factory/sdlc/blocks/look-plan.toml` and update `plugins/factory/sdlc/blocks/look.toml`.
5. Wire the step in `plugins/factory/sdlc/flows/feature-delivery.json`.
6. Edit `plugins/factory/skills/complete-feature/SKILL.md` and `plugins/factory/skills/design-task/SKILL.md`.
7. Delete SC024 from `plugins/factory/skillcheck/checks.py`, `plugins/factory/skillcheck/config.py`, `plugins/factory/skills/skills-review/references/rules.md` and `README.md`.
8. Update `docs/factory-sdlc.md` and `docs/factory-toml.md`.
9. Update `tests/test_look_spec.py`, `tests/test_look_run.py`, `tests/test_skillcheck.py`, `tests/test_sdlc.py`, `tests/test_delivery_flow.py` and `engine/tests/test_backlog_engine.py`.
10. Run `factory verify` and fix what it reports.

## Acceptance Criteria

- [ ] `factory look --check` exits 0 for a well-formed block with `serve` empty, and 1 for a malformed one (tests 2, 3).
- [ ] The look step with declared looks and no `serve` exits 0 and `looks.md` names the reason and each unverified criterion (test 4).
- [ ] The design approval and the merge approval of `feature-delivery` show a `looks.md` (test 6, existing wiring test).
- [ ] `complete-feature`'s SKILL.md says a not-taken criterion stays unticked and does not fail the step.
- [ ] No `SC024`, `flows_include` or `check_step_checks` remains outside `docs/designs/`.
- [ ] `design-task`'s SKILL.md no longer tells the agent to check `look.serve`.
- [ ] `factory verify` passes.

## Open Questions

- [ ] The task asks to delete the quick-change flow's looks instruction too. Recommended: keep "Omit the `## Looks`
  section: this flow takes none." It predates 392 (which only reworded it) and rests on that flow having no look step,
  not on `serve`. Without it, a quick-change design could declare looks that nothing takes and `complete` would fail.
- [ ] A new `look-plan` step for the design approval. Recommended: yes, because no look step has run by then and the
  task wants the fact computed by code. The smaller choice is to drop it and report only at the merge.

# #382: The factory is a project of itself: a project that has a UI and no way to serve it is found before a run is spent

**Design:** reviewed

## Description

A flow failed because `factory look --check` (a hard failure since #374) found no `[look] serve` in the project's `.factory.toml`, after the Design step had spent 4.5 minutes of model time. The factory's own repo was the project that hit it, but any managed project with a UI and no `[look] serve` fails the same way. This design closes the gap in two generic places, the same for every project; the factory's repo is one of them and gets no special case:

- **The Health check finds it.** A new check, `factory look --ready`, says in a line when a project with a UI has no `[look] serve`, so the gap is reported before any run is spent on it.
- **The Design step does not walk into it.** When the project has no `[look] serve`, `design-task` declares no looks: it lists the visual criteria under Open Questions with the recommendation to add `serve`. `factory look --check` then has nothing to fail on, and the person who approves sees what cannot be looked at. This holds whether or not the factory can tell the project has a UI (the factory's own Desk is server-rendered and carries no `frontend` marker).

The settings every shipped flow needs are already held by `factory sdlc check` (its "needs unset" problem, `sdlc.unmet_needs`), which the Health check runs for every project, so this design adds nothing there. Serving the factory's own Desk for a look is a separate, larger piece of work: it is proposed as its own task (Open Questions), not part of this one.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/look/ready.py` | Create | `problems(cfg)`: the project has a UI (the `frontend` practice applies) and `[look] serve` is empty → one problem line naming the setting |
| 2 | `plugins/factory/sfactory/look/cli.py` | Modify | `factory look --ready`: prints the problems, exit 1 when there are any; needs no design file |
| 3 | `plugins/factory/sdlc/blocks/check-look.toml` | Create | The Health check's block: `factory look --ready` |
| 4 | `plugins/factory/sdlc/flows/doctor.json` | Modify | A `look` check step (`on_fail: continue`) before `report` |
| 5 | `plugins/factory/skills/design-task/SKILL.md` | Modify | Looks: when `[look] serve` is empty, declare no looks; the visual criteria go under Open Questions with the recommendation to add `serve` |
| 6 | `tests/test_look_ready.py` | Create | `ready.problems` cases and the `--ready` command |
| 7 | `tests/test_doctor.py` | Modify | The shipped doctor flow has the look check and names it when it fails |
| 8 | `tests/test_practices.py` | Modify | A practice named `frontend` ships (the one `ready.py` reads as "has a UI") |
| 9 | `docs/factory-toml.md` | Modify | `[look]`: a project with a UI sets `serve`; `factory look --ready` tells you when it does not |
| 10 | `docs/factory-sdlc.md` | Modify | The Health check list gains the look check |

## Technical Design

A project "has a UI" when the `frontend` practice applies to it (`practices.applicability`): its markers (a UI framework dependency) or a project's own `[[lens]] name = "frontend" enabled = true`. That is the one owner of "this project has a UI"; no second detector, and a test fails if the practice is renamed away. A project with no UI is never asked for `serve`, so a CLI or library project is unaffected. The check is static (it reads settings, starts nothing): that the app starts is proved by `factory look` when a design declares looks, and costs a start and a port.

UI detection is best effort (a server-rendered UI has no dependency marker), so it only feeds the report. What keeps a run from being spent is the Design step itself: the agent knows from the task whether the design changes what a person sees, and `design-task` reads `[look] serve` (`factory config`) before it declares looks. A `before` hook on the Design step was weighed and left out: it would have to block every design of a UI project without `serve`, including ones that touch no page, and still pass a UI it cannot detect.

| Decision | Choice | Rationale |
|---|---|---|
| Generic or per project | One check over the loaded project config; no path, name or domain of any project | CLAUDE.md rule 3: a project-specific rule belongs in that project's config |
| UI detection | `practices.applicability` → the `frontend` practice | The existing owner; a UI its markers cannot see is adopted by `[[lens]] enabled = true`, which is also how a project says "I have a UI" |
| Settings gap of shipped flows | Already held by `factory sdlc check` (`unmet_needs`) in the Health check | One owner per fact: not a second test |
| `needs = ["look.serve"]` on `factory:look` | Not added | A project with no UI still ships feature-delivery; `needs` would block attaching it |
| Static or starting check | Static | Cheap enough for the Health check; the start is proved by the look itself |
| Where a run is saved | `design-task` declares no looks when `serve` is empty, and says so under Open Questions | The design knows whether it changes a page; a gate before it does not. `factory look --check` stays the hard check for looks that are declared |
| Serving the factory's own Desk | Out of scope, own task | It is an engine feature (fixtures, no sign-in, a throwaway state), not a check; the check here already tells the factory's repo what it lacks once the Desk counts as a UI |

### Code Examples

```python
# plugins/factory/sfactory/look/ready.py
"""Can this project be looked at? A project with a UI must say how to serve it (`[look] serve`); one without a UI is not asked.
Static: it reads settings and starts nothing (that the app starts is proved by `factory look` itself)."""

from __future__ import annotations

from .. import config as config_mod
from .. import practices

UI_PRACTICE = "frontend"


def problems(cfg: config_mod.Config) -> list[str]:
    """One line per gap, empty when the project can be looked at or has no UI."""
    if cfg.look.serve:
        return []
    for practice, applies, why in practices.applicability(cfg):
        if practice.name == UI_PRACTICE and applies:
            return [f"this project has a UI ({why}) and .factory.toml has no `[look] serve`, so no page can be looked at: "
                    "add one (docs/factory-toml.md#look in software-factory)"]
    return []
```

```python
# plugins/factory/sfactory/look/cli.py  (the parser, and the start of main, after the change; the rest of main is unchanged)
from . import ready, run, spec


def main(argv: list[str], cfg: config_mod.Config,
         open_driver: Callable[[config_mod.Config], Driver] | None = None) -> int:
    """`open_driver` is the seam a test gives a `MemoryDriver` through; the route passes none (Chrome)."""
    ap = argparse.ArgumentParser(prog="factory look", description=__doc__.split("\n\n")[0])
    ap.add_argument("design", nargs="?", help="the design file (`factory task design-path KEY`)")
    ap.add_argument("--check", action="store_true", help="read the `## Looks` block and the `look:ID` citations, and check "
                                                         "[look] serve and a browser are there when looks are declared")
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
    # ... the rest of main, as it is today
```

```toml
# plugins/factory/sdlc/blocks/check-look.toml
kind = "script"
name = "Check the app can be looked at"
does = "A project with a UI must say how to serve it (`[look] serve` in .factory.toml), so a design's looks can be taken; one without a UI passes. Reads settings only, starts nothing (`factory look --ready`)."
run = ["factory look --ready"]
runs_in = ["session", "engine"]
reads = ["look.serve"]
```

```json
// plugins/factory/sdlc/flows/doctor.json: after the "sandbox" step, directly before "report"
{"id": "look", "block": "factory:check-look", "description": "A project with a UI can be looked at", "on_fail": "continue"},
```

```markdown
<!-- plugins/factory/skills/design-task/SKILL.md, Looks: after "`factory look --check DESIGN` validates the block." -->
When the project has no `[look] serve` (`factory config` shows `look.serve` empty), no page can be looked at: declare no
looks, and put the visual criteria under `## Open Questions` as `- [ ] These criteria cannot be looked at: this project
has no [look] serve. Recommended: add one (docs/factory-toml.md#look in software-factory); a later design or review
can then look at these pages.`
```

## Constraints & Verification

- No project, path or person is named in code, flows or checks; the factory's repo gets no branch of its own.
- `ready.py` asks `practices.applicability` only; it adds no marker list of its own and starts nothing.
- A project with no UI, or with `[look] serve` set, passes (exit 0, silent). The problem line names the setting and the doc.
- The Health check reports the new step by its name in the report. The doctor tests assert checks by name and the failed count a case causes, not the total number of checks the flow holds, so the next check added breaks none of them.
- A design written while `[look] serve` is empty declares no looks, so `factory look --check` passes it (already proven by `tests/test_look_run.py` `test_check_with_looks_needs_serve_and_a_browser`), and its visual criteria are under Open Questions.
- Run `factory verify` (`factory verify --list` shows what it runs) and fix what it reports.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | A project with a UI marker and no serve has one problem naming `[look] serve` | `tests/test_look_ready.py` | unit | `ready.problems` over a temp repo with a `package.json` with `react` |
| 2 | Same project with `serve` set has none | `tests/test_look_ready.py` | unit | |
| 3 | A project with no UI and no serve has none | `tests/test_look_ready.py` | unit | a temp repo with no UI marker |
| 4 | `[[lens]] name = "frontend" enabled = true` makes a project with no marker need `serve` | `tests/test_look_ready.py` | unit | the adopted-UI case |
| 5 | A project with a `react` marker and `[[lens]] name = "frontend" enabled = false`, no serve, has none | `tests/test_look_ready.py` | unit | the dropped-UI case: a project says "no UI" the same way |
| 6 | `factory look --ready` exits 1 and writes the line to stderr; exits 0 silently when ready; needs no design file | `tests/test_look_ready.py` | unit | the CLI through `look.cli.main` |
| 7 | The shipped doctor flow runs the `look` check: in a repo whose `package.json` depends on `react` and has no `[look] serve` the report shows `Check the app can be looked at`, `FAILS` and the `[look] serve` line; in the existing no-UI cases it passes | `tests/test_doctor.py` | integration | extend the every-check-runs case; the existing cases' pinned totals (`all 4 pass`, `2 of 4 failed`) become the failed count each case causes, not the number of checks. The commands check finding `factory look` on the path is part of the same run |
| 8 | A practice named `ready.UI_PRACTICE` ships | `tests/test_practices.py` | unit | fails if `frontend` is renamed or split, which would turn the check into a silent pass |

Reuse the temp-repo and config helpers the neighbouring look and doctor tests already use (`tests/test_look_run.py`, `tests/test_doctor.py`) and `tests/isolation.py`.

## Implementation Checklist

1. Create `plugins/factory/sfactory/look/ready.py` with `problems(cfg)` as above.
2. Modify `plugins/factory/sfactory/look/cli.py`: add `--ready` and its branch.
3. Create `plugins/factory/sdlc/blocks/check-look.toml`.
4. Modify `plugins/factory/sdlc/flows/doctor.json`: add the `look` step after `sandbox`, directly before `report`.
5. Modify `plugins/factory/skills/design-task/SKILL.md`: no looks when `[look] serve` is empty.
6. Create `tests/test_look_ready.py` (tests 1-6).
7. Modify `tests/test_doctor.py` (test 7; unpin the totals) and `tests/test_practices.py` (test 8).
8. Modify `docs/factory-toml.md` and `docs/factory-sdlc.md`.
9. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [x] `plugins/factory/sfactory/look/ready.py` `problems` returns one line containing `[look] serve` and `docs/factory-toml.md#look` when the `frontend` practice applies and `serve` is empty, and none otherwise (tests 1-5).
- [x] `factory look --ready` exits 1 with that line on stderr, and 0 silently when ready; it needs no design file (test 6).
- [x] `plugins/factory/sdlc/flows/doctor.json` has a `look` step on `factory:check-look` with `on_fail: continue`, and the report names it when it fails (test 7).
- [x] `design-task` declares no looks when `[look] serve` is empty and lists the visual criteria under Open Questions (reading the skill).
- [x] A shipped practice is named `ready.UI_PRACTICE` (test 8).
- [x] No file added or changed names the factory's own repo, a path or a person in code (reading the diff).
- [x] `docs/factory-toml.md#look` and `docs/factory-sdlc.md` describe the check (reading the docs).
- [x] `factory verify` passes.

## Open Questions

- [ ] Should the factory's own Desk be servable for a look (a look mode with fixtures, a throwaway state folder, no sign-in, GET only)? Recommended: yes, as its own task, because it is an engine feature larger than this check; until it exists the factory's repo has no `[look] serve`, so its designs declare no looks and carry their visual criteria as open questions (the `design-task` rule above), and its Health check stays silent on looks because no `frontend` marker shows its server-rendered UI (it is flagged once it adopts the practice with `[[lens]] name = "frontend" enabled = true`, which this task leaves to that one, since adopting it also changes which reviews run on its designs). Not filed here: an unattended run does not create tasks; the person who approves files it.
- [x] Should the settings every shipped flow needs be tested for the factory's repo separately? Decided no: `factory sdlc check` already makes that check for every project (`unmet_needs`).
- [x] Test 7 expects the report to show `Check the app can be looked at` (the block's name), but the Health check's report names each check by its step's `description`, so it shows `A project with a UI can be looked at`. Decided (build): the test asserts the step's description, the `FAILS` verdict and the `[look] serve` line, the same way it asserts the other checks; the block keeps its name.

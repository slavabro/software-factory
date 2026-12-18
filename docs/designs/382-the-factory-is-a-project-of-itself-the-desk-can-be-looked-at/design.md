# #382: The factory is a project of itself: a project that has a UI and no way to serve it is found before a run is spent

**Design:** awaiting review

## Description

A flow failed because `factory look --check` (a hard failure since #374) found no `[look] serve` in the project's `.factory.toml`, after the Design step had spent 4.5 minutes of model time. The factory's own repo was the project that hit it, but any managed project with a UI and no `[look] serve` fails the same way. This design adds one generic check, `factory look --ready`, that says in a line whether a project with a UI can be looked at, and runs it where it is cheap: before the Design step's agent starts, and in the Health check. It is the same code for every project; the factory's repo is one of them and gets no special case.

The settings every shipped flow needs are already held by `factory sdlc check` (its "needs unset" problem, `sdlc.unmet_needs`), which the Health check runs for every project, so this design adds nothing there. Serving the factory's own Desk for a look is a separate, larger piece of work: it is proposed as its own task (Open Questions), not part of this one.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/look/ready.py` | Create | `problems(cfg)`: the project has a UI (the `frontend` practice applies) and `[look] serve` is empty → one problem line naming the setting |
| 2 | `plugins/factory/sfactory/look/cli.py` | Modify | `factory look --ready`: prints the problems, exit 1 when there are any; needs no design file |
| 3 | `plugins/factory/sdlc/blocks/check-look.toml` | Create | The Health check's block: `factory look --ready` |
| 4 | `plugins/factory/sdlc/flows/doctor.json` | Modify | A `look` check step (`on_fail: continue`) before `report` |
| 5 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | The Design step's `before` gains "the app can be looked at" (`factory look --ready`) |
| 6 | `tests/test_look_ready.py` | Create | `ready.problems` cases and the `--ready` command |
| 7 | `tests/test_doctor.py` | Modify | The shipped doctor flow has the look check and names it when it fails |
| 8 | `tests/test_sdlc.py` | Modify | The shipped `feature-delivery` Design step has the `before` hook |
| 9 | `docs/factory-toml.md` | Modify | `[look]`: a project with a UI sets `serve`; `factory look --ready` tells you when it does not |
| 10 | `docs/factory-sdlc.md` | Modify | The Health check list gains the look check; the Design step's `before` check |

## Technical Design

A project "has a UI" when the `frontend` practice applies to it (`practices.applicability`): its markers (a UI framework dependency) or a project's own `[[lens]] name = "frontend" enabled = true`. That is the one owner of "this project has a UI"; no second detector. A project with no UI is never asked for `serve`, so a CLI or library project is unaffected. The check is static (it reads settings, starts nothing): that the app starts is proved by `factory look` when a design declares looks, and costs a start and a port, which a `before` hook should not.

| Decision | Choice | Rationale |
|---|---|---|
| Generic or per project | One check over the loaded project config; no path, name or domain of any project | CLAUDE.md rule 3: a project-specific rule belongs in that project's config |
| UI detection | `practices.applicability` → the `frontend` practice | The existing owner; a UI its markers cannot see is adopted by `[[lens]] enabled = true`, which is also how a project says "I have a UI" |
| Settings gap of shipped flows | Already held by `factory sdlc check` (`unmet_needs`) in the Health check | One owner per fact: not a second test |
| `needs = ["look.serve"]` on `factory:look` | Not added | A project with no UI still ships feature-delivery; `needs` would block attaching it |
| Static or starting check | Static | Free enough for a `before` hook; the start is proved by the look itself |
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
            return [f"this project has a UI ({why}) and .factory.toml [look] has no `serve` command, so no page can be looked at: "
                    "add one (docs/factory-toml.md#look)"]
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
// plugins/factory/sdlc/flows/doctor.json: after the "boundary" step, before "report"
{"id": "look", "block": "factory:check-look", "description": "A project with a UI can be looked at", "on_fail": "continue"},
```

```json
// plugins/factory/sdlc/flows/feature-delivery.json: the Design step's "before" list gains
{
  "name": "the app can be looked at",
  "run": "factory look --ready"
}
```

## Constraints & Verification

- No project, path or person is named in code, flows or checks; the factory's repo gets no branch of its own.
- `ready.py` asks `practices.applicability` only; it adds no marker list of its own and starts nothing.
- A project with no UI, or with `[look] serve` set, passes (exit 0, silent). The problem line names the setting and the doc.
- The Health check reports the new step by its name in the report and counts it (the doctor test's "N of M failed" changes from 4 to 5 checks).
- The `before` hook runs ahead of the agent so a failure costs no model time; it fails the step with its stderr line.
- Run `factory verify` (`factory verify --list` shows what it runs) and fix what it reports.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | A project with a UI marker and no serve has one problem naming `[look] serve` | `tests/test_look_ready.py` | unit | `ready.problems` over a temp repo with a `package.json` with `react` |
| 2 | Same project with `serve` set has none | `tests/test_look_ready.py` | unit | |
| 3 | A project with no UI and no serve has none | `tests/test_look_ready.py` | unit | a temp repo with no UI marker |
| 4 | `[[lens]] name = "frontend" enabled = true` makes a project with no marker need `serve` | `tests/test_look_ready.py` | unit | the adopted-UI case |
| 5 | `factory look --ready` exits 1 and writes the line to stderr; exits 0 silently when ready; needs no design file | `tests/test_look_ready.py` | unit | the CLI through `look.cli.main` |
| 6 | The shipped doctor flow has the `look` check and the report names it when it fails | `tests/test_doctor.py` | integration | extend the existing every-check-runs case |
| 7 | The shipped `feature-delivery` Design step has the `factory look --ready` before hook | `tests/test_sdlc.py` | unit | |

Reuse the temp-repo and config helpers the neighbouring look and doctor tests already use (`tests/test_look_run.py`, `tests/test_doctor.py`) and `tests/isolation.py`.

## Implementation Checklist

1. Create `plugins/factory/sfactory/look/ready.py` with `problems(cfg)` as above.
2. Modify `plugins/factory/sfactory/look/cli.py`: add `--ready` and its branch.
3. Create `plugins/factory/sdlc/blocks/check-look.toml`.
4. Modify `plugins/factory/sdlc/flows/doctor.json`: add the `look` step before `report`.
5. Modify `plugins/factory/sdlc/flows/feature-delivery.json`: add the `before` hook to the Design step.
6. Create `tests/test_look_ready.py` (tests 1-5).
7. Modify `tests/test_doctor.py` (test 6; the failed count) and `tests/test_sdlc.py` (test 7).
8. Modify `docs/factory-toml.md` and `docs/factory-sdlc.md`.
9. Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `plugins/factory/sfactory/look/ready.py` `problems` returns one line naming `[look] serve` when the `frontend` practice applies and `serve` is empty, and none otherwise (tests 1-4).
- [ ] `factory look --ready` exits 1 with that line on stderr, and 0 silently when ready; it needs no design file (test 5).
- [ ] `plugins/factory/sdlc/flows/doctor.json` has a `look` step on `factory:check-look` with `on_fail: continue`, and the report names it when it fails (test 6).
- [ ] The Design step of `plugins/factory/sdlc/flows/feature-delivery.json` has the `factory look --ready` `before` hook (test 7).
- [ ] No file added or changed names the factory's own repo, a path or a person in code (reading the diff).
- [ ] `docs/factory-toml.md#look` and `docs/factory-sdlc.md` describe the check (reading the docs).
- [ ] `factory verify` passes.

## Open Questions

- [ ] Should the factory's own Desk be servable for a look (a look mode with fixtures, a throwaway state folder, no sign-in, GET only)? Recommended: yes, as its own task, because it is an engine feature larger than this check; until it exists the factory's repo (server-rendered UI, no `frontend` marker) passes `--ready` and a design of its that declares looks still fails at `factory look --check`, so its designs should declare none. Not split here: an unattended run does not create tasks.
- [x] Should the settings every shipped flow needs be tested for the factory's repo separately? Decided no: `factory sdlc check` already makes that check for every project (`unmet_needs`).

# #452: Every full test suite run is its own flow step you can see, add and remove; agents run only the tests they name

**Design:** awaiting review

## Description

Agents run the full test suite inside build, the review gate and the upgrade step, so its cost cannot be seen per flow
and nobody can decide whether it runs. After this change the suite is an ordinary flow of the Quality (QA) department,
**Full test suite**, that other flows call; agent steps are refused the suite and are asked only for named tests.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sdlc/flows/test-suite.json` | Create | The QA flow: one step, the project's gate |
| 2 | `plugins/factory/sdlc/flows/deprecation-check.json` | Create | The QA flow for the upgrade's deprecation run |
| 3 | `plugins/factory/sdlc/blocks/changed-since.toml` | Create | The condition: did a step change files since the tests last passed |
| 4 | `plugins/factory/sdlc/blocks/deprecations.toml` | Create | Script block: `[upgrade] deprecation_check` |
| 5 | `plugins/factory/sfactory/callflow.py` | Modify | A call says where a failure goes and where a pass goes; a flow that acts on the project can be called by any flow |
| 6 | `plugins/factory/sfactory/flow.py` | Modify | `changed_since_tests`; removal note; full log of a failed command; feedback wording |
| 7 | `plugins/factory/sfactory/cli.py` | Modify | `factory step changed`, `factory step deprecations` |
| 8 | `plugins/factory/sfactory/upgrade.py` | Modify | `check_deprecations` |
| 9 | `plugins/factory/sfactory/sdlc.py` | Modify | Block key `needs_after`; `run begin` records the driving chat |
| 10 | `plugins/factory/sfactory/runlog.py` | Modify | `drive()` and `driven()`: which chat has a run's agent step open |
| 11 | `plugins/factory/sfactory/runenv.py` | Modify | `simple_commands()`: shell text to commands |
| 12 | `plugins/factory/sfactory/suite.py` | Create | The one rule for "this command is a full-suite run" |
| 13 | `plugins/factory/sfactory/guard.py` | Modify | Refuse a full run inside an agent step, unattended or driven |
| 14 | `plugins/factory/hooks/hooks.json` | Modify | Guard also runs while a chat has an agent step open; also on `Monitor` |
| 15 | `plugins/factory/sfactory/runner.py` | Modify | Drop the `upgrade` capability |
| 16 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | `verify` and `recheck` call the QA flow; the condition and call after the gate |
| 17 | `plugins/factory/sdlc/flows/quick-change.json` | Modify | The same |
| 18 | `plugins/factory/sdlc/flows/design-to-main.json` | Modify | Also skips the two new steps |
| 19 | `plugins/factory/sdlc/blocks/upgrade.toml` | Modify | Prepares one branch, opens no PR; `needs_after` |
| 20 | `plugins/factory/sdlc/processes/upgrade.json` | Modify | upgrade, changed?, test suite, deprecations, open PR |
| 21 | `.factory/processes/upgrade.json` | Modify | The same, keeps `budget_usd` (written by the Docs step: see Constraints) |
| 22 | `engine/engine/desk/pages.py` | Modify | The Desk page only: a called flow's panel gets Move and Remove |
| 23 | `plugins/factory/skills/implement-feature/SKILL.md` | Modify | Named tests only |
| 24 | `plugins/factory/skills/quick-change/SKILL.md` | Modify | Named tests only |
| 25 | `plugins/factory/skills/review-code/SKILL.md` | Modify | Named tests only, PR block template too |
| 26 | `plugins/factory/skills/upgrade/SKILL.md` | Modify | One branch, `pr.md`; no verify, no PR |
| 27 | `plugins/factory/skills/upgrade/references/playbook.md` | Modify | "Verifying" says the flow's steps prove it |
| 28 | `plugins/factory/skills/design-task/SKILL.md` | Modify | The checklist ends with named tests, not the gate |
| 29 | `plugins/factory/skills/review-design/SKILL.md` | Modify | The same |
| 30 | `plugins/factory/sfactory/merge/decide.py` | Modify | Fix text no longer says "run the project's checks" |
| 31 | `plugins/factory/sfactory/merge/land.py` | Modify | The same |
| 32 | `CLAUDE.md` | Modify | "Check before you push" is for work by hand |
| 33 | `docs/factory-sdlc.md` | Modify | The QA flow; what a call may say; `needs_after` |
| 34 | `docs/factory-toml.md` | Modify | `factory run upgrade` removed; the upgrade flow's steps |
| 35 | `README.md` | Modify | The upgrade skill's line |
| 36 | `tests/test_suite_rule.py` | Create | The rule's cases and "no skill or flow asks for the suite" |
| 37 | `tests/test_suite_flows.py` | Create | Call routes, the condition, the deprecation step, removal |
| 38 | `tests/test_sfactory.py` | Modify | Guard; `factory run` tests use `efficiency` |
| 39 | `tests/test_callflow.py` | Modify | Shipped flows now hold calls; who can call whom |
| 40 | `tests/test_sdlc.py` | Modify | Step order, upgrade steps, `needs_after` |
| 41 | `tests/test_delivery_flow.py` | Modify | New step ids |
| 42 | `tests/test_cost.py` | Modify | `efficiency` for `factory run` |
| 43 | `tests/test_launcher.py` | Modify | The guard's hook is among the commands checked |
| 44 | `tests/test_reentry.py` | Modify | New feedback wording |
| 45 | `tests/test_script_outcomes.py` | Modify | `sync` instructions and the `recheck.run` id |
| 46 | `engine/tests/test_flow_desk.py` | Modify | Remove on a called flow's panel |
| 47 | `engine/tests/test_api.py` | Modify | The upgrade's steps |
| 48 | `engine/tests/test_flows_desk.py` | Modify | The upgrade's steps; the library holds two more flows |
| 49 | `engine/tests/test_backlog_engine.py` | Modify | Its patch also skips the two new steps |

## Technical Design

### The shape

```
Quality flow "Full test suite":   run  (factory:verify)

Feature delivery:
  build -> docs -> [call: Full test suite] -> look -> complete -> gate -> look-again
        -> Did the review gate change anything? --no--> open-pr
                                                 --yes-> [call: Full test suite] -> open-pr
  side path:  sync -> [call: Full test suite] -> open-pr

Upgrade:
  upgrade -> Did it change anything? --no--> end
          -> [call: Full test suite] -> [call: Deprecation check] -> open-pr
```

The engine that runs flows (`engine/engine/workflows`, `engine/engine/activities`) does not change: calls, script
outcomes and routes already exist, and `callflow.py` turns a call into ordinary steps before anything runs.

| Decision | Choice | Rationale |
|---|---|---|
| Where the suite lives | A shipped flow `test-suite`, `department: quality` (the org's Quality holds QA), called with `factory:flow` | What the principal asked: a flow brought from QA, a normal flow called by another. A change to it changes every caller |
| What a call may say | `on_fail` and `exits.ok`, besides today's keys | Without them a failing test stops the run instead of going back to build, and a called side step cannot say where it goes on |
| Who may call it | A flow that acts on the project (it needs no task) can be called by any flow | One QA flow serves delivery (tasks) and upgrade (project) |
| Skip after the gate | A visible condition step: a script reporting `changed`, routed by `exits` | A conditional flow, no new step key. It says in its result why the tests did or did not run |
| What "changed" means | The named step changed files since a test step last passed in this run | After a loop back through build, `verify` proved the tree, so an unchanged second gate skips |
| Upgrade | One branch and one PR per run, on the run's branch | The QA flow tests the checkout; flows have no "for each branch". The agent's install is already in the worktree |
| Remove on the Desk | A called flow's panel gets the Move and Remove that an own step has | Today a call can be added on the Desk but not removed: it must be both |
| What is a full run | `factory verify`, `factory doctor`, `factory step deprecations`; a known test runner with no test named; a command the project lists in its gate. Linters, type checkers and the factory's own checks are not | Raw variants are caught by the runner rule, `make ci` by the project's list |
| Unattended signal | `FACTORY_RUN`, which the guard already reads | Only an agent's tool calls reach the hook; script steps run no hook. No new variable |
| Driven signal | A marker file per chat, kept by the run log while that chat has an agent step open | Other chats start no Python |
| Flow copies with one upgrade step | `needs_after` on the block makes them invalid with a message | Otherwise their change is prepared and no PR is ever opened |

### Flows and blocks

```json
// plugins/factory/sdlc/flows/test-suite.json
{
  "name": "Full test suite",
  "description": "Runs the project's whole gate. Delivery and upgrade flows call it: a change here changes what every caller runs.",
  "department": "quality",
  "runs_in": ["engine", "session"],
  "triggers": [{"manual": true, "on": "project"}],
  "limits": {"budget_minutes": 30},
  "steps": [
    {"id": "run", "block": "factory:verify", "description": "The full test suite"}
  ]
}
```

```json
// plugins/factory/sdlc/flows/deprecation-check.json
{
  "name": "Deprecation check",
  "description": "Runs the project's deprecation check (the suites with warnings shown) and fails on a deprecation raised from our code.",
  "department": "quality",
  "runs_in": ["engine", "session"],
  "triggers": [{"manual": true, "on": "project"}],
  "limits": {"budget_minutes": 60},
  "steps": [
    {"id": "run", "block": "factory:deprecations", "description": "No deprecations from our code"}
  ]
}
```

```toml
# plugins/factory/sdlc/blocks/changed-since.toml
kind = "script"
name = "Check for changes"
does = "Reports `changed` when the step named by its `step` input changed files since the flow's tests last passed; a flow routes `ok` past the tests (its `exits`)."
outcomes = ["changed"]
run = ["factory step changed"]
runs_in = ["session", "engine"]
```

```toml
# plugins/factory/sdlc/blocks/deprecations.toml
kind = "script"
name = "Check deprecations"
does = "Runs [upgrade] deprecation_check; fails when a command fails or warns of a deprecation raised from our code."
run = ["factory step deprecations"]
runs_in = ["session", "engine"]
reads = ["upgrade.deprecation_check"]
```

If `check` refuses `reads = ["upgrade.deprecation_check"]` (not a known fact), leave `reads` out.

In `feature-delivery.json`, replace the steps `verify` and `recheck` (the ids stay; a patch that names them still works):

```json
// plugins/factory/sdlc/flows/feature-delivery.json  and  quick-change.json  ("verify")
    {"id": "verify", "block": "factory:flow", "flow": "test-suite",
     "description": "The project's gate on the finished tree", "on_fail": {"back_to": "build", "retries": 2}},
```

```json
// plugins/factory/sdlc/flows/feature-delivery.json  and  quick-change.json  ("recheck")
    {"id": "recheck", "block": "factory:flow", "flow": "test-suite",
     "description": "The project's gate on the merged tree", "side": true, "exits": {"ok": "open-pr"},
     "on_fail": {"back_to": "sync", "retries": 1}},
```

```json
// plugins/factory/sdlc/flows/feature-delivery.json  and  quick-change.json  (new, directly before "open-pr")
    {"id": "gate-changed", "block": "factory:changed-since", "description": "Did the review gate change anything?",
     "inputs": {"step": "gate"}, "exits": {"ok": "open-pr", "changed": "next"}},
    {"id": "tests-after-gate", "block": "factory:flow", "flow": "test-suite",
     "description": "The project's gate on what the review gate changed", "on_fail": {"back_to": "build", "retries": 2}},
```

In feature delivery that is after `look-again` (looks change no file, so their order against the tests does not
matter); in quick change after `gate`. Add `"gate-changed", "tests-after-gate"` to `patch.skip` in
`design-to-main.json`. In both `sync` instructions replace "and do not run `factory verify` (the next step, recheck,
runs the project's gate on the merged tree)" with "(the next step, recheck, proves the merged tree)".

```json
// plugins/factory/sdlc/processes/upgrade.json  ("steps"; .factory/processes/upgrade.json gets the same)
  "steps": [
    {"id": "upgrade", "block": "factory:upgrade", "stage": "Upgrade", "makes": ["pr.md"]},
    {"id": "moved", "block": "factory:changed-since", "description": "Did the upgrade change anything?",
     "inputs": {"step": "upgrade"}, "exits": {"ok": "end", "changed": "next"}},
    {"id": "verify", "block": "factory:flow", "flow": "test-suite", "description": "The project's gate on the upgrade",
     "on_fail": {"back_to": "upgrade", "retries": 2}},
    {"id": "deprecations", "block": "factory:flow", "flow": "deprecation-check",
     "description": "No deprecations from our code", "on_fail": {"back_to": "upgrade", "retries": 1}},
    {"id": "open-pr", "block": "factory:open-pr", "description": "Open the upgrade PR", "stage": "Land",
     "inputs": {"title": "Upgrade dependencies", "body": {"from": "upgrade", "file": "pr.md"}}}
  ]
```

```toml
# plugins/factory/sdlc/blocks/upgrade.toml
kind = "agent"
name = "Upgrade agent"
does = "Reads every release note between our version and the latest, changes the code for breaking changes and deprecations, and leaves the change on the run's branch for the next steps to prove and open; risky moves become tasks."
skill = "upgrade"
changes_code = true
runs_in = ["engine", "session"]
needs = ["verify"]
needs_after = "factory:open-pr"
[defaults]
model = "sonnet"
budget_minutes = 90
```

### Code: what a call may say

```python
# plugins/factory/sfactory/callflow.py  (CALL_KEYS)
CALL_KEYS = frozenset({"id", "block", "flow", "stage", "description", "when", "requires", "side", "on_fail", "exits"})
```

```python
# plugins/factory/sfactory/callflow.py  (_call: replaces the two lines of the "doesn't act on" check)
    takes = _takes(child)  # a flow that acts on the project needs no subject: any flow may call it
    if targets.PROJECT.key not in takes and (missing := sorted(_takes(caller) - takes)):
        return refuse(f"`{target}` doesn't act on {', '.join(missing)}")
```

```python
# plugins/factory/sfactory/callflow.py  (_call, after `every = [...]`)
    def script(one: dict[str, Any]) -> bool:
        block = project.blocks.get(str(one.get("block")))
        return "steps" not in one and block is not None and block.kind == "script"

    if "description" in step and len(inner) == 1:  # one step stands for the call: it goes by the call's name
        inner[0]["description"] = step["description"]
    if "on_fail" in step:  # where a failure of the called flow goes, for each script step that says nothing itself
        way = step["on_fail"]
        if isinstance(way, dict) and isinstance(way.get("back_to"), str):
            way = {**way, "back_to": rename.get(way["back_to"], way["back_to"])}  # a step of the caller
        if not (scripts := [s for s in every if script(s)]):
            return refuse(f"`on_fail` on the call, and `{target}` has no script step")
        for s in scripts:
            s.setdefault("on_fail", copy.deepcopy(way))
    if "exits" in step:  # where the run goes once the called flow passes
        routes = step["exits"]
        if not (isinstance(routes, dict) and set(routes) == {"ok"} and isinstance(routes["ok"], str)):
            return refuse("`exits` on a call is {\"ok\": STEP}: where the run goes when the called flow passes")
        if not script(inner[-1]) or "exits" in inner[-1]:
            return refuse(f"`exits` on the call: `{target}` must end in a script step with no `exits` of its own")
        inner[-1]["exits"] = {"ok": rename.get(routes["ok"], routes["ok"])}
```

### Code: the condition and the deprecation step

```python
# plugins/factory/sfactory/flow.py  (beside changed_paths)
def changed_since_tests(project: sdlc.Project, run: runlog.Run, step: str, own: str) -> tuple[bool, str]:
    """(whether `step` changed files since a test step last passed in the run, its name). `step` is named as the flow
    of the asking step (`own`) names it. An attempt whose tree could not be read counts as a change."""
    entries = {e["id"]: e for e in plan(project, run.process)}
    prefix = own.rpartition(callflow.SEP)[0]
    target = f"{prefix}{callflow.SEP}{step}" if prefix else step
    tests = {i for i, e in entries.items() if e.get("run_from") == "verify"}
    proved = max((s.seq for s in run.steps if s.result == "ok" and s.step in tests), default=0)
    changed = any(o["seq"] > proved and o["step"] == target and (o["files"] or not o["after"])
                  for o in runlog.outputs(run.id))
    return changed, entries[target]["name"] if target in entries else step
```

```python
# plugins/factory/sfactory/upgrade.py  (add; imports: os, subprocess, Callable, and `from . import deprecations, runenv`)
def check_deprecations(cfg: Config, out: Callable[[str], None] = print) -> str:
    """`[upgrade] deprecation_check`, command by command: what it found. ValueError when a command fails or warns of a
    deprecation raised from our code."""
    if not cfg.upgrade.deprecation_check:
        return "Not checked: this project sets no deprecation check ([upgrade] deprecation_check)"
    env = runenv.with_tools(cfg, cfg.root, dict(os.environ))
    ours: list[str] = []
    for line in cfg.upgrade.deprecation_check:
        done = subprocess.run(line, shell=True, cwd=cfg.root, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        out(f"$ {line}\n{done.stdout}")
        if done.returncode:
            raise ValueError(f"`{line}` failed (exit {done.returncode})")
        moved = [cwd for _, cwd in runenv.simple_commands(line) if cwd]  # the tool's paths are relative to its `cd`
        found = deprecations.parse(done.stdout, cfg.root, cfg.root / moved[-1] if moved else None)
        ours += [f"{d.file}:{d.line}" for d in found if d.kind == "ours"]
    if ours:
        raise ValueError(f"deprecations in our code: {', '.join(dict.fromkeys(ours))}")
    return "No deprecations from our code"
```

```python
# plugins/factory/sfactory/cli.py  (parsers, after `settings-change`)
    st.add_parser("changed", help="report `changed` when a step (input step) changed files since the tests last passed")
    st.add_parser("deprecations", help="run [upgrade] deprecation_check; fails on a deprecation from our code")
```

```python
# plugins/factory/sfactory/cli.py  (step(): set `outcome = ""` before the `try`; these two beside `settings-change`)
        elif args.action == "changed":
            from . import flow, sdlc

            if run is None:
                raise delivery.DeliveryError("this runs inside a flow run (no FACTORY_RUN)")
            moved, name = flow.changed_since_tests(sdlc.load(cfg), run, given("step"), os.environ.get("FACTORY_STEP", ""))
            outcome = "changed" if moved else ""
            summary = (f"{name} changed files since the tests last passed: they run again" if moved
                       else f"{name} changed no files since the tests last passed: they are not run again")
            links = []
        elif args.action == "deprecations":
            from . import upgrade

            summary, links = upgrade.check_deprecations(cfg), []
```

```python
# plugins/factory/sfactory/cli.py  (step(), the successful result at its end)
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": summary, "links": links,
                                            **({"outcome": outcome} if outcome else {})}))
```

A script's reported word routes at most `max_retries` (5) times in a run; a sixth change by the gate fails the run.

```python
# plugins/factory/sfactory/sdlc.py  (beside gate_problems; call it next to gate_problems in process_problems)
def landing_problems(process: dict[str, Any], project: Project) -> list[str]:
    """A block whose work another block lands (`needs_after`) has a later step of that block."""
    steps = list(_all_steps(process))
    found: list[str] = []
    for n, step in enumerate(steps):
        block = project.blocks.get(step.get("block", ""))
        if block and block.needs_after and not any(s.get("block") == block.needs_after for s in steps[n + 1:]):
            found.append(f"step `{step.get('id')}` ({block.ref}) needs a later step of `{block.needs_after}`, "
                         "or its work is never landed: take the flow's steps from the factory's starter")
    return found
```

Add `"needs_after"` to `BLOCK_KEYS`, `needs_after: str = ""` to `Block`, and `needs_after=str(raw.get("needs_after", ""))`
in `load_block`.

### Desk: a called flow can be moved and removed

`_panel` passes `form` on: `return _called_panel(view, entry, spend, est, names, settings, parts, form)`.

```python
# engine/engine/desk/pages.py  (_called_panel gains `form: str`; before its `return`; import `replace` from dataclasses)
    if form and not view.base and len(entry["calls"]) == 1:  # the call is this flow's own step: move or remove it
        call = entry["calls"][0][0]
        folded = replace(view, stages=tuple((name, tuple(dict.fromkeys(i.split(".", 1)[0] for i in ids)))
                                            for name, ids in view.stages))
        parts.append(place_html(folded, {**entry, "id": call}, form))
```

Keep `stages` the type `ops.FlowView` declares (tuple or list).

In `flow.preview`, a removal says what goes with it, on its own row:

```python
# plugins/factory/sfactory/flow.py  (preview: `left_out` above the loop; the `else` branch of the ops loop)
    def left_out(process: dict[str, Any]) -> set[str]:
        return {str(s.get("id")).split(callflow.SEP)[0] for s in callflow.expand(project, pid, process).left_out}

        else:
            before_op = left_out(changed) if isinstance(op, Remove) else set()
            what, before, after = _structure(changed, op, name_of)
            if isinstance(op, Remove):
                gone = left_out(changed) - before_op
                for sid in sorted(gone):
                    after += f"; {name_of(_find(changed, sid))} no longer runs either"
                for s in sdlc._all_steps(changed):
                    for word, to in (s.get("exits") or {}).items():
                        if to in gone and s.get("id") not in gone:
                            after += f", so \"{word}\" from {name_of(s)} counts as an ordinary failure"
            done.append(Done(op, None, what, before, after))
```

### Refusing the suite in agent steps

```python
# plugins/factory/sfactory/suite.py
"""What counts as a run of the full test suite. One owner: the agent guard and `factory verify` both ask here.
Standard library only.

Inside an agent step an agent runs only the tests it names. A command is a full run when it is `factory verify` (or
`factory doctor`, which runs the gate), a known test runner given no test by name, or one of the project's own gate
commands. It guards against habit; it is not a sandbox: a suite inside a script the project never listed is not seen."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Iterator

from . import runenv

REFUSED = ("the full test suite is a step of the flow, never an agent's: run only the tests you name "
           "(for example `python3 -m unittest tests.test_name`, `pytest tests/test_name.py`)")

CHECKERS = frozenset({"mypy", "ruff", "flake8", "pylint", "pyright", "tsc", "eslint", "prettier", "skillcheck"})
WRAPPERS = {"timeout": ("-k", "-s"), "gtimeout": ("-k", "-s"), "nice": ("-n",), "env": ("-u", "-C"),  # name: its
            "stdbuf": ("-i", "-o", "-e"), "caffeinate": ("-t",), "xargs": ("-I", "-n", "-P", "-L"),  # options with a value
            "nohup": (), "time": (), "command": (), "exec": ()}
THROUGH = (("uv", "run"), ("poetry", "run"), ("pipenv", "run"), ("pnpm", "exec"), ("npx",))
SHELLS = frozenset({"sh", "bash", "zsh", "dash"})
PYTHON = re.compile(r"python(\d(\.\d+)?)?\Z")
REDIRECT = re.compile(r"[<>&|]*[<>][<>&|]*\Z")
JS_FILE = re.compile(r"\.(test|spec)\.|\.[cm]?[jt]sx?\Z")


def _plain(words: list[str]) -> list[str]:
    """The words without redirections (`2>&1`, `> log`)."""
    out: list[str] = []
    skip = False
    for i, word in enumerate(words):
        if skip:
            skip = False
        elif REDIRECT.match(word):
            skip = True
        elif word.isdigit() and i + 1 < len(words) and REDIRECT.match(words[i + 1]):
            continue
        else:
            out.append(word)
    return out


def _commands(text: str, depth: int = 0) -> Iterator[list[str]]:
    """Each simple command of a shell text, unwrapped to the program it runs: [name, *arguments]."""
    for words, _cwd in runenv.simple_commands(text):
        argv = _plain(words)
        while argv:
            while argv and runenv.ASSIGNMENT.match(argv[0]):
                argv = argv[1:]
            if not argv:
                break
            name = os.path.basename(argv[0])
            through = next((t for t in THROUGH if tuple([name, *argv[1:len(t)]]) == t), None)
            if through:
                argv = argv[len(through):]
            elif name in WRAPPERS:
                argv = argv[1:]
                while argv and argv[0].startswith("-"):
                    argv = argv[2 if argv[0] in WRAPPERS[name] else 1:]
                if name.endswith("timeout"):
                    argv = argv[1:]  # the duration
            elif name in SHELLS:
                flag = next((i for i, w in enumerate(argv[1:], 1) if re.match(r"-[a-z]*c\Z", w)), 0)
                if flag:
                    if flag + 1 < len(argv) and depth < 3:
                        yield from _commands(argv[flag + 1], depth + 1)
                    argv = []
                else:
                    argv = argv[1:]
                    while argv and argv[0].startswith("-"):
                        argv = argv[1:]
            elif PYTHON.match(name) or [name, *argv[1:2]] == ["coverage", "run"]:
                rest = argv[1:] if PYTHON.match(name) else argv[2:]
                while rest and rest[0].startswith("-") and rest[0] not in ("-m", "-c"):
                    rest = rest[2:] if rest[0] in ("-W", "-X") else rest[1:]
                if rest[:1] == ["-m"]:
                    argv = rest[1:]
                elif rest[:1] == ["-c"]:
                    argv = []
                else:
                    argv = rest
            else:
                if name == "launch":  # the plugin's launcher: `launch sfactory verify`
                    argv = argv[1:]
                    continue
                yield [name, *argv[1:]]
                break


def _positionals(args: list[str], valued: frozenset[str]) -> list[str]:
    out, skip = [], False
    for word in args:
        if skip:
            skip = False
        elif word in valued:
            skip = True
        elif not word.startswith("-"):
            out.append(word)
    return out


def _option(args: list[str], flag: str) -> str:
    return next((args[i + 1] for i, w in enumerate(args[:-1]) if w == flag), "")


def _literal(word: str) -> bool:
    return bool(word) and not any(c in word for c in "*?[")


def _unittest(args: list[str]) -> bool:
    if _literal(_option(args, "-k")):
        return True
    found = _positionals(args, frozenset({"-s", "-t", "-p", "-k"}))
    if not found or found[0] == "discover":
        return _literal(_option(args, "-p"))
    return any(_literal(p) for p in found)


def _pytest(args: list[str]) -> bool:
    if (only := _option(args, "-k")) and not only.lstrip().startswith("not "):  # `not slow` leaves out, names nothing
        return True
    found = _positionals(args, frozenset({"-k", "-m", "-c", "-o", "-p", "-n", "-W", "--rootdir", "--deselect",
                                          "--ignore", "--tb", "--maxfail", "--durations", "--junitxml", "--cov"}))
    return bool(found) and all(_literal(p) and (".py" in p or "::" in p) for p in found)


def _js(args: list[str]) -> bool:
    return bool(_option(args, "-t")) or any(_literal(p) and JS_FILE.search(p) for p in args if not p.startswith("-"))


def _named(command: list[str]) -> bool | None:
    """For a known test runner: whether it names the tests it runs. None: not a test runner."""
    name, args = command[0], command[1:]
    if name == "unittest":
        return _unittest(args)
    if name in ("pytest", "py.test"):
        return _pytest(args)
    if name in ("jest", "vitest"):
        return _js(args)
    if name in ("npm", "pnpm", "yarn", "bun"):
        if args[:1] in (["test"], ["t"]):
            return _js(args[1:])
        if args[:1] == ["run"] and args[1:2] and args[1].split(":")[0] == "test":
            return _js(args[2:])
        return None
    if name == "go" and args[:1] == ["test"]:
        found = _positionals(args[1:], frozenset({"-run", "-count", "-timeout", "-tags"}))
        return bool(_option(args, "-run")) or (bool(found) and all("..." not in p for p in found))
    if name == "cargo" and args[:1] == ["test"]:
        return bool(_positionals(args[1:], frozenset({"-p", "--package", "--features"})))
    return None


def _factory(command: list[str]) -> list[str] | None:
    """A factory command's words after the program and `--repo X`; None for any other program."""
    if command[0] not in ("factory", "sfactory"):
        return None
    args = command[1:]
    return args[2:] if args[:1] == ["--repo"] else args


def full_run(command: str, gate: Iterable[str]) -> str:
    """The part of `command` that runs the full suite, or "" when none does. `gate`: the project's gate commands."""
    listed = [c for line in gate for c in _commands(line) if c[0] not in CHECKERS and _factory(c) is None]
    for words in _commands(command):
        args = _factory(words)
        if args is not None:
            if (args[:1] == ["doctor"] or args[:2] == ["step", "deprecations"]
                    or args[:1] == ["verify"] and not {"--list", "--help", "-h"} & set(args)):
                return " ".join(words)
            continue
        if words[0] in CHECKERS:
            continue
        named = _named(words)
        if named is False or words in listed or named is None and any(words[:len(c)] == c for c in listed):
            return " ".join(words)
    return ""
```

`simple_commands` replaces the body of `_words`; it skips heredoc bodies and lexes a quoted string over several lines,
so a commit message that says `pytest` is not a command.

```python
# plugins/factory/sfactory/runenv.py  (add HEREDOC beside ASSIGNMENT; replace _words)
HEREDOC = re.compile(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1")


def _lex(text: str) -> list[str] | None:
    """A line's tokens, or None while a quote is still open."""
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    try:
        return list(lexer)
    except ValueError:
        return None


def _logical_lines(command: str) -> list[list[str]]:
    """The tokens of each shell line: a quote left open or a trailing backslash joins the next; a heredoc's body is
    left out."""
    found: list[list[str]] = []
    held, until = "", ""
    for line in command.splitlines():
        if until:
            until = "" if line.strip() == until else until
            continue
        held = f"{held}\n{line}" if held else line
        if held.endswith("\\"):
            held = held[:-1] + " "
            continue
        tokens = _lex(held)
        if tokens is None:
            continue
        if opened := HEREDOC.search(held):
            until = opened.group(2)
        found.append(tokens)
        held = ""
    return found


def simple_commands(command: str) -> list[tuple[list[str], str]]:
    """Each simple command of a shell text as its words, with the folder a `cd` before it moved to ("" for the
    worktree's own). `VAR=x` and `if`/`then`/`do` before a command are not part of it."""
    found: list[tuple[list[str], str]] = []
    for tokens in _logical_lines(command):
        words: list[str] = []
        cwd, after_cd, in_cd = "", False, False
        for token in [*tokens, ";"]:
            if token in SEPARATORS:
                if words:
                    found.append((words, cwd))
                words, after_cd, in_cd = [], False, False
            elif after_cd:
                # a `cd` adds to the one before it; a `cd` the factory cannot follow (`$VAR`) is not guessed
                moved = "" if token.startswith(("$", "~", "-")) else os.path.normpath(os.path.join(cwd or ".", token))
                cwd, after_cd = ("" if moved == "." else moved), False
            elif in_cd or not words and (ASSIGNMENT.match(token) or token in KEYWORDS):
                continue
            elif not words and token == "cd":
                after_cd, in_cd = True, True
            else:
                words.append(token)
    return found


def _words(command: str) -> list[tuple[str, str]]:
    """The first word of each simple command in a shell line, with its folder: what has to be found for it to run."""
    return [(words[0], cwd) for words, cwd in simple_commands(command)]
```

```python
# plugins/factory/sfactory/guard.py  (new imports: from pathlib import Path; from . import suite)
def _root(cwd: str) -> Path:
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd or None, capture_output=True, text=True)
    return Path(top.stdout.strip() or cwd or ".")


def agent_step(event: dict) -> tuple[str, Path] | None:
    """(flow run id, the checkout) when this tool call is an agent's inside a flow run, else None. Only an agent's
    calls reach this hook: unattended, the run says so in its environment; a chat that drives a run has that run's
    agent step open."""
    if os.environ.get("FACTORY_RUN"):
        return os.environ.get("FACTORY_FLOW_RUN", ""), _root(event.get("cwd", ""))
    from . import runlog

    run = runlog.driven(event.get("session_id") or "")
    return (run.id, Path(run.root)) if run else None


def full_suite(event: dict, command: str) -> str | None:
    """Why an agent step may not run `command`, or None."""
    found = agent_step(event)
    if found is None:
        return None
    from . import config

    run, root = found
    cfg = config.governing(root, run=run)  # the run's rules, not the ones the agent may be editing
    if command.strip() in cfg.agent_sandbox.must_run:  # the sandbox probe's own commands
        return None
    gate = [*cfg.verify, *(c for tier in cfg.verify_tiers for c in tier.commands), *cfg.upgrade.deprecation_check]
    if not suite.full_run(command, gate):
        return None
    if os.environ.get("FACTORY_RUN"):
        return suite.REFUSED
    return (f"{suite.REFUSED}. This chat has an agent step of flow run {run} open: end the step, or end the run with "
            f"`factory sdlc run stop {run}`, and this chat runs what it likes again")


def main() -> int:
    unattended = bool(os.environ.get("FACTORY_RUN"))
    try:
        event = json.load(sys.stdin)
        if event.get("tool_name") not in ("Bash", "Monitor"):
            return 0
        command = (event.get("tool_input") or {}).get("command", "")
        why = check(command, os.environ.get("FACTORY_DEFAULT_BRANCH", "main"), event.get("cwd")) if unattended else None
        why = why or full_suite(event, command)
    except Exception as exc:
        if not unattended:
            return 0  # an ordinary session is never stopped by the guard's own failure
        print(f"factory guard: could not check the command ({exc}); blocked", file=sys.stderr)
        return 2
    if why:
        print(f"factory guard: blocked `{command[:120]}` — {why}", file=sys.stderr)
        return 2
    return 0
```

Update the module docstring: the git rules apply in unattended runs; the full-suite rule also in a driven session.

```json
// plugins/factory/hooks/hooks.json  (the PreToolUse entry)
      {
        "matcher": "Bash|Monitor",
        "hooks": [
          {
            "type": "command",
            "command": "set -- \"${FACTORY_ENGINE_STATE:-$HOME/.local/state/software-factory}\"/driven/*; [ -n \"$FACTORY_RUN\" ] || [ -e \"$1\" ] || exit 0; sh \"${CLAUDE_PLUGIN_ROOT}/launch\" sfactory.guard",
            "timeout": 10
          }
        ]
      }
```

The hook's folder is the one `runlog.driven_dir()` returns; a test runs the hook's command against it.

```python
# plugins/factory/sfactory/runlog.py  (beside finish(); imports: contextlib, re)
def driven_dir() -> Path:
    """One file per chat that has an agent step of a session run open, named by the chat's id and holding the run's:
    the guard's hook looks here before it starts any code. Empty when no chat drives a step."""
    return Path(os.environ.get("FACTORY_ENGINE_STATE", "~/.local/state/software-factory")).expanduser() / "driven"


def drive(run_id: str, session: str) -> None:
    """`session` has the run's agent step open now; a run resumed in another chat is that chat's."""
    undrive(run_id)
    if re.fullmatch(r"[\w-]+", session):
        driven_dir().mkdir(parents=True, exist_ok=True)
        (driven_dir() / session).write_text(run_id)


def undrive(run_id: str) -> None:
    """The run's agent step is closed: no chat is held to it."""
    for mark in driven_dir().glob("*"):
        with contextlib.suppress(OSError):
            if mark.read_text() == run_id:
                mark.unlink(missing_ok=True)


def driven(session: str) -> Run | None:
    """The run whose agent step this chat has open, else None (a marker left behind by a closed step counts for nothing)."""
    mark = driven_dir() / session
    if not re.fullmatch(r"[\w-]+", session) or not mark.is_file():
        return None
    run = get(mark.read_text())
    return run if run and not run.ended and run.open_step else None
```

`end()` and `finish()` call `undrive(run_id)` after their commit. In `sdlc.py`, give the `run begin` sub-parser
`--session` with the same default as `run start`'s, and in its handler, after `flow.begin` returned `ok`, call
`runlog.drive(run.id, args.session)` when `args.session` is set.

In `runner.py` remove the `"upgrade": "/factory:upgrade",` entry of `PROMPTS`: outside a flow it could neither prove
nor open anything.

### Failed log and feedback

A failed script command's full output goes to `log.txt` in the step's output folder, so the agent that fixes it can
read it.

```python
# plugins/factory/sfactory/flow.py  (run_action gains `log: Path | None = None`; before the return)
    result = {"name": name, "kind": kind, "code": code, "seconds": round(time.monotonic() - started, 3),
              "blocking": action.get("blocking", True), "tail": output.splitlines()[-TAIL_LINES:]}
    if log is not None and code != 0:
        with contextlib.suppress(OSError):
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(f"$ {name}\n{output}")
            result["log"] = str(log)
    return result
```

`_actions` passes `log=outputs.folder(run.id, step, attempt) / "log.txt"` when `phase == "run"`, else `None`.

```python
# plugins/factory/sfactory/flow.py  (_why's return; and a new _clip used by both `said[:700]` in _reasons)
    said = "\n".join(failed["tail"][-WHY_LINES:]).strip()
    head = f"`{failed['name']}` failed (exit {failed['code']})"
    if failed.get("log"):
        head += f"\nFull output: {failed['log']}"
    return head + (f":\n{said}" if said else "")[:1500]


def _clip(said: str, limit: int = 700) -> str:
    """A step's note as the next agent is told it: the first two lines (what failed, where its full output is) and
    the end, where a test run says what broke."""
    if len(said) <= limit:
        return said
    head = "\n".join(said.splitlines()[:2])[:limit // 2]
    return f"{head}\n…\n{said[-(limit - len(head)):]}"
```

```python
# plugins/factory/sfactory/flow.py  (feedback)
    tests = (", and run the tests you name for what you change (the full suite is a step of the flow),"
             if entry.get("changes_code") else "")
    return "This step runs again. What sent it back:\n" + "\n".join(lines) + merged + (
        f"\nThe work may be done on paper (a ticked checklist): check it against this{tests} before you report it done.")
```

### Skill and text changes (exact meaning)

The sentence each build skill uses: **"Run only the tests you name (the ones the design names for the item, and any
you add or touch); the full suite is a step of the flow, never yours, here or in a subagent."**

| File | Change |
|---|---|
| implement-feature | Re-run section, "Run the gate" paragraph, spec check line, closing, failure and `build.md` conditions: replace every `factory verify` with the sentence / "the named tests pass". Keep `factory spec check`. A test a flow's test step reports as failing: read its `Full output` file and run that test by name |
| quick-change | Both `factory verify` lines become the sentence |
| review-code | After fixes: run the tests that cover each fix, by name. PR block template: "tests run for the fixes: ...", no "`factory verify` passes" box |
| upgrade | Step 4: one PR per run, so all security and safe upgrades together; a breaking one only when there is none of those, and alone. Step 5: on the branch the step began on; bump, `[upgrade] install`, apply code changes, run named tests. Step 6: write `$FACTORY_OUT/pr.md` (what moved, why safe, notes read; "Nothing to upgrade" when nothing), open no PR. Remove `max_prs` from the text. A rerun reads the failed step's `Full output` and fixes, or drops the package and files it. Description, report and "Never" line follow |
| playbook | "Verifying": the flow's test suite and deprecation steps prove the change |
| design-task, review-design | The gate is the flow's: Constraints name no gate run; the last checklist item is "run the tests named in Testing Approach" |
| merge/decide.py, land.py | "... resolve the conflicts, push." (CI runs the checks) |
| CLAUDE.md | Under "Check before you push": "For work by hand. Inside a flow's agent step run only the tests you name; the flow's test steps run these." |

`[upgrade] max_prs` stays accepted in `.factory.toml` (projects set it) and is documented as unused; see Open Questions.

## Constraints & Verification

- Nothing under `engine/engine/workflows` or `engine/engine/activities` changes. The only file of `engine/engine`
  touched is `desk/pages.py`.
- No new step key, no new run variable, no new `.factory.toml` setting.
- One owner of "full run": `suite.py`. No other file lists runners or matches gate commands.
- Standard library only; `factory os check` stays green.
- Script steps, before/after actions and CI are never refused: they do not pass through the agent's hook.
- `.github/workflows/ci.yml`, `doctor.json` and `[verify] commands` are unchanged.
- `.factory/processes/upgrade.json` is a project rule an agent's build step cannot write. The Docs step (`sync-docs`,
  which may edit rules) writes it, with the steps shown above; the build step leaves it.
- Errors: an unreadable run log or config in an ordinary session allows the command; in an unattended run it blocks.
  A failing deprecation command fails its step with the command's name.
- An agent step left open in an abandoned driven run keeps that one chat restricted until `factory sdlc run stop`.
- The build is itself an agent step: it proves this work with the named tests below, not the whole suite.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | Refused forms | `tests/test_suite_rule.py` | unit | `factory verify`, `factory doctor`, `factory step deprecations`, `python3 -m unittest discover -s tests`, `cd engine && ../.venv/bin/python -W default::DeprecationWarning -m unittest discover -s tests -t .`, `timeout -k 5 600 pytest`, `sh -c 'pytest'`, `pytest tests/`, `npm test`, `go test ./...`, a listed `make ci` and `make ci V=1`, `coverage run -m pytest`, `pytest -k 'not slow'`, `pytest tests/test_a.py tests/` |
| 2 | Allowed forms | same | unit | named unittest, `discover -p test_x.py`, `pytest a.py::t`, `factory verify --list`, `factory skillcheck . --strict`, `-m sfactory os check`, `-m mypy engine`, a multi-line `git commit -m` naming pytest, a heredoc containing `pytest`, `factory sdlc run exec R verify` |
| 3 | No asking | same | unit | For every `SKILL.md`, playbook and flow instruction under `plugins/factory`: no backquoted or fenced command is a full run, and "run the project's gate", "run the project's checks" and "run the gate" are absent, except where a line forbids it. The fix texts of `merge/decide.py` and `merge/land.py` ask for no checks |
| 4 | Call routes | `tests/test_suite_flows.py` | integration | A call's `on_fail` reaches the called script step and a failure goes back to the caller's step; a step's own `on_fail` wins; `exits.ok` on a side call goes where it says; the call's description names the step; refusals: another exit word, a called flow ending in an agent step, `on_fail` with no script step |
| 5 | Condition | same | integration | Gate changed nothing: `tests-after-gate.run` never begins and the condition's summary says why. Changed: it runs. After a failed one, a passing `verify` and an unchanged gate: skipped. Inside a flow that calls feature delivery the prefixed `gate` is read. Upgrade with no change ends ok with no test run and no PR |
| 6 | Deprecation step | same | integration | Temporary project: a warning from our file fails, also after `cd sub &&`; a failing command fails; none configured says "Not checked" |
| 7 | Removal | same | integration | On feature delivery, removing `verify`, `recheck` and `tests-after-gate` in one draft publishes one PR (fake `gh`) and the plan left runs no gate; the `recheck` row says by name that the conflict step no longer runs. The same for `verify` and `deprecations` on the upgrade |
| 8 | Failed log | same | integration | A failing command leaves `log.txt`; the re-run's feedback has its path and the output's end |
| 9 | Guard scopes | `tests/test_sfactory.py` | integration | Blocks with `FACTORY_RUN`; blocks for a chat with an open agent step, and for the chat a run was resumed in, not the first; allows another session, an open human step, an ended run, a stale marker, a `must_run` command; the hook's command starts no Python without a marker |
| 10 | Desk remove | `engine/tests/test_flow_desk.py` | integration | A called flow's panel has "Remove from the flow" with the call's id; none in the base scope or for a nested call |

Existing tests this change breaks, which the build updates and runs by name:

| File | What changes |
|---|---|
| `tests/test_callflow.py` | `test_every_library_flow_expands_to_its_own_steps` covers only flows with no call; the "doesn't act on" case uses a flow that acts on a task, called by a project flow |
| `tests/test_delivery_flow.py` (397, 1035), `tests/test_sdlc.py` (99) | Step ids: `verify.run`, `recheck.run`, `gate-changed`, `tests-after-gate.run` |
| `tests/test_sdlc.py` (228, 289, 706) | A lone agent step uses `factory:efficiency` (a lone `factory:upgrade` is now refused); the upgrade template's steps |
| `tests/test_cost.py` (380 to 390) | `runner.run` is given `efficiency` |
| `tests/test_launcher.py` (69) | Asserts the guard's command was among those it ran |
| `tests/test_reentry.py`, `tests/test_script_outcomes.py` | Wording; `recheck.run` |
| `engine/tests/test_api.py` (226), `engine/tests/test_flows_desk.py` (181, 272, 787, 1030) | The upgrade's plan; two more library flows; the flow `twin` gets a later `factory:open-pr` step |
| `engine/tests/test_backlog_engine.py` (90) | Its `skip` adds `gate-changed`, `tests-after-gate` |

Reuse the fixtures of `tests/test_flow.py` and `tests/test_callflow.py`, `tests/isolation.py`, and the fake-`gh`
stand-ins of `tests/test_sfactory.py`.

## Looks

```toml
[[look]]
id = "delivery-flow"
page = "/projects/slavabro%2Fsoftware-factory/flows/feature-delivery"
```

This project sets no `[look] serve`, so the look step records "not taken" and the page stays unverified by a picture.

## Implementation Checklist

1. Extend calls in `plugins/factory/sfactory/callflow.py`.
2. Create `plugins/factory/sdlc/flows/test-suite.json`.
3. Create `plugins/factory/sdlc/flows/deprecation-check.json`.
4. Create `plugins/factory/sdlc/blocks/changed-since.toml`.
5. Create `plugins/factory/sdlc/blocks/deprecations.toml`.
6. Add `simple_commands` to `plugins/factory/sfactory/runenv.py`.
7. Add `check_deprecations` to `plugins/factory/sfactory/upgrade.py`.
8. Add `changed_since_tests`, the removal note, the failed log, the clip and the feedback wording to `plugins/factory/sfactory/flow.py`.
9. Add the two `factory step` actions to `plugins/factory/sfactory/cli.py`.
10. Add `needs_after` and `run begin --session` to `plugins/factory/sfactory/sdlc.py`.
11. Add `drive`, `undrive` and `driven` to `plugins/factory/sfactory/runlog.py`.
12. Create `plugins/factory/sfactory/suite.py`.
13. Extend `plugins/factory/sfactory/guard.py`.
14. Update `plugins/factory/hooks/hooks.json`.
15. Remove the `upgrade` capability in `plugins/factory/sfactory/runner.py`.
16. Change `plugins/factory/sdlc/flows/feature-delivery.json`.
17. Change `plugins/factory/sdlc/flows/quick-change.json`.
18. Extend the `skip` list in `plugins/factory/sdlc/flows/design-to-main.json`.
19. Update `plugins/factory/sdlc/blocks/upgrade.toml`.
20. Replace the steps in `plugins/factory/sdlc/processes/upgrade.json`.
21. Add Move and Remove to the called panel in `engine/engine/desk/pages.py`.
22. Update `plugins/factory/skills/implement-feature/SKILL.md`.
23. Update `plugins/factory/skills/quick-change/SKILL.md`.
24. Update `plugins/factory/skills/review-code/SKILL.md`.
25. Update `plugins/factory/skills/upgrade/SKILL.md`.
26. Update `plugins/factory/skills/upgrade/references/playbook.md`.
27. Update `plugins/factory/skills/design-task/SKILL.md`.
28. Update `plugins/factory/skills/review-design/SKILL.md`.
29. Update the fix text in `plugins/factory/sfactory/merge/decide.py`.
30. Update the fix text in `plugins/factory/sfactory/merge/land.py`.
31. Update `CLAUDE.md`.
32. Document the QA flow, what a call may say and `needs_after` in `docs/factory-sdlc.md`.
33. Remove `factory run upgrade` and describe the upgrade's steps in `docs/factory-toml.md`.
34. Update the upgrade line of `README.md`.
35. Create `tests/test_suite_rule.py` (cases 1 to 3).
36. Create `tests/test_suite_flows.py` (cases 4 to 8).
37. Add case 9 to `tests/test_sfactory.py`, and use `efficiency` for `factory run`.
38. Add case 10 to `engine/tests/test_flow_desk.py`.
39. Update `tests/test_callflow.py`.
40. Update `tests/test_sdlc.py`.
41. Update `tests/test_delivery_flow.py`.
42. Update `tests/test_cost.py`.
43. Update `tests/test_launcher.py`.
44. Update `tests/test_reentry.py`.
45. Update `tests/test_script_outcomes.py`.
46. Update `engine/tests/test_api.py`.
47. Update `engine/tests/test_flows_desk.py`.
48. Update `engine/tests/test_backlog_engine.py`.
49. In the Docs step, write the upgrade's steps into `.factory/processes/upgrade.json`.
50. Run every test module named in Testing Approach, by name, `factory skillcheck . --strict` and `factory sdlc check`; fix what they report (before the Docs step, `sdlc check` reports this repo's old upgrade copy: expected).

## Acceptance Criteria

- [ ] `test-suite.json` is a `quality` flow, and every full-suite run of feature delivery, quick change and upgrade is a call of it (the deprecation run a call of `deprecation-check.json`).
- [ ] Feature delivery and quick change have a condition step and a call after the review gate; an unchanged gate runs no tests and the condition's result says so.
- [ ] On the Desk a called flow can be removed and added, saved as a PR; a removed run happens nowhere else (tests 7 and 10).
- [ ] `git diff main -- engine/engine` shows only `desk/pages.py`.
- [ ] No skill, playbook, flow instruction or factory prompt asks for the full suite.
- [ ] `suite.full_run` refuses the forms of test 1 and allows those of test 2.
- [ ] The refusal holds in an unattended and in a session-driven agent step, and not in an ordinary chat.
- [ ] No new `.factory.toml` setting exists, and CI configuration is unchanged.
- [ ] The feature delivery flow page shows the Full test suite steps and the condition step (look:delivery-flow).

## Open Questions

- [x] A dedicated mechanism or a flow? A flow of the Quality department, called by other flows (the principal's change request).
- [ ] "Not a dedicated test checkbox": read here as no mechanism made only for tests, just a flow that is called. If you meant a tick box you saw on a page or in the design, say which. Recommended: keep this reading, because it matches the rest of the request.
- [x] Change the engine? No. The engine-side pieces of the earlier design are gone: the skip key, the step time limit, stopping a cut-off command, the agent mark. The Desk page file under `engine/` still changes, because a called flow has no Remove button today.
- [ ] Is "Quality" the QA department you meant? Recommended: yes, because the org's Quality holds QA and there is no separate one.
- [ ] One upgrade PR per run instead of grouped PRs? Recommended: yes, because the QA flow tests one checkout and flows cannot repeat steps per branch. Several PRs would need a "for each" in flows, a task of its own. `[upgrade] max_prs` then does nothing; delete it in a later change once no project sets it.
- [ ] May `factory run upgrade` be removed? Recommended: yes, because outside a flow it can neither prove nor open a PR. A cron job that calls it must use the flow.
- [ ] A test step added back on the Desk has no way back to build: a failure stops the run. Recommended: accept it; stopping is safe, and Desk editing of a call's failure route can follow.
- [ ] The doctor's `gate` step (every tier) and a flow made by `factory sdlc init` still use the verify block directly. Recommended: leave them, because they are already visible, removable steps and a call passes no input.
- [ ] A project patch that skips `open-pr`, or other projects' own copies of the upgrade flow, will fail `factory sdlc check` until updated. Recommended: accept it; the message names the step.
- [ ] A project patch that removed `verify` will now get the check after the gate. Recommended: accept it; it is removed the same way.
- [ ] A linter or build listed in `[verify]` under an unknown name (`make build`) is refused too. Recommended: yes, because the list is the project's gate.
- [ ] Only Claude agents are refused (the guard is the plugin's hook). Recommended: accept it, because there is no second client's hook yet.

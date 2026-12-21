# #452: Every full test suite run is its own flow step you can see, add and remove; agents run only the tests they name

**Design:** awaiting review

## Description

Agents run the full test suite inside build, the review gate and the upgrade step, so its cost cannot be seen per flow
and nobody can decide whether it runs. After this change every full run is a visible script step, agent steps are
refused the full suite, and skills and prompts ask only for named tests.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/suite.py` | Create | The one rule for "this command is a full-suite run" |
| 2 | `plugins/factory/sfactory/runenv.py` | Modify | `simple_commands()`: shell text to commands; `_words` built on it |
| 3 | `plugins/factory/sfactory/runner.py` | Modify | Mark a flow's agent step; drop the `upgrade` capability |
| 4 | `plugins/factory/sfactory/guard.py` | Modify | Refuse a full run inside an agent step, unattended or driven |
| 5 | `plugins/factory/hooks/hooks.json` | Modify | Guard also runs in sessions that have a run log; also on `Monitor` |
| 6 | `plugins/factory/sfactory/gate.py` | Modify | `factory verify` refuses inside an agent step (any agent client) |
| 7 | `plugins/factory/sfactory/runlog.py` | Modify | `driven_by(run_id, session)` |
| 8 | `plugins/factory/sfactory/sdlc.py` | Modify | Step key `if_changed`; block key `needs_after`; `run begin` records the session |
| 9 | `plugins/factory/sfactory/flow.py` | Modify | `if_changed` skip; full log of a failed command; feedback wording; removal checks and notes |
| 10 | `plugins/factory/sfactory/upgrade.py` | Modify | `prove()` and `land()` for the upgrade's branches |
| 11 | `plugins/factory/sfactory/cli.py` | Modify | `factory upgrade prove [--deprecations] FILE`, `factory upgrade land FILE` |
| 12 | `plugins/factory/sdlc/blocks/upgrade.toml` | Modify | Prepares branches only; `needs_after` |
| 13 | `plugins/factory/sdlc/blocks/upgrade-verify.toml` | Create | Script block: the gate on each branch |
| 14 | `plugins/factory/sdlc/blocks/upgrade-deprecations.toml` | Create | Script block: the deprecation check on each branch |
| 15 | `plugins/factory/sdlc/blocks/upgrade-open-prs.toml` | Create | Script block: a PR per branch |
| 16 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | Step `reverify`; `sync` instructions |
| 17 | `plugins/factory/sdlc/flows/quick-change.json` | Modify | The same |
| 18 | `plugins/factory/sdlc/processes/upgrade.json` | Modify | Four steps |
| 19 | `.factory/processes/upgrade.json` | Modify | Four steps, keeps `budget_usd` |
| 20 | `engine/engine/desk/pages.py` | Modify | A step's sentence says when `if_changed` skips it |
| 21 | `plugins/factory/skills/implement-feature/SKILL.md` | Modify | Named tests only |
| 22 | `plugins/factory/skills/quick-change/SKILL.md` | Modify | Named tests only |
| 23 | `plugins/factory/skills/review-code/SKILL.md` | Modify | Named tests only, PR block template too |
| 24 | `plugins/factory/skills/upgrade/SKILL.md` | Modify | Prepare branches and `groups.json`; no verify, no PR |
| 25 | `plugins/factory/skills/upgrade/references/playbook.md` | Modify | "Verifying" says the flow's steps prove it |
| 26 | `plugins/factory/skills/design-task/SKILL.md` | Modify | The checklist ends with named tests, not the gate |
| 27 | `plugins/factory/skills/review-design/SKILL.md` | Modify | The same |
| 28 | `plugins/factory/sfactory/merge/decide.py` | Modify | Fix text no longer says "run the project's checks" |
| 29 | `plugins/factory/sfactory/merge/land.py` | Modify | The same |
| 30 | `CLAUDE.md` | Modify | "Check before you push" is for work by hand |
| 31 | `docs/factory-sdlc.md` | Modify | "The full suite is a step"; `if_changed`; `needs_after` |
| 32 | `docs/factory-toml.md` | Modify | `factory run upgrade` removed; the upgrade flow's steps |
| 33 | `README.md` | Modify | The upgrade skill's line |
| 34 | `tests/test_suite_rule.py` | Create | The rule's cases and "no skill or flow asks for the suite" |
| 35 | `tests/test_sfactory.py` | Modify | Guard; `factory run` tests use `efficiency` |
| 36 | `tests/isolation.py` | Modify | Pop `FACTORY_AGENT_STEP` |
| 37 | `tests/test_flow.py` | Modify | `if_changed`, failed log, removal |
| 38 | `tests/test_sdlc.py` | Modify | Step order, upgrade steps, `needs_after`, patch cascade |
| 39 | `tests/test_reentry.py` | Modify | New feedback wording |
| 40 | `tests/test_script_outcomes.py` | Modify | `sync` instructions |
| 41 | `tests/test_upgrade_prove.py` | Create | `prove` and `land` on a temporary repo |

## Technical Design

### The four pieces

```
agent step  --Bash/Monitor--> guard hook --> suite.full_run()  -> refused: "run only the tests you name"
            --factory verify (any client)--> gate.main         -> refused
flow        build -> docs -> verify -> look -> complete -> gate -> reverify (only if gate changed files) -> look-again
upgrade     upgrade (agent) -> upgrade-verify -> deprecations -> open-prs        (script steps, one result each)
```

| Decision | Choice | Rationale |
|---|---|---|
| What is a full run | `factory verify`/`factory doctor`; a known test runner with no test named; a command the project lists in its gate. Type checkers, linters and the factory's own checks are not | `skillcheck` and `os check` are gate commands but not the suite. Raw variants (`-v`, `cd x &&`, `-W`) are caught by the runner rule; `make ci` is caught by the project's own list |
| No new setting | The list comes from `[verify] commands`, `[[verify.tier]]` and `[upgrade] deprecation_check` | Decided on the task |
| Strength | A guard against habit, not a sandbox | A suite inside an unlisted script is not seen; say so in the docs |
| Unattended signal | `FACTORY_AGENT_STEP`, set by `runner.agent_invocation` when `FACTORY_FLOW_RUN` is set | `FACTORY_RUN` also marks script steps |
| Driven signal | The run log: an open run with `executor = session`, this session's id, and an open agent step | No new record. An ordinary chat matches no run |
| Skip after the gate | Generic step key `if_changed: "<step>"`: the step runs only if that step changed files since a step of the same block last passed in this run | A skipped row is visible with its reason. After a loop through build, `verify` passes again, so an unchanged second gate skips |
| Upgrade | The agent prepares one branch per group and writes `groups.json`; script steps prove and open them | Keeps grouped PRs; each full run is a step that can be removed |
| `factory run upgrade` | Removed | It runs outside a flow, so it could neither verify nor open PRs. The flow has the schedule and manual triggers |
| Flow copies with one upgrade step | `needs_after` on the block makes them invalid with a message | Otherwise their branches are silently never landed |

### Code: the rule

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

INSIDE = "FACTORY_AGENT_STEP"  # set in the environment of a flow run's agent step (runner.agent_invocation)
REFUSED = ("the full test suite is a step of the flow, never an agent's: run only the tests you name "
           "(for example `python3 -m unittest tests.test_name`, `pytest tests/test_name.py`)")

CHECKERS = frozenset({"mypy", "ruff", "flake8", "pylint", "pyright", "tsc", "eslint", "prettier", "skillcheck"})
WRAPPERS = frozenset({"timeout", "gtimeout", "nohup", "nice", "env", "time", "command", "exec", "caffeinate",
                      "stdbuf", "xargs"})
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
                    argv = argv[1:]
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
            elif PYTHON.match(name):
                rest = argv[1:]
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
    if _option(args, "-k"):
        return True
    found = _positionals(args, frozenset({"-k", "-m", "-c", "-o", "-p", "-n", "-W", "--rootdir", "--deselect",
                                          "--ignore", "--tb"}))
    return any(_literal(p) and (".py" in p or "::" in p) for p in found)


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
            if args[:1] == ["doctor"] or args[:1] == ["verify"] and not {"--list", "--help", "-h"} & set(args):
                return " ".join(words)
            continue
        if words[0] in CHECKERS:
            continue
        named = _named(words)
        if named is False or words in listed or named is None and any(words[:len(c)] == c for c in listed):
            return " ".join(words)
    return ""
```

### Code: shell splitting

`simple_commands` replaces the body of `_words`. It lexes a whole quoted string that spans lines and skips heredoc
bodies, so a commit message or a written file that says `pytest` is not a command.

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

### Code: marking and refusing

```python
# plugins/factory/sfactory/runner.py  (agent_invocation; import `suite` with the other `from . import`)
    run_env = runenv.with_tools(wcfg, worktree, dict(env))
    if run_env.get("FACTORY_FLOW_RUN"):  # a flow's agent step: it runs named tests only (sfactory/suite.py)
        run_env[suite.INSIDE] = "1"
```

In the same file remove the `"upgrade": "/factory:upgrade",` entry of `PROMPTS`.

```python
# plugins/factory/sfactory/gate.py  (in main(), after `args = ap.parse_args(argv)`; import `from . import lenses, runenv, suite`)
    if os.environ.get(suite.INSIDE) and not args.list:
        out(f"factory verify: refused, {suite.REFUSED}")
        return 2
```

```python
# plugins/factory/sfactory/guard.py  (new imports: from pathlib import Path; from . import suite)
def _root(cwd: str) -> Path:
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd or None, capture_output=True, text=True)
    return Path(top.stdout.strip() or cwd or ".")


def agent_step(event: dict) -> tuple[str, Path] | None:
    """(flow run id, the checkout) when this tool call is made inside an agent step of a flow run, else None: an
    unattended step says so in its environment; a session that drives a run has that run's agent step open."""
    if os.environ.get(suite.INSIDE):
        return os.environ.get("FACTORY_FLOW_RUN", ""), _root(event.get("cwd", ""))
    session = event.get("session_id")
    if os.environ.get("FACTORY_RUN") or not session:
        return None
    from . import config, flow, runlog, sdlc

    for run in runlog.open_runs():
        if run.executor != "session" or run.session != session or (step := run.open_step) is None:
            continue
        project = sdlc.load(config.load(Path(run.root)))
        if any(e["id"] == step.step and e["kind"] == "agent" for e in flow.plan(project, run.process)):
            return run.id, Path(run.root)
    return None


def full_suite(event: dict, command: str) -> str | None:
    """Why an agent step may not run `command`, or None."""
    found = agent_step(event)
    if found is None:
        return None
    from . import config

    run, root = found
    cfg = config.governing(root, run=run)  # the run's rules, not the ones the agent may be editing
    gate = [*cfg.verify, *(c for tier in cfg.verify_tiers for c in tier.commands), *cfg.upgrade.deprecation_check]
    return suite.REFUSED if suite.full_run(command, gate) else None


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
            "command": "[ -n \"$FACTORY_RUN$FACTORY_RUNS_DB\" ] || ls \"${FACTORY_ENGINE_STATE:-$HOME/.local/state/software-factory}\"/runs.v*.db >/dev/null 2>&1 || exit 0; sh \"${CLAUDE_PLUGIN_ROOT}/launch\" sfactory.guard",
            "timeout": 10
          }
        ]
      }
```

```python
# plugins/factory/sfactory/runlog.py  (beside finish(); use the module's connect() and its commit style)
def driven_by(run_id: str, session: str) -> None:
    """The session now driving a session run: a run resumed in another chat is that chat's."""
    con = connect()
    try:
        with con:
            con.execute("UPDATE runs SET session=? WHERE id=? AND executor='session'", (session, run_id))
    finally:
        con.close()
```

In `sdlc.py`, give `rb` (the `begin` sub-parser) `--session` with the same default as `r1`'s, and in the handler call
`runlog.driven_by(run.id, args.session)` before `flow.begin` when `args.session` is set.

### Code: `if_changed`

```python
# plugins/factory/sfactory/flow.py  (above advance())
def unchanged(run: runlog.Run, entry: dict[str, Any], by: dict[str, dict[str, Any]]) -> bool:
    """Whether the step its `if_changed` names has changed no file since a step of this step's block last passed in
    the run: what that block proved still holds. An attempt whose tree could not be read counts as a change."""
    proved = max((s.seq for s in run.steps
                  if s.result == "ok" and (by.get(s.step) or {}).get("block") == entry["block"]), default=0)
    return not any(o["seq"] > proved and o["step"] == entry["if_changed"] and (o["files"] or not o["after"])
                   for o in runlog.outputs(run.id))
```

```python
# plugins/factory/sfactory/flow.py  (_advance, right after the `when` branch)
        if entry.get("if_changed") and unchanged(run, entry, by):
            row = runlog.begin(run.id, target)
            runlog.output_begin(run.id, row.seq, target, row.attempt, "")
            runlog.output_end(run.id, row.seq, after="", head=version(run), commit_sha="", files=[], kept=[],
                              summary=f"Skipped: `{entry['if_changed']}` changed no file", links=[], note="")
            runlog.end(run.id, "skipped")
            run = _reload(run.id)
            continue
```

```python
# plugins/factory/sfactory/flow.py  (plan entry, beside `when`)
    if step.get("if_changed"):
        entry["if_changed"] = step["if_changed"]
```

In `sdlc.py`: add `"if_changed"` to `COMMON_KEYS`; in `_step_problems`, beside the `when` check:

```python
# plugins/factory/sfactory/sdlc.py  (_step_problems)
    if "if_changed" in step and not (isinstance(step["if_changed"], str) and step["if_changed"] in earlier):
        found.append("if_changed: the id of an earlier step (this one runs only when that one changed files)")
```

In `apply_patch`, after the `skips` loop, a step whose reason is gone goes with it:

```python
# plugins/factory/sfactory/sdlc.py  (apply_patch, after the `for step_id in skips` loop)
    gone = {i for i in skips}
    while found := next(((group, i, step) for group in _step_lists(steps) for i, step in enumerate(group)
                         if isinstance(step, dict) and step.get("if_changed") in gone), None):
        group, i, step = found
        del group[i]
        gone.add(step.get("id"))
        if notes is not None:
            notes.append(f"`{step.get('id')}` is left out: patch.skip drops `{step['if_changed']}`, whose changes it checks")
```

A patch that already skips that dependent step must still work (the Desk writes both): the cascade runs after all
`skips`, so it finds nothing left to drop.

In `flow._referrers`, a step also refers to `step` when `s.get("if_changed") == step`, so the Desk refuses to remove
it and names the dependent step.

### Code: `needs_after`

Add `"needs_after"` to `BLOCK_KEYS`, `needs_after: str = ""` to `Block`, and `needs_after=str(raw.get("needs_after", ""))`
in `load_block`. Call `landing_problems` next to `gate_problems` in the process validation.

```python
# plugins/factory/sfactory/sdlc.py  (beside gate_problems)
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

### Code: removal note, failed log, feedback

In `flow.preview`, after the ops loop and the validation, say what a removal takes with it:

```python
# plugins/factory/sfactory/flow.py  (preview, before `return changed, done`)
    if any(isinstance(d.op, Remove) for d in done):
        def left(process: dict[str, Any]) -> set[str]:
            return {str(s.get("id")) for s in sdlc.side_pruned(project, process.get("steps", []))[2]}

        if gone := sorted(left(changed) - left(proc)):
            last = max(i for i, d in enumerate(done) if isinstance(d.op, Remove))
            done[last] = dataclasses.replace(done[last], after=(
                f"{done[last].after}; {', '.join(gone)} also no longer run{'s' if len(gone) == 1 else ''}, "
                "so what was routed there stops the run"))
```

(`import dataclasses` at the top.) Removing `recheck` in feature delivery must yield a note naming `sync`.

Full output of a failed script command goes to `log.txt` in the step's output folder, so it is a kept file of the
step and the next agent can read it.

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

In `feedback()` replace the `gate = ...` line and its use:

```python
# plugins/factory/sfactory/flow.py  (feedback)
    tests = (", and run the tests you name for what you change (the full suite is a step of the flow),"
             if entry.get("changes_code") else "")
    return "This step runs again. What sent it back:\n" + "\n".join(lines) + merged + (
        f"\nThe work may be done on paper (a ticked checklist): check it against this{tests} before you report it done.")
```

In `engine/desk/pages.py`, beside the `when` sentence:

```python
# engine/engine/desk/pages.py  (the step's sentence; append `changed` wherever `when` is appended)
    changed = (f' Only when <code>{e(names.get(entry["if_changed"], entry["if_changed"]))}</code> changed files since '
               'this check last passed; else it is skipped.' if entry.get("if_changed") else "")
```

### Flows and blocks

```json
// plugins/factory/sdlc/flows/feature-delivery.json  and  quick-change.json  (new step directly after "gate")
    {
      "id": "reverify",
      "block": "factory:verify",
      "description": "The project's gate on what the review gate changed",
      "if_changed": "gate",
      "on_fail": {
        "back_to": "build",
        "retries": 2
      }
    },
```

In both `sync` instructions replace "change nothing else: fix no other finding, tick nothing, and do not run
`factory verify` (the next step, recheck, runs the project's gate on the merged tree). This overrides" with "change
nothing else: fix no other finding and tick nothing (the next step, recheck, proves the merged tree). This overrides".

```toml
# plugins/factory/sdlc/blocks/upgrade.toml
kind = "agent"
name = "Upgrade agent"
does = "Reads every release note between our version and the latest, changes the code for breaking changes and deprecations, and prepares one branch per group for the next steps to prove and open; risky moves become tasks."
skill = "upgrade"
changes_code = true
runs_in = ["engine", "session"]
needs_after = "factory:upgrade-open-prs"
[defaults]
model = "sonnet"
budget_minutes = 90
makes = ["groups.json"]
```

If `makes` is refused as a block default (`_not_a_default`), put `"makes": ["groups.json"]` on the step in both
upgrade flow files instead.

```toml
# plugins/factory/sdlc/blocks/upgrade-verify.toml
kind = "script"
name = "Prove each upgrade branch"
does = "Installs each upgrade branch's versions and runs the project's gate on it; fails when any branch fails."
run = ["factory upgrade prove \"$FACTORY_IN_GROUPS\""]
runs_in = ["session", "engine"]
needs = ["verify"]
takes = ["groups"]
```

```toml
# plugins/factory/sdlc/blocks/upgrade-deprecations.toml
kind = "script"
name = "Check deprecations"
does = "Runs [upgrade] deprecation_check on each upgrade branch; fails on a deprecation raised from our code."
run = ["factory upgrade prove --deprecations \"$FACTORY_IN_GROUPS\""]
runs_in = ["session", "engine"]
takes = ["groups"]
```

```toml
# plugins/factory/sdlc/blocks/upgrade-open-prs.toml
kind = "script"
name = "Open the upgrade PRs"
does = "Pushes each upgrade branch and opens its PR, or updates the one already open. Never merges."
run = ["factory upgrade land \"$FACTORY_IN_GROUPS\""]
runs_in = ["session", "engine"]
takes = ["groups"]
```

```json
// plugins/factory/sdlc/processes/upgrade.json  ("steps"; .factory/processes/upgrade.json gets the same)
  "steps": [
    {"id": "upgrade", "block": "factory:upgrade", "stage": "Upgrade"},
    {"id": "upgrade-verify", "block": "factory:upgrade-verify", "description": "The project's gate on each branch",
     "inputs": {"groups": {"from": "upgrade", "file": "groups.json"}}, "on_fail": {"back_to": "upgrade", "retries": 2}},
    {"id": "deprecations", "block": "factory:upgrade-deprecations", "description": "No deprecations from our code",
     "inputs": {"groups": {"from": "upgrade", "file": "groups.json"}}, "on_fail": {"back_to": "upgrade", "retries": 1}},
    {"id": "open-prs", "block": "factory:upgrade-open-prs", "description": "Open a PR per branch",
     "stage": "Land", "inputs": {"groups": {"from": "upgrade", "file": "groups.json"}}}
  ]
```

### Code: proving and landing upgrade branches

```python
# plugins/factory/sfactory/upgrade.py  (add; imports: json, os, subprocess, time, tempfile, Callable,
# and `from . import deprecations, gate, runenv`)
def groups(path: Path) -> list[dict[str, str]]:
    """groups.json: [{"branch", "title", "body"}], one per PR the upgrade prepared."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise ValueError(f"cannot read the upgrade's groups at {path}: {e}") from None
    if not isinstance(data, list) or not all(
            isinstance(g, dict) and all(isinstance(g.get(k), str) and g[k].strip() for k in ("branch", "title", "body"))
            and g["branch"].startswith("factory/") for g in data):
        raise ValueError(f"{path}: a list of {{branch (factory/...), title, body}}")
    return data


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if done.returncode:
        raise ValueError(f"git {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout.strip()


def _summary(said: str, links: list[dict[str, str]] | None = None) -> None:
    if result := os.environ.get("FACTORY_RESULT"):
        Path(result).write_text(json.dumps({"summary": said, "links": links or []}))


def _prove_one(cfg: Config, warnings: bool, out: Callable[[str], None]) -> str:
    """The checked-out branch: "" when it passes, else what failed."""
    env = runenv.with_tools(cfg, cfg.root, dict(os.environ))
    checks = cfg.upgrade.deprecation_check if warnings else gate.commands(cfg, gate.changed(cfg, cfg.default_branch))
    ours: list[str] = []
    for line in [*cfg.upgrade.install, *checks]:
        out(f"$ {line}")
        done = subprocess.run(line, shell=True, cwd=cfg.root, env=env, capture_output=True, text=True)
        said = done.stdout + done.stderr
        out(said)
        if done.returncode:
            return f"`{line}` failed"
        if warnings and line in checks:
            ours += [f"{d.file}:{d.line}" for d in deprecations.parse(said, cfg.root) if d.kind == "ours"]
    return f"deprecations in our code: {', '.join(dict.fromkeys(ours))}" if ours else ""


def prove(cfg: Config, todo: list[dict[str, str]], warnings: bool, out: Callable[[str], None] = print) -> int:
    """Each branch checked out, installed and checked; every branch is tried; the checkout is put back."""
    start = _git(cfg.root, "rev-parse", "--abbrev-ref", "HEAD")
    said: list[str] = []
    failed = 0
    try:
        for group in todo:
            _git(cfg.root, "checkout", "--quiet", group["branch"])
            began = time.monotonic()
            why = _prove_one(cfg, warnings, out)
            failed += bool(why)
            said.append(f"{group['branch']}: {why or 'passes'} ({time.monotonic() - began:.0f} s)")
    finally:
        _git(cfg.root, "checkout", "--quiet", start)
    summary = "; ".join(said) or "no upgrade branch to check"
    out(summary)
    _summary(summary)
    return 1 if failed else 0


def land(cfg: Config, todo: list[dict[str, str]], out: Callable[[str], None] = print) -> int:
    """A PR per branch through `factory step open-pr`, which updates one already open."""
    links: list[dict[str, str]] = []
    with tempfile.TemporaryDirectory(prefix="factory-upgrade-") as tmp:
        for n, group in enumerate(todo):
            body = Path(tmp) / f"body-{n}.md"
            body.write_text(group["body"])
            env = {k: v for k, v in os.environ.items() if k != "FACTORY_RESULT"}  # the step's result is written here
            done = subprocess.run(["factory", "step", "open-pr", "--branch", group["branch"], "--title",
                                   group["title"], "--body-file", str(body)], cwd=cfg.root, env=env,
                                  capture_output=True, text=True)
            out(done.stdout + done.stderr)
            if done.returncode:
                return done.returncode
            if url := next((w for w in done.stdout.split() if w.startswith("https://")), ""):
                links.append({"label": group["title"], "url": url})
    _summary(f"{len(links)} upgrade PR(s)" if todo else "nothing to upgrade", links)
    return 0
```

`Config` and `Path` are already imported or imported from `.config` / `pathlib`. In `cli.py` add beside `deprecations`:

```python
# plugins/factory/sfactory/cli.py  (parsers, after `dp`)
    pv = up.add_parser("prove", help="run the gate (or the deprecation check) on each prepared upgrade branch")
    pv.add_argument("file", type=Path)
    pv.add_argument("--deprecations", action="store_true")
    up.add_parser("land", help="open a PR per prepared upgrade branch").add_argument("file", type=Path)
```

```python
# plugins/factory/sfactory/cli.py  (dispatch, beside `upgrade deprecations`)
    if args.cmd == "upgrade" and args.action in ("prove", "land"):
        try:
            todo = upgrade.groups(args.file)
            return upgrade.prove(cfg, todo, args.deprecations) if args.action == "prove" else upgrade.land(cfg, todo)
        except ValueError as e:
            print(f"factory upgrade: {e}", file=sys.stderr)
            return 1
```

### Skill and text changes (exact meaning)

The one sentence each build skill uses: **"Run only the tests you name (the ones the design names for the item, and
any you add or touch); the full suite is a step of the flow, never yours, here or in a subagent."**

| File | Change |
|---|---|
| implement-feature | Re-run section, "Run the gate" paragraph, spec check line, closing, failure and `build.md` conditions: replace every `factory verify` with the sentence / "the named tests pass". Keep `factory spec check`. The box-refusal paragraph keeps its rule, applied to named tests. A test the flow's verify step reports as failing: read its `Full output` file, run that test by name |
| quick-change | Both `factory verify` lines become the sentence |
| review-code | After fixes: run the tests that cover each fix, by name. PR block template: "tests run for the fixes: ...", no "`factory verify` passes" box |
| upgrade | Step 5: bump, install, apply code changes, run named tests for the code changed, commit on `$FACTORY_BRANCH-<group>` (no `FACTORY_BRANCH`: `factory/upgrade-YYYYMMDD-<group>`). Step 6: write `$FACTORY_OUT/groups.json` (`[{"branch","title","body"}]`, `[]` when nothing), switch back to the branch the step began on, do not open PRs. The task-files branch is a group too. A rerun reads the failed step's `Full output`, fixes on the group's branch, or drops the group and files it. Report lists branches, not PR links. Description and "Never" line follow |
| playbook | "Verifying": the flow's `upgrade-verify` and `deprecations` steps run the gate and the check |
| design-task, review-design | The gate is the flow's: Constraints name no gate run; the last checklist item is "run the tests named in Testing Approach" |
| merge/decide.py, land.py | "... resolve the conflicts, push." (CI runs the checks) |
| CLAUDE.md | Under "Check before you push": "For work by hand. Inside a flow's agent step run only the tests you name; the flow's verify step runs these." |

## Constraints & Verification

- One owner of "full run": `suite.py`. No other file lists runners or matches gate commands.
- Standard library only; `factory os check` stays green.
- Do not add a quick-check setting, a `[verify]` key or an environment escape hatch.
- `factory verify --list` stays allowed everywhere. Script steps, before/after actions and CI are never refused (they
  do not pass through the hook, and do not carry `FACTORY_AGENT_STEP`).
- `.github/workflows/ci.yml`, `doctor.json` and `[verify] commands` are unchanged.
- Errors: unreadable run log or config in an ordinary session allows the command silently; in an unattended run it
  blocks. A malformed `groups.json` fails the script step with the message of `upgrade.groups`. A checkout that fails
  (dirty tree) fails the step and names git's error.
- An agent step left open in an abandoned driven run keeps that one chat restricted until `factory sdlc run stop`.
  Say this in the docs.
- The build itself is an agent step: it proves this work with the named tests below, not the whole suite.
- The gate that must pass is the project's (`factory verify --list` shows it); the flow's `verify` step runs it.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | Refused forms | `tests/test_suite_rule.py` | unit | `factory verify`, `factory doctor`, `python3 -m unittest discover -s tests`, `cd engine && ../.venv/bin/python -W default::DeprecationWarning -m unittest discover -s tests -t .`, `timeout 600 pytest`, `sh -c 'pytest'`, `pytest tests/`, `npm test`, `go test ./...`, a listed `make ci` and `make ci V=1` |
| 2 | Allowed forms | same | unit | named unittest, `discover -p test_x.py`, `pytest a.py::t`, `factory verify --list`, `factory skillcheck . --strict`, `-m sfactory os check`, `-m mypy engine`, `git commit -m` with a multi-line message naming pytest, a heredoc containing `pytest`, `factory sdlc run exec R verify` |
| 3 | No asking | same | unit | No `SKILL.md`, playbook or flow JSON under `plugins/factory` contains `factory verify` except as `factory verify --list` |
| 4 | Guard scopes | `tests/test_sfactory.py` | integration | Blocks with `FACTORY_AGENT_STEP`; blocks for a session with an open agent step; allows another session id, an open human step, an ended run; unreadable log allows outside a run |
| 5 | `factory verify` refusal | `tests/test_suite_rule.py` | unit | `gate.main` returns 2 with the variable; `--list` works |
| 6 | Agent mark | `tests/test_sfactory.py` | unit | `agent_invocation` sets the variable only with `FACTORY_FLOW_RUN` |
| 7 | `if_changed` | `tests/test_flow.py` | integration | Unchanged gate: `reverify` skipped with summary. Changed: runs. After a failed `reverify`, a passing `verify` and an unchanged gate: skipped |
| 8 | Failed log | `tests/test_flow.py` | integration | A failing command leaves `log.txt`; the re-run's feedback has its path and the output's end |
| 9 | Removal | `tests/test_flow.py` | integration | Removing `verify`/`reverify`: the run executes no gate at that point; removing `recheck` notes `sync`; removing `gate` is refused |
| 10 | Flow shape | `tests/test_sdlc.py` | unit | Order `gate`, `reverify`, `look-again`; a patch skipping `gate` drops `reverify`; upgrade without `open-prs` is invalid |
| 11 | Prove and land | `tests/test_upgrade_prove.py` | integration | Temporary repo, two branches, gate `true`/`false`: every branch tried, checkout restored, summary; a deprecation line from our file fails; `land` with a fake `factory` on PATH; bad `groups.json` |

Reuse the fixtures of `tests/test_flow.py` (project and run builders), `tests/isolation.py`, and the fake-`gh`/PATH
stand-ins of `tests/test_sfactory.py`.

## Looks

```toml
[[look]]
id = "delivery-flow"
page = "/projects/slavabro%2Fsoftware-factory/flows/feature-delivery"
```

This project sets no `[look] serve`, so the look step records "not taken" and the page sentence stays unverified by a
picture.

## Implementation Checklist

1. Add `simple_commands` to `plugins/factory/sfactory/runenv.py` and rebuild `_words` on it.
2. Create `plugins/factory/sfactory/suite.py`.
3. Create `tests/test_suite_rule.py` with cases 1, 2 and 5; pop `FACTORY_AGENT_STEP` in `tests/isolation.py`.
4. Refuse in `plugins/factory/sfactory/gate.py`.
5. Set the mark and remove the `upgrade` capability in `plugins/factory/sfactory/runner.py`.
6. Add `driven_by` to `plugins/factory/sfactory/runlog.py`.
7. Extend `plugins/factory/sfactory/guard.py`.
8. Update `plugins/factory/hooks/hooks.json`.
9. Add `if_changed`, `needs_after`, the patch cascade and `run begin --session` to `plugins/factory/sfactory/sdlc.py`.
10. Add the skip, log, clip, feedback, referrer and removal note to `plugins/factory/sfactory/flow.py`.
11. Add `reverify` and the `sync` wording to `plugins/factory/sdlc/flows/feature-delivery.json`.
12. Do the same in `plugins/factory/sdlc/flows/quick-change.json`.
13. Add `prove` and `land` to `plugins/factory/sfactory/upgrade.py`.
14. Add the two commands to `plugins/factory/sfactory/cli.py`.
15. Update `plugins/factory/sdlc/blocks/upgrade.toml`.
16. Create `plugins/factory/sdlc/blocks/upgrade-verify.toml`.
17. Create `plugins/factory/sdlc/blocks/upgrade-deprecations.toml`.
18. Create `plugins/factory/sdlc/blocks/upgrade-open-prs.toml`.
19. Replace the steps in `plugins/factory/sdlc/processes/upgrade.json`.
20. Replace the steps in `.factory/processes/upgrade.json`, keeping `budget_usd`.
21. Add the `if_changed` sentence to `engine/engine/desk/pages.py`.
22. Update `plugins/factory/skills/implement-feature/SKILL.md`.
23. Update `plugins/factory/skills/quick-change/SKILL.md`.
24. Update `plugins/factory/skills/review-code/SKILL.md`.
25. Rewrite steps 5 to 7 of `plugins/factory/skills/upgrade/SKILL.md`.
26. Update `plugins/factory/skills/upgrade/references/playbook.md`.
27. Update `plugins/factory/skills/design-task/SKILL.md`.
28. Update `plugins/factory/skills/review-design/SKILL.md`.
29. Update the fix text in `plugins/factory/sfactory/merge/decide.py`.
30. Update the fix text in `plugins/factory/sfactory/merge/land.py`.
31. Update `CLAUDE.md`.
32. Document the rule, `if_changed` and `needs_after` in `docs/factory-sdlc.md`.
33. Remove `factory run upgrade` and describe the four steps in `docs/factory-toml.md`.
34. Update the upgrade line of `README.md`.
35. Update `tests/test_sfactory.py` (cases 4, 6; `efficiency` in place of `upgrade` for `factory run`).
36. Add cases 7 to 9 to `tests/test_flow.py`.
37. Add case 10 to `tests/test_sdlc.py`.
38. Update the wording constants in `tests/test_reentry.py`.
39. Update the `sync` assertions in `tests/test_script_outcomes.py`.
40. Create `tests/test_upgrade_prove.py`.
41. Run the tests named in Testing Approach by name, `factory skillcheck . --strict` and `factory sdlc check`; fix what they report.

## Acceptance Criteria

- [ ] `feature-delivery.json` and `quick-change.json` have `reverify` after `gate`; it shows as a step with result and time, or as skipped with its reason.
- [ ] The upgrade flow's gate run and deprecation run are the steps `upgrade-verify` and `deprecations`, each with a result, a time and a per-branch summary.
- [ ] The Desk's existing draft removes `verify`, `reverify`, `recheck`, `upgrade-verify` and `deprecations` and publishes one PR; a removed step's run happens nowhere else.
- [ ] Removing `recheck` says on the draft that `sync` no longer runs.
- [ ] No skill, playbook, flow instruction or factory prompt asks for the full suite (test 3 and the re-entry wording).
- [ ] `suite.full_run` refuses the forms of test 1 and allows those of test 2.
- [ ] The refusal holds in an unattended flow step and in a session-driven agent step, and not in an ordinary chat (test 4).
- [ ] No new `.factory.toml` setting exists.
- [ ] CI configuration is unchanged.
- [ ] The feature delivery flow page says when `reverify` is skipped (look:delivery-flow).

## Open Questions

- [ ] The design touches about 40 files. Split it? Recommended: build it as one, because the three parts are only safe together (refusing the suite without `reverify` leaves the gate's fixes to CI alone). If split anyway: (1) `reverify` with `if_changed`, (2) upgrade steps, (3) the refusal and the skill texts, in that order.
- [ ] May `factory run upgrade` be removed? Recommended: yes, because outside a flow it can neither prove nor open PRs, and the flow has a schedule and a manual trigger. A cron job that calls it must use the flow instead.
- [ ] Should a linter or build listed in `[verify]` under an unknown name (`npm run lint`, `make build`) be refused too? Recommended: yes, as designed: the list is the project's gate and the factory cannot know which entry runs tests. Known checkers stay allowed.
- [ ] Other projects with their own copy of the upgrade flow will fail `factory sdlc check` until they take the new steps. Recommended: accept it; the message says what to do, and silently unopened PRs would be worse.
- [ ] A project patch that removed `verify` will now get `reverify`. Recommended: accept it; it is its own visible step and can be removed the same way.
- [ ] The refusal relies on the Claude plugin's hook; another agent client gets only the `factory verify` refusal. Recommended: accept it here, because the factory has no second client's hooks yet.
- [ ] `fleet` tells PR agents to "re-run the standalone tests". Recommended: leave it, because those are chats (#453), not flow steps.

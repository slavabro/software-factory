# #452: Every full test suite run is its own flow step you can see, add and remove; agents run only the tests they name

**Design:** reviewed

## Description

Agents run the full test suite inside build, the review gate and the upgrade step, so its cost cannot be seen per flow
and nobody can decide whether it runs. After this change every full run is a visible script step, agent steps are
refused the full suite, and skills and prompts ask only for named tests.

## Files to Create/Modify

| # | File | Action | Description |
|---|---|---|---|
| 1 | `plugins/factory/sfactory/suite.py` | Create | The one rule for "this command is a full-suite run" |
| 2 | `plugins/factory/sfactory/runenv.py` | Modify | `simple_commands()`: shell text to commands; `_words` built on it |
| 3 | `plugins/factory/sfactory/runner.py` | Modify | Drop the `upgrade` capability |
| 4 | `engine/engine/process.py` | Modify | `StepProcesses`: a script step's process group, recorded and stopped |
| 5 | `engine/engine/activities/flows.py` | Modify | `flow_exec` heartbeats and stops its command on a cancel |
| 6 | `engine/engine/workflows/flow.py` | Modify | A heartbeat timeout on `flow_exec` |
| 7 | `engine/engine/activities/agent.py` | Modify | Mark a flow's agent step in its environment |
| 8 | `plugins/factory/sfactory/guard.py` | Modify | Refuse a full run inside an agent step, unattended or driven |
| 9 | `plugins/factory/hooks/hooks.json` | Modify | Guard also runs while a chat has an agent step open; also on `Monitor` |
| 10 | `plugins/factory/sfactory/gate.py` | Modify | `factory verify` refuses inside an agent step (any agent client) |
| 11 | `plugins/factory/sfactory/runlog.py` | Modify | `drive()` and `driven()`: which chat has a run's agent step open |
| 12 | `plugins/factory/sfactory/sdlc.py` | Modify | Step key `if_changed`; block keys `needs_after`, `timeout_minutes`; `run begin` records the driving chat |
| 13 | `plugins/factory/sfactory/callflow.py` | Modify | A called flow's `if_changed` gets the call's prefix |
| 14 | `plugins/factory/sfactory/flow.py` | Modify | `if_changed` skip; step time limit that stops the whole process group; full log of a failed command; feedback wording; removal checks and notes |
| 15 | `plugins/factory/sfactory/upgrade.py` | Modify | `prove()` and `land()` for the upgrade's branches |
| 16 | `plugins/factory/sfactory/cli.py` | Modify | `factory step upgrade-prove [--deprecations]`, `factory step upgrade-land` |
| 17 | `plugins/factory/sdlc/blocks/upgrade.toml` | Modify | Prepares branches only; `needs_after` |
| 18 | `plugins/factory/sdlc/blocks/upgrade-verify.toml` | Create | Script block: the gate on each branch |
| 19 | `plugins/factory/sdlc/blocks/upgrade-deprecations.toml` | Create | Script block: the deprecation check on each branch |
| 20 | `plugins/factory/sdlc/blocks/upgrade-open-prs.toml` | Create | Script block: a PR per branch |
| 21 | `plugins/factory/sdlc/flows/feature-delivery.json` | Modify | Step `reverify`; `sync` instructions |
| 22 | `plugins/factory/sdlc/flows/quick-change.json` | Modify | The same |
| 23 | `plugins/factory/sdlc/processes/upgrade.json` | Modify | Four steps |
| 24 | `.factory/processes/upgrade.json` | Modify | Four steps, keeps `budget_usd` |
| 25 | `engine/engine/desk/pages.py` | Modify | A step's sentence says when `if_changed` skips it; a summary keeps its lines |
| 26 | `plugins/factory/skills/implement-feature/SKILL.md` | Modify | Named tests only |
| 27 | `plugins/factory/skills/quick-change/SKILL.md` | Modify | Named tests only |
| 28 | `plugins/factory/skills/review-code/SKILL.md` | Modify | Named tests only, PR block template too |
| 29 | `plugins/factory/skills/upgrade/SKILL.md` | Modify | Prepare branches and `groups.json`; no verify, no PR |
| 30 | `plugins/factory/skills/upgrade/references/playbook.md` | Modify | "Verifying" says the flow's steps prove it |
| 31 | `plugins/factory/skills/design-task/SKILL.md` | Modify | The checklist ends with named tests, not the gate |
| 32 | `plugins/factory/skills/review-design/SKILL.md` | Modify | The same |
| 33 | `plugins/factory/sfactory/merge/decide.py` | Modify | Fix text no longer says "run the project's checks" |
| 34 | `plugins/factory/sfactory/merge/land.py` | Modify | The same |
| 35 | `CLAUDE.md` | Modify | "Check before you push" is for work by hand |
| 36 | `docs/factory-sdlc.md` | Modify | "The full suite is a step"; `if_changed`; `needs_after`; `timeout_minutes` |
| 37 | `docs/factory-toml.md` | Modify | `factory run upgrade` removed; the upgrade flow's steps |
| 38 | `README.md` | Modify | The upgrade skill's line |
| 39 | `tests/test_suite_rule.py` | Create | The rule's cases and "no skill or flow asks for the suite" |
| 40 | `tests/test_sfactory.py` | Modify | Guard; `factory run` tests use `efficiency` |
| 41 | `tests/isolation.py` | Modify | Pop `FACTORY_AGENT_STEP` |
| 42 | `tests/test_flow.py` | Modify | `if_changed`, failed log, time limit, removal |
| 43 | `engine/tests/test_activities.py` | Modify | The agent's environment has the mark |
| 44 | `engine/tests/test_flow_engine.py` | Modify | A script step cut off and tried again |
| 45 | `engine/tests/test_production_flows.py` | Modify | `flow_exec` through `ActivityEnvironment` |
| 46 | `engine/tests/test_flow_desk.py` | Modify | The `if_changed` sentence and a summary's lines |
| 47 | `tests/test_sdlc.py` | Modify | Step order, upgrade steps, `needs_after`, patch cascade, a flow that calls feature delivery |
| 48 | `tests/test_delivery_flow.py` | Modify | `reverify` in the step ids |
| 49 | `tests/test_cost.py` | Modify | `efficiency` for `factory run` |
| 50 | `tests/test_launcher.py` | Modify | The guard's hook is among the commands checked |
| 51 | `engine/tests/__init__.py` | Modify | Pop `FACTORY_AGENT_STEP` |
| 52 | `engine/tests/test_api.py` | Modify | The upgrade's four steps |
| 53 | `engine/tests/test_flows_desk.py` | Modify | The upgrade's four steps |
| 54 | `tests/test_reentry.py` | Modify | New feedback wording |
| 55 | `tests/test_script_outcomes.py` | Modify | `sync` instructions |
| 56 | `tests/test_upgrade_prove.py` | Create | `prove` and `land` on a temporary repo |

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
| Unattended signal | `FACTORY_AGENT_STEP`, set by the engine's agent activity | `FACTORY_RUN` also marks script steps. `runner.agent_invocation` also starts the sandbox probe, which may run a test runner, so it is not marked there |
| Driven signal | A marker file per chat, kept by the run log only while that chat has an agent step open | The hook tests for a marker before it starts Python, so other chats pay nothing. `runs.session` stays as it is: it is also the key of the run's spend |
| Skip after the gate | Generic step key `if_changed: "<step>"`: the step runs only if that step changed files since a step of the same block last passed in this run | A skipped row is visible with its reason. After a loop through build, `verify` passes again, so an unchanged second gate skips |
| Upgrade | The agent prepares one branch per group and writes `groups.json`; script steps prove and open them | Keeps grouped PRs; each full run is a step that can be removed |
| Rules that judge the upgrade | `factory step ...` commands, which read the run's pinned `.factory.toml` | The agent's own edit of the gate cannot loosen the gate that judges it |
| Time | `upgrade-prove` shares its minutes out over the branches and stops a branch at its share; the block's `timeout_minutes` lies above it, below the engine's 2 hours for a script step | One slow branch cannot take the others' time |
| A step cut off | The engine records each command's process group, stops it on a cancel, and stops what is left before a second try; the step heartbeats | Two tries in one worktree could pass a branch on another branch's code |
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

INSIDE = "FACTORY_AGENT_STEP"  # set in the environment of a flow run's agent step (engine/activities/agent.py)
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
# engine/engine/activities/agent.py  (run_agent_session, resolve(); import `suite` from sfactory)
        env = {**run_env(cfg, inp.paths, worktree.name), suite.INSIDE: "1"}  # it runs named tests only (sfactory/suite.py)
```

and pass `env` to `runner.agent_invocation` in place of the `run_env(...)` call.

In `runner.py` remove the `"upgrade": "/factory:upgrade",` entry of `PROMPTS`.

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
    unattended step says so in its environment; a chat that drives a run has that run's agent step open."""
    if os.environ.get(suite.INSIDE):
        return os.environ.get("FACTORY_FLOW_RUN", ""), _root(event.get("cwd", ""))
    if os.environ.get("FACTORY_RUN"):
        return None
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
    gate = [*cfg.verify, *(c for tier in cfg.verify_tiers for c in tier.commands), *cfg.upgrade.deprecation_check]
    if not suite.full_run(command, gate):
        return None
    if os.environ.get(suite.INSIDE):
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

The hook's folder is the one `runlog.driven_dir()` returns; a test runs the hook's command against it, so the two
cannot drift.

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

`end()` and `finish()` call `undrive(run_id)` after their commit.

In `sdlc.py`, give `rb` (the `begin` sub-parser) `--session` with the same default as `r1`'s, and in the handler, after
`flow.begin` returned `ok`, call `runlog.drive(run.id, args.session)` when `args.session` is set. `flow.begin` opens
agent steps only, so no other step is ever marked.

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
                              summary=f"Skipped: {by[entry['if_changed']]['name']} changed no files since this check last passed",
                              links=[], note="")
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

A flow that calls this one puts a prefix before its step ids, so the reference is rewritten with the others:

```python
# plugins/factory/sfactory/callflow.py  (_rewrite, after the `requires` lines)
    if isinstance(step.get("if_changed"), str):
        step["if_changed"] = to(step["if_changed"])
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

Removing a step that an `if_changed` names is refused in the Desk's draft, in its own words (it leads nowhere, so
"leads back to" would be false):

```python
# plugins/factory/sfactory/flow.py  (_structure, first lines of the `Remove` branch)
        if checks := [s for s in sdlc._all_steps(process) if s.get("if_changed") == op.step]:
            raise FlowError(f"{', '.join(name_of(s) for s in checks)} only checks what {name_of(_find(process, op.step))} "
                            "changed: remove it first")
```

A draft that removes `reverify` and then `gate` passes both checks.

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

### Code: a script step's time limit, and a step cut off

Add `"timeout_minutes"` to `BLOCK_KEYS` and `timeout_minutes: int = 60` to `Block` (script blocks only, 1 to 110: the
engine gives a script step 2 hours, `COMMANDS` in `engine/engine/workflows/flow.py`), and carry it in the plan entry.
It is one deadline for the step: `flow.execute` takes the end time once, and `_actions` gives each command the time
that is left. `COMMAND_TIMEOUT` goes.

A command that runs out of time is stopped with everything it started, not only its shell. `run_action` and
`upgrade.prove` share one function for it:

```python
# plugins/factory/sfactory/flow.py  (above run_action, which calls it in place of its subprocess.run)
TIMED_OUT = 124


class Processes(Protocol):
    """Who keeps track of the process groups a script step starts, so that a try cut off leaves none running
    (engine/process.py, StepProcesses). A chat's run has none."""
    stopped: bool  # the step is being stopped: what its commands say now is not their result

    def clear(self) -> None: ...  # stop what a cut-off try left running
    def started(self, pid: int) -> None: ...


def run_command(argv: list[str], root: Path, env: dict[str, str], timeout: float, processes: Processes | None = None,
                grace: float | None = None) -> tuple[int, str]:
    """(exit code, output) of a command in a process group of its own; at `timeout` seconds the whole group is stopped,
    KILL following TERM after `grace` seconds (runner.stop_group's default when None)."""
    from . import runner

    try:
        proc = subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, start_new_session=True)
    except OSError as e:
        return 127, f"could not run: {e.strerror or e}"
    if processes is not None:
        processes.started(proc.pid)
    try:
        said = proc.communicate(timeout=timeout)[0]
        return proc.returncode, said
    except subprocess.TimeoutExpired:
        runner.stop_group(proc, grace)
        return TIMED_OUT, f"{proc.communicate()[0]}\ntimed out after {timeout:.0f} s"
    except BaseException:  # a signal in a process of its own (upgrade-prove, a chat's CLI); the engine's thread gets none
        runner.stop_group(proc, grace)
        raise
```

A group of its own outlives a worker that dies, so the engine records it the way it records an agent, and a second try
never runs beside the first:

- `flow.execute` takes `processes: Processes | None = None` and hands it down to `run_command`. Holding the step's lock
  (`_one`) and finding the attempt not ended, it calls `processes.clear()` before anything runs: with the lock free,
  whatever still runs is an orphan.
- After the commands, `_execute` raises `FlowError("the step was stopped")` when `processes.stopped`: nothing is
  recorded, the step stays open, and the next try runs it again. A stopped gate is never read as a failed one.

```python
# engine/engine/process.py  (after kill_stale; the worktree's one pidfile, as an agent and a script step never run together)
class StepProcesses:
    """The process group of a script step's running command (sfactory/flow.py, Processes)."""

    def __init__(self, worktree: Path) -> None:
        self.worktree, self.stopped = worktree, False

    def clear(self) -> None:
        kill_stale(self.worktree)

    def started(self, pid: int) -> None:
        write_pidfile(self.worktree, pid)
        if self.stopped:  # stopped between two commands
            kill_stale(self.worktree)

    def stop(self) -> None:
        self.stopped = True
        kill_stale(self.worktree)
```

`prepare_worktree` and `remove_worktree` already call `kill_stale`, so they stop a script step's group too.

```python
# engine/engine/activities/flows.py  (flow_exec, in place of `done = await asyncio.to_thread(go)`; `go` passes `processes`)
        run = await asyncio.to_thread(runlog.get, inp.run_id)
        # its own worktree; a run with none works in the project's checkout, which others share: the run's own folder
        own = run is not None and run.root.startswith("/") and Path(run.root) != Path(inp.ref.repo)
        processes = process.StepProcesses(Path(run.root) if own else outputs.root() / inp.run_id)
        task = asyncio.ensure_future(asyncio.to_thread(go))
        try:
            while not task.done():
                activity.heartbeat()
                await asyncio.wait({task}, timeout=HEARTBEAT_EVERY)
        except asyncio.CancelledError:  # a worker shutting down, a run stopped, a try the server gave up on
            await asyncio.to_thread(processes.stop)
            raise
        done = task.result()
```

`HEARTBEAT_EVERY` is the one in `activities/repo.py`. Tests that call `flow_exec` outside an activity
(`test_flow_engine.py`, `test_production_flows.py`) run it through `ActivityEnvironment`.

```python
# engine/engine/workflows/flow.py  (_drive, the `exec` branch)
                await workflow.execute_activity(
                    "flow_exec", this, result_type=FlowStepResult, start_to_close_timeout=COMMANDS,
                    heartbeat_timeout=HEARTBEAT_TIMEOUT, retry_policy=SHORT, summary="flow exec",
                    cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED)
```

A dead worker is noticed in 3 minutes, not 2 hours. A machine that slept past the 3 minutes runs the command again
from its start. Open runs stay on the build that started them (`VersioningBehavior.PINNED`), so the workflow needs no
patch marker.

### Code: removal note, failed log, feedback

In `flow.preview`, each removal says what goes with it, on its own row, by name:

```python
# plugins/factory/sfactory/flow.py  (preview, the `else` branch of the ops loop; `left_out` is a local helper above it)
    def left_out(process: dict[str, Any]) -> set[str]:
        return {str(s.get("id")) for s in sdlc.side_pruned(project, process.get("steps", []))[2]}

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

Removing `recheck` in feature delivery reads: "removed; Merge main and resolve the conflict no longer runs either, so
"conflict" from Wait for the merge gate: CI green on the exact head counts as an ordinary failure" (that step's
`on_fail` then sends the run back to `build`, as `sdlc.side_pruned` says).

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

In `output_html` of the same file the summary keeps its line breaks: `e(o["summary"]).replace("\n", "<br>")`.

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
run = ["factory step upgrade-prove --minutes 100"]
timeout_minutes = 110
runs_in = ["session", "engine"]
needs = ["verify"]
takes = ["groups"]
```

```toml
# plugins/factory/sdlc/blocks/upgrade-deprecations.toml
kind = "script"
name = "Check deprecations"
does = "Runs [upgrade] deprecation_check on each upgrade branch; fails on a deprecation raised from our code."
run = ["factory step upgrade-prove --deprecations --minutes 100"]
timeout_minutes = 110
runs_in = ["session", "engine"]
takes = ["groups"]
```

```toml
# plugins/factory/sdlc/blocks/upgrade-open-prs.toml
kind = "script"
name = "Open the upgrade PRs"
does = "Pushes each upgrade branch and opens its PR, or updates the one already open. Never merges."
run = ["factory step upgrade-land"]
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
# plugins/factory/sfactory/upgrade.py  (add; imports: json, os, signal, subprocess, sys, time, Any, Callable, Path,
# and `from . import delivery, deprecations, flow, gate, runenv`)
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


STOP_GRACE = 10.0  # inside the 30 s the engine gives the step itself, so the checkout is put back before it is killed


def _prove_one(cfg: Config, warnings: bool, seconds: float, out: Callable[[str], None], clock: Any) -> str:
    """The checked-out branch: "" when it passes within `seconds`, else what failed."""
    env = runenv.with_tools(cfg, cfg.root, dict(os.environ))
    checks = cfg.upgrade.deprecation_check if warnings else gate.commands(cfg, gate.changed(cfg, cfg.default_branch))
    until = clock.monotonic() + seconds
    ours: list[str] = []
    for n, line in enumerate([*cfg.upgrade.install, *checks]):
        for _ in range(2 if n < len(cfg.upgrade.install) else 1):  # an install that fails is tried once more: a registry's hiccup
            code, said = flow.run_command(["sh", "-c", line], cfg.root, env, max(1.0, until - clock.monotonic()),
                                          grace=STOP_GRACE)
            out(f"$ {line}\n{said}")
            if code in (0, flow.TIMED_OUT):
                break
        if code == flow.TIMED_OUT:
            return f"`{line}` was stopped: the branch's {seconds / 60:.0f} minutes were used up"
        if code:
            return f"`{line}` failed"
        if warnings and n >= len(cfg.upgrade.install):
            moved = [cwd for _, cwd in runenv.simple_commands(line) if cwd]  # the tool's paths are relative to its `cd`
            found = deprecations.parse(said, cfg.root, cfg.root / moved[-1] if moved else None)
            ours += [f"{d.file}:{d.line}" for d in found if d.kind == "ours"]
    if ours:
        return f"deprecations in our code: {', '.join(dict.fromkeys(ours))}"
    changed = _git(cfg.root, "diff", "--name-only", "HEAD")
    return f"installing or checking it changed tracked files: {', '.join(changed.splitlines())}" if changed else ""


def prove(cfg: Config, todo: list[dict[str, str]], warnings: bool, minutes: float,
          out: Callable[[str], None] = print, clock: Any = time) -> str:
    """Each branch checked out, installed and checked, within an equal share of the time left; every branch is tried and
    the checkout is put back. What it found; ValueError with the same words when a branch fails."""
    if warnings and not cfg.upgrade.deprecation_check:
        return "Not checked: this project sets no deprecation check ([upgrade] deprecation_check)"
    start = _git(cfg.root, "rev-parse", "--abbrev-ref", "HEAD")
    if start in {g["branch"] for g in todo}:  # an earlier try was killed on this branch: what it left is not work
        start = os.environ.get("FACTORY_BRANCH", "")
        if not start:
            raise ValueError("the checkout is on an upgrade branch: check out the branch the run began on")
    elif _git(cfg.root, "diff", "--name-only", "HEAD"):
        raise ValueError("the checkout has uncommitted changes: commit them before the branches are checked")
    before = signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # stopped from outside: the checkout is still put back
    until = clock.monotonic() + minutes * 60
    failed: list[str] = []
    passed: list[str] = []
    try:
        for n, group in enumerate(todo):
            _git(cfg.root, "checkout", "--quiet", "--force", group["branch"])
            began = clock.monotonic()
            why = _prove_one(cfg, warnings, (until - began) / (len(todo) - n), out, clock)
            spent = clock.monotonic() - began
            took = f"{spent / 60:.0f} min" if spent >= 60 else "under 1 min"
            (failed if why else passed).append(f"{'Failed' if why else 'Passed'}: {group['branch']}, {took}"
                                               + (f": {why}" if why else ""))
    finally:
        _git(cfg.root, "checkout", "--quiet", "--force", start)  # nothing of a person's: the tree was clean at the start
        signal.signal(signal.SIGTERM, before)
    summary = "\n".join([*failed, *passed]) or "No upgrade branch to check"  # a line per branch, failures first
    if failed:
        raise ValueError(summary)
    return summary


def land(cfg: Config, todo: list[dict[str, str]], gh: str = "gh") -> tuple[str, list[dict[str, str]]]:
    """A PR per branch, or the one already open updated: what was done, and the links. DeliveryError when one fails."""
    links: list[dict[str, str]] = []
    for group in todo:
        made = delivery.open_pr(cfg, None, title=group["title"], body=group["body"], branch=group["branch"], gh=gh)
        links.append({"label": f"PR #{made['number']}: {group['title']}", "url": made["url"]})
    return f"{len(links)} upgrade PR{'' if len(links) == 1 else 's'}" if links else "Nothing to upgrade", links
```

In `cli.py` both are actions of `factory step`, which already loads the run's pinned rules (`config.governing`), writes
the summary and links to `$FACTORY_RESULT`, and turns a `ValueError` or `DeliveryError` into exit 1 with its reason.
One change there: `upgrade-land` exits 75 on a `DeliveryError` (a push or `gh` that failed), which the catalog's
`transient_exits` runs again, twice at most; a rerun updates the PRs already open. Everything else is the work's failure:
a gate that fails, an install that fails twice, a branch out of time (back to `upgrade`), a malformed `groups.json`.
A failed `upgrade-prove` writes its summary as it is, without the "Not done:" the other actions put before a reason.

```python
# plugins/factory/sfactory/cli.py  (parsers, after `settings-change`)
    pv = st.add_parser("upgrade-prove", help="the gate (or the deprecation check) on each prepared upgrade branch (input groups)")
    pv.add_argument("--deprecations", action="store_true")
    pv.add_argument("--minutes", type=float, default=100, help="for all branches together")
    st.add_parser("upgrade-land", help="open a PR per prepared upgrade branch (input groups)")
```

```python
# plugins/factory/sfactory/cli.py  (step(), beside `settings-change`)
        elif args.action == "upgrade-prove":
            summary, links = upgrade.prove(cfg, upgrade.groups(Path(given("groups"))), args.deprecations, args.minutes), []
        elif args.action == "upgrade-land":
            summary, links = upgrade.land(cfg, upgrade.groups(Path(given("groups"))))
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
| playbook | "Verifying": the flow's `upgrade-verify` and `deprecations` steps prove each branch |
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
  blocks. A malformed `groups.json`, an unclean checkout or a git error fails the script step with its reason.
- `runs.session` and the run log's schema stay as they are.
- An agent step left open in an abandoned driven run keeps that one chat restricted until `factory sdlc run stop`.
  Say this in the docs.
- The build itself is an agent step: it proves this work with the named tests below, not the whole suite.
- The gate that must pass is the project's (`factory verify --list` shows it); the flow's `verify` step runs it.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|---|---|---|---|
| 1 | Refused forms | `tests/test_suite_rule.py` | unit | `factory verify`, `factory doctor`, `python3 -m unittest discover -s tests`, `cd engine && ../.venv/bin/python -W default::DeprecationWarning -m unittest discover -s tests -t .`, `timeout 600 pytest`, `sh -c 'pytest'`, `pytest tests/`, `npm test`, `go test ./...`, a listed `make ci` and `make ci V=1`, `timeout -k 5 600 pytest`, `nice -n 10 pytest`, `coverage run -m pytest`, `pytest -k 'not slow'`, `pytest tests/test_a.py tests/` |
| 2 | Allowed forms | same | unit | named unittest, `discover -p test_x.py`, `pytest a.py::t`, `factory verify --list`, `factory skillcheck . --strict`, `-m sfactory os check`, `-m mypy engine`, `git commit -m` with a multi-line message naming pytest, a heredoc containing `pytest`, `pytest --maxfail 1 tests/test_a.py`, `factory sdlc run exec R verify` |
| 3 | No asking | same | unit | For every `SKILL.md`, playbook and flow instruction under `plugins/factory`: `suite.full_run` finds no full run in any backquoted or fenced command, and "run the project's gate", "run the project's checks" and "run the gate" are absent, except where a line forbids it (`sync-docs`). The fix texts of `merge/decide.py` and `merge/land.py` ask for no checks |
| 4 | Guard scopes | `tests/test_sfactory.py` | integration | Blocks with `FACTORY_AGENT_STEP`; blocks for a chat with an open agent step, and for the chat a run was resumed in, not the first one; allows another session id, an open human step, an ended run, a marker left behind; unreadable log allows outside a run. In a chat the refusal names the run and `factory sdlc run stop`. The hook's own command starts no Python without a marker and does with one |
| 5 | `factory verify` refusal | `tests/test_suite_rule.py` | unit | `gate.main` returns 2 with the variable; `--list` works |
| 6 | Agent mark | `engine/tests/test_activities.py` | integration | The agent's environment has the variable; the sandbox probe's has not, also when the tests run inside an agent step |
| 7 | `if_changed` | `tests/test_flow.py` | integration | Unchanged gate: `reverify` skipped, its summary names Review gate and no id. Changed: runs. After a failed `reverify`, a passing `verify` and an unchanged gate: skipped |
| 8 | Failed log | `tests/test_flow.py` | integration | A failing command leaves `log.txt`; the re-run's feedback has its path and the output's end |
| 9 | Time limit | `tests/test_flow.py` | integration | A command past its limit is stopped with its children, and its output so far is kept. `FACTORY_STOP_GRACE` is set low; the test waits for the child to be gone with a deadline, not a fixed sleep |
| 10 | Cut off | `engine/tests/test_flow_engine.py` | integration | `flow_exec` cancelled in the middle of a command: its group is gone, the step is still open and not failed; the same attempt then runs it to the end. A group left by a dead worker (a pidfile, a live process) is stopped before the second try's command starts |
| 11 | Desk words | `engine/tests/test_flow_desk.py` | integration | The flow page says when `reverify` is skipped; a summary of two lines shows as two lines |
| 12 | Removal | `tests/test_flow.py` | integration | Removing `verify`/`reverify`: the run executes no gate at that point; removing `recheck` then `verify` puts the note about `sync` on the `recheck` row, by name; removing `gate` is refused with "remove it first", and passes after `reverify` is removed. One draft that removes `verify`, `reverify` and `recheck` from feature delivery, and one that removes `upgrade-verify` and `deprecations` from the upgrade, each publish as one PR (fake `gh`), and the plan left has no command of a removed step |
| 13 | Flow shape | `tests/test_sdlc.py` | unit | In both shipped flows: order `gate`, `reverify`, then the step that followed `gate`; a patch skipping `gate` drops `reverify`; upgrade without `open-prs` is invalid; a flow that calls `feature-delivery` is valid and its `reverify` names the prefixed `gate` |
| 14 | Prove and land | `tests/test_upgrade_prove.py` | integration | Temporary repo, two branches, gate `true`/`false`: every branch tried, checkout restored, a summary line per branch with failures first; a deprecation line from our file fails, also as a relative path after `cd sub &&`; no check configured says so; with a fake clock and 100 minutes for two branches, the first gets 50 and, when it used 10, the second gets 90; a branch out of time fails and the next still runs; 59 s reads "under 1 min", 60 s "1 min"; a gate loosened in the worktree's `.factory.toml` is not used; an unclean checkout is refused; a first try killed on the second branch, then the same step again: every branch is checked on its own code and the checkout ends on the run's branch; an install that fails once passes; `land` with the fake `gh`: "1 upgrade PR", "2 upgrade PRs"; when the second of two fails the step ends with exit 75 and its reason, and a rerun updates the first PR; `[]` reads "No upgrade branch to check" and "Nothing to upgrade"; bad `groups.json` |

Existing tests this change breaks, which the build updates and runs by name:

| File | What changes |
|---|---|
| `tests/test_delivery_flow.py` (397, 1035) | The step ids of quick change and feature delivery gain `reverify` after `gate` |
| `tests/test_cost.py` (380 to 390) | `runner.run` is given `efficiency`, with the budget on it; `upgrade` is the other capability |
| `tests/test_launcher.py` (69) | Its loop asserts that the guard's command was among those it ran |
| `tests/test_sdlc.py` (228, 289) | A lone agent step uses `factory:efficiency`: a lone `factory:upgrade` is now refused |
| `tests/test_sdlc.py` (706) | The upgrade template has four steps |
| `engine/tests/test_api.py` (226), `engine/tests/test_flows_desk.py` (272, 1030) | The upgrade's plan has four ids |
| `engine/tests/test_flows_desk.py` (787) | The flow `twin` gets a later `factory:upgrade-open-prs` step with its input |
| `engine/tests/__init__.py` | Pops `FACTORY_AGENT_STEP`, as `tests/isolation.py` does |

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
5. Remove the `upgrade` capability in `plugins/factory/sfactory/runner.py`.
6. Set the mark in `engine/engine/activities/agent.py`.
7. Add `drive`, `undrive` and `driven` to `plugins/factory/sfactory/runlog.py`.
8. Extend `plugins/factory/sfactory/guard.py`.
9. Update `plugins/factory/hooks/hooks.json`.
10. Add `if_changed`, `needs_after`, `timeout_minutes`, the patch cascade and `run begin --session` to `plugins/factory/sfactory/sdlc.py`.
11. Rewrite `if_changed` in `plugins/factory/sfactory/callflow.py`.
12. Add the skip, time limit, log, clip, feedback, referrer and removal note to `plugins/factory/sfactory/flow.py`.
13. Add `StepProcesses` to `engine/engine/process.py`.
14. Heartbeat, and stop the command on a cancel, in `engine/engine/activities/flows.py`.
15. Set the heartbeat timeout in `engine/engine/workflows/flow.py`.
16. Add `reverify` and the `sync` wording to `plugins/factory/sdlc/flows/feature-delivery.json`.
17. Do the same in `plugins/factory/sdlc/flows/quick-change.json`.
18. Add `prove` and `land` to `plugins/factory/sfactory/upgrade.py`.
19. Add the two `factory step` actions to `plugins/factory/sfactory/cli.py`.
20. Update `plugins/factory/sdlc/blocks/upgrade.toml`.
21. Create `plugins/factory/sdlc/blocks/upgrade-verify.toml`.
22. Create `plugins/factory/sdlc/blocks/upgrade-deprecations.toml`.
23. Create `plugins/factory/sdlc/blocks/upgrade-open-prs.toml`.
24. Replace the steps in `plugins/factory/sdlc/processes/upgrade.json`.
25. Replace the steps in `.factory/processes/upgrade.json`, keeping `budget_usd`.
26. Add the `if_changed` sentence and the summary's line breaks to `engine/engine/desk/pages.py`.
27. Update `plugins/factory/skills/implement-feature/SKILL.md`.
28. Update `plugins/factory/skills/quick-change/SKILL.md`.
29. Update `plugins/factory/skills/review-code/SKILL.md`.
30. Rewrite steps 5 to 7 of `plugins/factory/skills/upgrade/SKILL.md`.
31. Update `plugins/factory/skills/upgrade/references/playbook.md`.
32. Update `plugins/factory/skills/design-task/SKILL.md`.
33. Update `plugins/factory/skills/review-design/SKILL.md`.
34. Update the fix text in `plugins/factory/sfactory/merge/decide.py`.
35. Update the fix text in `plugins/factory/sfactory/merge/land.py`.
36. Update `CLAUDE.md`.
37. Document the rule, `if_changed`, `needs_after` and `timeout_minutes` in `docs/factory-sdlc.md`.
38. Remove `factory run upgrade` and describe the four steps in `docs/factory-toml.md`.
39. Update the upgrade line of `README.md`.
40. Update `tests/test_sfactory.py` (case 4; `efficiency` in place of `upgrade` for `factory run`).
41. Add case 6 to `engine/tests/test_activities.py`.
42. Add case 10 to `engine/tests/test_flow_engine.py`.
43. Run `flow_exec` through `ActivityEnvironment` in `engine/tests/test_production_flows.py`.
44. Add case 11 to `engine/tests/test_flow_desk.py`.
45. Add cases 7, 8, 9 and 12 to `tests/test_flow.py`.
46. Add case 13 to `tests/test_sdlc.py`, and update its lone upgrade steps and the upgrade template.
47. Update the wording constants in `tests/test_reentry.py`.
48. Update the `sync` assertions in `tests/test_script_outcomes.py`.
49. Create `tests/test_upgrade_prove.py` (case 14).
50. Update `tests/test_delivery_flow.py`.
51. Update `tests/test_cost.py`.
52. Update `tests/test_launcher.py`.
53. Pop `FACTORY_AGENT_STEP` in `engine/tests/__init__.py`.
54. Update `engine/tests/test_api.py`.
55. Update `engine/tests/test_flows_desk.py`.
56. Run every test module named in Testing Approach, the updated ones included, by name, `factory skillcheck . --strict` and `factory sdlc check`; fix what they report. The project's gate runs after this, as the flow's `verify` step.

## Acceptance Criteria

- [ ] `feature-delivery.json` and `quick-change.json` have `reverify` after `gate`; it shows as a step with result and time, or as skipped with its reason.
- [ ] The upgrade flow's gate run and deprecation run are the steps `upgrade-verify` and `deprecations`, each with a result, a time and a per-branch summary.
- [ ] The Desk's existing draft removes `verify`, `reverify` and `recheck` from feature delivery, and `upgrade-verify` and `deprecations` from the upgrade, and publishes one PR per flow; a removed step's run happens nowhere else.
- [ ] Removing `recheck` says on its row of the draft, by name, that the conflict step no longer runs and what happens to a conflict.
- [ ] No skill, playbook, flow instruction or factory prompt asks for the full suite (test 3 and the re-entry wording).
- [ ] `suite.full_run` refuses the forms of test 1 and allows those of test 2.
- [ ] The refusal holds in an unattended flow step and in a session-driven agent step, and not in an ordinary chat (test 4).
- [ ] A script step cut off by a worker stop or a cancel leaves nothing running, is not recorded as failed, and runs again (test 10).
- [ ] No new `.factory.toml` setting exists.
- [ ] CI configuration is unchanged.
- [ ] The feature delivery flow page says when `reverify` is skipped (look:delivery-flow).

## Open Questions

- [ ] The design touches 56 files, 18 of them tests. Split it? Recommended: build it as one, because the three parts are only safe together (refusing the suite without `reverify` leaves the gate's fixes to CI alone). If split anyway: (1) `reverify` with `if_changed`, (2) upgrade steps, (3) the refusal and the skill texts, in that order.
- [ ] May `factory run upgrade` be removed? Recommended: yes, because outside a flow it can neither prove nor open PRs, and the flow has a schedule and a manual trigger. A cron job that calls it must use the flow instead.
- [ ] Should a linter or build listed in `[verify]` under an unknown name (`npm run lint`, `make build`) be refused too? Recommended: yes, as designed: the list is the project's gate and the factory cannot know which entry runs tests. Known checkers stay allowed.
- [ ] Other projects with their own copy of the upgrade flow will fail `factory sdlc check` until they take the new steps. Recommended: accept it; the message says what to do, and silently unopened PRs would be worse.
- [ ] A project patch that removed `verify` will now get `reverify`. Recommended: accept it; it is its own visible step and can be removed the same way.
- [ ] The refusal relies on the Claude plugin's hook; another agent client gets only the `factory verify` refusal. Recommended: accept it here, because the factory has no second client's hooks yet.
- [ ] `fleet` tells PR agents to "re-run the standalone tests". Recommended: leave it, because those are chats (#453), not flow steps.

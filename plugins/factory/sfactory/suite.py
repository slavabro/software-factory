"""What counts as a run of the full test suite. One owner: the agent guard asks here.
Standard library only.

Inside an agent step an agent runs only the tests it names. A command is a full run when it is `factory verify` (or
`factory doctor`, which runs the gate), a known test runner given no test by name, or one of the project's own gate
commands. It guards against habit; it is not a sandbox. Not seen: a suite inside a script or runner the project never
listed, a listed `make` target behind make's own flags, backquotes, and a loop over the test files."""

from __future__ import annotations

import functools
import os
import re
from collections.abc import Iterable, Iterator

from . import hostos, runenv

REFUSED = ("the full test suite is CI's, never an agent's: run only the tests you name "
           "(for example `python3 -m unittest tests.test_name`, `pytest tests/test_name.py`)")

CHECKERS = frozenset({"mypy", "ruff", "flake8", "pylint", "pyright", "tsc", "eslint", "prettier", "skillcheck"})
WRAPPERS = {"timeout": ("-k", "-s"), "gtimeout": ("-k", "-s"), "nice": ("-n",), "env": ("-u", "-C"),  # name: its
            "stdbuf": ("-i", "-o", "-e"), "xargs": ("-I", "-n", "-P", "-L"),  # options with a value
            "nohup": (), "time": (), "command": (), "exec": (),
            **{name: valued for each in hostos.AWAKE_WRAPPERS.values() for name, valued in each.items()}}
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


def _commands(text: str) -> Iterator[list[str]]:
    """Each simple command of a shell text, unwrapped to the program it runs: [name, *arguments]. A shell's `-c` text
    is unwrapped too: it is shorter than the text that holds it, so the unwrapping ends."""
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
            elif name == "command" and argv[1:2] in (["-v"], ["-V"]):  # asks where a program is, runs nothing
                argv = []
            elif name in WRAPPERS:
                argv = argv[1:]
                while argv and argv[0].startswith("-"):
                    argv = argv[2 if argv[0] in WRAPPERS[name] else 1:]
                if name.endswith("timeout"):
                    argv = argv[1:]  # the duration
            elif name in SHELLS:
                flag = next((i for i, w in enumerate(argv[1:], 1) if re.match(r"-[a-z]*c\Z", w)), 0)
                if flag:
                    if flag + 1 < len(argv):
                        yield from _commands(argv[flag + 1])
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


@functools.cache
def _gate_runs() -> tuple[tuple[str, ...], ...]:
    """The factory commands its gate blocks run (role `verify`, each a command's words after `factory`)."""
    from . import sdlc

    return tuple(tuple(args) for b in sdlc.factory_blocks().values() if b.role == "verify" for line in b.run
                 for c in _commands(line) if (args := _factory(c)) is not None)


def full_run(command: str, gate: Iterable[str]) -> str:
    """The part of `command` that runs the full suite, or "" when none does. `gate`: the project's gate commands."""
    listed = [c for line in gate for c in _commands(line) if c[0] not in CHECKERS and _factory(c) is None]
    for words in _commands(command):
        args = _factory(words)
        if args is not None:
            if (args[:1] == ["doctor"] or any(tuple(args[:len(g)]) == g for g in _gate_runs())
                    or args[:1] == ["verify"] and not {"--list", "--help", "-h"} & set(args)):
                return " ".join(words)
            continue
        if words[0] in CHECKERS or {"--version", "--help"} & set(words[1:]):
            continue
        named = _named(words)
        if named is False or words in listed or named is None and any(words[:len(c)] == c for c in listed):
            return " ".join(words)
    return ""

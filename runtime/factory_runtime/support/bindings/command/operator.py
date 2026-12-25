"""A declared command as an operation: an argv run with no shell, its `{name}` items filled from the case's data."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from ...core.model import Case
from ...core.operations import Operation, Outcome

SAFE = re.compile(r"[\w.:#@/][\w.:#@/-]*")  # a data value is never an option and never more than one word
HOLE = re.compile(r"\{([a-z_]+)\}")
# How a command runs to its end, captured as text: (argv, cwd, env) -> its CompletedProcess, raising
# subprocess.TimeoutExpired when it is taken as gone. The caller's: the runtime names no time of its own (the factory's
# engine passes runner.streamed: what the command says counts as heard, silence for the liveness bound is gone).
Run = Callable[[list[str], Path, dict[str, str]], "subprocess.CompletedProcess[str]"]


def holes(argv: Sequence[str]) -> tuple[str, ...]:
    """The data names a command needs: what the composition makes the operation's `needs`."""
    return tuple(dict.fromkeys(name for item in argv for name in HOLE.findall(item)))


class CommandOperator:
    """`commands`: operation id -> argv; `run`: how each runs, and when one is taken as gone (`Run`)."""

    def __init__(self, commands: Mapping[str, Sequence[str]], cwd: Path, env: Mapping[str, str], run: Run):
        self._commands, self._cwd, self._env, self._run = commands, cwd, dict(env), run

    def run(self, operation: Operation, case: Case) -> Outcome:
        argv = []
        for item in self._commands[operation.id]:
            for name in HOLE.findall(item):
                if not SAFE.fullmatch(case.data.get(name, "")):
                    return Outcome(False, f"{operation.id}: the case names no usable {name}")
            argv.append(HOLE.sub(lambda m: case.data[m.group(1)], item))
        try:
            done = self._run(argv, self._cwd, self._env)
        except (OSError, subprocess.TimeoutExpired) as e:
            return Outcome(False, f"{operation.id} did not run: {e}")
        if done.returncode:
            return Outcome(False, f"{operation.id} failed: {(done.stderr or done.stdout).strip()[-200:]}")
        return Outcome(True, operation.says)

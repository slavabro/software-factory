"""Steps a run executes in a child process, so an activity can cancel them by killing the process group:
`python -m engine.steps prepare` reads a StepInput as JSON on stdin and prints {"code": int, "message": str}."""

from __future__ import annotations

import json
import os
import signal
import sys
from pathlib import Path
from typing import Any

from engine.factory import config, flow, install, runenv, runner
from engine.models import RunPaths, StepInput

NOT_OPTED_IN = runner.NOT_OPTED_IN
# Results the run can't fix by retrying; any other non-zero code is worth another attempt.
FINAL = {runner._NOT_OPTED_IN, runner._INVALID_CONFIG}


def run_env(cfg: Any, paths: RunPaths, run_name: str) -> dict[str, str]:
    """The environment a run's commands see: the caller's, scrubbed, plus the run's names (as `factory run` sets)."""
    env: dict[str, str] = runenv.start(cfg, Path(paths.worktree), run_name, paths.branch)
    env[flow.IN_FLOW] = run_name  # a flow step: its agent and its setup may neither answer nor act on production
    env[install.RUN_PYTHON] = sys.executable  # `factory engine <verb>` in the run is this build's (sfactory/engine.py)
    return env


def prepare(inp: StepInput) -> tuple[int, str]:
    cfg = config.load_committed(Path(inp.repo), Path(inp.paths.worktree).name)
    env = run_env(cfg, inp.paths, Path(inp.paths.worktree).name)
    place = runner.RunPlace(worktree=Path(inp.paths.worktree), branch=inp.paths.branch, log=Path(inp.paths.log),
                            report=Path(inp.paths.report))
    code, said = runner.prepare_run(cfg, place, env, process=inp.process, ref=inp.start_ref, reuse=True,
                                    who="factory engine")
    return int(code), str(said)


def _exit_on_term(*_: object) -> None:
    raise SystemExit(143)


def main() -> None:
    # A cancel kills this process group with SIGTERM. Turned into an exception, it lets the runner kill the setup
    # command it started in a group of its own (runner._sh stops its child on any exception), instead of leaving it.
    signal.signal(signal.SIGTERM, _exit_on_term)
    if sys.argv[1:] != ["prepare"]:
        raise SystemExit("usage: python -m engine.steps prepare < step.json")
    code, message = prepare(StepInput.model_validate_json(sys.stdin.read()))
    print(json.dumps({"code": code, "message": message}))


if __name__ == "__main__":
    main()

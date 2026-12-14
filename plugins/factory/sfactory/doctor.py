"""Does a run work here? `factory doctor` answers before a ticket spends an hour finding out. Standard library only.

Every gap the first tickets met had one shape: a run's environment is assembled from several places (the base
environment, the repo's setup, its tool environments, the PATH, the sandbox), and some executor (an agent session, a
step's command, a before/after action, a check) saw a different world from the one the project's own gate needs. Each was
found by running a real ticket and waiting for it to fail. The doctor finds them in minutes, without a model:

    prepare   a scratch worktree off the default branch, prepared exactly as a run prepares it (`runner.prepare_worktree`:
              the repo's setup and its shared environments), with the environment a run starts from (`runenv.start`)
    gate      the project's own verification (`[verify] commands`, e.g. `make ci`), run through the code path the verify
              step uses (`flow.run_action` with `flow.step_env`), so a tool it needs is found the way a run finds it
    commands  every flow's own commands (a step's, a before/after action's) are found on the run's PATH: the check a run
              also makes when it starts (`runenv.preflight`)
    flows     `factory sdlc check`: every process, block and hook is valid and reads no variable the factory no longer sets
    agent     the sandbox probe (`factory agent probe`): what an agent must be able to do runs, what it must not does not

A check is a name, a verdict in words, the seconds it took and, when it fails, the line that says why. The exit code is
the number of failed checks capped at 1. Run it after changing `.factory.toml`, the pinned factory, a machine, or the
client's version, and before the first ticket of a new project.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import agentprobe, flow, runenv, runlog, runner, sdlc
from . import config as config_mod

GATE_SECONDS = 1800  # the project's own gate may be long (a full local CI)


@dataclass
class Check:
    name: str
    passed: bool
    seconds: float
    why: str = ""  # the line that says why it failed


def _timed(name: str, step: Callable[[], str]) -> Check:
    """Run one check; `step` returns "" when it passes, else the reason. An exception is a failed check, with its text."""
    started = time.monotonic()
    try:
        why = step()
    except Exception as e:  # noqa: BLE001 - the doctor reports, it never crashes on what it is checking
        why = f"{type(e).__name__}: {e}"
    return Check(name, not why, round(time.monotonic() - started, 1), why)


def _stub_run(cfg: config_mod.Config, tree: Path) -> runlog.Run:
    """A run record that exists only to build the environment a flow step's commands get."""
    return runlog.Run(id="doctor", project=cfg.project, root=str(tree), process="doctor", target="project", subject="",
                      who="doctor", session="", executor="engine", billing="plan", started="")


CAUSE = re.compile(r"error|cannot|can't|not found|no such|no rule|failed|refused|denied|missing|not permitted", re.IGNORECASE)


def _tail(lines: list[str]) -> str:
    """The line that says why: the first of the last forty that names a problem, else the last non-empty line, with the
    last line after it (what the command ended on)."""
    text = [line.strip() for line in lines[-40:] if line.strip()]
    if not text:
        return ""
    cause = next((line for line in text if CAUSE.search(line)), text[-1])
    return (cause if cause == text[-1] else f"{cause} | ... | {text[-1]}")[:300]


def report(checks: list[Check]) -> str:
    """The table, in words: no colour carries a verdict."""
    width = max((len(c.name) for c in checks), default=5)
    out = [f"{'check'.ljust(width)}  verdict   seconds"]
    for c in checks:
        out.append(f"{c.name.ljust(width)}  {('passes' if c.passed else 'FAILS').ljust(8)}  {c.seconds:>7}" + (f"   {c.why}" if c.why else ""))
    failed = [c for c in checks if not c.passed]
    out.append(f"{len(failed)} of {len(checks)} failed" if failed else f"all {len(checks)} pass")
    return "\n".join(out)


def run(cfg: config_mod.Config, agent: bool = True, model: str = "haiku", keep: bool = False,
        out: Callable[[str], None] = print, ref: str = "") -> int:
    """Prepare a scratch worktree like a run and check it; 0 when every check passes. `ref`: a branch or commit to check
    instead of the default branch (a change to the config, before it merges)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tmp = Path(tempfile.mkdtemp(prefix="factory-doctor-"))
    tree, branch = tmp / "tree", f"factory/doctor-{stamp}"
    log_path = tmp / "prepare.log"
    checks: list[Check] = []
    env = runenv.start(cfg, tree, f"doctor-{stamp}", branch)
    wcfg: config_mod.Config | None = None

    def prepare() -> str:
        nonlocal wcfg
        with open(log_path, "w") as log:
            if ref:
                subprocess.run(["git", "fetch", "-q", "origin", ref.removeprefix("origin/")], cwd=cfg.root, capture_output=True)
            code, loaded = runner.prepare_worktree(cfg, tree, branch, env, log, ref=ref)
        if code or loaded is None:
            return f"code {code}: " + _tail(log_path.read_text().splitlines())
        wcfg = loaded
        return ""

    try:
        checks.append(_timed("prepare the worktree and its environments", prepare))
        out(report(checks[-1:]).splitlines()[1])
        if wcfg is not None:
            step_env = flow.step_env(_stub_run(wcfg, tree), "verify", "run", 1)
            for command in [*wcfg.verify, *(c for tier in wcfg.verify_tiers for c in tier.commands)]:  # the whole gate
                def gate(command: str = command) -> str:
                    done = flow.run_action(tree, {"run": command, "timeout_seconds": GATE_SECONDS}, step_env)
                    return "" if done["code"] == 0 else f"exit {done['code']}: {_tail(done['tail'])}"
                checks.append(_timed(f"gate: {command}", gate))
                out(report(checks[-1:]).splitlines()[1])

            def commands() -> str:
                problems = runenv.preflight(wcfg, tree, env)
                return f"{len(problems)} unresolved, first: {problems[0]}" if problems else ""
            checks.append(_timed("every flow's own commands are found on the run's PATH", commands))
            out(report(checks[-1:]).splitlines()[1])

            def flows() -> str:
                problems = sdlc.check(wcfg).errors
                return f"{len(problems)} problems, first: {problems[0]}" if problems else ""
            checks.append(_timed("flows are valid (sdlc check)", flows))
            out(report(checks[-1:]).splitlines()[1])
            if agent:
                def sandbox() -> str:
                    folder = tmp / "probe-out"
                    folder.mkdir()
                    table, differ, problem = agentprobe.probe_in(wcfg, tree, folder, dict(os.environ), model)
                    return problem or (f"{differ} probes differ (factory agent probe shows which)" if differ else "")
                checks.append(_timed(f"agent sandbox probe ({model})", sandbox))
                out(report(checks[-1:]).splitlines()[1])
        out("")
        out(report(checks))
        return 0 if all(c.passed for c in checks) else 1
    finally:
        if not keep:
            subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=cfg.root, capture_output=True)
            subprocess.run(["git", "worktree", "prune"], cwd=cfg.root, capture_output=True)
            subprocess.run(["git", "branch", "-D", branch], cwd=cfg.root, capture_output=True)
            shutil.rmtree(tmp, ignore_errors=True)

"""A throwaway repo with an origin, a .factory.toml whose agent is a shell command (so activities run for real) and
one flow on a schedule, `qa` (its Temporal Schedule: QA_SCHEDULE)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock


QA_FLOW = {
    "name": "QA", "runs_in": ["engine"], "triggers": [{"schedule": "0 2 * * *"}, {"manual": True}],
    "steps": [{"id": "check", "block": "factory:verify"}],
}
PROJECT = "local/demo"  # its id: origin is a local path, so the checkout's folder names it (sfactory/identity.py)
QA_SCHEDULE = f"schedule/{PROJECT}/flow-qa-0"


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_repo(case: unittest.TestCase, agent_script: str, extra_toml: str = "",
              agent_toml: str = "") -> tuple[Path, Path, tempfile.TemporaryDirectory]:
    """(repo, state dir, the temp dir to clean). The agent runs `sh -c <agent_script>` in the worktree. `agent_toml`:
    the whole body of `[agent]` instead (for a command whose text a Python repr cannot carry into TOML). The state dir is
    FACTORY_ENGINE_STATE until `case` ends, then the environment is as it was: a test never leaves the next one (or
    test_isolation, in the same shard) pointed at its deleted folder."""
    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)
    origin, repo, state = base / "origin.git", base / "demo", base / "state"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
    git("init", "-q", "-b", "main", str(repo), cwd=base)
    for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)
    (repo / ".factory.toml").write_text(
        '\n[verify]\ncommands = ["true"]\n' + (  # a flow that verifies needs the project to say how: stated, not assumed
        f'\n[agent]\n{agent_toml}' if agent_toml else f'\n[agent]\ncommand = ["sh", "-c", {agent_script!r}]\n{extra_toml}')
    )
    (repo / ".factory/processes").mkdir(parents=True)
    (repo / ".factory/processes/qa.json").write_text(json.dumps(QA_FLOW, indent=2))
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(origin), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    env = mock.patch.dict(os.environ, {"FACTORY_ENGINE_STATE": str(state)})
    env.start()
    case.addCleanup(env.stop)
    return repo, state, tmp


def read_only_record(case: unittest.TestCase) -> str:
    """Register a deploy record named `read-only` for this test: it takes no request and has no pause. The engine's own
    record takes requests since D-49, so it is no longer the example of one that does not."""
    from dataclasses import dataclass

    from engine.factory import deploy_records

    @dataclass(frozen=True)
    class ReadOnly(deploy_records.EngineBuilds):
        name: str = "read-only"
        can: frozenset[str] = frozenset()

    patch = mock.patch.dict(deploy_records.RECORDS, {"read-only": ReadOnly()})
    patch.start()
    case.addCleanup(patch.stop)
    return "read-only"

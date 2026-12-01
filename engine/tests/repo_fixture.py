"""A throwaway repo with an origin, a .factory.toml whose agent is a shell command (so activities run for real) and
one flow on a schedule, `qa` (its Temporal Schedule: QA_SCHEDULE)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path


QA_FLOW = {
    "name": "QA", "runs_in": ["engine"], "triggers": [{"schedule": "0 2 * * *"}, {"manual": {}}],
    "stages": [{"name": "Check", "steps": ["check"]}],
    "steps": [{"id": "check", "type": "check", "block": "factory:verify"}],
}
QA_SCHEDULE = "schedule/demo/flow-qa-0"


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_repo(agent_script: str, extra_toml: str = "") -> tuple[Path, Path, tempfile.TemporaryDirectory]:
    """(repo, state dir, the temp dir to clean). The agent runs `sh -c <agent_script>` in the worktree."""
    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)
    origin, repo, state = base / "origin.git", base / "repo", base / "state"
    git("init", "-q", "--bare", "-b", "main", str(origin), cwd=base)
    git("init", "-q", "-b", "main", str(repo), cwd=base)
    for key, value in (("user.email", "t@example.com"), ("user.name", "t"), ("commit.gpgsign", "false")):
        git("config", key, value, cwd=repo)
    (repo / ".factory.toml").write_text(
        f'[repo]\nname = "demo"\n\n[agent]\ncommand = ["sh", "-c", {agent_script!r}]\n{extra_toml}'
    )
    (repo / ".factory/processes").mkdir(parents=True)
    (repo / ".factory/processes/qa.json").write_text(json.dumps(QA_FLOW, indent=2))
    git("add", ".", cwd=repo)
    git("commit", "-q", "-m", "init", cwd=repo)
    git("remote", "add", "origin", str(origin), cwd=repo)
    git("push", "-q", "origin", "main", cwd=repo)
    os.environ["FACTORY_ENGINE_STATE"] = str(state)
    return repo, state, tmp

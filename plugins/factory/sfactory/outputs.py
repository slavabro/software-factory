"""What a step leaves (D-31, docs/designs/outputs.md section 2): a result, repo changes and kept files.

    folder(run, step, attempt) -> Path      the step's output folder, `$FACTORY_OUT`: whatever it saves there is kept
    result_path(folder) -> Path             `$FACTORY_RESULT`: an optional JSON file, {"summary": …, "links": […]}
    snapshot(root) -> str                   the working tree as a git tree id, committed or not (nothing is staged)
    changes(root, before, after, rules)     each changed path with its kind and its added and removed lines
    commit(root, paths, message) -> str     commit what a step left uncommitted, only its own paths
    kept(folder) -> list                    the files a step kept: name, bytes, sha256
    sort_rules(cfg) / kind_of(path, rules)  code, tests, docs, config or schema: the project's globs, then the defaults

The same functions serve every executor: a developer's session (`factory sdlc run`) and the engine. Folders live in
the factory's state folder beside the run log, never in the repo; the run log keeps what was found in them.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import runlog
from .sdlc import FILE_NAME  # noqa: F401  a kept file's name, as `makes` and inputs name it

KINDS = ("code", "tests", "docs", "config", "schema")  # how a changed file is sorted; code is what nothing else claims
# Checked in this order after a project's own globs. Shared by every project; a project adds its own in `[files]`.
DEFAULT_GLOBS: dict[str, tuple[str, ...]] = {
    "tests": ("tests/**", "test/**", "**/__tests__/**", "**/test_*.*", "**/*_test.*", "**/*.test.*", "**/*.spec.*",
              "**/testdata/**", "**/fixtures/**"),
    "schema": ("**/migrations/**", "**/*.sql", "**/schema.prisma", "**/schema.graphql"),
    "docs": ("docs/**", "**/*.md", "**/*.mdx", "**/*.rst", "**/*.adoc", "LICENSE*", "**/CHANGELOG*"),
    "config": (".factory.toml", ".factory/**", ".github/**", ".gitignore", ".gitattributes", ".editorconfig",
               "**/*.toml", "**/*.yml", "**/*.yaml", "**/*.ini", "**/*.cfg", "**/package.json", "**/tsconfig*.json",
               "**/Dockerfile*", "**/docker-compose*", "**/Makefile", "**/.env.example", "**/*.lock",
               "**/package-lock.json", "**/requirements*.txt"),
}
RESULT_NAME = "result.json"  # beside the folder, not in it: kept files are only what the step chose to keep


def root() -> Path:
    """Where output folders live: beside the run log (so `FACTORY_RUNS_DB` moves both, as tests do)."""
    return runlog.db_path().parent / "outputs"


def folder(run_id: str, step: str, attempt: int) -> Path:
    return root() / run_id / f"{step}-{attempt}"


def result_path(out: Path) -> Path:
    return out.parent / f"{out.name}.{RESULT_NAME}"


# ---- sorting changed files -----------------------------------------------------------------------------------------

@lru_cache(maxsize=512)
def _glob_re(pattern: str) -> re.Pattern[str]:
    """A glob as a regex over a repo-relative POSIX path: `**` any folders (or none), `*` within one name, `?` one
    character. A pattern without a slash matches at any depth, like .gitignore."""
    if "/" not in pattern:
        pattern = "**/" + pattern
    out, i = "", 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif c == "*":
            out, i = out + "[^/]*", i + 1
        elif c == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(c), i + 1
    return re.compile(out + r"\Z")


def matches(path: str, pattern: str) -> bool:
    return bool(_glob_re(pattern).match(path))


def sort_rules(cfg: Any) -> list[tuple[str, tuple[str, ...]]]:
    """(kind, globs) in the order they are tried: the project's `[files]` (code first, so it can claim a path back),
    then the factory's defaults. A path nothing claims is code."""
    files = getattr(cfg, "files", None)
    own = [(k, tuple(getattr(files, k, ()) or ())) for k in KINDS] if files else []
    return [(k, g) for k, g in own if g] + [(k, DEFAULT_GLOBS[k]) for k in ("tests", "schema", "docs", "config")]


def kind_of(path: str, rules: list[tuple[str, tuple[str, ...]]]) -> str:
    for kind, globs in rules:
        if any(matches(path, g) for g in globs):
            return kind
    return "code"


def tally(files: list[dict[str, Any]]) -> dict[str, int]:
    """Changed files per kind, in KINDS order, only the kinds present."""
    counts = {k: 0 for k in KINDS}
    for f in files:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    return {k: n for k, n in counts.items() if n}


def tally_words(files: list[dict[str, Any]]) -> str:
    """"9 code · 4 tests · 1 doc", or "" when nothing changed."""
    singular = {"tests": "test", "docs": "doc"}
    return " · ".join(f"{n} {singular.get(k, k) if n == 1 else k}" for k, n in tally(files).items())


# ---- the repo before and after -------------------------------------------------------------------------------------

def _git(root: Path, *args: str, env: dict[str, str] | None = None, check: bool = True, timeout: float = 300) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, env=env, timeout=timeout)
    if check and done.returncode:
        raise OSError(f"git {' '.join(args[:3])}: {done.stderr.strip() or done.returncode}")
    return done.stdout


def is_repo(root: Path) -> bool:
    return subprocess.run(["git", "rev-parse", "--git-dir"], cwd=root, capture_output=True).returncode == 0


def snapshot(root: Path) -> str:
    """The working tree as git would commit it with `git add -A`, as a tree id, written through a scratch index so
    the repo's own index and HEAD are untouched; "" outside a git repo."""
    if not is_repo(root):
        return ""
    with tempfile.TemporaryDirectory(prefix="factory-snap-") as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))
        has_head = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd=root,
                                  capture_output=True).returncode == 0
        if has_head:
            _git(root, "read-tree", "HEAD", env=env)
        _git(root, "add", "-A", ".", env=env)
        return _git(root, "write-tree", env=env).strip()


def branch_paths(root: Path, commit: str, tree: str, default_branch: str, *, timeout: float) -> set[str] | None:
    """The paths the branch changes as of `commit` (its work as `tree`, a tree or that commit): its diff from where it
    meets the default branch, so what a merge of that branch brought in is not the branch's own. None when git cannot
    tell (`commit` is no commit, no common ancestor)."""
    for ref in (f"origin/{default_branch}", default_branch):
        found = subprocess.run(["git", "merge-base", commit, ref], cwd=root, capture_output=True, text=True,
                               timeout=timeout, stdin=subprocess.DEVNULL)
        if found.returncode == 0 and found.stdout.strip():
            names = _git(root, "diff", "--name-only", "-z", "--no-renames", found.stdout.strip(), tree, timeout=timeout)
            return {n for n in names.split("\0") if n}
    return None


def changes(root: Path, before: str, after: str, rules: list[tuple[str, tuple[str, ...]]],
            timeout: float = 300) -> list[dict[str, Any]]:
    """Each path that differs between two snapshots: {path, change (added, changed, deleted, renamed), added,
    removed (lines; None for a binary file), kind}. `timeout`: seconds each git read may take
    (`subprocess.TimeoutExpired` past it)."""
    if not before or not after or before == after:
        return []
    words = {"A": "added", "M": "changed", "D": "deleted", "R": "renamed", "T": "changed", "C": "added"}
    status: dict[str, str] = {}
    for line in _git(root, "diff", "--name-status", "-M", "--no-color", before, after, timeout=timeout).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            status[parts[-1]] = words.get(parts[0][:1], "changed")
    out = []
    for line in _git(root, "diff", "--numstat", "-M", "--no-color", before, after, timeout=timeout).splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        path = parts[2]
        if " => " in path:  # a rename: `a/{x => y}/b` or `x => y`
            path = re.sub(r"\{[^{}]* => ([^{}]*)\}", r"\1", path) if "{" in path else path.split(" => ")[-1]
            path = path.replace("//", "/")
        binary = parts[0] == "-"
        out.append({"path": path, "change": status.get(path, "changed"),
                    "added": None if binary else int(parts[0]), "removed": None if binary else int(parts[1]),
                    "kind": kind_of(path, rules)})
    return sorted(out, key=lambda f: (KINDS.index(f["kind"]), f["path"]))


def touched(root: Path, before: str, after: str) -> list[str]:
    """Every path a step changed between two snapshots, a rename's old path too (what its commit must hold)."""
    if not before or not after or before == after:
        return []
    return [p for p in _git(root, "diff", "--name-only", "--no-renames", before, after).splitlines() if p]


def uncommitted(root: Path, paths: list[str]) -> list[str]:
    """Which of `paths` differ from HEAD in the working tree (what a step left for the factory to commit)."""
    if not paths:
        return []
    found = _git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--", *paths)
    out = []
    entries = found.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        if len(entry) > 3:
            out.append(entry[3:])
            if entry[0] in "RC":  # a rename names its source next
                i += 1
        i += 1
    return out


def merging(root: Path) -> bool:
    return is_repo(root) and subprocess.run(["git", "rev-parse", "--verify", "--quiet", "MERGE_HEAD"], cwd=root,
                                            capture_output=True).returncode == 0


def conflicted(root: Path) -> list[str]:
    return [p for p in _git(root, "diff", "--name-only", "--diff-filter=U", "-z").split("\0") if p]


def catch_up(root: Path, branch: str) -> None:
    """Merge origin's `branch` into the run's worktree. The factory does it, never an agent: a merge rewrites the rule
    files (`.factory.toml`, hooks) that an agent's box rightly refuses to write. Conflicts stay in the worktree, the
    merge open, for the agent to resolve; `commit` closes it. Done already, or a merge already open: nothing."""
    if merging(root):
        return
    _git(root, "fetch", "--quiet", "origin", branch)
    done = subprocess.run(["git", "merge", "--quiet", "--no-edit", f"origin/{branch}"], cwd=root, capture_output=True,
                          text=True, timeout=300)
    if done.returncode and not (merging(root) and conflicted(root)):
        if merging(root):
            _git(root, "merge", "--abort", check=False)
        raise OSError(f"origin/{branch} could not be merged into the run's branch: {done.stderr.strip()[:500]}")


def commit(root: Path, paths: list[str], message: str) -> str:
    """Commit only `paths` (what the step touched and left uncommitted), with the repo's own hooks and identity.
    A merge `catch_up` left open is committed whole, once no file of it still holds a conflict marker (OSError names
    those that do). Returns the new commit, or "" when there was nothing to commit."""
    if merging(root):
        open_ = conflicted(root)
        marked = [p for p in open_ if (root / p).is_file()
                  and re.search(rb"(?m)^(<<<<<<<|>>>>>>>) ", (root / p).read_bytes())]
        if marked:
            raise OSError("conflicts left unresolved in " + ", ".join(marked))
        if touch := [*open_, *uncommitted(root, paths)]:
            _git(root, "add", "-A", "--", *dict.fromkeys(touch))
        _git(root, "commit", "-q", "-m", message)
        return _git(root, "rev-parse", "HEAD").strip()
    left = uncommitted(root, paths)
    if not left:
        return ""
    _git(root, "add", "-A", "--", *left)
    _git(root, "commit", "-q", "-m", message, "--only", "--", *left)
    return _git(root, "rev-parse", "HEAD").strip()


def head(root: Path) -> str:
    return _git(root, "rev-parse", "--verify", "--quiet", "HEAD", check=False).strip()


# ---- kept files and the result -------------------------------------------------------------------------------------

def kept(out: Path) -> list[dict[str, Any]]:
    """Every file under the output folder (folders inside it kept by their relative path), sorted by name."""
    if not out.is_dir():
        return []
    found = []
    for path in sorted(p for p in out.rglob("*") if p.is_file() and not p.is_symlink()):
        data = path.read_bytes()
        found.append({"name": path.relative_to(out).as_posix(), "bytes": len(data),
                      "sha256": hashlib.sha256(data).hexdigest()})
    return found


def read_result(out: Path) -> tuple[str, list[dict[str, str]], str]:
    """(summary, links, problem) from the step's result file; a file that isn't the agreed shape is a problem,
    never a failure of the step."""
    path = result_path(out)
    if not path.is_file():
        return "", [], ""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        return "", [], f"{path.name}: not JSON ({e})"
    if not isinstance(data, dict):
        return "", [], f"{path.name}: must be an object"
    summary = data.get("summary", "")
    links = data.get("links", [])
    problem = ""
    if not isinstance(summary, str):
        summary, problem = "", "summary must be text"
    if not isinstance(links, list) or not all(
            isinstance(x, dict) and isinstance(x.get("url"), str) and x["url"].startswith(("https://", "http://"))
            for x in links):
        links, problem = [], "links must be a list of {label, url} with an http(s) url"
    return summary.strip()[:2000], [{"label": str(x.get("label") or x["url"]), "url": x["url"]}
                                    for x in links], problem


def read_cause(out: Path) -> str:
    """The words a script step's command left in its result file for why it failed (`cause`), when it names that itself
    (a gate's open findings): what two of its tries are told apart by (flow.failure_text). "" when none."""
    try:
        data = json.loads(result_path(out).read_text())
    except (OSError, ValueError):
        return ""
    said = data.get("cause", "") if isinstance(data, dict) else ""
    return said if isinstance(said, str) else ""


def read_facts(out: Path) -> dict[str, str]:
    """What a script step's command knows about how it failed and left in its result file (`facts`: {name: text},
    e.g. the commit it failed against), each kept as it is: part of the failure's cause, never masked like its words
    (flow.cause_key). {} when none; what isn't {name: text} is left out."""
    try:
        data = json.loads(result_path(out).read_text())
    except (OSError, ValueError):
        return {}
    said = data.get("facts", {}) if isinstance(data, dict) else {}
    return {k: v for k, v in said.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(said, dict) else {}


def read_retry_after(out: Path) -> str:
    """When the failure a step's command left in its result file says it may be tried again (`retry_after`, an ISO
    time: a service's own Retry-After), else "". The world's rerun waits for it in place of the engine's pause."""
    try:
        data = json.loads(result_path(out).read_text())
    except (OSError, ValueError):
        return ""
    said = data.get("retry_after", "") if isinstance(data, dict) else ""
    return said if isinstance(said, str) else ""


def causes_path(run_id: str, step: str) -> Path:
    """What a step's failures were in a run, and each time a person said it goes on after one came again (flow.py,
    `_failed_again`): one JSON line each, in the run's own folder beside its attempts' folders."""
    return root() / run_id / f"{step}.causes.jsonl"


def read_outcome(out: Path) -> str:
    """The outcome word a script step left in its result file ("" when none, or the file is not the agreed shape)."""
    try:
        data = json.loads(result_path(out).read_text())
    except (OSError, ValueError):
        return ""
    word = data.get("outcome", "") if isinstance(data, dict) else ""
    return word if isinstance(word, str) else ""


def read_events(out: Path) -> list[dict[str, Any]]:
    """The events a script step left in its result file for the runner to deliver once it is ok: `events`, each
    {"event": "source.what", "data": {name: text}}. What isn't that shape is left out."""
    path = result_path(out)
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except (OSError, ValueError):
        return []
    found = data.get("events", []) if isinstance(data, dict) else []
    return [{"event": e["event"], "data": {str(k): str(v) for k, v in (e.get("data") or {}).items()}}
            for e in found if isinstance(e, dict) and isinstance(e.get("event"), str)
            and re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+", e["event"]) and isinstance(e.get("data", {}), dict)]


def read_waits(out: Path) -> dict[str, str] | None:
    """What a script step's command says it waits for, from its result file: `waits`, the data the event must hold
    ({"pr": "12"}), its block naming which events it may wait on. None when it waits for nothing (the step is done)."""
    path = result_path(out)
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except (OSError, ValueError):
        return None
    found = data.get("waits") if isinstance(data, dict) else None
    if not isinstance(found, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in found.items()):
        return None
    return dict(found)


def read_about(out: Path) -> str:
    """What a waiting step's wait is about, from its result file: `about`, a pull request's url, which the engine may
    listen to while the step waits; "" when it names none."""
    path = result_path(out)
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except (OSError, ValueError):
        return ""
    about = data.get("about") if isinstance(data, dict) else None
    return about if isinstance(about, str) and about.startswith("https://") else ""


def read_starts(out: Path) -> list[dict[str, Any]]:
    """What a script step hands over once it is ok: `starts`, each {"action"} and, when the action takes them,
    "subject", "flow" (else the bound one), "given" (its inputs), "data" (the new run's own) and "note" (why, in words
    the new run's page shows). What isn't that shape is left out; every one that is, is read. Whether the step's
    block may start the action, the spend switch and the run places are the engine's checks (engine/handover.py)."""
    path = result_path(out)
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except (OSError, ValueError):
        return []
    found = data.get("starts") if isinstance(data, dict) else None
    return [{"action": s["action"], "subject": s.get("subject", ""), "flow": s.get("flow", ""),
             "note": s.get("note", ""), **{part: {str(k): str(v) for k, v in s.get(part, {}).items()} for part in ("given", "data")}}
            for s in (found if isinstance(found, list) else []) if isinstance(s, dict) and s.get("action")
            and all(isinstance(s.get(k, ""), str) for k in ("action", "subject", "flow", "note"))
            and all(isinstance(s.get(k, {}), dict) for k in ("given", "data"))]


def kept_file(run_id: str, seq: int, name: str) -> Path | None:
    """A kept file of a recorded step attempt, by its name; None when there is no such file (never a path outside
    the step's folder)."""
    row = next((o for o in runlog.outputs(run_id) if o["seq"] == seq), None)
    if row is None or name not in {k["name"] for k in row["kept"]}:
        return None
    base = folder(run_id, row["step"], row["attempt"]).resolve()
    target = (base / name).resolve()
    return target if target.is_relative_to(base) and target.is_file() else None

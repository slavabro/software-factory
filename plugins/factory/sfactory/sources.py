"""Sources: facts a step can be given as an input (D-31, docs/designs/outputs.md section 3), each made into a file when
the step starts, from the run's repo and its record. A step names one as `{"source": NAME}`; `factory sdlc check`
refuses a name not here. Each reads only the repo, the run log and, for GitHub's, the `gh` command.

    SOURCES: {name: what it gives}
    make(name, root, run, dest) -> Path       the source written into `dest` (a file); SourceError when it can't be
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import gh, runlog



class SourceError(RuntimeError):
    """A source that could not be made: the step that needs it fails with this reason."""


@dataclass(frozen=True)
class Source:
    does: str
    make: Callable[[Path, runlog.Run], str]


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise SourceError(f"git {' '.join(args[:2])}: {done.stderr.strip() or done.returncode}")
    return done.stdout


def last_release(root: Path) -> str:
    """The latest tag reachable from HEAD, or "" when the repo has none."""
    done = subprocess.run(["git", "describe", "--tags", "--abbrev=0"], cwd=root, capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def _task(root: Path, run: runlog.Run) -> str:
    lines = [f"# The run's task\n", f"- Run: {run.id} ({run.process})", f"- Acts on: {run.about or 'the project'}"]
    if run.event:
        lines.append(f"- Started by: {run.event}")
    lines += [f"- {k}: {v}" for k, v in sorted(run.data.items())]  # what it was given: a release's tag, an input
    if key := run.on("task"):
        lines += ["", *_the_task(root, key)]
    return "\n".join(lines) + "\n"


def _the_task(root: Path, key: str) -> list[str]:
    """The task a run works on, from the project's tracker: its fields, its design file (the one owner of where it is,
    `board.design_file`), the ask and the comments that add to it. What `factory task show` and `factory task
    design-path` say, given once by code so no agent step looks them up (engineering rules §7)."""
    from . import board, config
    from .tasks import settings as settings_mod
    from .tasks.port import TrackerError, open_tracker

    try:
        cfg = config.load(root)
        settings = settings_mod.load(cfg)
        task = open_tracker(settings, cfg.root, cfg.project).get(key) if settings else None
    except (TrackerError, ValueError, OSError) as e:
        return [f"The task could not be read from the tracker: {e}"]
    if task is None:
        return [f"No task {key} on the project's board."]
    path, exists = board.design_file(cfg.root, settings.designs, task)
    lines = [f"- Task: {task.key} {task.title}"]
    lines += [f"- {name}: {value}" for name, value in (
        ("Kind", task.kind), ("Status", task.status), ("Parent", task.parent), ("Size", task.size),
        ("Priority", task.priority), ("Blocked by", ", ".join(task.blocked_by)), ("Link", task.url)) if value]
    lines.append(f"- Design file: {path} ({'it exists' if exists else 'not written yet: write it there'})")
    lines += ["", "## The ask", "", task.body.strip() or "(no description)"]
    for c in task.comments:  # part of the ask: whoever reads the task reads them
        lines += ["", f"### Comment by {c.get('author') or 'someone'}, {str(c.get('at', ''))[:16].replace('T', ' ')}",
                  "", str(c.get("body", "")).strip()]
    return lines


def _diff(root: Path, run: runlog.Run) -> str:
    """Everything the run has changed so far: from the tree its first step started on to the working tree now."""
    from . import outputs

    left = [o for o in runlog.outputs(run.id) if o["base"]]
    if not left:
        return "# The run's changes\n\nNothing has changed yet.\n"
    now = outputs.snapshot(root)
    stat = _git(root, "diff", "--stat", left[0]["base"], now)
    patch = _git(root, "diff", "--no-color", left[0]["base"], now)
    return f"# The run's changes\n\n```\n{stat}```\n\n```diff\n{patch}```\n"


def _commits(root: Path, run: runlog.Run) -> str:
    tag = last_release(root)
    span = [f"{tag}..HEAD"] if tag else ["HEAD"]
    log = _git(root, "log", "--no-merges", "--format=- %h %s (%an, %as)", *span)
    since = f"since {tag}" if tag else "in the whole history (no release tag yet)"
    return f"# Commits {since}\n\n{log or 'None.'}\n"


def _merged_prs(root: Path, run: runlog.Run) -> str:
    if shutil.which("gh") is None:
        raise SourceError("merged-prs-since-release needs the GitHub CLI (gh) on PATH")
    tag = last_release(root)
    search = "is:merged"
    if tag:
        date = _git(root, "log", "-1", "--format=%cs", tag).strip()
        search += f" merged:>={date}"

    def read(limit: int) -> list[Any]:
        done = gh.call(root, "pr", "list", "--state", "merged", "--search", search, "--limit", str(limit),
                       "--json", "number,title,url,author,mergedAt,labels,body", timeout=120)
        if done.returncode:
            raise SourceError(f"gh pr list: {done.stderr.strip() or done.returncode}")
        try:
            return list(json.loads(done.stdout or "[]"))
        except ValueError:
            raise SourceError("gh pr list: not JSON") from None
    prs = gh.every(read)
    since = f"since {tag}" if tag else "(no release tag yet)"
    lines = [f"# Pull requests merged {since}\n"]
    if len(prs) >= gh.SEARCH_RESULTS:
        lines.append(f"GitHub's search gives at most {gh.SEARCH_RESULTS} pull requests: these are the newest.\n")
    for pr in sorted(prs, key=lambda p: p.get("mergedAt", "")):
        labels = ", ".join(x.get("name", "") for x in pr.get("labels", []))
        lines.append(f"## #{pr['number']} {pr['title']}\n\n{pr.get('url', '')} · {pr.get('author', {}).get('login', '')}"
                     f" · merged {str(pr.get('mergedAt', ''))[:10]}" + (f" · {labels}" if labels else "") + "\n\n"
                     + (pr.get("body") or "").strip() + "\n")
    return "\n".join(lines) if prs else lines[0] + "\nNone.\n"


def _repo_map(root: Path, run: runlog.Run) -> str:
    """The repo's folders with their file counts and kinds, and its top-level files: the outline an architecture or
    README writer starts from."""
    from . import config, outputs

    files = [f for f in _git(root, "ls-files").splitlines() if f]
    rules = outputs.sort_rules(config.load(root)) if (root / config.CONFIG_NAME).is_file() else outputs.sort_rules(None)
    folders: dict[str, dict[str, int]] = {}
    for f in files:
        parts = f.split("/")
        key = "/".join(parts[:2]) + "/" if len(parts) > 2 else (parts[0] + "/" if len(parts) == 2 else "(top level)")
        kinds = folders.setdefault(key, {})
        kind = outputs.kind_of(f, rules)
        kinds[kind] = kinds.get(kind, 0) + 1
    lines = [f"# Map of the repository ({len(files)} files)\n"]
    for key in sorted(folders):
        lines.append(f"- {key} " + ", ".join(f"{n} {k}" for k, n in sorted(folders[key].items())))
    top = [f for f in files if "/" not in f]
    lines.append("\n## Top-level files\n\n" + "\n".join(f"- {f}" for f in top))
    return "\n".join(lines) + "\n"


SOURCES: dict[str, Source] = {
    "task": Source("what the run acts on, what it was given (its data: a release's tag), and the event that started it; "
                   "for a task, its fields, design file, ask and comments (every agent step of a run on a task is "
                   "given it)", _task),
    "diff": Source("everything the run has changed so far, as a patch", _diff),
    "commits-since-release": Source("the commits since the latest release tag", _commits),
    "merged-prs-since-release": Source("the pull requests merged since the latest release tag, with their "
                                       "descriptions (needs gh)", _merged_prs),
    "repo-map": Source("the repo's folders with their file counts by kind, and its top-level files", _repo_map),
}


def make(name: str, root: Path, run: runlog.Run, dest: Path) -> Path:
    source = SOURCES.get(name)
    if source is None:
        raise SourceError(f"no source `{name}` (known: {', '.join(SOURCES)})")
    try:
        text = source.make(root, run)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SourceError(f"{name}: {e}") from None
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text)  # whole: the step reads it a part at a time if it must
    return dest

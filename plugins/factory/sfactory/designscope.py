"""What a design says it will change and what must be done before it: the files of its `## Files to Create/Modify`
table, their one list (`table`), and the fenced toml block under its `## Scope` heading, as its looks are the block
under `## Looks` (look/spec.py):

    blocked_by = ["482"]                              the tasks that must be done first, by key (optional)

One reader, and what reads it:
- the check after every step that writes the design (`factory task step scope`) refuses a design without a valid
  table or block, and one whose files make a page a person sees (`pages`) while it declares no look; it writes its
  blockers into the task's `blocked_by` (tasks/steps.py), so the start of a run refuses a task with an open blocker;
- the brief before a person approves the design (brief.py, the Scope view) lists the declared files that are the
  project's rules (`rules`) and those a change in flight also changes (`in_flight`);
- the guard (agentsandbox, rulesguard) lets the build write exactly the rules files the approved design declares
  (`allowed`), and nothing else of the rules (decision 3 of the delivery plan).
- the step after the build (`factory task step widened`) names the rules files the design lists beyond the approved
  ones, and the flow takes the run back to the approval for them.
"""

from __future__ import annotations

import fnmatch
import glob
import json
import re
import subprocess
import tomllib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import config as config_mod
from .look.spec import BLOCK, section

if TYPE_CHECKING:
    from . import runlog, sdlc

HEADING = re.compile(r"^## Scope\s*$", re.M)
KEYS = {"blocked_by"}
TASK_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")  # tasks/model.py KEY
DESIGN_SET = "design"  # the review set of the decision that approves a design (catalog [review_sets.design])
APPROVED = "approved"
PR_LIMIT = 100


@dataclass(frozen=True)
class Scope:
    files: tuple[str, ...]
    blocked_by: tuple[str, ...] = ()


def _path_problem(path: object) -> str:
    if not isinstance(path, str) or not path.strip():
        return "is not a path"
    if "{" in path or "}" in path:
        return "names several files: write one row per file"
    if path.startswith("/") or path.endswith("/") or ".." in path.split("/") or any(c in path for c in "*?["):
        return "is a file's path from the repo's root: no leading or trailing /, no .., no wildcard"
    return ""


FILES_HEADING = re.compile(r"^## Files to Create/Modify\s*$", re.M)
ACTIONS = ("Create", "Modify", "Delete")


@dataclass(frozen=True)
class Row:
    path: str
    action: str
    description: str


def table(text: str) -> tuple[list[Row], list[str]]:
    """(the rows, the problems) of the design's Files table: the one list of the files the build creates, changes or
    deletes, each with its action and why. Its `File` cell is the path, in backticks or bare."""
    body = section(text, FILES_HEADING)
    if not body.strip():
        return [], ["the design has no `## Files to Create/Modify` table: one row (`#`, `File`, `Action`, "
                    "`Description`) for every file the build creates, changes or deletes"]
    lines = [[c.strip() for c in line.strip().strip("|").split("|")] for line in body.splitlines()
             if line.strip().startswith("|")]
    if not lines:
        return [], ["the `## Files to Create/Modify` section holds no table"]
    head = [c.lower() for c in lines[0]]
    if "file" not in head or "action" not in head:
        return [], ["the Files table's header names a `File` and an `Action` column"]
    at, act = head.index("file"), head.index("action")
    said = head.index("description") if "description" in head else None
    rows, problems = [], []
    for cells in lines[1:]:
        if all(set(c) <= set("-: ") for c in cells) or len(cells) <= max(at, act):
            continue  # the separator row
        path = cells[at].strip("`").strip()
        if why := _path_problem(path):
            problems.append(f"Files table: `{path}` {why}")
            continue
        if cells[act] not in ACTIONS:
            problems.append(f"Files table: `{path}`: Action is {', '.join(ACTIONS[:-1])} or {ACTIONS[-1]}, not `{cells[act]}`")
        rows.append(Row(path, cells[act], cells[said] if said is not None and said < len(cells) else ""))
    if not rows and not problems:
        problems.append("the Files table lists no file")
    return rows, problems


def read(text: str, strict: bool = False) -> tuple[Scope | None, list[str]]:
    """(the scope, the problems) of a design's text. Its files are the Files table's (`table`, their one owner); its
    `## Scope` block, when it has one, holds only `blocked_by`: the tasks that must be done first.

    A design approved before the table owned the list carries `files` in its Scope block (`carrying_files` finds
    them): read as it was approved, those are its files, so a run in flight keeps what a person approved. `strict`
    (the check of a design written or edited now) refuses the key: the table is the list."""
    rows, from_table = table(text)
    problems: list[str] = []
    keys: list[str] = []
    listed: list[str] | None = None
    if HEADING.search(text):
        blocks = BLOCK.findall(section(text, HEADING))
        if len(blocks) > 1:
            problems.append("the `## Scope` section holds at most one ```toml block")
        elif blocks:
            try:
                raw = tomllib.loads(blocks[0])
            except tomllib.TOMLDecodeError as e:
                return None, [*problems, f"the `## Scope` block is not valid toml: {e}"]
            if "files" in raw:
                given = raw["files"] if isinstance(raw["files"], list) else []
                if strict:
                    problems.append("`## Scope` `files`: move these to the Files table: " + ", ".join(map(str, given)))
                else:
                    listed = [str(f) for f in given]
                    problems += [f"`## Scope`: `{f}` {why}" for f in listed if (why := _path_problem(f))]
            problems += [f"`## Scope`: unknown key `{k}` (only {', '.join(sorted(KEYS))})"
                         for k in sorted(set(raw) - KEYS - {"files"})]
            blocked = raw.get("blocked_by", [])
            if not isinstance(blocked, list):
                problems.append("`## Scope`: `blocked_by` is a list of task keys")
                blocked = []
            keys = [str(b).strip().lstrip("#") for b in blocked]
            problems += [f"`## Scope`: `{b}` in `blocked_by` is not a task key" for b in keys if not TASK_KEY.fullmatch(b)]
    if listed is None:  # the table is the list; as approved with the block's own list, the table was only its copy
        problems = from_table + problems
    if problems:
        return None, problems
    return Scope(tuple(dict.fromkeys(listed if listed is not None else (r.path for r in rows))),
                 tuple(dict.fromkeys(keys))), []


LISTS = (("Create", "New Files", "new"), ("Modify", "Modified Files", "modified"), ("Delete", "Deleted Files", "deleted"))
LIST_HEADINGS = re.compile(r"^## (?:New|Modified|Deleted) Files\s*$", re.M)
TOTALS = re.compile(r"^Totals:.*\n?", re.M)
AFTER_LISTS = ("## Promises That Change", "## Key Decisions", "## Open Questions", "## Approval")  # review-template.md


def review_lists(rows: Sequence[Row]) -> str:
    """REVIEW.md's file lists, drawn from the Files table: a section per action that has files, each file with its
    Description (written for the person approving), then the totals."""
    parts = []
    for action, heading, _ in LISTS:
        mine = [r for r in rows if r.action == action]
        if mine:
            parts.append(f"## {heading}\n\n" + "".join(f"- `{r.path}`\n  {r.description}\n" for r in mine))
    totals = ", ".join(f"{sum(r.action == action for r in rows)} {word}" for action, _, word in LISTS)
    return "\n".join(parts) + f"\nTotals: {totals}\n"


def with_lists(review: str, lists: str) -> str:
    """`review` (a REVIEW.md) with its file lists and totals replaced by `lists`, where the template puts them: before
    the first of the sections that follow them, else at the end. Everything else stays as written."""
    text = TOTALS.sub("", review)
    while found := LIST_HEADINGS.search(text):
        after = re.search(r"^## ", text[found.end():], re.M)
        text = text[:found.start()] + (text[found.end() + after.start():] if after else "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    at = min((i for h in AFTER_LISTS if (i := text.find(h)) >= 0), default=len(text))
    head, tail = text[:at].rstrip("\n"), text[at:]
    return f"{head}\n\n{lists}" + (f"\n{tail}" if tail else "")


def carrying_files(cfg: config_mod.Config) -> list[str]:
    """The project's designs whose Scope block still lists `files` (written before the Files table owned the list),
    for `factory sdlc check` to name: each is read as approved, and moves its list to the table when next edited."""
    found = []
    pattern = designs_pattern(cfg).replace("{key}", "*").replace("{slug}", "*")
    for path in sorted(cfg.root.glob(pattern)):
        text = path.read_text(errors="replace")
        blocks = BLOCK.findall(section(text, HEADING)) if HEADING.search(text) else []
        if blocks and re.search(r"^\s*files\s*=", blocks[0], re.M):
            found.append(path.relative_to(cfg.root).as_posix())
    return found


def rules(cfg: config_mod.Config, files: Iterable[str]) -> list[str]:
    """The files among `files` that hold the project's rules (config.protected_paths): what no step may change, unless
    an approved design names it."""
    protected = config_mod.protected_paths(cfg)
    return [f for f in files if any(f == p or f.startswith(p.rstrip("/") + "/") for p in protected)]


DESIGNER = "designer"  # the lens that reviews what a person sees (sdlc/lenses.toml): its paths are the page code


def pages(cfg: config_mod.Config, files: Iterable[str]) -> list[str]:
    """The files among `files` that make a page a person sees, where the project can look at one: the paths its
    designer lens covers (the factory's globs and the project's `when_also`), when `[look] serve` serves its app. []
    when it has nothing to look at."""
    from . import lenses

    if not cfg.look.serve:
        return []
    globs = [g for lens in lenses.effective(cfg) if lens.name == DESIGNER and lens.enabled for g in lens.when]
    return lenses.matching(globs, list(files))


def _git(root: Path, *args: str) -> str | None:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


def at(root: Path, pattern: str, key: str, commit: str) -> str | None:
    """The text of the task's design as `commit` has it (`pattern`: tasks.toml's `designs`, board.find_design's
    rule); None when that commit has none."""
    if not commit or not root.is_dir():
        return None
    wanted = pattern.replace("{key}", glob.escape(key)).replace("{slug}", "*")
    listed = (_git(root, "ls-tree", "-r", "--name-only", commit) or "").splitlines()
    found = sorted(p for p in listed if fnmatch.fnmatchcase(p, wanted))
    return _git(root, "show", f"{commit}:{found[0]}") if found else None


def designs_pattern(cfg: config_mod.Config) -> str:
    from .tasks import settings as task_settings

    found = task_settings.load(cfg)
    return found.designs if found else task_settings.DEFAULT_DESIGNS


def approved(project: "sdlc.Project", run: "runlog.Run", root: Path) -> Scope | None:
    """The scope of the design a person approved in this run, as the run's work stood when they approved it (a later
    step's edit of the design is no approval); None when no design approval stands or the design declares none."""
    from . import flow, runlog, sdlc

    key = run.on("task")
    if not key:
        return None
    for entry in flow.plan(project, run.process):
        if entry["kind"] != "human" or sdlc.effective_review(project, entry)["set"] != DESIGN_SET:
            continue
        given = flow.decision(run, entry["id"], project.catalog.human_outcomes)
        if given is None or given.result != APPROVED:
            continue
        head = next((o["head"] for o in reversed(runlog.outputs(run.id)) if o["seq"] < given.seq and o["head"]), "")
        text = at(root, designs_pattern(project.cfg), key, head)
        return read(text)[0] if text is not None else None
    return None


def allowed(run_id: str, root: Path, branch: str = "") -> tuple[str, ...]:
    """The rules files the run's approved design declares: what the guard lets its steps write. () when there is no
    such design, or it cannot be read (the guard then holds every rule)."""
    from . import flow, runlog

    run = runlog.get(run_id) if run_id else None
    if run is None or not run.on("task"):
        return ()
    try:
        with flow.at_ref(root, config_mod.governing_ref(root, branch, run_id)) as project:
            scope = approved(project, run, root)
            return tuple(rules(project.cfg, scope.files)) if scope else ()
    except (flow.FlowError, config_mod.ConfigError, OSError, ValueError):
        return ()


def open_prs(root: Path, gh: str = "gh") -> tuple[list[dict[str, Any]], str]:
    """The open pull requests, each with its number, title, branch and files; (rows, "") or ([], why they can't be
    read)."""
    from . import gh as gh_mod

    try:
        got = gh_mod.call(root, "pr", "list", "--state", "open", "--limit", str(PR_LIMIT), "--json",
                          "number,title,headRefName,files", gh=gh, timeout=60)
        if got.returncode:
            return [], got.stderr.strip()[:200] or f"gh exited {got.returncode}"
        return json.loads(got.stdout), ""
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return [], str(e)


def in_flight(run: "runlog.Run", files: Sequence[str], prs: list[dict[str, Any]]) -> list[tuple[str, list[str]]]:
    """Each declared file that a change in flight also changes, with those changes: the project's other open runs (the
    files their steps changed, by the run log) and the open pull requests (`prs`), less this run's own branch's."""
    from . import brief, runlog

    wanted = set(files)
    where: dict[str, list[str]] = {}
    for other in runlog.open_runs():
        if other.project != run.project or other.id == run.id:
            continue
        name = f"run {other.id} ({other.process}" + (f" on {other.about}" if other.about else "") + ")"
        for f in brief.record(other)["files"]:
            if f["path"] in wanted:
                where.setdefault(f["path"], []).append(name)
    own = (_git(Path(run.root), "rev-parse", "--abbrev-ref", "HEAD") or "").strip() if Path(run.root).is_dir() else ""
    for pr in prs:
        if own and pr.get("headRefName") == own:
            continue
        for f in pr.get("files") or []:
            if f.get("path") in wanted:
                where.setdefault(f["path"], []).append(f"PR #{pr['number']} ({pr.get('title', '')})")
    return [(f, where[f]) for f in files if f in where]

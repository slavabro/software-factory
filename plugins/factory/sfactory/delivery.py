"""Delivery: the ready-made Scripts every project shares (D-31, docs/designs/outputs.md section 5). Each is a
mechanism, never a policy: where a product deploys, how its PRs merge and what its documents say stay the project's.

    open_pr(cfg, run, ...)            push the run's branch and open its PR, or update the one that is open
    publish_release(cfg, run, ...)    once the run's PR has merged, create or update the release with notes
    add_to_file(root, src, target)    put a kept file at the top (below the title) or the bottom of a repo file
    named_in(folder, run)             a file in a folder, named after the day and what the run acts on
    record_body(run)                  the run's record: steps, commits, files by kind
    pr_body(cfg, run, extra)          the run's PR body, whole, rendered from what the run recorded: its one writer
    keep_body(cfg, run, url, extra)   the run's open PR given that body again, as each step ends

`factory step open-pr|publish-release|add-to-file` runs them as a flow's script step, reading the step's inputs
($FACTORY_IN_<NAME>) and writing its result ($FACTORY_RESULT).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from . import gh as gh_mod
from . import display, outputs, runlog, targets
from .config import Config

TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]*")


class DeliveryError(RuntimeError):
    """Why a delivery step could not do its job, in words for the run page. `cause`: what failed, in the step's own
    words, when the words for the page change between two tries of the same failure (the result file's `cause`)."""

    def __init__(self, message: str, cause: str = "") -> None:
        super().__init__(message)
        self.cause = cause


def _run(args: list[str], root: Path) -> subprocess.CompletedProcess[str]:
    """git, captured, through the one door for outside commands (runner.outside: a push heard while it moves)."""
    from .runner import outside

    return outside(args, cwd=root)


def _gh(gh: str, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """`gh <args>` through `gh.call`: never a prompt, its hints for people dropped."""
    return gh_mod.call(root, *args, gh=gh)


def _said(done: subprocess.CompletedProcess[str], what: str) -> str:
    if done.returncode:
        raise DeliveryError(f"{what}: {(done.stderr or done.stdout).strip()[-400:] or done.returncode}")
    return done.stdout


def _must(args: list[str], root: Path) -> str:
    return _said(_run(args, root), " ".join(args[:3]))


def _gh_must(gh: str, root: Path, *args: str) -> str:
    return _said(_gh(gh, root, *args), " ".join(("gh", *args[:2])))


def current_branch(root: Path) -> str:
    return _must(["git", "rev-parse", "--abbrev-ref", "HEAD"], root).strip()


def _branch(cfg: Config, branch: str) -> str:
    branch = branch or current_branch(cfg.root)
    if branch == "HEAD":
        raise DeliveryError("the checkout is on no branch: start the run on one")
    if branch == cfg.default_branch:
        raise DeliveryError(f"the run's commits are on {branch}, the default branch: the factory never pushes it. "
                            "Start the run on a branch of its own")
    return branch


# ---- the run's record ---------------------------------------------------------------------------------------------


PR_LINK = re.compile(r"PR #\d+$")  # the label of the link Open the PR leaves: the run's PR
TASK_LINK = re.compile(r"Task (\S+)$")  # the label of the link a task step leaves (`tasks.steps.record`)


def fit_body(record: str, extra: str, limit: int = gh_mod.BODY_CHARS) -> str:
    """The PR body: the run's record, then `extra` (the review block a merge bar may require). `extra` is kept whole when it fits
    and the record gives way first, cut at a line with a word saying so; an `extra` that alone is too long is cut last."""
    extra = extra.strip()
    tail = ("\n\n" + extra) if extra else ""
    if len(record) + len(tail) + 1 <= limit:
        return record.rstrip() + tail + "\n"
    note = "\n\n_(the run's record is longer than a pull request body may be: the Desk's run page has all of it)_"
    room = limit - len(tail) - len(note) - 1
    cut = record[:room].rsplit("\n", 1)[0] if room > 0 else ""
    if not cut:  # the review block leaves no room for a line of the record: keep its start, say so
        said = "\n\n_(cut: the review block is longer than a pull request body may be)_"
        keep = extra[: limit - len(note) - len(said) - 1].rsplit("\n", 1)[0]
        return keep + said + note + "\n"
    return cut + note + tail + "\n"


def given_text(value: str) -> str:
    """A step's input as text: the file's content when it names one (a kept file, a template), else the text given."""
    path = Path(value) if value else None
    return path.read_text() if path is not None and path.is_absolute() and path.is_file() else value


def record_body(run: runlog.Run) -> str:
    """What the run did, for a reviewer: each step's result and what it left, then every changed file by kind."""
    by_seq = {o["seq"]: o for o in runlog.outputs(run.id)}
    rows, files = [], {}
    for s in run.steps:
        o = by_seq.get(s.seq) or {}
        left = []
        if o.get("summary"):
            left.append(o["summary"])
        if o.get("files"):
            left.append(f"changed {outputs.tally_words(o['files'])}"
                        + (f" in {o['commit_sha'][:10]}" if o.get("commit_sha") else ""))
            files.update({f["path"]: f for f in o["files"]})
        if o.get("kept"):
            names, glance = [k["name"] for k in o["kept"]], display.glance()  # the Desk's run page names every one
            left.append("kept " + ", ".join(names[:glance]) + (f" and {len(names) - glance} more" if len(names) > glance else ""))
        attempt = f" (attempt {s.attempt})" if s.attempt > 1 else ""
        rows.append(f"| {s.step}{attempt} | {s.result or 'open'} | {'; '.join(left).replace('|', '/') or '—'} |")
    lines = [f"Run `{run.id}` of **{run.process}**" + (f" for {run.subject}" if run.subject else "") + ".", "",
             "| Step | Result | What it left |", "|---|---|---|", *rows]
    if files:
        lines += ["", f"**Files** ({outputs.tally_words(list(files.values()))}):"]
        for kind in outputs.KINDS:
            paths = sorted(p for p, f in files.items() if f["kind"] == kind)
            if paths:
                lines.append(f"- {kind}: " + ", ".join(f"`{p}`" for p in paths[:40]) + (" …" if len(paths) > 40 else ""))
    return "\n".join(lines) + "\n"


def left_links(run: runlog.Run) -> list[str]:
    """The tasks the run's steps linked, other than its own subject (a task a step filed), in the order they were."""
    seen: list[str] = []
    for o in runlog.outputs(run.id):
        for link in o.get("links") or []:
            m = TASK_LINK.match(str(link.get("label", "")))
            if m and link.get("url") and not (run.target == "task" and m.group(1) == run.subject) \
                    and link["url"] not in seen:
                seen.append(str(link["url"]))
    return seen


def pr_body(cfg: Config, run: runlog.Run, extra: str) -> str:
    """The run's PR body, whole: its record, then `extra` (the open-pr step's `body` input, a review block), then its
    subject's reference as a PR names it (`targets.naming`) and the tasks it left. The one writer of the body: it is
    rendered from what the run recorded, never patched, so the steps that change it cannot race."""
    _, mention = targets.naming(cfg, run.target, run.subject)
    named = "\n".join([*([mention] if mention else []), *(f"Left for later: {url}" for url in left_links(run))])
    return fit_body(record_body(run), "\n\n".join(p for p in (extra.strip(), named) if p))


# ---- Open the PR --------------------------------------------------------------------------------------------------

def pr_for(root: Path, branch: str, gh: str, state: str = "open") -> dict[str, Any] | None:
    """The PR of a branch (open, or in any `state`), or None: the one lookup of a branch's PR. A branch used again has
    had several; its PR is the newest, which GitHub lists first: that one is all that is asked for."""
    found = json.loads(_gh_must(gh, root, "pr", "list", "--head", branch, "--state", state, "--limit", "1",
                              "--json", "number,url,state,mergedAt,title") or "[]")
    return found[0] if found else None


def open_heads(root: Path, gh: str) -> tuple[tuple[str, int], ...]:
    """(head branch, number) of every open PR of the repo."""
    found = gh_mod.every(lambda limit: json.loads(_gh_must(gh, root, "pr", "list", "--state", "open", "--limit",
                                                         str(limit), "--json", "headRefName,number") or "[]"))
    return tuple((str(p["headRefName"]), int(p["number"])) for p in found)


# Conventional Commits 1.0.0 (https://www.conventionalcommits.org/en/v1.0.0/): `feat` is a commit that adds a feature,
# `fix` one that patches a bug, and other types may be used. A task's kind names the type; one the spec has no word
# for is its own type.
CONVENTIONAL_TYPES = {"feature": "feat", "bug": "fix"}


def headline(cfg: Config, run: runlog.Run, step: str = "") -> str:
    """The one line that names a run's work, in the project's style (`[commits] style`), from what is known: the run's
    subject as shown ("#12") and its task's title and kind (`targets`). With `step` it is a commit's subject: plain,
    "#12 Build: Export to CSV"; conventional, the type its task's kind names (the flow when it has no task), the
    subject as its scope and the title ("fix(#12): Export to CSV"). Without, the PR's title: the same with no step;
    "" when the subject's title cannot be read (the PR then takes its last commit's subject)."""
    shown, _ = targets.naming(cfg, run.target, run.subject)
    found = targets.found(cfg, run.target, run.subject) if shown else None
    title = found.title if found else ""
    if not (title or step):
        return ""
    if cfg.commits.style == "conventional":
        kind = found.value if found and run.target == targets.TASK.key else ""
        return (f"{CONVENTIONAL_TYPES.get(kind, kind) or run.process}" + (f"({shown})" if shown else "")
                + f": {title or step}")
    return " ".join(p for p in (shown, f"{step}: {title}" if step and title else step or title) if p)


def open_pr(cfg: Config, run: runlog.Run | None, *, title: str = "", body: str = "", extra: str = "",
            branch: str = "", draft: bool = False, gh: str = "gh", hold: str = "") -> dict[str, Any]:
    """Push the branch (the checkout's own by default) and open its PR on the default branch, or update the body of
    the one already open. The body is `body` followed by `extra`, else the run's (`pr_body`). `hold`: a label the PR carries from
    the moment it exists (the merge gate's hold label), so no window opens in which it is green and free to merge."""
    root = cfg.root
    branch = _branch(cfg, branch)
    if not body and run is None:
        raise DeliveryError("give the PR's body (--body-file): there is no run to describe")
    text = fit_body(body, extra) if body else pr_body(cfg, run, extra)
    found = pr_for(root, branch, gh)
    if hold and found:  # a PR already open is held before anything new reaches it
        _gh(gh, root, "label", "create", hold, "--description", "held until the principal decides", "--color", "BFD4F2")
        _gh_must(gh, root, "pr", "edit", str(found["number"]), "--add-label", hold)
    _must(["git", "push", "--quiet", "-u", "origin", f"{branch}:{branch}"], root)
    body_file = outputs.root() / f"pr-body-{branch.replace('/', '-')}.md"
    body_file.parent.mkdir(parents=True, exist_ok=True)
    body_file.write_text(text)
    if hold:  # a repository with no such label gets it; one that has it refuses, which is the answer wanted
        _gh(gh, root, "label", "create", hold, "--description", "held until the principal decides", "--color", "BFD4F2")
    try:
        if found:
            _gh_must(gh, root, "pr", "edit", str(found["number"]), "--body-file", str(body_file),
                   *(["--title", title] if title else []))
            return {"number": found["number"], "url": found["url"], "branch": branch, "updated": True}
        if not title:  # the work's own name, as its commits name it (`headline`), else its last commit's subject
            title = (headline(cfg, run) if run else "") or _must(["git", "log", "-1", "--format=%s", branch], root).strip()
        made = _gh_must(gh, root, "pr", "create", "--base", cfg.default_branch, "--head", branch, "--title", title,
                      "--body-file", str(body_file), *(["--draft"] if draft else []), *(["--label", hold] if hold else []))
    finally:
        body_file.unlink(missing_ok=True)
    url = made.strip().splitlines()[-1]
    number = int(url.rstrip("/").rsplit("/", 1)[-1]) if url.rstrip("/").rsplit("/", 1)[-1].isdigit() else 0
    return {"number": number, "url": url, "branch": branch, "updated": False}


def run_pr(run: runlog.Run, opened_by: set[str]) -> str:
    """The address of the run's PR: the newest link one of the steps `opened_by` (its Open the PR steps) left; "" before
    there is one."""
    steps = {s.seq: s.step for s in run.steps}
    for o in reversed(runlog.outputs(run.id)):
        if steps.get(o.get("seq")) not in opened_by:
            continue
        for link in o.get("links") or []:
            if PR_LINK.match(str(link.get("label", ""))) and link.get("url"):
                return str(link["url"])
    return ""


def keep_body(cfg: Config, run: runlog.Run, url: str, extra: str, gh: str = "gh") -> bool:
    """The run's open PR at `url` given its body (`pr_body`) again, so it shows the run's real state to its end,
    whichever step ran last. The forge is asked only when the rendering changed since it was last given (a file beside
    the run's outputs). True when it was given. Never raises: a forge that cannot be reached is asked again at the next
    step's end."""
    text, kept = pr_body(cfg, run, extra), outputs.root() / run.id / "pr-body.md"
    try:
        if kept.is_file() and kept.read_text() == text:
            return False
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text(text)
        cwd = Path(run.root) if Path(run.root).is_dir() else None
        try:
            _said(gh_mod.call(cwd, "pr", "edit", url, "--body-file", str(kept), gh=gh), "gh pr edit")
        except BaseException:
            kept.unlink(missing_ok=True)  # not given: the next step's end asks again
            raise
        return True
    except (DeliveryError, OSError, ValueError, subprocess.SubprocessError):
        return False


# ---- Publish the release ------------------------------------------------------------------------------------------

def landed_pr(cfg: Config, branch: str, gh: str = "gh") -> dict[str, Any]:
    """The branch's PR, merged: the flow lands it first (`queue`, then `landed`), so this reads its state once and
    never waits. DeliveryError when it is missing, closed unmerged, or not merged yet."""
    pr = pr_for(cfg.root, branch, gh, "all")
    if pr is None:
        raise DeliveryError(f"no PR for {branch}: open it first (Open the PR)")
    if pr.get("mergedAt") or pr.get("state") == "MERGED":
        return pr
    if pr.get("state") == "CLOSED":
        raise DeliveryError(f"PR #{pr['number']} was closed without merging: nothing to release")
    raise DeliveryError(f"PR #{pr['number']} is not merged: the release follows its landing (put it in the lane, "
                        "and wait for the landing, before this step)")


def publish_release(cfg: Config, run: runlog.Run | None, tag: str, notes: Path, *, branch: str = "",
                    gh: str = "gh") -> dict[str, Any]:
    """The release `tag` on the default branch with `notes` as its text, once the run's PR has landed: created, or
    its notes replaced when it exists."""
    tag = (tag or (run.data.get("tag", "") if run else "")).strip()
    if not TAG.fullmatch(tag):
        raise DeliveryError(f"`{tag}` is not a tag: give the step's input `tag` (e.g. v1.4.0), or start the run with "
                            "it as its data (`factory sdlc run start … --data tag=v1.4.0`, `factory engine flow run "
                            "… --data tag=v1.4.0`)")
    if not notes.is_file():
        raise DeliveryError(f"no notes at {notes}")
    root = cfg.root
    current = branch or current_branch(root)
    pr = None if current == cfg.default_branch else landed_pr(cfg, current, gh)
    exists = _gh(gh, root, "release", "view", tag, "--json", "url")
    if exists.returncode == 0:
        _gh_must(gh, root, "release", "edit", tag, "--notes-file", str(notes))
        url = json.loads(exists.stdout or "{}").get("url", "")
        return {"tag": tag, "url": url, "updated": True, "pr": pr}
    made = _gh_must(gh, root, "release", "create", tag, "--target", cfg.default_branch, "--title", tag,
                  "--notes-file", str(notes))
    return {"tag": tag, "url": made.strip().splitlines()[-1] if made.strip() else "", "updated": False, "pr": pr}


# ---- Add to a file ------------------------------------------------------------------------------------------------

def named_in(folder: str, run: runlog.Run | None, today: str = "") -> str:
    """A file in `folder` (always a folder, with or without its trailing /) for this run: `<YYYY-MM-DD>-<the run's
    subject, else its flow>.md` (an incident report on production: docs/incidents/2026-12-06-production.md). A second
    one that day goes at the top of the same file."""
    import datetime as dt

    day = today or dt.date.today().isoformat()
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", (run.subject or run.process) if run else "notes").strip("-") or "notes"
    return f"{folder.rstrip('/')}/{day}-{name}.md"


def add_to_file(root: Path, src: Path, target: str, at: str = "top") -> Path:
    """Put `src`'s text into the repo file `target` (created when missing): at the top, below a leading `# ` title,
    or at the bottom; a blank line apart."""
    if at not in ("top", "bottom"):
        raise DeliveryError("`at` is top or bottom")
    if not src.is_file():
        raise DeliveryError(f"nothing to add: no file at {src}")
    path = (root / target).resolve() if not Path(target).is_absolute() else Path(target).resolve()
    try:
        path.relative_to(root.resolve())
    except ValueError:
        raise DeliveryError(f"{target} is outside the repo") from None
    adding = src.read_text().strip("\n") + "\n"
    old = path.read_text() if path.is_file() else ""
    if at == "bottom":
        new = (old.rstrip("\n") + "\n\n" if old.strip() else "") + adding
    else:
        lines = old.splitlines(keepends=True)
        head = 0
        if lines and lines[0].startswith("# "):
            head = 1
            while head < len(lines) and not lines[head].strip():
                head += 1
            # the title's own paragraph (what the file is) stays above what is added
            while head < len(lines) and lines[head].strip() and not lines[head].startswith("#"):
                head += 1
            while head < len(lines) and not lines[head].strip():
                head += 1
        top = "".join(lines[:head]).rstrip("\n")
        rest = "".join(lines[head:]).strip("\n")
        new = (top + "\n\n" if top else "") + adding + ("\n" + rest + "\n" if rest else "")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new)
    return path

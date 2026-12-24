"""Delivery: the ready-made Scripts every project shares (D-31, docs/designs/outputs.md section 5). Each is a
mechanism, never a policy: where a product deploys, how its PRs merge and what its documents say stay the project's.

    open_pr(cfg, run, ...)            push the run's branch and open its PR, or update the one that is open
    publish_release(cfg, run, ...)    once the run's PR has merged, create or update the release with notes
    add_to_file(root, src, target)    put a kept file at the top (below the title) or the bottom of a repo file
    named_in(folder, run)             a file in a folder, named after the day and what the run acts on
    record_body(run)                  the run's record as a PR body: steps, commits, files by kind
    keep_record(run)                  the run's record in its open PR brought up to date, as each step ends

`factory step open-pr|publish-release|add-to-file` runs them as a flow's script step, reading the step's inputs
($FACTORY_IN_<NAME>) and writing its result ($FACTORY_RESULT).
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from . import gh as gh_mod
from . import outputs, runlog
from .config import Config

WAIT_MINUTES = 45  # how long Publish the release waits for the PR to merge by default (a script step has 60)
POLL_SECONDS = 30
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]*")


class DeliveryError(RuntimeError):
    """Why a delivery step could not do its job, in words for the run page."""


def _run(args: list[str], root: Path) -> subprocess.CompletedProcess[str]:
    """git, captured."""
    return subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=300)


def _gh(gh: str, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """`gh <args>` through `gh.call`: never a prompt, its hints for people dropped."""
    return gh_mod.call(root, *args, gh=gh, timeout=300)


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

KEPT_SHOWN = 6  # kept files named per step in the record: a step that kept a folder's worth is said so, not listed
BODY_LIMIT = 60_000  # a forge refuses a PR body past its limit (GitHub: 65,536 characters); leave room for its own wrapping


RECORD_START, RECORD_END = "<!-- run record -->", "<!-- /run record -->"  # around the run's record in its PR's body
PR_LINK = re.compile(r"PR #\d+$")  # the label of the link Open the PR leaves: the run's PR


def fit_body(record: str, extra: str, limit: int = BODY_LIMIT, marked: bool = False) -> str:
    """The PR body: the run's record, then `extra` (the review block a merge bar may require). `extra` is kept whole when it fits
    and the record gives way first, cut at a line with a word saying so; an `extra` that alone is too long is cut last.
    `marked`: the record (what is kept of it) is between RECORD_START and RECORD_END, so a later step can replace it."""
    extra = extra.strip()
    tail = ("\n\n" + extra) if extra else ""
    start, end = (RECORD_START + "\n", "\n" + RECORD_END) if marked else ("", "")
    if len(start) + len(record) + len(end) + len(tail) + 1 <= limit:
        return start + record.rstrip() + end + tail + "\n"
    note = "\n\n_(the run's record is longer than a pull request body may be: the Desk's run page has all of it)_"
    room = limit - len(start) - len(end) - len(tail) - len(note) - 1
    if room < 2_000:  # the review block alone fills it: keep its start, say so, and give the record no room
        keep = extra[: limit - len(note) - 200].rsplit("\n", 1)[0]
        return keep + "\n\n_(cut: the review block is longer than a pull request body may be)_" + note + "\n"
    cut = record[:room].rsplit("\n", 1)[0]
    return start + cut + note + end + tail + "\n"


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
            names = [k["name"] for k in o["kept"]]
            left.append("kept " + ", ".join(names[:KEPT_SHOWN]) + (f" and {len(names) - KEPT_SHOWN} more" if len(names) > KEPT_SHOWN else ""))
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


# ---- Open the PR --------------------------------------------------------------------------------------------------

def pr_for(root: Path, branch: str, gh: str, state: str = "open") -> dict[str, Any] | None:
    """The PR of a branch (open, or in any `state`), or None: the one lookup of a branch's PR."""
    found = json.loads(_gh_must(gh, root, "pr", "list", "--head", branch, "--state", state, "--limit", "5",
                              "--json", "number,url,state,mergedAt,title") or "[]")
    return found[0] if found else None


def open_heads(root: Path, gh: str) -> tuple[tuple[str, int], ...]:
    """(head branch, number) of every open PR of the repo."""
    found = json.loads(_gh_must(gh, root, "pr", "list", "--state", "open", "--limit", "200",
                              "--json", "headRefName,number") or "[]")
    return tuple((str(p["headRefName"]), int(p["number"])) for p in found)


def open_pr(cfg: Config, run: runlog.Run | None, *, title: str = "", body: str = "", extra: str = "",
            branch: str = "", draft: bool = False, gh: str = "gh", hold: str = "") -> dict[str, Any]:
    """Push the branch (the checkout's own by default) and open its PR on the default branch, or update the body of
    the one already open. The body is `body`, else the run's record, followed by `extra`. `hold`: a label the PR carries from
    the moment it exists (the merge gate's hold label), so no window opens in which it is green and free to merge."""
    root = cfg.root
    branch = _branch(cfg, branch)
    if not body and run is None:
        raise DeliveryError("give the PR's body (--body-file): there is no run to describe")
    text = fit_body(body, extra) if body else fit_body(record_body(run), extra, marked=True)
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
        if not title:
            title = (f"{run.process}: {run.subject}" if run and run.subject
                     else _must(["git", "log", "-1", "--format=%s", branch], root).strip())
        made = _gh_must(gh, root, "pr", "create", "--base", cfg.default_branch, "--head", branch, "--title", title,
                      "--body-file", str(body_file), *(["--draft"] if draft else []), *(["--label", hold] if hold else []))
    finally:
        body_file.unlink(missing_ok=True)
    url = made.strip().splitlines()[-1]
    number = int(url.rstrip("/").rsplit("/", 1)[-1]) if url.rstrip("/").rsplit("/", 1)[-1].isdigit() else 0
    return {"number": number, "url": url, "branch": branch, "updated": False}


def run_pr(run: runlog.Run) -> str:
    """The address of the run's PR: the newest link Open the PR left in the run's outputs; "" before there is one."""
    for o in reversed(runlog.outputs(run.id)):
        for link in o.get("links") or []:
            if PR_LINK.match(str(link.get("label", ""))) and link.get("url"):
                return str(link["url"])
    return ""


def keep_record(run: runlog.Run, gh: str = "gh") -> bool:
    """The run's record in its PR's body (between RECORD_START and RECORD_END) brought up to date, so the PR shows
    every step's result to the run's end, whichever step ran last; what is below the record (the review block, a
    task's reference) stays. Asks the forge only when the record changed since it was last kept (a file beside the
    run's outputs). True when the body changed. Never raises: a forge that cannot be read is asked again at the next
    step's end."""
    url = run_pr(run)
    if not url:
        return False
    record, kept = record_body(run), outputs.root() / run.id / "pr-record.md"
    try:
        if kept.is_file() and kept.read_text() == record:
            return False
        cwd = Path(run.root) if Path(run.root).is_dir() else None
        body = str(json.loads(_said(gh_mod.call(cwd, "pr", "view", url, "--json", "body", gh=gh), "gh pr view")
                              or "{}").get("body") or "")
        start, end = body.find(RECORD_START), body.find(RECORD_END)
        changed = False
        if 0 <= start < end:
            head, below = body[:start], body[end + len(RECORD_END):]
            made = head + fit_body(record, below, BODY_LIMIT - len(head), marked=True)
            if made.strip() != body.strip():
                body_file = outputs.root() / run.id / "pr-body.md"
                body_file.parent.mkdir(parents=True, exist_ok=True)
                body_file.write_text(made)
                try:
                    _said(gh_mod.call(cwd, "pr", "edit", url, "--body-file", str(body_file), gh=gh), "gh pr edit")
                finally:
                    body_file.unlink(missing_ok=True)
                changed = True
        kept.parent.mkdir(parents=True, exist_ok=True)
        kept.write_text(record)  # a body with no record in it (a PR opened with a body of its own) is not asked again
        return changed
    except (DeliveryError, OSError, ValueError, subprocess.SubprocessError):
        return False


# ---- Publish the release ------------------------------------------------------------------------------------------

def wait_for_merge(cfg: Config, branch: str, minutes: float, gh: str = "gh", poll: float = POLL_SECONDS,
                   clock: Any = time) -> dict[str, Any]:
    """The branch's PR once merged; DeliveryError when it is closed unmerged, missing, or still open at the limit."""
    deadline = clock.monotonic() + minutes * 60
    while True:
        pr = pr_for(cfg.root, branch, gh, "all")
        if pr is None:
            raise DeliveryError(f"no PR for {branch}: open it first (Open the PR)")
        if pr.get("mergedAt") or pr.get("state") == "MERGED":
            return pr
        if pr.get("state") == "CLOSED":
            raise DeliveryError(f"PR #{pr['number']} was closed without merging: nothing to release")
        if clock.monotonic() >= deadline:
            raise DeliveryError(f"PR #{pr['number']} is not merged after {minutes:g} minutes: release once it merges "
                                "(run the step again)")
        clock.sleep(poll)


def publish_release(cfg: Config, run: runlog.Run | None, tag: str, notes: Path, *, wait_minutes: float = WAIT_MINUTES,
                    branch: str = "", gh: str = "gh", poll: float = POLL_SECONDS, clock: Any = time) -> dict[str, Any]:
    """Once the run's PR has merged, the release `tag` on the default branch with `notes` as its text: created, or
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
    pr = None if current == cfg.default_branch else wait_for_merge(cfg, current, wait_minutes, gh, poll, clock)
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

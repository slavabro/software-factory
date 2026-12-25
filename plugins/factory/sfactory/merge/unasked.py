"""Whether a change lands without asking the person again: `factory pr unasked <n> [--step <approval>]`, the step a
delivery flow runs before its merge approval; with no step named, the approval is the one its step's `exits.unasked`
leads to in the run's flow (asked_at). Its answer is a kept file the approval's `preapproved` rule reads, so
the approval passes on its own (recorded as automatic) only when the project's own rule, applied here, says so:

- **A yes that still stands.** The person said yes at the approval, and since that head the branch gained only merges
  of the default branch whose resolution stayed within the lines the two sides conflicted on (gitrepo.beyond), with
  `[landing] ask_after_repair = "beyond"` (the default). A resolution that went beyond them asks again.
- **A flow that lands without asking** (`[landing] unasked`, none by default): the checks on the head passed, the merge
  gate's rules pass (the review block), and no path is one of the project's protected files.

Anything else asks: the person is the default.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from .. import config as config_mod
from .. import runlog, sdlc
from .checks import State, judge
from .decide import Policy, permits, short
from .forge import Forge, ForgeError
from .gitrepo import Git, GitError

KEPT = "yes.md"  # the file the approval's `preapproved.if_kept` names
WORD = "unasked"  # the word the step reports when the approval need not ask: its `exits` skip the report


def asked_at(cfg: config_mod.Config, run_id: str, step: str) -> str:
    """The approval the step `step` of run `run_id` is about: the one its `exits.unasked` leads to in the run's flow;
    "" with no run, or when the step skips to none."""
    run = runlog.get(run_id) if run_id else None
    if run is None:
        return ""
    project = sdlc.load(cfg)
    process = project.processes.get(run.process)
    if not isinstance(process, dict):
        return ""
    entry = next((s for s in sdlc._all_steps(sdlc.process_steps(project, run.process, process)) if s.get("id") == step),
                 {})
    return str((entry.get("exits") or {}).get(WORD, ""))


def carried(git: Git, run: runlog.Run | None, step: str, head: str) -> str:
    """Why the person's last yes at `step` still stands for `head`; "" when it does not."""
    yes = next((s for s in reversed(run.steps) if s.step == step and not s.auto), None) if run else None
    if yes is None or yes.result != "approved" or not yes.basis:
        return ""
    if yes.basis == head:
        return f"your yes was for this head ({short(head)})"
    try:
        git.fetch(yes.basis, head)
        since = git.merges(yes.basis, head)
        if not since or any(git.beyond(sha) for sha in since):
            return ""
    except GitError:
        return ""
    return (f"your yes for {short(yes.basis)} stands: since then only {len(since)} merge(s) of the default branch, "
            "resolved within the conflicting lines")


def unasked(cfg: config_mod.Config, policy: Policy, forge: Forge, number: int, process: str) -> str:
    """Why this flow's change lands without asking (`[landing] unasked`); "" when it asks."""
    if process not in cfg.landing.unasked:
        return ""
    try:
        pr = forge.pull_request(number)
        files = forge.files(number)
    except ForgeError:
        return ""
    if permits(pr, files, replace(policy, hold_label="")) is not None:  # its hold is the approval's to release
        return ""
    if judge(pr.checks, policy, pr.head).state is not State.PASSED:
        return ""
    if any(p.match(f) for p in policy.protected for f in files):
        return ""
    return f"{process} lands without asking ([landing] unasked): a clean review, green checks, no protected file"


def decide(cfg: config_mod.Config, policy: Policy, forge: Forge, git: Git, number: int, step: str,
           run_id: str, head: str) -> str:
    """The reason the approval at `step` need not ask, or "" when it asks."""
    run = runlog.get(run_id) if run_id else None
    if cfg.landing.ask_after_repair == "beyond" and (why := carried(git, run, step, head)):
        return why
    return unasked(cfg, policy, forge, number, run.process if run else "")


def keep(out: Path | None, why: str) -> None:
    if out is not None and why:
        out.mkdir(parents=True, exist_ok=True)
        (out / KEPT).write_text(why + "\n")

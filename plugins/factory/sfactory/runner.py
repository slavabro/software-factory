"""Run a factory capability unattended: a fresh worktree off the default branch, the repo's setup, then the agent.

The agent is whatever `[agent] command` says (Claude Code by default), so another client or a cloud runner is a
config change, not a code change. Safety: one run per repo and capability (a PID lock a dead run can't hold
forever), a timeout that kills the agent's whole process group, a scrubbed environment, and cleanup that never
deletes unpushed commits.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shlex
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import agentresult, agentsandbox, causes, envcache, identity, outputs, pin, runenv
from . import config as config_mod
from .config import CONFIG_NAME, Config
from .runenv import REPORT_REL, RUN_DIR, SCRUB

HOME = Path(os.environ.get("FACTORY_HOME", Path.home() / ".cache" / "solo"))
PRUNE_DAYS = 30

PROMPTS = {
    "efficiency": "/factory:efficiency",
}

# The agent writes its digest inside its own worktree (a path outside it is not writable in an unattended run);
# git ignores it there, and the runner copies it out before cleanup.

NOT_OPTED_IN = "not opted in"  # how a run in a repo with no .factory.toml on its default branch ends
# The runner's own ends, after causes.TIMED_OUT and below it, so no command can end with one either. _OVER_BUDGET: the
# run's hard per-run cap ([[budgets]] run_spend_usd) was passed; _BLOCKED: the agent was refused commands it needed
# (`[agent] on_denied = "fail"`).
_TIMED_OUT = causes.TIMED_OUT
_NOT_CREATED, _NOT_OPTED_IN, _INVALID_CONFIG, _SETUP_FAILED, _OVER_BUDGET, _BLOCKED = range(
    causes.TIMED_OUT - 1, causes.TIMED_OUT - 7, -1)
_ENDED = {_TIMED_OUT: causes.said(_TIMED_OUT), _OVER_BUDGET: "stopped at its spend cap", _BLOCKED: "refused commands it needed"}
RESULT_SCHEMA_NAME = "result-schema.json"  # in the run's folder: agentresult.SCHEMA, for a client that reads it from a file


def _sh(cmd: str | list[str], cwd: Path, env: dict, log, timeout: float | None = None) -> int:
    """Run `cmd` in its own process group, its output into `log`; past `timeout` seconds the group is stopped."""
    log.write(f"\n$ {cmd if isinstance(cmd, str) else shlex.join(cmd)}\n")
    log.flush()
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, shell=isinstance(cmd, str), stdout=log, stderr=subprocess.STDOUT, start_new_session=True
    )
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        stop_group(proc)
        log.write(f"\nfactory: timed out after {timeout:.0f}s; process group killed\n")
        return _TIMED_OUT
    except BaseException:
        stop_group(proc)  # our own SIGTERM/^C: take the child's whole group down with us, for good
        raise


def stop_grace() -> float:
    """How long work being stopped gets to save before what is left is killed: engine.toml's `stop_grace`, read at each
    stop (a change holds from the next)."""
    from . import engine as install

    return float(install.shared().stop_grace)
def supervise(argv: list[str], cwd: Path, env: dict, out, log, heard: agentresult.Heard,
              watch: Callable[[], str | None] | None = None) -> int:
    """Run an agent session in its own process group until it ends: no wall time bounds it. What it prints goes into
    `out` as it prints it, and is read as it comes (`heard`, its own events), never on a clock. `watch` (the run's
    spend against its cap) is asked when the session reports a reply, the only time spend moves (on each read for a
    record with no events); a reason back stops the group. A call whose own declared timeout passed with nothing heard
    is said in `log`, once for that call, and the session works on: the person stops it, as any process."""
    import codecs
    import selectors

    log.write(f"\n$ {shlex.join(argv)}\n")
    log.flush()
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            start_new_session=True)
    assert proc.stdout is not None
    decode = codecs.getincrementaldecoder("utf-8")(errors="replace").decode
    told: set[str] = set()
    heard_at, heard_ts = time.monotonic(), dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                doing = heard.doing
                due = None if doing.bound_ms is None or doing.key in told else \
                    max(0.0, heard_at + doing.bound_ms / 1000 - time.monotonic())
                if not sel.select(due):  # the bound that state declared passed with nothing heard
                    told.add(doing.key)
                    log.write(f"\nfactory: nothing heard from the session since {heard_ts}: {doing.what}, which "
                              f"declared it would end within {doing.bound_ms / 1000:g} s; it works on (stop it with "
                              f"`kill -TERM -{proc.pid}`)\n")
                    log.flush()
                    continue
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                out.write(chunk.decode(errors="replace") if "b" not in getattr(out, "mode", "") else chunk)
                out.flush()
                replies = heard.replies
                if heard.feed(decode(chunk)):
                    heard_at = time.monotonic()
                    heard_ts = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                if watch is not None and (heard.replies != replies or not heard.reads) and (reason := watch()):
                    stop_group(proc)
                    log.write(f"\nfactory: stopped — {reason}\n")
                    return _OVER_BUDGET
        return proc.wait()
    except BaseException:
        stop_group(proc)  # our own SIGTERM/^C: take the child's whole group down with us, for good
        raise
    finally:
        proc.stdout.close()


def stop_group(proc: subprocess.Popen, grace: float | None = None) -> None:
    """TERM the child's process group, wait for the child to exit up to `grace` seconds (stop_grace()), then KILL what
    ignored it, and return once the child has ended (its exit is the event: KILL cannot be refused), reaped, so what
    follows never meets it still running."""
    grace = stop_grace() if grace is None else grace
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    except ProcessLookupError:
        proc.wait()  # the group is gone already: the child is only reaped here
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # what is left of the group, whether or not the child ended on TERM
    except ProcessLookupError:
        pass
    except PermissionError:  # a member we may not signal: the child itself is ours
        proc.kill()
    proc.wait()


# Denied to every agent the factory runs, whatever a project's [agent] allows (a deny wins over an allow, so
# `Bash(factory *)` doesn't reach them): answering a decision, changing production, and reading or clearing the
# variable that marks a flow step (flow.IN_FLOW): showing the environment (`env`, `printenv`, a bare `export`),
# un-exporting or unsetting (`export -n`, `unset`), running a command in a changed one (`env …`, which also slips a
# command past the rules here), and naming it. Setting a variable of the agent's own (`export NAME=value`) is none of
# those, and runs. A guard against a step acting by accident or by a prompt injection,
# not a sandbox: the agent runs as the user (docs/factory-sdlc.md, "Who counts as a person").
FLOW_DENIED = (
    "Bash(factory engine flow answer*)", "Bash(factory sdlc run answer*)", "Bash(factory engine do answer*)",
    "Bash(factory engine flow discuss*)", "Bash(factory engine do discuss*)",  # a person's session, never an agent's
    "Bash(factory engine do production-*)", "Bash(factory engine do flow-*)", "Bash(env *)", "Bash(env)",
    "Bash(printenv*)", "Bash(unset *)", "Bash(export)", "Bash(export -*)", "Bash(*FACTORY_FLOW_RUN*)",
    # the refs and objects are the factory's to move: git plumbing that rewrites them would let a step change what judges
    # it without touching a file. What lands (the lane's CLI, a pull request's labels and state) is the guard's
    # (sfactory/guard.py LANDS), which reads a command's global options a pattern here would miss
    "Bash(git update-ref*)", "Bash(git commit-tree*)",
    "Bash(git symbolic-ref*)", "Bash(git update-index*)",
    # and every commit is the factory's (flow._close_outputs, named by flow.commit_message): what moves HEAD is not an
    # agent's. A step during which HEAD moved anyway fails as its contract (flow.head_moved)
    "Bash(git commit*)", "Bash(git merge *)", "Bash(git rebase*)", "Bash(git reset*)", "Bash(git cherry-pick*)",
    "Bash(git revert*)", "Bash(git pull*)", "Bash(git am *)",
    # what support does is the factory's: an agent proposes, and a script step acts. Every route that names it: the
    # `support` command, the `support-*` actions (`do support-close`) and the `support.*` catalog actions (`act`, `do act`)
    "Bash(factory engine*support*)",
)

# All an agent step whose block is `read_only` may use, in place of `[agent] allowed_tools`: it looks, and writes its
# answer. An allow list, because it reads logs anyone may have written: a deny list misses what it does not name.
READ_ONLY_TOOLS = (
    "Read", "Glob", "Grep", "Write", "Skill",
    "Bash(git log*)", "Bash(git show*)", "Bash(git diff*)", "Bash(git blame*)",
    "Bash(gh run view*)", "Bash(gh pr view*)", "Bash(gh pr diff*)", "Bash(gh issue view*)",
)


def _allowed(cfg: Config, tools: list[str] | None, sandboxed: bool) -> list[str]:
    """The tools the agent may use. In a sandbox every shell command is allowed (the sandbox confines what it can touch
    and the deny list forbids the outward few), so the per-command rules fall away and the shell is allowed whole; a
    narrow agent (`tools`, as a decision's brief writer) keeps exactly the tools it was given."""
    if tools is not None:
        return list(tools)
    if not sandboxed:
        return list(cfg.agent_allowed_tools)
    return [*[t for t in cfg.agent_allowed_tools if not t.startswith("Bash(")], "Bash"]


def given(cfg: Config, tools: list[str] | None = None, sandboxed: bool = False,
          deny: tuple[str, ...] = ()) -> tuple[list[str], list[str]]:
    """The allow and deny rules an agent session is given (agent_argv's `--allowedTools` and `--disallowedTools`, the
    default branch filled in): what it runs under, and what a refusal of it is read against (agentresult.blocked)."""
    denied = dict.fromkeys([*cfg.agent_disallowed_tools, *FLOW_DENIED, *deny])
    return _allowed(cfg, tools, sandboxed), [rule.replace("{default_branch}", cfg.default_branch) for rule in denied]


def session_rules(wcfg: Config, read_only: bool = False) -> tuple[list[str], list[str]]:
    """The rules a session agent_invocation starts is given: a read-only step's tools, the box when it is on."""
    return given(wcfg, list(READ_ONLY_TOOLS) if read_only else None, wcfg.agent_isolation == "sandbox")


def _placed(command: list[str], extra: list[str], resume: list[str]) -> list[str]:
    """`command` with `{args}` and `{resume}` put where it names them, else at its end."""
    out: list[str] = []
    for part in command:
        out += extra if part == "{args}" else resume if part == "{resume}" else [part]
    return out + ([] if "{args}" in command else extra) + ([] if "{resume}" in command else resume)


def agent_argv(cfg: Config, prompt: str, model: str = "", tools: list[str] | None = None,
               deny: tuple[str, ...] = (), dirs: tuple[str, ...] = (), settings: Path | None = None,
               session: str = "", resume: bool = False, interactive: bool = False,
               result_schema: Path | None = None) -> list[str]:
    """The agent command with its placeholders filled; with a model, `[agent] model_args` added. `session`: the
    session's ID; with `resume` it is continued (`[agent] resume_args`), else a new one is given that name where the
    client can (`[agent] session_args`). `interactive`: `[agent] interactive_command`, for a person at a terminal.
    `tools`: the tools it may use instead of `[agent] allowed_tools` (a narrow agent, as a decision's brief writer),
    `deny` more it may not. FLOW_DENIED is always denied. `dirs`: folders outside the worktree the step is told to use,
    each given to the agent with `[agent] dir_args`. `settings`: the run's box (isolation = "sandbox"), by which the
    client confines itself. In a tree pinned to factory code (pin.py), `[agent] plugin_args` loads that code's plugin,
    so the session's skills and hooks are the engine's build's, not the installed copy's. `result_schema`: a flow step's
    result is asked for (`[agent] result_args`), the file holding agentresult.SCHEMA."""
    allowed, denied = given(cfg, tools, settings is not None, deny)
    fill = {"{prompt}": prompt, "{allowed_tools}": ",".join(allowed), "{disallowed_tools}": ",".join(denied)}

    def filled(part: str) -> str:
        for k, v in fill.items():
            part = part.replace(k, v)
        return part.replace("{default_branch}", cfg.default_branch)

    extra: list[str] = []
    if model:
        extra += [a.replace("{model}", model) for a in cfg.agent_model_args]
    if session and not resume:
        extra += [a.replace("{session}", session) for a in cfg.agent_session_args]
    for folder in dirs:
        extra += [a.replace("{dir}", folder) for a in cfg.agent_dir_args]
    if code := pin.code():
        extra += [a.replace("{plugin}", code) for a in cfg.agent_plugin_args]
    if settings is not None:
        isolation = cfg.agent_interactive_isolation_args if interactive else cfg.agent_isolation_args
        extra += [a.replace("{settings}", str(settings)) for a in isolation]
    if result_schema is not None:
        schema = json.dumps(agentresult.SCHEMA, separators=(",", ":"))
        extra += [a.replace("{result_schema_file}", str(result_schema)).replace("{result_schema}", schema)
                  for a in cfg.agent_result_args]
    resumed = [a.replace("{session}", session) for a in cfg.agent_resume_args] if resume else []
    command = cfg.agent_interactive_command if interactive else cfg.agent_command
    # placeholders are placed first: a prompt that holds `{args}` is text, never a place
    return [filled(p) for p in _placed(command, extra, resumed)]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def acquire(lock: Path) -> bool:
    """Take the lock; take over one left by a dead process."""
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                pid = int(lock.read_text().strip() or 0)
            except (OSError, ValueError):
                pid = 0
            if pid and _alive(pid):
                return False
            lock.unlink(missing_ok=True)  # stale: its run died without cleaning up
    return False


def _git(args: list[str], cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True).stdout.strip()


def cleanup(cfg: Config, worktree: Path, prefix: str, log=None) -> str:
    """Remove the run's worktree and local branches unless a commit would be lost. Returns what it did."""
    remote = {
        line.split("refs/heads/", 1)[1]
        for line in _git(["ls-remote", "--heads", "origin", f"{prefix}*"], cfg.root).splitlines()
        if "refs/heads/" in line
    }
    local = [b.strip("* +") for b in _git(["branch", "--list", f"{prefix}*"], cfg.root).splitlines() if b.strip()]
    unpushed = []
    for b in local:
        base = f"origin/{b}" if b in remote else f"origin/{cfg.default_branch}"
        if _git(["rev-list", "--count", f"{base}..{b}"], cfg.root) not in ("", "0"):
            unpushed.append(b)
    dirty = worktree.is_dir() and bool(_git(["status", "--porcelain"], worktree))
    if unpushed or dirty:
        msg = f"kept {worktree}: unpushed commits on {', '.join(unpushed) or '—'}{' and uncommitted changes' if dirty else ''}"
    else:
        if worktree.is_dir():
            subprocess.run(["git", "worktree", "remove", "--force", str(worktree)], cwd=cfg.root, capture_output=True)
        for b in local:
            subprocess.run(["git", "branch", "-D", b], cwd=cfg.root, capture_output=True)
        msg = f"cleaned up {worktree.name} ({len(remote)} branch(es) pushed)"
    if log:
        log.write(f"\nfactory: {msg}\n")
    return msg


def prune(cfg: Config, runs: Path, days: int = PRUNE_DAYS) -> None:
    """Old run dirs whose work is all pushed go; anything with unpushed commits stays."""
    cutoff = time.time() - days * 86400
    for d in runs.glob("*-20*"):
        if d.is_dir() and d.stat().st_mtime < cutoff:
            cleanup(cfg, d, f"factory/{d.name}")
    subprocess.run(["git", "worktree", "prune"], cwd=cfg.root, capture_output=True)


def _raise_exit(*_):
    raise SystemExit(143)


def run(cfg: Config, capability: str, dry_run: bool = False, keep: bool = False) -> int:
    if capability not in PROMPTS:
        raise SystemExit(f"factory: unknown capability {capability!r} (known: {', '.join(PROMPTS)})")
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    runs = HOME / "runs" / identity.slug(cfg.project)
    logs = HOME / "logs" / identity.slug(cfg.project)
    lock = runs / f"{capability}.lock"
    log_path = logs / f"{capability}-{stamp}.log"
    report = logs / f"{capability}-{stamp}.report.md"
    worktree = runs / f"{capability}-{stamp}"
    branch = f"factory/{capability}-{stamp}"

    if dry_run:
        # Show what the run will use: the config on origin/<default_branch> (as last fetched), not the checkout's.
        ref = f"origin/{cfg.default_branch}"
        rcfg = config_mod.load_ref(cfg.root, ref)
        opted_in = subprocess.run(["git", "cat-file", "-e", f"{ref}:{CONFIG_NAME}"], cwd=cfg.root, capture_output=True).returncode == 0
        print(f"repo      {cfg.root}\nworktree  {worktree}\nbranch    {branch} (from {ref})")
        print(f"config    {ref}:{CONFIG_NAME}" + ("" if opted_in else " — missing: not opted in, a run does nothing"))
        print("setup     " + (" && ".join(rcfg.worktree_setup) or "—"))
        print(f"agent     {shlex.join(agent_argv(rcfg, PROMPTS[capability]))}")
        print(f"log       {log_path}\nreport    {report}")
        print("budget    " + ("; ".join(budget_blockers(cfg, capability)) or "within every hard limit"))
        return 0
    stopped = budget_blockers(cfg, capability)
    if stopped:
        for reason in stopped:
            print(f"factory: {capability} run for {cfg.project} not started — budget {reason}")
        print("factory: `factory cost budgets` shows every budget; raise the limit or wait for the window to reset")
        return 1
    runs.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    if not acquire(lock):
        print(f"factory: a {capability} run for {cfg.project} is already going ({lock}); skipping")
        return 0
    previous = signal.signal(signal.SIGTERM, _raise_exit)  # launchd/systemd stop → finally still cleans up

    env = runenv.start(cfg, worktree, f"{capability}-{stamp}", branch)
    created = False
    try:
        prune(cfg, runs)
        with open(log_path, "w") as log:
            log.write(f"factory {capability} run {stamp} for {cfg.root}\n")
            code = _prepare_and_run(cfg, capability, worktree, branch, env, log, log_path)
        created = code != _NOT_CREATED
        if code == _NOT_CREATED:
            return 1
        if code == _NOT_OPTED_IN:
            return 0
        if code == _TIMED_OUT:
            print(f"factory: {capability} run timed out — log {log_path}")
        collect_report(worktree, log_path, report)
        deliver(cfg, report, worktree, env, log_path)
        print(f"factory: {capability} run finished ({_ENDED.get(code, f'agent exit {code}')}) — log {log_path}")
        return code if code >= 0 else 1  # the runner's own end, or a signal's: a failure, which the line above names
    finally:
        if created and not keep:
            with open(log_path, "a") as log:
                print("factory: " + cleanup(cfg, worktree, branch, log))
        lock.unlink(missing_ok=True)
        signal.signal(signal.SIGTERM, previous)


def budget_blockers(cfg: Config, capability: str) -> list[str]:
    """Hard budgets over their limit that cover this run (sfactory/cost.py owns the rule)."""
    from . import cost  # here: cost imports usage, which imports this module

    return cost.run_blockers(cfg.root, capability)


def run_budget_watch(cfg: Config, capability: str, worktree: Path) -> Callable[[], str | None] | None:
    """A check of the run's own spend against the lowest hard `run_spend_usd` cap on it; None without one. Asked as
    the session replies (`supervise`)."""
    from . import cost, usage

    try:
        settings = cost.Settings.load(None, cfg.root)
    except Exception:  # noqa: BLE001 — a broken budget file already held the run at the gate
        return None
    cap = cost.run_cap(settings, cfg.project, capability)
    if cap is None:
        return None
    limit, source = cap
    prices = settings.prices(cfg.project)

    def check() -> str | None:
        spent = usage.spend_under(worktree, prices=prices)
        return f"spent {cost.fmt_usd(spent)} of its {cost.fmt_usd(limit)} per-run cap (set in {source})" if spent > limit else None

    return check


def agent_output_path(log_path: Path) -> Path:
    """What the agent said, readable: the run's digest."""
    return log_path.with_suffix(".agent.md")


def agent_raw_path(log_path: Path) -> Path:
    """What the agent client printed, as it printed it; `settle_agent_output` reads it into the digest."""
    return log_path.with_suffix(".agent.raw")


STOPS = {"cancelled": "the step was cancelled before the agent finished",
         "signal": "the agent was stopped by a signal (a shutdown or a restart)",
         "stuck": "it made a failing call again with nothing changed between, and was stopped"}


def settle_agent_output(cfg: Config, log_path: Path, stop: str | None = None, since: int = 0,
                        attempt: int = 0) -> agentresult.AgentResult:
    """The agent has ended or been stopped: read what it printed from `since` (the size of the raw file when this
    attempt began: one file holds every step's output), keep its message as the digest and, when the box refused
    commands, say so once. `stop` is why the engine stopped it (a key of STOPS, or None when it ended on its own); this
    only renders the reason, never infers it. Each attempt adds a section headed `attempt N`: a retried step adds to the
    digest, it never overwrites it."""
    raw = agent_raw_path(log_path)
    text = ""
    if raw.is_file():
        with open(raw, "rb") as f:
            f.seek(since)
            text = f.read().decode(errors="replace")
    result = agentresult.read(cfg.agent_result, text)
    parts = [result.message.rstrip("\n")] if result.message.strip() else []
    if note := agentresult.boxed_note(result.boxed):
        parts.append(f"Blocked by the box: {note}")
    if stop:
        why = STOPS[stop]
        parts.append(f"Stopped: {why}." + (f"\n{trail}" if (trail := agentresult.trail_note(result.trail, cfg.logs.excerpt_lines, str(raw))) else ""))
    with open(agent_output_path(log_path), "a") as out:
        if attempt:
            out.write(f"## attempt {attempt}\n\n")
        out.write("\n\n".join(parts) + "\n" if parts else "(the agent said nothing)\n")
    return result


def collect_report(worktree: Path, log_path: Path, report: Path) -> None:
    """The agent's digest file, else its final output (`claude -p` prints only its last message)."""
    written, said = worktree / REPORT_REL, agent_output_path(log_path)
    if written.is_file() and written.read_text().strip():
        shutil.copyfile(written, report)
    elif said.is_file() and said.read_text().strip():
        shutil.copyfile(said, report)


def ignore_report_dir(worktree: Path) -> None:
    """Keep the run's own folder out of git, in the repo's shared exclude file; only that folder: `.factory/` is the
    project's SDLC (processes, gates, blocks) and stays visible."""
    exclude = Path(_git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], worktree).strip())
    exclude.parent.mkdir(parents=True, exist_ok=True)
    line = f"/{RUN_DIR}/"
    lines = exclude.read_text().splitlines() if exclude.is_file() else []
    if line not in lines:
        exclude.write_text("\n".join([*lines, "", line] if lines and lines[-1] else [*lines, line]) + "\n")
    (worktree / REPORT_REL).parent.mkdir(parents=True, exist_ok=True)


def deliver(cfg: Config, report: Path, worktree: Path, env: dict, log_path: Path) -> None:
    if not report.is_file():
        print(f"factory: the run wrote no report ({report})")
        return
    print(f"factory: report {report}")
    wcfg = config_mod.governing(worktree, run=env.get(config_mod.FLOW_RUN, "")) if (worktree / CONFIG_NAME).is_file() else cfg
    if wcfg.report_with:
        with open(log_path, "a") as log:
            _sh(wcfg.report_with.replace("{file}", shlex.quote(str(report))), cfg.root, env, log, timeout=120)


@dataclass(frozen=True)
class RunPlace:
    """Where a flow run works: its worktree on a branch of its own, and its log and report, all named after the run.
    The one owner of these names: an engine run and a session run get them here (`run_place`)."""
    worktree: Path
    branch: str
    log: Path
    report: Path


def run_place(state: Path, project: str, process: str, run_id: str) -> RunPlace:
    """The place of run `run_id` of `process` in `project`, under the state directory `state`."""
    kind = f"flow-{process}"
    logs = state / "logs" / identity.slug(project) / kind
    return RunPlace(worktree=state / "worktrees" / identity.slug(project) / kind / run_id,
                    branch=f"factory/{kind}/{run_id}", log=logs / f"{run_id}.log", report=logs / f"{run_id}.report.md")


def prepare_run(cfg: Config, place: RunPlace, env: dict, *, process: str = "", ref: str = "", reuse: bool = False,
                who: str = "factory") -> tuple[int, str]:
    """A run's worktree, made and set up (`prepare_worktree`), then the preflight of its flow: a tool the flow's steps
    call that the run cannot find is refused here, in one line, not found an hour in by the step that needs it.
    Returns (0, "") or (a code, what went wrong in words, naming the log). The engine's prepare step and a session's
    `factory sdlc run start` both call it."""
    place.worktree.parent.mkdir(parents=True, exist_ok=True)
    place.log.parent.mkdir(parents=True, exist_ok=True)
    with open(place.log, "a") as log:
        log.write(f"{who}: run in {place.worktree}\n")
        code, prepared = prepare_worktree(cfg, place.worktree, place.branch, env, log, reuse=reuse, process=process,
                                          ref=ref)
        if code == 0 and prepared is not None and process:
            problems = runenv.preflight(prepared, place.worktree, env, process)
            if problems:
                said = "the flow cannot run in this environment: " + "; ".join(problems[:3]) + (
                    f" (and {len(problems) - 3} more)" if len(problems) > 3 else "")
                log.write(f"{who}: {said}\n")
                return _SETUP_FAILED, said
    messages = {
        0: "",
        _NOT_OPTED_IN: f"{NOT_OPTED_IN}: no .factory.toml on {cfg.default_branch}",
        _INVALID_CONFIG: f"the repo's .factory.toml is invalid; log {place.log}",
        _NOT_CREATED: f"could not create the worktree; log {place.log}",
        _SETUP_FAILED: f"the repo's worktree setup failed; log {place.log}",
    }
    return code, messages.get(code, f"prepare failed (code {code}); log {place.log}")


def _usable_worktree(worktree: Path, branch: str) -> bool:
    """A complete worktree on `branch` (a directory left by a worktree add that died half way is not)."""
    return _git(["rev-parse", "--abbrev-ref", "HEAD"], worktree) == branch


def prepare_worktree(
    cfg: Config, worktree: Path, branch: str, env: dict, log, reuse: bool = False, process: str = "", ref: str = ""
) -> tuple[int, Config | None]:
    """Fresh worktree off the default branch, its config, then its setup. With `reuse` (an engine retry of the same
    run) a complete worktree on `branch` is kept, and anything else at that path is removed and recreated; without
    it an existing path fails, as `factory run` always has. `ref`: what it starts at instead of the default branch; the
    branch an `origin/…` one names is fetched too. Returns (0, the worktree's config) or (code, None)."""
    if reuse and worktree.is_dir() and not any(worktree.iterdir()):
        worktree.rmdir()  # the folder the run's light steps ran in
    if reuse and worktree.is_dir() and _usable_worktree(worktree, branch):
        log.write(f"reusing worktree {worktree}\n")
    else:
        if reuse and worktree.exists():
            log.write(f"removing an incomplete worktree at {worktree}\n")
            _sh(["git", "worktree", "remove", "--force", str(worktree)], cfg.root, env, log)
            shutil.rmtree(worktree, ignore_errors=True)
            _sh(["git", "worktree", "prune"], cfg.root, env, log)
            _sh(["git", "branch", "-D", branch], cfg.root, env, log)
        wanted = [cfg.default_branch]
        if ref.startswith("origin/"):
            named = ref.removeprefix("origin/")
            wanted.append(f"+refs/heads/{named}:refs/remotes/origin/{named}")
        if _sh(["git", "fetch", "--quiet", "origin", *wanted], cfg.root, env, log) or _sh(
            ["git", "worktree", "add", "--quiet", "-b", branch, str(worktree), ref or f"origin/{cfg.default_branch}"],
            cfg.root, env, log,
        ):
            return _NOT_CREATED, None
    # The run follows the default branch's config, not a possibly stale main checkout.
    if not (worktree / CONFIG_NAME).is_file():
        log.write(f"no {CONFIG_NAME} on origin/{cfg.default_branch}: repo not opted in\n")
        return _NOT_OPTED_IN, None
    try:
        wcfg = config_mod.governing(worktree, run=env.get(config_mod.FLOW_RUN, ""))
    except config_mod.ConfigError as exc:
        log.write(f"invalid config: {exc}\n")
        return _INVALID_CONFIG, None
    ignore_report_dir(worktree)
    if wcfg.worktree_envs and not envcache.ensure(
        HOME / "envs" / identity.slug(cfg.project), wcfg.worktree_envs, worktree, env, log, process
    ):
        return _SETUP_FAILED, None
    for cmd in wcfg.worktree_setup:
        if _sh(cmd, worktree, env, log, timeout=1800):
            log.write(f"worktree setup `{cmd}` failed\n")
            return _SETUP_FAILED, None
    return 0, wcfg


def did_work(worktree: Path, before: str, folders: list[Path], since: float) -> bool:
    """Whether an agent step produced anything: the working tree is not the tree it started from (`before`, a
    snapshot), or a file in the folders it was told to save in is newer than `since`. A step refused a command that
    still did this found another way, and is not failed for the refusal."""
    if before and outputs.snapshot(worktree) != before:
        return True
    return any(p.stat().st_mtime >= since for f in folders if f.is_dir() for p in f.rglob("*") if p.is_file())


def agent_invocation(wcfg: Config, prompt: str, worktree: Path, env: dict, model: str = "",
                     dirs: tuple[str, ...] = (), edits_rules: bool = False,
                     session: str = "", resume: bool = False, interactive: bool = False,
                     read_only: bool = False, result: bool = False,
                     allowed: tuple[str, ...] = ()) -> tuple[list[str], dict] | None:
    """The agent's argv and environment for a session in `worktree`, or None when the agent CLI isn't on PATH.
    `session`, `resume`, `interactive`: which session, and for whom (`agent_argv`). `read_only`: the step's block only
    looks and reports (READ_ONLY_TOOLS). `result`: a flow step, which returns its result (agentresult.SCHEMA, kept in
    the run's folder for a client that reads it from a file). `allowed`: the rules files the run's approved design
    declares, which the agent may write (designscope.allowed)."""
    run_env = runenv.with_tools(wcfg, worktree, dict(env))
    settings = agentsandbox.write(wcfg, worktree, list(dirs), worktree / RUN_DIR, edits_rules, interactive, allowed)
    schema = None
    if result:
        schema = worktree / RUN_DIR / RESULT_SCHEMA_NAME
        schema.parent.mkdir(parents=True, exist_ok=True)
        schema.write_text(json.dumps(agentresult.SCHEMA, indent=2) + "\n")
    argv = agent_argv(wcfg, prompt, model, dirs=dirs, settings=settings, session=session, resume=resume,
                      interactive=interactive, tools=list(READ_ONLY_TOOLS) if read_only else None,
                      result_schema=schema)
    return (argv, run_env) if shutil.which(argv[0], path=run_env.get("PATH")) else None


def _prepare_and_run(cfg: Config, capability: str, worktree: Path, branch: str, env: dict, log, log_path: Path) -> int:
    """Fresh worktree off the default branch, its config and setup, then the agent. Returns the agent's exit code."""
    code, wcfg = prepare_worktree(cfg, worktree, branch, env, log, process=capability)
    if code == _NOT_CREATED:
        print(f"factory: could not create the run worktree — see {log_path}")
        return code
    if code == _NOT_OPTED_IN:
        print(f"factory: {cfg.project} has no {CONFIG_NAME} on {cfg.default_branch} — not opted in; nothing to do")
        return code
    if code or wcfg is None:
        why = "invalid config" if code == _INVALID_CONFIG else "worktree setup failed"
        print(f"factory: the run could not start ({why}; the log has the details) — see {log_path}")
        return 1
    invocation = agent_invocation(wcfg, PROMPTS[capability], worktree, env)
    if invocation is None:
        print(f"factory: agent command {agent_argv(wcfg, '')[0]!r} not found on PATH — see {log_path}")
        return 1
    argv, run_env = invocation
    log.write(f"\n$ {shlex.join(argv)}  (output → {agent_output_path(log_path)})\n")
    log.flush()
    watch = run_budget_watch(cfg, capability, worktree)
    before, started = outputs.snapshot(worktree), time.time()
    with open(agent_raw_path(log_path), "w") as out:
        code = supervise(argv, worktree, run_env, out, log, agentresult.Heard(wcfg.agent_result, run_env), watch)
    result = settle_agent_output(wcfg, log_path)
    if code == 0 and result.denials:
        worked = did_work(worktree, before, [], started)
        said = agentresult.blocked(result.denials, *session_rules(wcfg), FLOW_DENIED, worked, "run")
        log.write(f"\nfactory: {said}\n")
        if wcfg.agent_on_denied == "fail" and not worked:
            print(f"factory: {capability} run: {said} — see {log_path}")
            code = _BLOCKED
    if code == _OVER_BUDGET:
        print(f"factory: {capability} run stopped at its per-run spend cap — see {log_path}")
    return code

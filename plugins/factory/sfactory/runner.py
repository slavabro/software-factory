"""Run a factory capability unattended: a fresh worktree off the default branch, the repo's setup, then the agent.

The agent is whatever `[agent] command` says (Claude Code by default), so another client or a cloud runner is a
config change, not a code change. Safety: one run per repo and capability (a PID lock a dead run can't hold
forever), a timeout that kills the agent's whole process group, a scrubbed environment, and cleanup that never
deletes unpushed commits.
"""

from __future__ import annotations

import datetime as dt
import os
import shlex
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Callable

from . import agentresult, agentsandbox, envcache, identity, outputs
from . import config as config_mod
from .config import CONFIG_NAME, Config

HOME = Path(os.environ.get("FACTORY_HOME", Path.home() / ".cache" / "software-factory"))
PRUNE_DAYS = 30
SCRUB = ("PYTHONPATH", "VIRTUAL_ENV", "PYTHONHOME", "CLAUDECODE")  # the caller's interpreter setup is not the run's

PROMPTS = {
    "upgrade": "/factory:upgrade",
    "efficiency": "/factory:efficiency",
}

# The agent writes its digest inside its own worktree (a path outside it is not writable in an unattended run);
# git ignores it there, and the runner copies it out before cleanup.
RUN_DIR = ".factory-run"  # a run's own files in its worktree (report, agent pid and lock); git-excluded
REPORT_REL = f"{RUN_DIR}/report.md"

_NOT_CREATED = -1000
_NOT_OPTED_IN = -1001
_INVALID_CONFIG = -1002
_SETUP_FAILED = -1003
_TIMED_OUT = 124
_OVER_BUDGET = 125  # the run's hard per-run cap ([[budgets]] run_spend_usd) was passed
_BLOCKED = 126  # the agent was refused commands it needed (`[agent] on_denied = "fail"`)


def _sh(cmd: str | list[str], cwd: Path, env: dict, log, timeout: float | None = None,
        watch: Callable[[], str | None] | None = None, every: float = 60.0) -> int:
    """Run `cmd` in its own process group. `watch` is asked every `every` seconds; a reason back stops the group."""
    log.write(f"\n$ {cmd if isinstance(cmd, str) else shlex.join(cmd)}\n")
    log.flush()
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, shell=isinstance(cmd, str), stdout=log, stderr=subprocess.STDOUT, start_new_session=True
    )
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        while True:
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            step = left if watch is None else (every if left is None else min(every, left))
            try:
                return proc.wait(timeout=step)
            except subprocess.TimeoutExpired:
                if deadline is not None and time.monotonic() >= deadline:
                    _stop_group(proc)
                    log.write(f"\nfactory: timed out after {timeout:.0f}s; process group killed\n")
                    return _TIMED_OUT
                reason = watch() if watch else None
                if reason:
                    _stop_group(proc)
                    log.write(f"\nfactory: stopped — {reason}\n")
                    return _OVER_BUDGET
    except BaseException:
        _stop_group(proc)  # our own SIGTERM/^C: take the child's whole group down with us, for good
        raise


def _stop_group(proc: subprocess.Popen, grace: float | None = None) -> None:
    """TERM the child's process group, wait up to `grace` seconds (FACTORY_STOP_GRACE, default 30), then KILL what
    ignored it."""
    grace = float(os.environ.get("FACTORY_STOP_GRACE", 30)) if grace is None else grace
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        pass
    except ProcessLookupError:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


# Denied to every agent the factory runs, whatever a project's [agent] allows (a deny wins over an allow, so
# `Bash(factory *)` doesn't reach them): answering a decision, changing production, and reading or clearing the
# variable that marks a flow step (flow.IN_FLOW). A guard against a step acting by accident or by a prompt injection,
# not a sandbox: the agent runs as the user (docs/factory-sdlc.md, "Who counts as a person").
FLOW_DENIED = (
    "Bash(factory engine flow answer*)", "Bash(factory sdlc run answer*)", "Bash(factory engine do answer*)",
    "Bash(factory engine do production-*)", "Bash(factory engine do flow-*)", "Bash(env *)", "Bash(env)",
    "Bash(printenv*)", "Bash(unset *)", "Bash(export *)", "Bash(*FACTORY_FLOW_RUN*)",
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


def agent_argv(cfg: Config, prompt: str, model: str = "", tools: list[str] | None = None,
               deny: tuple[str, ...] = (), dirs: tuple[str, ...] = (), settings: Path | None = None) -> list[str]:
    """The agent command with its placeholders filled; with a model, `[agent] model_args` appended. `tools`: the
    tools it may use instead of `[agent] allowed_tools` (a narrow agent, as a decision's brief writer), `deny` more it
    may not. FLOW_DENIED is always denied. `dirs`: folders outside the worktree the step is told to use, each given to
    the agent with `[agent] dir_args`."""
    fill = {
        "{prompt}": prompt,
        "{allowed_tools}": ",".join(_allowed(cfg, tools, settings is not None)),
        "{disallowed_tools}": ",".join(dict.fromkeys([*cfg.agent_disallowed_tools, *FLOW_DENIED, *deny])),
    }
    out = []
    for part in cfg.agent_command:
        for k, v in fill.items():
            part = part.replace(k, v)
        out.append(part.replace("{default_branch}", cfg.default_branch))
    if model:
        out += [a.replace("{model}", model) for a in cfg.agent_model_args]
    for folder in dirs:
        out += [a.replace("{dir}", folder) for a in cfg.agent_dir_args]
    if settings is not None:  # isolation = "sandbox": the client confines itself by the run's settings, and never prompts
        out += [a.replace("{settings}", str(settings)) for a in cfg.agent_isolation_args]
    return out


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
        print(f"agent     {shlex.join(agent_argv(rcfg, PROMPTS[capability]))}\ntimeout   {rcfg.agent_timeout_minutes} min")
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

    env = {k: v for k, v in os.environ.items() if k not in SCRUB}
    env.update(REPO=str(cfg.root), WORKTREE=str(worktree), FACTORY_RUN=f"{capability}-{stamp}",
               FACTORY_BRANCH=branch, FACTORY_REPORT=REPORT_REL, FACTORY_DEFAULT_BRANCH=cfg.default_branch)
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
        print(f"factory: {capability} run finished (agent exit {code}) — log {log_path}")
        return code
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
    """A check of the run's own spend against the lowest hard `run_spend_usd` cap on it; None without one."""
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


def settle_agent_output(cfg: Config, log_path: Path) -> agentresult.AgentResult:
    """The agent has ended: read its raw output in the client's format, keep its message as the digest, and return
    the result (its refusals included)."""
    raw = agent_raw_path(log_path)
    text = raw.read_text(errors="replace") if raw.is_file() else ""
    result = agentresult.read(cfg.agent_result, text)
    with open(agent_output_path(log_path), "a") as out:
        out.write(result.message if result.message.endswith("\n") else result.message + "\n")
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
    wcfg = config_mod.load(worktree) if (worktree / CONFIG_NAME).is_file() else cfg
    if wcfg.report_with:
        with open(log_path, "a") as log:
            _sh(wcfg.report_with.replace("{file}", shlex.quote(str(report))), cfg.root, env, log, timeout=120)


def _usable_worktree(worktree: Path, branch: str) -> bool:
    """A complete worktree on `branch` (a directory left by a worktree add that died half way is not)."""
    return _git(["rev-parse", "--abbrev-ref", "HEAD"], worktree) == branch


def prepare_worktree(
    cfg: Config, worktree: Path, branch: str, env: dict, log, reuse: bool = False, process: str = ""
) -> tuple[int, Config | None]:
    """Fresh worktree off the default branch, its config, then its setup. With `reuse` (an engine retry of the same
    run) a complete worktree on `branch` is kept, and anything else at that path is removed and recreated; without
    it an existing path fails, as `factory run` always has. Returns (0, the worktree's config) or (code, None)."""
    if reuse and worktree.is_dir() and _usable_worktree(worktree, branch):
        log.write(f"reusing worktree {worktree}\n")
    else:
        if reuse and worktree.exists():
            log.write(f"removing an incomplete worktree at {worktree}\n")
            _sh(["git", "worktree", "remove", "--force", str(worktree)], cfg.root, env, log)
            shutil.rmtree(worktree, ignore_errors=True)
            _sh(["git", "worktree", "prune"], cfg.root, env, log)
            _sh(["git", "branch", "-D", branch], cfg.root, env, log)
        if _sh(["git", "fetch", "--quiet", "origin", cfg.default_branch], cfg.root, env, log) or _sh(
            ["git", "worktree", "add", "--quiet", "-b", branch, str(worktree), f"origin/{cfg.default_branch}"],
            cfg.root, env, log,
        ):
            return _NOT_CREATED, None
    # The run follows the default branch's config, not a possibly stale main checkout.
    if not (worktree / CONFIG_NAME).is_file():
        log.write(f"no {CONFIG_NAME} on origin/{cfg.default_branch}: repo not opted in\n")
        return _NOT_OPTED_IN, None
    try:
        wcfg = config_mod.load(worktree)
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
                     dirs: tuple[str, ...] = ()) -> tuple[list[str], dict] | None:
    """The agent's argv and environment for a session in `worktree`, or None when the agent CLI isn't on PATH."""
    run_env = dict(env)
    if wcfg.worktree_path:
        run_env["PATH"] = os.pathsep.join([str(worktree / p) for p in wcfg.worktree_path] + [env.get("PATH", "")])
    settings = agentsandbox.write(wcfg, worktree, list(dirs), worktree / RUN_DIR)
    argv = agent_argv(wcfg, prompt, model, dirs=dirs, settings=settings)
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
        code = _sh(argv, worktree, run_env, out, timeout=wcfg.agent_timeout_minutes * 60, watch=watch,
                   every=float(os.environ.get("FACTORY_BUDGET_POLL", 60)))
    result = settle_agent_output(wcfg, log_path)
    if code == 0 and result.denials:
        said = agentresult.blocked(result.denials, wcfg.agent_allowed_tools)
        worked = did_work(worktree, before, [], started)
        log.write(f"\nfactory: {said}" + ("; the run produced its work another way, so it goes on" if worked else "") + "\n")
        if wcfg.agent_on_denied == "fail" and not worked:
            print(f"factory: {capability} run: {said} — see {log_path}")
            code = _BLOCKED
    if code == _OVER_BUDGET:
        print(f"factory: {capability} run stopped at its per-run spend cap — see {log_path}")
    return code

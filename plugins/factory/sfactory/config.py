"""`.factory.toml` — what a repo tells the factory about itself.

Every capability reads its own section; anything not set falls back to a default that works for a plain repo, so
the file only holds what is specific to the repo. Unknown keys are an error (a typo must not silently drop a
safety setting). Reference with every key: docs/factory-toml.md.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

from . import costconfig

CONFIG_NAME = ".factory.toml"

# What an unattended agent may run: narrow on purpose. Merging, pushing the default branch and anything that
# runs arbitrary code by name (`python3 *`, `npx *`) are not on it; `{default_branch}` is filled in at run time.
DEFAULT_ALLOWED_TOOLS = [
    "Read", "Edit", "Write", "Glob", "Grep", "WebFetch", "WebSearch", "Skill", "Agent", "TodoWrite",
    "Bash(git status*)", "Bash(git diff*)", "Bash(git log*)", "Bash(git show*)", "Bash(git add *)",
    "Bash(git commit *)", "Bash(git checkout -b factory/*)", "Bash(git switch *)", "Bash(git branch*)",
    "Bash(git fetch*)", "Bash(git merge origin/{default_branch}*)", "Bash(git rev-parse*)", "Bash(git ls-remote*)",
    "Bash(git grep *)", "Bash(git restore *)", "Bash(git push -u origin factory/*)", "Bash(git push origin factory/*)", "Bash(git push -u origin HEAD*)",
    "Bash(git merge-base*)",
    "Bash(gh pr create *)", "Bash(gh pr list*)", "Bash(gh pr view*)", "Bash(gh pr checks*)", "Bash(gh pr edit *)",
    "Bash(gh run list*)", "Bash(gh run view*)", "Bash(gh run rerun *)", "Bash(gh issue create *)",
    "Bash(gh issue list*)", "Bash(gh api repos/*/releases*)", "Bash(gh release view *)", "Bash(gh release list *)",
    "Bash(factory *)", "Bash(skillcheck *)",
    "Bash(npm install *)", "Bash(npm ci*)", "Bash(npm run *)", "Bash(npm view *)", "Bash(npm outdated*)", "Bash(npm ls*)", "Bash(npm audit*)",
    "Bash(gh api /advisories*)", "Bash(gh api advisories*)",
    "Bash(make ci*)", "Bash(make lint*)", "Bash(make fmt*)", "Bash(make test*)",
    "Bash(ls *)", "Bash(cat *)", "Bash(head *)", "Bash(tail *)", "Bash(grep *)", "Bash(sed *)", "Bash(jq *)",
    "Bash(echo *)", "Bash(wc *)", "Bash(sort *)", "Bash(diff *)", "Bash(mktemp*)", "Bash(cd *)",
    "Bash(mkdir *)", "Bash(touch *)", "Bash(cp *)", "Bash(mv *)", "Bash(test *)", "Bash(printf *)", "Bash(true)",
]
# Refused even if an allow rule matches (Claude Code applies deny first). Pushes to the default branch are refused by
# the guard hook (sfactory/guard.py), which matches the refspec itself rather than a substring of the command.
DEFAULT_DISALLOWED_TOOLS = [
    "Bash(gh pr merge*)", "Bash(gh api *merge*)", "Bash(gh api -X*)", "Bash(gh api --method*)", "Bash(gh repo *)",
    "Bash(gh secret *)", "Bash(gh release create*)", "Bash(gh api graphql*)", "Bash(git push*--force*)",
    "Bash(git push*-f *)", "Bash(git push*--delete*)", "Bash(git reset --hard*)", "Bash(git stash*)",
    "Bash(rm -rf /*)", "Bash(rm -rf ~*)", "Bash(sudo *)", "Bash(curl *|*sh*)",
]


@dataclass
class Upgrade:
    enabled: bool = True
    schedule: str = "0 6 * * 1"  # cron: minute hour day-of-month month day-of-week; "off" disables
    ecosystems: list[str] = field(default_factory=lambda: ["pip", "npm", "docker"])
    manifests: list[str] = field(default_factory=list)  # empty = auto-detect
    risky: list[str] = field(default_factory=list)  # globs of package names that become tasks, never PRs
    ignore: list[str] = field(default_factory=list)  # globs of package names never touched
    install: list[str] = field(default_factory=list)  # commands that install the changed manifests in the worktree
    deprecation_check: list[str] = field(default_factory=list)  # commands whose output lists deprecation warnings
    max_prs: int = 3  # per run


# A task reference in prose, per task system: the factory's IDs are {priority}.{n} with an optional sub-task letter
# (docs/tasks.md); with system = "commands" the default is a GitHub issue number. `[tasks] id_pattern` overrides.
TASK_ID_PATTERNS = {"factory": r"(?<![\w.])\d+\.\d+[a-z]?(?!\w)(?!\.\d)", "commands": r"(?<![\w&])#\d+\b"}


@dataclass
class Specs:
    """Capability specs (docs/factory-toml.md [specs]): what each capability promises today, proven by tests."""

    dir: str = "specs"  # repo-relative folder of `<capability>.md` files
    resolver: str = "pytest"  # how a `Proven by:` entry is found without running it (sfactory/specs.py RESOLVERS)


@dataclass
class Sdlc:
    """The project's SDLC (docs/factory-sdlc.md): its processes, gates and own blocks live in `dir`."""

    dir: str = ".factory"  # repo-relative folder: processes/*.json, gates.json, blocks/*.toml
    skills_dirs: list[str] = field(default_factory=lambda: [".claude/skills"])  # where `repo:` agent skills live
    extra_models: list[str] = field(default_factory=list)  # model aliases beyond the factory catalog's
    extra_events: list[str] = field(default_factory=list)  # event names this repo's sources deliver


# The efficiency scout's detector thresholds (docs/factory-toml.md → [efficiency]); a repo overrides any of them.
DEFAULT_THRESHOLDS: dict[str, float] = {
    "min_usd": 0.25,  # a finding below this ($ at stake) is not reported
    "repeat_read_min": 3,  # reads of one file in one session (no edit or compaction in between)
    "big_read_tokens": 8000,  # a whole-file Read returning more than this
    "oversized_tokens": 6000,  # any other tool result larger than this
    "repeat_call_min": 3,  # identical tool calls in one session
    "retry_window": 3,  # a failed call repeated unchanged within this many calls
    "cache_gap_seconds": 300,  # a pause longer than this lets the prompt cache expire
    "cache_rebuild_tokens": 20000,  # a cache write this large mid-session is a rebuild
    "long_context_tokens": 150000,  # context carried above this, turn after turn, without compaction
    "max_subagents": 6,  # subagents spawned by one session
    "base_context_tokens": 30000,  # what a session loads before its first prompt (system, tools, CLAUDE.md, skills)
    "duplicate_shared_files": 3,  # sessions in different worktrees editing this many of the same files
    "duplicate_overlap": 0.6,  # … and this share of the smaller session's edited files
    "poll_min": 5,  # sleeps and status checks in one session
    "permission_prompts": 5,  # tool calls the user had to approve in one session
    "runtime_repeat_min": 3,  # runtime calls with the same prompt hash
    "runtime_trivial_output_tokens": 500,  # median output of a job an expensive model is wasted on
}
DEFAULT_POLL_COMMANDS = ["gh pr checks", "gh run view", "gh run watch", "gh run list", "gh pr view", "docker ps"]
EFFICIENCY_SOURCES = ("sessions", "runs", "runtime")


@dataclass
class Efficiency:
    enabled: bool = False  # the engine's team `efficiency`; `factory efficiency scan` works either way
    schedule: str = "0 7 * * 1"  # cron in the engine's time zone; "off" = manual runs only
    scope: str = "repo"  # what a run scans: "repo" (this repo, its worktrees and `repos`) or "all" (every project)
    since: str = "7d"  # the window a run looks back over
    sources: list[str] = field(default_factory=lambda: list(EFFICIENCY_SOURCES))
    repos: list[str] = field(default_factory=list)  # more repo paths whose sessions count as this repo's
    projects_dir: str = "~/.claude/projects"  # where the agent client keeps session transcripts
    runtime_usage: str = ""  # command printing the app's own model usage as JSONL ({since} = ISO date, quoted)
    thresholds: dict = field(default_factory=dict)  # overrides of DEFAULT_THRESHOLDS
    disabled: list[str] = field(default_factory=list)  # detector names not run
    ignore: list[str] = field(default_factory=list)  # globs of session working dirs and file paths left out
    poll_commands: list[str] = field(default_factory=lambda: list(DEFAULT_POLL_COMMANDS))
    corrections: list[str] = field(default_factory=list)  # regexes for a correcting prompt; empty = the defaults
    expensive_models: list[str] = field(default_factory=lambda: ["*opus*"])  # globs: a top-tier model
    max_tasks: int = 5  # tasks or PRs one run files

    def limit(self, name: str) -> float:
        return self.thresholds.get(name, DEFAULT_THRESHOLDS[name])


# Why a team is woken besides its schedule (engine events, docs/designs/engine.md).
WAKE_REASONS = ("ci_red", "deploy_failed", "incident", "merged")


@dataclass
class Team:
    """A standing team: an agent session the engine runs on this repo on a schedule and on events."""

    prompt: str = ""  # what the agent session is asked to do, e.g. "/factory:qa"
    schedule: str = "off"  # cron (UTC); "off" = events and manual runs only
    budget_minutes: int = 90  # one run's agent time across retries
    wake_on: list[str] = field(default_factory=list)  # events that wake it (WAKE_REASONS)


@dataclass
class Config:
    root: Path
    name: str = ""
    default_branch: str = "main"
    verify: list[str] = field(default_factory=lambda: ["make ci"])  # proves the code still works
    land: str = "skill:land"  # "skill:<name>" or a shell command that opens the PR
    # Tasks: "factory" = the factory's task system (docs/tasks/, `factory task`); "commands" = new/exists below.
    tasks_system: str = "factory"
    tasks_legacy_duplicate_ids: list[str] = field(default_factory=list)  # IDs that shipped twice before IDs were checked
    tasks_id_pattern: str = TASK_ID_PATTERNS["factory"]  # a task reference in prose (regex); default per system
    # With system = "commands". Placeholders are shell-quoted by `factory task …`: {title} {body_file} {priority} {query}.
    new_task: str = "gh issue create --title {title} --body-file {body_file}"
    task_exists: str = "gh issue list --state open --search {query} --json number --jq 'length > 0' | grep -q true"
    worktree_setup: list[str] = field(default_factory=list)  # run in a fresh worktree; $REPO = the main checkout
    worktree_path: list[str] = field(default_factory=list)  # worktree-relative dirs put first on PATH (e.g. .venv/bin)
    agent_command: list[str] = field(
        default_factory=lambda: [
            "claude", "-p", "{prompt}", "--allowedTools", "{allowed_tools}", "--disallowedTools", "{disallowed_tools}",
        ]
    )
    agent_allowed_tools: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED_TOOLS))
    agent_disallowed_tools: list[str] = field(default_factory=lambda: list(DEFAULT_DISALLOWED_TOOLS))
    agent_timeout_minutes: int = 180
    # Appended to the agent command when a step names a model ({model} = the catalog alias, e.g. "sonnet"); [] when
    # the agent client takes no model.
    agent_model_args: list[str] = field(default_factory=lambda: ["--model", "{model}"])
    report_with: str = ""  # shell command run with {file} = the run's digest; empty = path printed to the log
    upgrade: Upgrade = field(default_factory=Upgrade)
    specs: Specs = field(default_factory=Specs)
    sdlc: Sdlc = field(default_factory=Sdlc)
    efficiency: Efficiency = field(default_factory=Efficiency)
    extra_teams: dict[str, Team] = field(default_factory=dict)  # [teams.<name>]
    cost: costconfig.CostConfig = field(default_factory=costconfig.CostConfig)  # [cost] [departments.*] [[budgets]]

    def teams(self) -> dict[str, Team]:
        """Every team the engine runs here. The upgrade and efficiency capabilities are the teams `upgrade` and
        `efficiency`, each configured by its own section."""
        teams = dict(self.extra_teams)
        for name, section in (("upgrade", self.upgrade), ("efficiency", self.efficiency)):
            if section.enabled:
                teams[name] = Team(
                    prompt=f"/factory:{name}", schedule=section.schedule, budget_minutes=self.agent_timeout_minutes
                )
        return teams


class ConfigError(ValueError):
    pass


SECTIONS = {
    "repo": {"name", "default_branch"},
    "verify": {"commands"},
    "land": {"with"},
    "tasks": {"system", "new", "exists", "legacy_duplicate_ids", "id_pattern"},
    "worktree": {"setup", "path"},
    "agent": {"command", "allowed_tools", "extra_allowed_tools", "disallowed_tools", "extra_disallowed_tools", "timeout_minutes",
              "model_args"},
    "report": {"with"},
    "upgrade": {f.name for f in fields(Upgrade)},
    "specs": {f.name for f in fields(Specs)},
    "sdlc": {f.name for f in fields(Sdlc)},
    "efficiency": {f.name for f in fields(Efficiency)},
    "teams": set(),  # one table per team, keys TEAM_KEYS
}
COST_SECTIONS = costconfig.SECTIONS  # [cost], [departments.*], [[budgets]]: sfactory/costconfig.py checks them
TEAM_KEYS = {f.name for f in fields(Team)}
TEAM_NAME = re.compile(r"[a-z][a-z0-9-]*")


def _check(raw: dict, path: Path) -> None:
    for section, body in raw.items():
        if section in COST_SECTIONS:
            continue  # parse() checks them through costconfig
        if section not in SECTIONS:
            known = sorted(set(SECTIONS) | set(COST_SECTIONS))
            raise ConfigError(f"{path}: unknown section [{section}] (known: {', '.join(known)})")
        if not isinstance(body, dict):
            raise ConfigError(f"{path}: [{section}] must be a table")
        if section == "teams":
            _check_teams(body, path)
            continue
        for key in body:
            if key not in SECTIONS[section]:
                raise ConfigError(f"{path}: unknown key {section}.{key} (known: {', '.join(sorted(SECTIONS[section]))})")
    for section, defaults in (("upgrade", Upgrade()), ("specs", Specs()), ("sdlc", Sdlc()), ("efficiency", Efficiency())):
        for key, value in raw.get(section, {}).items():
            want = type(getattr(defaults, key))
            if not isinstance(value, want) or (want is int and isinstance(value, bool)):
                raise ConfigError(f"{path}: {section}.{key} must be {want.__name__}, got {type(value).__name__}")
    specs = raw.get("specs", {})
    from .specs import RESOLVERS  # the resolvers live with the check that runs them

    if specs.get("resolver", Specs.resolver) not in RESOLVERS:
        raise ConfigError(f"{path}: specs.resolver must be one of {', '.join(sorted(RESOLVERS))}")
    folder = Path(specs.get("dir", Specs.dir))
    if not specs.get("dir", Specs.dir).strip() or folder.is_absolute() or ".." in folder.parts or folder == Path("."):
        raise ConfigError(f"{path}: specs.dir must be a folder inside the repo, e.g. \"specs\"")
    sdlc = raw.get("sdlc", {})
    for key in ("dir",):
        if key in sdlc and not _inside(sdlc[key]):
            raise ConfigError(f"{path}: sdlc.{key} must be a folder inside the repo, e.g. \".factory\"")
    for key in ("skills_dirs", "extra_models", "extra_events"):
        if not all(isinstance(v, str) and v.strip() for v in sdlc.get(key, [])):
            raise ConfigError(f"{path}: sdlc.{key} must be a list of non-empty strings")
    if not all(_inside(d) for d in sdlc.get("skills_dirs", [])):
        raise ConfigError(f"{path}: sdlc.skills_dirs must be folders inside the repo")
    pattern = raw.get("tasks", {}).get("id_pattern")
    if pattern is not None:
        try:
            re.compile(str(pattern))
        except re.error as e:
            raise ConfigError(f"{path}: tasks.id_pattern is not a regular expression ({e})") from None
    _check_efficiency(raw.get("efficiency", {}), path)


def _check_efficiency(eff: dict, path: Path) -> None:
    for key, value in eff.get("thresholds", {}).items():
        if key not in DEFAULT_THRESHOLDS:
            raise ConfigError(f"{path}: unknown efficiency.thresholds.{key} (known: {', '.join(sorted(DEFAULT_THRESHOLDS))})")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{path}: efficiency.thresholds.{key} must be a number")
    if eff.get("scope", "repo") not in ("repo", "all"):
        raise ConfigError(f'{path}: efficiency.scope must be "repo" or "all"')
    bad = [s for s in eff.get("sources", []) if s not in EFFICIENCY_SOURCES]
    if bad:
        raise ConfigError(f"{path}: efficiency.sources: unknown {', '.join(bad)} (known: {', '.join(EFFICIENCY_SOURCES)})")
    for pattern in eff.get("corrections", []):
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ConfigError(f"{path}: efficiency.corrections: bad pattern {pattern!r}: {exc}") from None


def _inside(rel: str) -> bool:
    """A non-empty repo-relative folder that stays inside the repo."""
    folder = Path(rel)
    return bool(rel.strip()) and not folder.is_absolute() and ".." not in folder.parts and folder != Path(".")


def _check_teams(teams: dict, path: Path) -> None:
    defaults = Team()
    for name, body in teams.items():
        where = f"{path}: teams.{name}"
        if not TEAM_NAME.fullmatch(name):
            raise ConfigError(f"{where}: a team name is lowercase letters, digits and dashes")
        if name in ("upgrade", "efficiency"):
            raise ConfigError(f"{where}: the {name} team is configured by [{name}]")
        if not isinstance(body, dict):
            raise ConfigError(f"{where} must be a table")
        for key, value in body.items():
            if key not in TEAM_KEYS:
                raise ConfigError(f"{where}: unknown key {key} (known: {', '.join(sorted(TEAM_KEYS))})")
            want = type(getattr(defaults, key))
            if not isinstance(value, want) or (want is int and isinstance(value, bool)):
                raise ConfigError(f"{where}.{key} must be {want.__name__}, got {type(value).__name__}")
        if not body.get("prompt"):
            raise ConfigError(f"{where}: prompt is required")
        bad = [r for r in body.get("wake_on", []) if r not in WAKE_REASONS]
        if bad:
            raise ConfigError(f"{where}.wake_on: unknown {', '.join(bad)} (known: {', '.join(WAKE_REASONS)})")
        if body.get("budget_minutes", 1) < 1:
            raise ConfigError(f"{where}.budget_minutes must be at least 1")


def load(root: Path) -> Config:
    path = root.resolve() / CONFIG_NAME
    return parse(root, path.read_text() if path.is_file() else None, path)


def load_ref(root: Path, ref: str) -> Config:
    """The config as committed at `ref` (e.g. origin/main) — what a run will use, whatever the checkout holds."""
    shown = subprocess.run(["git", "show", f"{ref}:{CONFIG_NAME}"], cwd=root, capture_output=True, text=True)
    return parse(root, shown.stdout if shown.returncode == 0 else None, Path(f"{ref}:{CONFIG_NAME}"))


def committed(root: Path, ref: str) -> bool:
    """Whether `ref` has a .factory.toml: a repo without one is not opted in to unattended factory work."""
    return subprocess.run(["git", "cat-file", "-e", f"{ref}:{CONFIG_NAME}"], cwd=root, capture_output=True).returncode == 0


def parse(root: Path, text: str | None, path: Path) -> Config:
    root = root.resolve()
    cfg = Config(root=root, name=root.name)
    if text is None:
        return cfg
    raw = tomllib.loads(text)
    _check(raw, path)
    repo = raw.get("repo", {})
    cfg.name = str(repo.get("name", cfg.name))
    cfg.default_branch = str(repo.get("default_branch", cfg.default_branch))
    cfg.verify = list(raw.get("verify", {}).get("commands", cfg.verify))
    cfg.land = str(raw.get("land", {}).get("with", cfg.land))
    tasks = raw.get("tasks", {})
    cfg.tasks_system = str(tasks.get("system", "commands" if {"new", "exists"} & set(tasks) else cfg.tasks_system))
    if cfg.tasks_system not in ("factory", "commands"):
        raise ConfigError(f'{path}: tasks.system must be "factory" or "commands", got "{cfg.tasks_system}"')
    cfg.tasks_legacy_duplicate_ids = [str(i) for i in tasks.get("legacy_duplicate_ids", [])]
    cfg.tasks_id_pattern = str(tasks.get("id_pattern", TASK_ID_PATTERNS[cfg.tasks_system]))
    cfg.new_task = str(tasks.get("new", cfg.new_task))
    cfg.task_exists = str(tasks.get("exists", cfg.task_exists))
    wt = raw.get("worktree", {})
    cfg.worktree_setup = list(wt.get("setup", cfg.worktree_setup))
    cfg.worktree_path = list(wt.get("path", cfg.worktree_path))
    agent = raw.get("agent", {})
    cfg.agent_command = list(agent.get("command", cfg.agent_command))
    cfg.agent_allowed_tools = list(agent.get("allowed_tools", cfg.agent_allowed_tools))
    cfg.agent_allowed_tools += [t for t in agent.get("extra_allowed_tools", []) if t not in cfg.agent_allowed_tools]
    cfg.agent_disallowed_tools = list(agent.get("disallowed_tools", cfg.agent_disallowed_tools))
    cfg.agent_disallowed_tools += [t for t in agent.get("extra_disallowed_tools", []) if t not in cfg.agent_disallowed_tools]
    cfg.agent_timeout_minutes = int(agent.get("timeout_minutes", cfg.agent_timeout_minutes))
    cfg.agent_model_args = [str(a) for a in agent.get("model_args", cfg.agent_model_args)]
    cfg.report_with = str(raw.get("report", {}).get("with", cfg.report_with))
    for key, value in raw.get("upgrade", {}).items():
        setattr(cfg.upgrade, key, value)
    for key, value in raw.get("specs", {}).items():
        setattr(cfg.specs, key, value)
    for key, value in raw.get("sdlc", {}).items():
        setattr(cfg.sdlc, key, value)
    for key, value in raw.get("efficiency", {}).items():
        setattr(cfg.efficiency, key, value)
    cfg.extra_teams = {name: Team(**body) for name, body in raw.get("teams", {}).items()}
    try:
        cfg.cost = costconfig.parse(raw, path, owner_repo=cfg.name)
    except costconfig.CostConfigError as exc:
        raise ConfigError(str(exc)) from None
    return cfg

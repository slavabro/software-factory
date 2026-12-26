"""`.factory.toml` — what a repo tells the factory about itself.

Every capability reads its own section; anything not set falls back to a default that works for a plain repo, so
the file only holds what is specific to the repo. Unknown keys are an error (a typo must not silently drop a
safety setting). Reference with every key: docs/factory-toml.md.
"""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from collections.abc import Callable, Mapping
from enum import Enum
from typing import Any
from pathlib import Path

from . import agentclients, costconfig, envcache, identity, oscheck, supportsettings, tomledit
from .branches import settings as branches_settings
from .ci import settings as ci_settings
from .deploy import settings as deploy_settings
from .look import settings as look_settings
from .machine import settings as machine_settings
from .machine.core import ROLES as MACHINE_ROLES
from .machine.core import MachineError

CONFIG_NAME = ".factory.toml"
_CLAUDE = agentclients.CLIENTS["claude"]  # the default client: what `[agent]` is when a repo says nothing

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
    "Bash(gh issue list*)", "Bash(gh issue view*)", "Bash(gh api repos/*/releases*)", "Bash(gh release view *)", "Bash(gh release list *)",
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
    "Bash(gh secret *)", "Bash(gh release create*)", "Bash(factory step publish-release*)", "Bash(gh api graphql*)", "Bash(git push*--force*)",
    "Bash(git push*-f *)", "Bash(git push*--delete*)", "Bash(git push* {default_branch})", "Bash(git push*:{default_branch})",
    "Bash(git push* {default_branch} *)", "Bash(git push*refs/heads/{default_branch}*)", "Bash(git push*--mirror*)", "Bash(git reset --hard*)", "Bash(git stash*)",
    "Bash(rm -rf /*)", "Bash(rm -rf ~*)", "Bash(sudo *)", "Bash(curl *|*sh*)",
]


SANDBOX_DOMAINS = ["github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com",
                   "pypi.org", "files.pythonhosted.org", "registry.npmjs.org"]
# What cannot run inside a sandbox (it needs the machine's credentials or its TLS service) and leaves the machine: these
# run outside the box and meet the allow and deny lists one by one. The list is the outward commands, a short fixed set.
SANDBOX_EXCLUDED = ["gh *", "git push *", "git fetch *", "git pull *", "git ls-remote *", "git clone *"]


# Credentials a command inside the box must not read: the outward commands (run outside it) read their own. Not gh's own
# folder: `gh ... | jq` runs inside the box and needs it (a repo that keeps its token there lists it in `hide`).
SANDBOX_HIDDEN = ["~/.ssh", "~/.aws", "~/.gnupg", "~/.netrc", "~/.docker/config.json", "~/.npmrc", "~/.pypirc"]


@dataclass
class Sandbox:
    format: str = "claude"  # which client's settings document is written (agentsandbox.FORMATS)
    domains: list[str] = field(default_factory=lambda: list(SANDBOX_DOMAINS))  # reachable from inside the box
    extra_domains: list[str] = field(default_factory=list)  # added to `domains`: usually what a repo wants
    write: list[str] = field(default_factory=list)  # folders it may write besides the worktree and the run's folders
    excluded: list[str] = field(default_factory=lambda: list(SANDBOX_EXCLUDED))  # run outside the box, by allow rule
    # macOS: lets `gh ... | jq` (gh left inside the box by the pipe) verify TLS through the system's trust service, which
    # the box otherwise blocks. The service is a narrow channel data could leave by; false closes it and breaks piped gh.
    tls_service: bool = True
    # a gate that starts a test server on this machine (a database, a workflow engine's test server) binds a local port; the box
    # refuses that unless the project says its gate needs it. Local only: no host beyond `domains` is reachable by it.
    local_binding: bool = False
    hide: list[str] = field(default_factory=lambda: list(SANDBOX_HIDDEN))  # unreadable inside the box (`~` = the home folder)
    # commands the box must let run, as the project's own gate needs them (reading the process table, binding a port): each
    # is a probe, so `factory agent probe` says a command is blocked before a run spends an hour finding out
    must_run: list[str] = field(default_factory=list)


@dataclass
class Upgrade:
    ecosystems: list[str] = field(default_factory=lambda: ["pip", "npm", "docker"])
    manifests: list[str] = field(default_factory=list)  # empty = auto-detect
    risky: list[str] = field(default_factory=list)  # globs of package names that become tasks, never PRs
    ignore: list[str] = field(default_factory=list)  # globs of package names never touched
    install: list[str] = field(default_factory=list)  # commands that install the changed manifests in the worktree
    deprecation_check: list[str] = field(default_factory=list)  # commands whose output lists deprecation warnings


@dataclass
class Merge:
    """`[merge]`: a project's own bar for a pull request to land (docs/designs/merge-gate.md); the rest is the gate's."""
    hold_label: str = "hold"  # a pull request with it is held for a person
    review_block: str = ""  # the heading a code PR's body must carry ("" for none), e.g. "## Review gate"
    review_check: str = ""  # a command that judges the body instead (stdin: the body; env MERGE_AUTHOR): exit 0 passes
    review_exempt: list[str] = field(default_factory=list)  # authors whose PRs need no review block (a dependency bot)
    light_check: str = ""  # a check whose success says "a change of settings only": no review block needed
    docs_only: list[str] = field(default_factory=list)  # globs: a PR touching only these needs its own checks, not the gate
    ci_hold: str = ""  # a command asked about red CI (env MERGE_HEAD): exit 0 the CI system is re-running it, 2 it is not the code's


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
    runs_in: list[str] = field(default_factory=lambda: ["engine"])  # where a flow that has no `runs_in` of its own may run
    replace: dict = field(default_factory=dict)  # a factory block -> the repo's own block that runs in its place (explicit, checked)


@dataclass
class Files:
    """How a step's changed files are sorted (D-31): globs per kind, tried before the factory's defaults
    (sfactory/outputs.py DEFAULT_GLOBS); a path nothing claims is code. `code` claims a path back from the defaults."""

    code: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    docs: list[str] = field(default_factory=list)
    config: list[str] = field(default_factory=list)
    schema: list[str] = field(default_factory=list)  # stored data: migrations, SQL, schema files


@dataclass
class Review:
    """What a "You decide" step shows when it sets nothing (D-31): a starting set from the catalog, or views, and how
    much; an optional form (a template's name). `factory sdlc check` checks the names against the catalog."""

    set: str = ""
    views: list[str] = field(default_factory=list)
    detail: str = ""
    form: str = ""
    lenses_at_once: int | None = None  # lenses a review runs at once (`factory lenses --changed`); none: every one chosen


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
class Practices:
    # lines of text a project's addendum to a shipped practice may have (docs/designs/practice-rules.md)
    # chosen: how much a reviewer reads on top of a shipped practice is the reviewer's call; no text says it is enough
    addendum_lines: int = 40


@dataclass
class Efficiency:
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


@dataclass
class Dispatch:
    """`[dispatch]`: what the dispatch flow may start (docs/factory-toml.md#dispatch)."""
    max_parallel: int | None = None  # run places: task runs working at once in this project, however started
    # (runlog.Slots); none: only the machine's own (engine.toml max_parallel) bounds it
    kinds: list[str] = field(default_factory=list)  # the task kinds it takes; empty: every kind
    flows: list[str] = field(default_factory=list)  # besides the kind's own, for a simple task; not given: the flows
    # whose file says `simple` (dispatch.simple_flows)
    auto_approve: str = "standard"  # the highest triage level that may skip the design approval; "": always ask
    ask_kinds: list[str] = field(default_factory=list)  # kinds that always ask, whatever their level


@dataclass
class Limits:
    """`[limits]`: the stop rule's limits on the ruler's numbers, over the line's last `window` tasks (sfactory/limits.py,
    docs/factory-toml.md#limits). Over one, dispatch starts no new task but a fix to the line."""
    # The stop rule is the principal's: each limit says what the line may not get worse than, a regression line, not a
    # norm a task should meet. Each is shown and changed on the Desk, the API and `factory limits`.
    # the tasks measured: the last ones a delivery flow started
    # chosen: how many tasks a judgement rests on, against how slowly it notices a change, is the principal's call
    window: int = 20
    # the median hours from a task's first start to its last end
    # chosen: the principal's stop rule: how slow the line may get before it fixes itself first
    lead_hours: int = 8
    # the hours the oldest open change (a delivery run on a task) has been open
    # chosen: the principal's stop rule: how long one change may stay open before the line fixes itself first
    open_hours: int = 10
    # of the window's delivery runs that ended, the share that failed
    # chosen: the principal's stop rule: how many failures the line may carry before it fixes itself first
    failed_percent: int = 20
    # of the machine's time on the window's tasks, the share on repeated steps
    # chosen: the principal's stop rule: how much repeated work the line may carry before it fixes itself first
    repeated_percent: int = 30
    # of the landings, the share whose rollout failed or that a revert undid
    # chosen: the principal's stop rule: how many bad landings the line may carry before it fixes itself first
    rollout_failed_percent: int = 10


@dataclass
class Landing:
    """`[landing]`: the lane that lands approved changes on the default branch, one after another (sfactory/merge/lane.py,
    docs/factory-toml.md#landing)."""
    # changes tested at once: the second on the default branch plus the first, and so on. Testing a change on top of
    # others spends CI on a run thrown away when one below fails, and one tests each change on what has landed:
    # chosen: how much CI is worth a shorter wait is the person's to weigh, and nothing the factory holds says it
    candidates: int = 1
    ask_after_repair: str = "beyond"  # after a conflict is resolved, ask again: "beyond" the conflicting lines, or "always"
    unasked: list[str] = field(default_factory=list)  # flows whose changes land without asking (a clean review, green
    # checks, no protected file); none: every change asks


@dataclass
class Commits:
    """`[commits]`: how the commits the factory makes for a run's steps are named (flow.commit_message), the project's
    own choice of convention (docs/factory-toml.md#commits): "plain" ("#12 Build: Export to CSV") or "conventional"
    (Conventional Commits 1.0.0: "fix(#12): Export to CSV", its type from the task's kind)."""
    style: str = "plain"


@dataclass
class Logs:
    """`[logs]`: how much of a long output a reader is told (sfactory/excerpt.py, docs/factory-toml.md#logs): a step's
    failed command, a stopped agent's commands, a failed CI log, what support reads about a case. The lines that name
    a failure come first, then the end; the excerpt says where the whole is."""
    excerpt_lines: int = 150  # chosen: a test run's failures and its summary, with room for a traceback each


COMMIT_STYLES = ("plain", "conventional")
ASK_AFTER_REPAIR = ("beyond", "always")  # beyond: only when the resolution changed more than the conflicting lines


# each limit's number, in words (sfactory/limits.py measures it; its unit is the key's last word: hours or percent)
LIMIT_WORDS = {"lead_hours": "the median time per task", "open_hours": "the oldest open change",
               "failed_percent": "the runs that failed", "repeated_percent": "the machine time on repeated steps",
               "rollout_failed_percent": "the landings whose rollout failed or that a revert undid"}


@dataclass
class Config:
    root: Path
    project: str = ""  # the repository's id, the same on every machine (sfactory/identity.py)
    default_branch: str = "main"
    verify: list[str] = field(default_factory=lambda: ["make ci"])  # proves the code still works
    verify_tiers: list["Tier"] = field(default_factory=list)  # more of it, when a change touches what a tier covers
    explicit: frozenset = frozenset()  # "section.key" for every setting the file itself gives (a default is not a statement)
    lenses: list[dict] = field(default_factory=list)  # the project's `[[lens]]` tables: over the factory's own, or new (lenses.effective)
    # Tasks: "factory" = the factory's task system (docs/tasks/, `factory task`); "commands" = new/exists below.
    tasks_system: str = "factory"
    tasks_id_pattern: str = TASK_ID_PATTERNS["factory"]  # a task reference in prose (regex); default per system
    # With system = "commands". Placeholders are shell-quoted by `factory task …`: {title} {body_file} {priority} {query}.
    new_task: str = "gh issue create --title {title} --body-file {body_file}"
    task_exists: str = "gh issue list --state open --search {query} --json number --jq 'length > 0' | grep -q true"
    worktree_setup: list[str] = field(default_factory=list)  # run in a fresh worktree; $REPO = the main checkout
    worktree_path: list[str] = field(default_factory=list)  # worktree-relative dirs put first on PATH (e.g. .venv/bin)
    worktree_envs: list[envcache.Env] = field(default_factory=list)  # dependencies built once per change, shared (envcache.py)
    # Which client runs the agent steps (agentclients.CLIENTS): every client-shaped key below defaults to its entry.
    # A repo that gives its own `command` and names no client is "custom".
    agent_client: str = "claude"
    agent_command: list[str] = field(default_factory=lambda: list(_CLAUDE.command))
    # How the client's output is read (sfactory/agentresult.py FORMATS): its final message and the commands it was
    # refused. The default command prints claude's JSON; a command a repo sets itself reads as `text` unless it says.
    agent_result: str = _CLAUDE.result
    # What a refusal means: "fail" ends the step failed, naming the commands to allow; "note" records them only.
    agent_on_denied: str = "fail"
    # Whether the agent's commits and pull requests may carry the client's AI attribution (a Co-Authored-By trailer, a
    # "Generated with" line). False: the run's settings hide it.
    agent_attribution: bool = False
    agent_allowed_tools: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED_TOOLS))
    agent_disallowed_tools: list[str] = field(default_factory=lambda: list(DEFAULT_DISALLOWED_TOOLS))
    # Appended to the agent command when a step names a model ({model} = the catalog alias, e.g. "sonnet"); [] when
    # the agent client takes no model.
    agent_model_args: list[str] = field(default_factory=lambda: list(_CLAUDE.model_args))
    # Give a new session the ID {session}; [] when the client picks its own and its output says which (`result`).
    agent_session_args: list[str] = field(default_factory=lambda: list(_CLAUDE.session_args))
    # Continue the session {session} (a failed `after` check sent back, a revision); [] when the client cannot resume:
    # the prompt then goes as a fresh one, carrying what it needs.
    agent_resume_args: list[str] = field(default_factory=lambda: list(_CLAUDE.resume_args))
    # Asks a flow step's agent for its result (agentresult.SCHEMA) by the client's structured output: {result_schema}
    # is the schema's JSON, {result_schema_file} a file holding it; [] when the client has none: its output's last line
    # is then read as the result (`result = "text"`).
    agent_result_args: list[str] = field(default_factory=lambda: list(_CLAUDE.result_args))
    # Opens a session for a person at a terminal (Discuss); [] when the client has no such mode.
    agent_interactive_command: list[str] = field(default_factory=lambda: list(_CLAUDE.interactive_command))
    agent_interactive_isolation_args: list[str] = field(
        default_factory=lambda: list(_CLAUDE.interactive_isolation_args))
    # Appended in a run pinned to the engine's build; {plugin} = that build's plugin. It replaces the installed copy.
    agent_plugin_args: list[str] = field(default_factory=lambda: list(_CLAUDE.plugin_args))
    # Appended once per folder outside the worktree the agent is told to use (the run's output folders); {dir} = it.
    agent_isolation: str = _CLAUDE.isolation  # "sandbox": confine it, allow what is inside; "allowlist": the command list is the fence
    # Appended when isolation is "sandbox" ({settings} = the run's settings file); the client then never waits on a prompt.
    agent_isolation_args: list[str] = field(default_factory=lambda: list(_CLAUDE.isolation_args))
    agent_sandbox: Sandbox = field(default_factory=Sandbox)
    agent_dir_args: list[str] = field(default_factory=lambda: list(_CLAUDE.dir_args))
    report_with: str = ""  # shell command run with {file} = the run's digest; empty = path printed to the log
    upgrade: Upgrade = field(default_factory=Upgrade)
    merge: Merge = field(default_factory=Merge)
    dispatch: Dispatch = field(default_factory=Dispatch)  # [dispatch]
    limits: Limits = field(default_factory=Limits)  # [limits]
    landing: Landing = field(default_factory=Landing)  # [landing]
    commits: Commits = field(default_factory=Commits)  # [commits]
    logs: Logs = field(default_factory=Logs)  # [logs]
    specs: Specs = field(default_factory=Specs)
    sdlc: Sdlc = field(default_factory=Sdlc)
    files: Files = field(default_factory=Files)
    review: Review = field(default_factory=Review)
    efficiency: Efficiency = field(default_factory=Efficiency)
    practices: Practices = field(default_factory=Practices)
    cost: costconfig.CostConfig = field(default_factory=costconfig.CostConfig)  # [cost] [departments.*] [[budgets]]
    ci: ci_settings.CiSettings = field(default_factory=ci_settings.CiSettings)  # [ci]: sfactory/ci/settings.py
    deploy: deploy_settings.DeploySettings = field(default_factory=deploy_settings.DeploySettings)  # [deploy]
    machine: machine_settings.MachineSettings = field(default_factory=machine_settings.MachineSettings)  # [machine]
    os: oscheck.OsSettings = field(default_factory=oscheck.OsSettings)  # [os]: where OS-specific code lives
    branches: branches_settings.BranchSettings = field(default_factory=branches_settings.BranchSettings)  # [branches]
    look: look_settings.LookSettings = field(default_factory=look_settings.LookSettings)  # [look]: sfactory/look/settings.py
    support: supportsettings.SupportSettings = field(default_factory=supportsettings.SupportSettings)  # [support]



class ConfigError(ValueError):
    pass


# Settings the factory used to read and no longer does, with what took their place. A project's file that still sets
# one loads and the value is ignored (an unknown key is an error, which would stop every command of that project), and
# `factory sdlc check` names it, as RETIRED_ENV (sdlc.py) does for a step's variables. Add a row when a key is removed.
RETIRED_KEYS = {
    "merge.watch_deploy": "the lane waits for the rollout that carries each change through [deploy] (`factory:landed`)",
    "merge.risky": "the lane waits for the rollout of every change it lands, risky or not",
    "merge.method": "the lane lands each change as the commit its checks passed on",
    "upgrade.max_prs": "an upgrade run opens one pull request",
    "dispatch.max_failures": "a task is left alone once a run fails the way an earlier one in a row did (once for each "
                             "cause)",
    "landing.reruns": "failed checks run again once, and count when they fail on their own re-run",
    "agent.timeout_minutes": "no wall time bounds an agent session: the client bounds its own requests, a call past the "
                             "timeout it declared is said in the run's log, and its spend cap stops it as it replies",
    "support.attempts": "support does a case's known operation once a round: the case is the cause, and its "
                        "coming back is the next rung",
}


SECTIONS = {
    "repo": {"default_branch"},
    "verify": {"commands", "tier"},
    "tasks": {"system", "new", "exists", "id_pattern"},
    "worktree": {"setup", "path", "env"},
    "agent": {"client", "session_args", "interactive_command", "interactive_isolation_args",
              "command", "allowed_tools", "extra_allowed_tools", "disallowed_tools", "extra_disallowed_tools",
              "model_args", "resume_args", "result_args", "dir_args", "plugin_args", "result", "on_denied", "attribution", "isolation", "isolation_args", "sandbox"},
    "report": {"with"},
    "upgrade": {f.name for f in fields(Upgrade)},
    "merge": {f.name for f in fields(Merge)},
    "dispatch": {f.name for f in fields(Dispatch)},
    "limits": {f.name for f in fields(Limits)},
    "landing": {f.name for f in fields(Landing)},
    "commits": {f.name for f in fields(Commits)},
    "logs": {f.name for f in fields(Logs)},
    "specs": {f.name for f in fields(Specs)},
    "sdlc": {f.name for f in fields(Sdlc)},
    "files": {f.name for f in fields(Files)},
    "review": {f.name for f in fields(Review)},
    "efficiency": {f.name for f in fields(Efficiency)},
    "practices": {f.name for f in fields(Practices)},
}
COST_SECTIONS = costconfig.SECTIONS  # [cost], [departments.*], [[budgets]]: sfactory/costconfig.py checks them
# Sections with a reader of their own, which refuses a key it doesn't know: each one's keys, from that reader.
APART = {"ci": ci_settings.KEYS, "deploy": deploy_settings.KEYS, "machine": (*MACHINE_ROLES, *machine_settings.SHARED),
         "os": oscheck.KEYS, "branches": branches_settings.KEYS, "look": look_settings.KEYS,
         "support": supportsettings.KEYS}


def declared() -> tuple[str, ...]:
    """Every setting `.factory.toml` takes, as `section.key`: each key a reader accepts, `[agent.sandbox]`'s by their
    own names, and an array of tables (`[[lens]]`, `[[budgets]]`) as one. What the faces show and change (CLAUDE.md
    rule 12; engine/tests/test_every_face.py holds every one to its read and its action)."""
    tables = {**SECTIONS, **APART, "cost": costconfig.COST_KEYS, "org": costconfig.REPO_ORG_KEYS}
    out = [f"{section}.{key}" for section, keys in tables.items() for key in sorted(keys)
           if (section, key) != ("agent", "sandbox")]
    return (*out, *(f"agent.sandbox.{k}" for k in sorted(SANDBOX_KEYS)), "budgets", "lens")


# Where a setting's value in force sits on Config, when it is neither `cfg.<section>.<key>` nor `cfg.<section>_<key>`.
# A key a reader folds into another (`extra_allowed_tools` into `allowed_tools`) is in force as the file says it.
IN_FORCE: dict[str, Callable[["Config", Any], Any]] = {
    "repo.default_branch": lambda c, raw: c.default_branch,
    "verify.commands": lambda c, raw: c.verify,
    "verify.tier": lambda c, raw: c.verify_tiers,
    "tasks.new": lambda c, raw: c.new_task,
    "tasks.exists": lambda c, raw: c.task_exists,
    "worktree.env": lambda c, raw: c.worktree_envs,
    "report.with": lambda c, raw: c.report_with,
    "agent.extra_allowed_tools": lambda c, raw: raw if raw is not None else [],
    "agent.extra_disallowed_tools": lambda c, raw: raw if raw is not None else [],
    "deploy.order": lambda c, raw: [e.name for e in c.deploy.environments],
    "machine.dev": lambda c, raw: c.machine.roles.get("dev"),
    "machine.production": lambda c, raw: c.machine.roles.get("production"),
    "support.operations": lambda c, raw: c.support.modes,
    "support.signal": lambda c, raw: c.support.signals,
    "support.operation": lambda c, raw: c.support.commands,
    **{f"cost.{k}": (lambda key: lambda c, raw: getattr(c.cost.settings, key))(k) for k in costconfig.COST_KEYS},
    **{f"org.{k}": (lambda key: lambda c, raw: c.cost.org.get(key, {}))(k) for k in costconfig.REPO_ORG_KEYS},
    "budgets": lambda c, raw: c.cost.budgets,
    "lens": lambda c, raw: c.lenses,
}


def as_written(text: str | None, name: str) -> Any:
    """What `.factory.toml`'s text says for the setting `name` (`section.key`, `agent.sandbox.key`), or None."""
    value: Any = tomllib.loads(text or "")
    for part in name.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def in_force(cfg: "Config", name: str, raw: Any = None) -> Any:
    """The value the setting `name` (one of declared()) has for runs: what the file says, else its default. `raw` is
    what the file says (as_written), for a key a reader folds into another."""
    if name in IN_FORCE:
        return IN_FORCE[name](cfg, raw)
    section, _, key = name.rpartition(".")
    owner: Any = cfg.agent_sandbox if section == "agent.sandbox" else getattr(cfg, section, None)
    if owner is not None and is_dataclass(owner) and hasattr(owner, key):
        return getattr(owner, key)
    return getattr(cfg, f"{section}_{key}")


# The settings whose value is a table or an array of tables: a form gives each as its TOML. The rest are one value: a
# whole number, yes or no, a word or a line, or a list of them.
TABLES = frozenset({"verify.tier", "worktree.env", "lens", "budgets", "sdlc.replace", "efficiency.thresholds",
                    "ci.suites", "ci.targets", "ci.stages", "ci.checks", "deploy.environments", "deploy.services",
                    "machine.dev", "machine.production", "machine.secret_store", "machine.tools", "os.exempt",
                    "support.flows", "support.signal", "support.operation", "support.operations", "cost.prices",
                    "org.agents", "org.capabilities", "org.skills"})


def settings_shown(cfg: "Config", text: str | None) -> list[dict[str, Any]]:
    """Every setting `.factory.toml` takes (declared()), each with its value in force, what the file says (None: the
    default holds), its default and whether it is a table (TABLES), a table's also as its TOML (`toml`): what the faces
    show (CLAUDE.md rule 12)."""
    defaults = Config(root=cfg.root)
    out = []
    for name in declared():
        raw = as_written(text, name)
        row = {"name": name, "value": plain(in_force(cfg, name, raw)), "written": plain(raw),
               "default": plain(in_force(defaults, name)), "table": name in TABLES}
        if name in TABLES:  # as a form shows it and the settings kind takes it back (tomledit.set_table)
            row["toml"] = tomledit.table_text(tuple(name.split(".")), raw) if raw not in (None, {}, []) else ""
        out.append(row)
    return out


def _check(raw: dict, path: Path) -> None:
    for section, body in raw.items():
        if section == "lens":
            continue  # parse() checks it: an array of tables
        if section in COST_SECTIONS or section in APART:
            continue  # parse() checks them through costconfig and each one's reader (APART)
        if section not in SECTIONS:
            known = sorted(set(SECTIONS) | set(COST_SECTIONS) | set(APART) | {"lens"})
            raise ConfigError(f"{path}: unknown section [{section}] (known: {', '.join(known)})")
        if not isinstance(body, dict):
            raise ConfigError(f"{path}: [{section}] must be a table")
        for key in body:
            if key not in SECTIONS[section]:
                raise ConfigError(f"{path}: unknown key {section}.{key} (known: {', '.join(sorted(SECTIONS[section]))})")
    for section, defaults in (("upgrade", Upgrade()), ("merge", Merge()), ("specs", Specs()), ("sdlc", Sdlc()), ("files", Files()),
                              ("review", Review()), ("efficiency", Efficiency()), ("practices", Practices()),
                              ("dispatch", Dispatch()), ("limits", Limits()), ("landing", Landing()),
                              ("commits", Commits()), ("logs", Logs())):
        for key, value in raw.get(section, {}).items():
            if getattr(defaults, key) is None:  # an optional count: checked as a whole number of its own, below
                continue
            want = type(getattr(defaults, key))
            if not isinstance(value, want) or (want is int and isinstance(value, bool)):
                raise ConfigError(f"{path}: {section}.{key} must be {want.__name__}, got {type(value).__name__}")
    from .agentresult import FORMATS

    agent = raw.get("agent", {})
    if str(agent.get("result", "text")) not in FORMATS:
        raise ConfigError(f"{path}: agent.result must be one of {', '.join(sorted(FORMATS))}")
    if str(agent.get("isolation", "sandbox")) not in ("sandbox", "allowlist"):
        raise ConfigError(f"{path}: agent.isolation must be sandbox or allowlist")
    if str(agent.get("on_denied", "fail")) not in ("fail", "note"):
        raise ConfigError(f"{path}: agent.on_denied must be fail or note")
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
    for old, new in sdlc.get("replace", {}).items() if isinstance(sdlc.get("replace", {}), dict) else []:
        if not (isinstance(old, str) and re.fullmatch(r"factory:[a-z][a-z0-9-]*", old)
                and isinstance(new, str) and re.fullmatch(r"(repo|skill):[a-z][a-z0-9-]*", new)):
            raise ConfigError(f"{path}: sdlc.replace must map a factory block to the repo's own, "
                              f'e.g. {{ "factory:design-task" = "skill:my-design" }}; got {old!r} = {new!r}')
    for key in ("skills_dirs", "extra_models", "extra_events", "runs_in"):
        if not all(isinstance(v, str) and v.strip() for v in sdlc.get(key, [])):
            raise ConfigError(f"{path}: sdlc.{key} must be a list of non-empty strings")
    if not all(_inside(d) for d in sdlc.get("skills_dirs", [])):
        raise ConfigError(f"{path}: sdlc.skills_dirs must be folders inside the repo")
    for key, globs in raw.get("files", {}).items():
        if not all(isinstance(g, str) and g.strip() and not g.startswith("/") and ".." not in g.split("/")
                   for g in globs):
            raise ConfigError(f"{path}: files.{key} must be repo-relative globs, e.g. \"docs/**\" or \"*.md\"")
    pattern = raw.get("tasks", {}).get("id_pattern")
    if pattern is not None:
        try:
            re.compile(str(pattern))
        except re.error as e:
            raise ConfigError(f"{path}: tasks.id_pattern is not a regular expression ({e})") from None
    _check_efficiency(raw.get("efficiency", {}), path)


SANDBOX_KEYS = {"format", "domains", "extra_domains", "write", "excluded", "hide", "tls_service", "local_binding", "must_run"}


def _sandbox(raw: object, path: Path) -> Sandbox:
    """`[agent.sandbox]`, checked: lists of strings, a format the factory can write."""
    from . import agentsandbox
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: agent.sandbox must be a table")
    bad = sorted(set(raw) - SANDBOX_KEYS)
    if bad:
        raise ConfigError(f"{path}: unknown key agent.sandbox.{bad[0]} (known: {', '.join(sorted(SANDBOX_KEYS))})")
    box = Sandbox()
    if raw.get("format", box.format) not in agentsandbox.FORMATS:
        raise ConfigError(f"{path}: agent.sandbox.format must be one of {', '.join(agentsandbox.FORMATS)}")
    box.format = str(raw.get("format", box.format))
    if not isinstance(raw.get("tls_service", True), bool):
        raise ConfigError(f"{path}: agent.sandbox.tls_service must be true or false")
    box.tls_service = bool(raw.get("tls_service", box.tls_service))
    if not isinstance(raw.get("local_binding", False), bool):
        raise ConfigError(f"{path}: agent.sandbox.local_binding must be true or false")
    box.local_binding = bool(raw.get("local_binding", box.local_binding))
    for key in ("domains", "extra_domains", "write", "excluded", "hide", "must_run"):
        value = raw.get(key, getattr(box, key))
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            raise ConfigError(f"{path}: agent.sandbox.{key} must be a list of non-empty strings")
        setattr(box, key, list(value))
    return box


ENV_KEYS = {"link", "inputs", "build", "private_for", "inside"}


# Where a project setting lives in `.factory.toml`, when its name on `Config` is not the table it is written in.
DEFAULTED_FACTS = {"verify": "verify.commands"}  # facts whose value has a fallback when the file is silent: unset until stated
FACT_SOURCES = {"verify": "[verify] commands", "verify_tiers": "[[verify.tier]]", "worktree_setup": "[worktree] setup",
                "worktree_path": "[worktree] path", "worktree_envs": "[worktree.env.<name>]"}


@dataclass(frozen=True)
class WritableFact:
    """A project setting a form can write: where it sits in .factory.toml, what a person calls it, and the kind of
    settings change that writes it (sfactory/settingskinds.py KINDS: the one writer, given {key: what was typed})."""
    table: tuple[str, ...]
    key: str
    label: str
    kind: str
    many: bool = False  # a list, one item per line


# Beside FACT_SOURCES: the one list of the settings a form can write (read as flowlib.SETTINGS), and each one's kind.
WRITABLE_FACTS = {"verify": WritableFact(("verify",), "commands", "Commands that prove the code works", "verify",
                                         many=True),
                  "ci.gate": WritableFact(("ci",), "gate", "The CI job a merge waits for", "ci"),
                  "limits.window": WritableFact(("limits",), "window", "Tasks the limits are measured over", "limits"),
                  **{f"limits.{key}": WritableFact(("limits",), key, f"Limit on {words} ({key.rpartition('_')[2]})",
                                                   "limits") for key, words in LIMIT_WORDS.items()},
                  "landing.candidates": WritableFact(("landing",), "candidates", "Changes the lane tests at once",
                                                     "landing"),
                  "landing.ask_after_repair": WritableFact(("landing",), "ask_after_repair", "After a conflict is "
                                                           "resolved, ask again: beyond the conflicting lines, or always",
                                                           "landing"),
                  "landing.unasked": WritableFact(("landing",), "unasked", "Flows whose changes land without asking",
                                                  "landing", many=True)}


def fact(cfg: "Config", name: str) -> tuple[Any, str] | None:
    """A project setting by name, as a block names what it needs or reads: `verify`, `ci.gate`, `merge.docs_only`.
    (its value, where it is set in .factory.toml), or None when the project has no such setting: the one reader of
    "what does this project say", so a typo in a block is caught and a person can be shown where a value came from."""
    value: Any = cfg
    parts = name.split(".")
    for part in parts:
        if part.startswith("_") or not hasattr(value, part):
            return None
        value = getattr(value, part)
    if name in DEFAULTED_FACTS and DEFAULTED_FACTS[name] not in cfg.explicit:
        return [], FACT_SOURCES.get(name, name)  # the code's fallback is not the project's word: a block that needs it is not met
    where = FACT_SOURCES.get(name) or (f"[{parts[0]}] {'.'.join(parts[1:])}" if len(parts) > 1 else f"[{name}]")
    return value, where


def plain(value: Any) -> Any:
    """A setting's value as a person or JSON reads it."""
    if is_dataclass(value) and not isinstance(value, type):
        return {k: plain(v) for k, v in asdict(value).items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, Mapping):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, Enum):
        return plain(value.value)
    if isinstance(value, Path):
        return str(value)
    return value


@dataclass(frozen=True)
class Tier:
    """The tests that go with some paths (`[[verify.tier]]`): they run when the change touches those paths, not for every
    change. A path no tier declares runs every tier."""
    name: str
    when: list[str]  # path globs (`common/**`, `*.sql`) a change must touch for it to run
    commands: list[str]  # empty: the paths it declares need only the gate
    result: str = ""  # the file its commands write in the step's folder ($FACTORY_OUT): its typed result, kept whole


def _tiers(raw: object, path: Path) -> list[Tier]:
    """`[[verify.tier]]` tables, checked: a name, the paths it covers, the commands it runs."""
    if not isinstance(raw, list):
        raise ConfigError(f"{path}: verify.tier must be an array of tables ([[verify.tier]])")
    out = []
    for n, body in enumerate(raw, 1):
        where = f"{path}: verify.tier #{n}"
        if not isinstance(body, dict):
            raise ConfigError(f"{where} must be a table")
        if bad := sorted(set(body) - {"name", "when", "commands", "result"}):
            raise ConfigError(f"{where}: unknown key {', '.join(bad)} (known: name, when, commands, result)")
        name = body.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ConfigError(f"{where}.name must be text")
        when, commands = body.get("when"), body.get("commands")
        if not isinstance(when, list) or not when or not all(isinstance(v, str) and v.strip() for v in when):
            raise ConfigError(f"{where} ({name}).when must be a non-empty list of text")
        if not isinstance(commands, list) or not all(isinstance(v, str) and v.strip() for v in commands):
            raise ConfigError(f"{where} ({name}).commands must be a list of text (empty: its paths need only the gate)")
        result = body.get("result", "")
        if not isinstance(result, str) or (result and (Path(result).name != result or result in (".", ".."))):
            raise ConfigError(f"{where} ({name}).result must be a file name: the file its commands write in the step's "
                              "folder ($FACTORY_OUT)")
        out.append(Tier(name, list(body["when"]), list(body["commands"]), result))
    if len({t.name for t in out}) != len(out):
        raise ConfigError(f"{path}: verify.tier names must be distinct")
    return out


LENS_MODES = ("design", "code", "both")
LENS_KEYS = ("name", "skill", "mode", "when", "when_also", "when_text", "when_added", "enabled")


@dataclass
class Lens:
    """A reviewer the delivery flow runs on a design or a diff (`[[lens]]`): a skill run as a fresh-context reviewer. The
    factory ships the general ones in the same shape (sdlc/lenses.toml); an entry of the same `name` replaces those
    fields, `enabled = false` switches one off. With no `when*` a lens always runs; with any, when any of them hits."""
    name: str
    skill: str = ""  # a skill of the repo, or factory:<skill>; empty: the shipped lens's own
    mode: str = "both"  # design, code or both
    when: list[str] = field(default_factory=list)  # path globs: changed paths (code) or paths the design names (design)
    when_also: list[str] = field(default_factory=list)  # more path globs added to the lens's own `when` (a project's paths, on a shipped lens)
    when_text: list[str] = field(default_factory=list)  # regexes on a design's words (design mode)
    when_added: list[str] = field(default_factory=list)  # regexes on a diff's added lines (code mode)
    enabled: bool = True
    practice: str = ""  # set by the factory for a lens derived from a practice (never from `.factory.toml`): the practice it reviews


def lens_problems(n: int, body: object, fixed_name: str = "") -> list[str]:
    """What is wrong with one `[[lens]]` table ([] when it is sound); `n` numbers it for the message."""
    where = f"lens #{n}"
    if not isinstance(body, dict):
        return [f"{where} must be a table"]
    found = []
    if bad := sorted(set(body) - set(LENS_KEYS)):
        found.append(f"{where}: unknown key {', '.join(bad)} (known: {', '.join(LENS_KEYS)})")
    name = body.get("name", fixed_name)
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", name):
        found.append(f"{where}.name must be an id (lower case, digits, dashes)")
    skill = body.get("skill", "")
    if not isinstance(skill, str) or (skill and not re.fullmatch(r"(factory:)?[a-z][a-z0-9-]*", skill)):
        found.append(f"{where} ({name}).skill must be a skill's name, or factory:<skill>")
    if body.get("mode", "both") not in LENS_MODES:
        found.append(f"{where} ({name}).mode must be one of {', '.join(LENS_MODES)}")
    if not isinstance(body.get("enabled", True), bool):
        found.append(f"{where} ({name}).enabled is true or false")
    for key in ("when", "when_also", "when_text", "when_added"):
        value = body.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            found.append(f"{where} ({name}).{key} must be a list of text")
        elif key not in ("when", "when_also"):
            for rx in value:
                if len(rx) > 300:
                    found.append(f"{where} ({name}).{key}: a pattern is at most 300 characters")
                    continue
                try:
                    re.compile(rx)
                except re.error as e:
                    found.append(f"{where} ({name}).{key}: `{rx}` is not a regular expression ({e})")
        elif not all(not g.startswith("/") and ".." not in g.split("/") for g in value):
            found.append(f"{where} ({name}).{key} must be repo-relative path globs")
    return found


def _lenses(raw: object, path: Path) -> list[dict]:
    """The `[[lens]]` tables, checked. A name is used once."""
    if not isinstance(raw, list):
        raise ConfigError(f"{path}: lens must be an array of tables ([[lens]])")
    found: list[str] = []
    for n, body in enumerate(raw, 1):
        found += lens_problems(n, body)
    if found:
        raise ConfigError(f"{path}: {found[0]}")
    out = [dict(body) for body in raw]
    if len({lens["name"] for lens in out}) != len(out):
        raise ConfigError(f"{path}: lens names must be distinct")
    return out


def glob_match(path: str, glob: str) -> bool:
    """The one path-glob dialect of `.factory.toml` (`[[verify.tier]] when`, `[[lens]] when`, ...): `**` crosses folders, `*` and
    `?` do not cross `/`, matched against the whole repo-relative path."""
    from pathlib import PurePosixPath

    return PurePosixPath(path.removeprefix("./")).full_match(glob.removeprefix("./"))


def tiers_for(cfg: "Config", changed: list[str]) -> list[Tier]:
    """The tiers a change to `changed` (repo-relative paths) must also pass: those with a glob some path matches, or every
    tier when some path matches none (a path nobody declared is never left untested)."""
    covers = lambda tier, path: any(glob_match(path, g) for g in tier.when)  # noqa: E731
    if any(not any(covers(t, c) for t in cfg.verify_tiers) for c in changed):
        return list(cfg.verify_tiers)
    return [t for t in cfg.verify_tiers if any(covers(t, c) for c in changed)]


def _envs(raw: object, path: Path) -> list[envcache.Env]:
    """`[worktree.env.<name>]` tables, checked: a link inside the repo, a build that fills $ENV_DIR."""
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: worktree.env must be a table of environments")
    out = []
    for name, body in raw.items():
        where = f"{path}: worktree.env.{name}"
        if not isinstance(body, dict):
            raise ConfigError(f"{where} must be a table")
        bad = sorted(set(body) - ENV_KEYS)
        if bad:
            raise ConfigError(f"{where}: unknown key {', '.join(bad)} (known: {', '.join(sorted(ENV_KEYS))})")
        link, build = body.get("link"), body.get("build")
        if not isinstance(link, str) or not _inside(link):
            raise ConfigError(f"{where}.link must be a folder name inside the repo, e.g. \".venv\"")
        if not isinstance(build, str) or "$ENV_DIR" not in build and "${ENV_DIR}" not in build:
            raise ConfigError(f"{where}.build must be a command that builds the environment into $ENV_DIR")
        inside = body.get("inside", "")
        if not isinstance(inside, str) or (inside and not _inside(inside)):
            raise ConfigError(f"{where}.inside must be a folder name inside the environment, e.g. \"node_modules\"")
        for key in ("inputs", "private_for"):
            if not all(isinstance(v, str) and v.strip() for v in body.get(key, [])):
                raise ConfigError(f"{where}.{key} must be a list of non-empty strings")
        out.append(envcache.Env(name=name, link=link, build=build, inputs=list(body.get("inputs", [])),
                                private_for=list(body.get("private_for", [])), inside=inside))
    return out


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


def load(root: Path, project: str | None = None) -> Config:
    """The checkout's config. `project`: its repository's id when `root` is not a checkout of it (an extracted tree)."""
    path = root.resolve() / CONFIG_NAME
    return parse(root, path.read_text() if path.is_file() else None, path, project)


def text_at(root: Path, ref: str) -> str | None:
    """`.factory.toml`'s text as committed at `ref`; None when it has none."""
    shown = subprocess.run(["git", "show", f"{ref}:{CONFIG_NAME}"], cwd=root, capture_output=True, text=True)
    return shown.stdout if shown.returncode == 0 else None


def load_ref(root: Path, ref: str) -> Config:
    """The config as committed at `ref` (e.g. origin/main) — what a run will use, whatever the checkout holds."""
    return parse(root, text_at(root, ref), Path(f"{ref}:{CONFIG_NAME}"))


def _lenient_repo_key(root: Path, key: str) -> str:
    """`[repo] <key>` of the checkout's .factory.toml, or "" when it is missing, broken or not a string."""
    try:
        value = tomllib.loads((root / CONFIG_NAME).read_text()).get("repo", {}).get(key)
    except (OSError, tomllib.TOMLDecodeError, AttributeError):
        return ""
    return value if isinstance(value, str) else ""


def default_branch(root: Path) -> str:
    """The repo's default branch, the one thing read from the checkout itself: its `.factory.toml` `[repo]
    default_branch` read leniently (a stale or broken working-tree config never blocks what is merged), else origin's
    HEAD, else "main". Everything else comes from that branch as committed (`load_committed`)."""
    if value := _lenient_repo_key(root, "default_branch"):
        return value
    head = subprocess.run(["git", "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], cwd=root,
                          capture_output=True, text=True)
    return head.stdout.strip().removeprefix("origin/") if head.returncode == 0 and head.stdout.strip() else "main"


PIN = "refs/factory/flows"  # one ref per open flow run: the commit its flow, settings and skills were read at
FLOW_RUN = "FACTORY_FLOW_RUN"  # set in every flow step's environment: the run's id


def pinned(root: Path, run_id: str) -> str:
    """The commit a run is pinned to in the repo at `root`; empty when it has none there."""
    if not run_id or not root.is_dir():
        return ""
    found = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"{PIN}/{run_id}^{{commit}}"], cwd=root,
                           capture_output=True, text=True)
    return found.stdout.strip() if found.returncode == 0 else ""


# A run's work is governed by one commit from its start to its end, whoever reads: the engine, a step's command, an
# agent. The code that reads is the run's build, so reading the branch as it is now would hand old code new settings.
# `run` names the run for the engine's own process; a step's processes carry it in FLOW_RUN.

def governing_ref(root: Path, branch: str = "", run: str = "") -> str:
    """What the repo's rules are read at: the run's pin, else the default branch as last fetched."""
    return pinned(root, run or os.environ.get(FLOW_RUN, "")) or f"origin/{branch or default_branch(root.resolve())}"


def governing(root: Path, project: str | None = None, run: str = "") -> Config:
    """The settings a flow step works by: the run's pin, else (outside a run) the checkout's own. Never for checking
    a tree (`factory config`, `os check`, a suite): that reads the files being checked (`load`)."""
    if sha := pinned(root, run or os.environ.get(FLOW_RUN, "")):
        return parse(root, text_at(root, sha), Path(f"{sha[:12]}:{CONFIG_NAME}"), project)
    return load(root, project)


def load_committed(root: Path, run: str = "") -> Config:
    """The config as the default branch has it (origin/<default>, as last fetched): what every unattended run uses.
    For a run, as it was when the run started (`governing_ref`)."""
    return load_ref(root, governing_ref(root, run=run))


def committed(root: Path, ref: str) -> bool:
    """Whether `ref` has a .factory.toml: a repo without one is not opted in to unattended factory work."""
    return subprocess.run(["git", "cat-file", "-e", f"{ref}:{CONFIG_NAME}"], cwd=root, capture_output=True).returncode == 0


def _client_keys(cfg: Config, agent: dict[str, Any], spec: agentclients.Client, path: Path) -> None:
    """The client-shaped `[agent]` keys: the project's own, else the client's."""

    def parts(key: str) -> list[str]:
        return [str(a) for a in agent.get(key, getattr(spec, key))]

    cfg.agent_command = parts("command")
    if not cfg.agent_command:
        raise ConfigError(f"{path}: agent.client `{cfg.agent_client}` needs agent.command")
    for key in ("model_args", "dir_args", "plugin_args", "isolation_args", "session_args", "resume_args", "result_args",
                "interactive_command", "interactive_isolation_args"):
        setattr(cfg, f"agent_{key}", parts(key))
    if cfg.agent_resume_args and not any("{session}" in a for a in cfg.agent_resume_args):
        raise ConfigError(f"{path}: agent.resume_args must name {{session}}: resuming the latest session in the "
                          "folder would resume another step's")
    cfg.agent_isolation = str(agent.get("isolation", spec.isolation))
    cfg.agent_result = str(agent.get("result", spec.result))
    if cfg.agent_isolation == "sandbox" and not any("{settings}" in a for a in cfg.agent_isolation_args):
        raise ConfigError(f"{path}: agent.isolation \"sandbox\" needs {{settings}} in agent.isolation_args: without it "
                          "the agent would run with every command allowed and no sandbox")


def parse(root: Path, text: str | None, path: Path, project: str | None = None) -> Config:
    """`project` is the repository's id, read from `root`'s origin when not given."""
    root = root.resolve()
    cfg = Config(root=root, project=project or identity.of(root))
    if text is None:
        return cfg
    given = tomllib.loads(text)
    raw = {section: {k: v for k, v in body.items() if f"{section}.{k}" not in RETIRED_KEYS} if isinstance(body, dict)
           else body for section, body in given.items()}  # a retired key is ignored; `factory sdlc check` names it
    _check(raw, path)
    repo = raw.get("repo", {})
    cfg.default_branch = str(repo.get("default_branch", cfg.default_branch))
    cfg.verify = list(raw.get("verify", {}).get("commands", cfg.verify))
    cfg.verify_tiers = _tiers(raw.get("verify", {}).get("tier", []), path)
    cfg.lenses = _lenses(raw.get("lens", []), path)
    cfg.explicit = frozenset(f"{section}.{key}" for section, body in given.items() if isinstance(body, dict) for key in body)
    tasks = raw.get("tasks", {})
    cfg.tasks_system = str(tasks.get("system", "commands" if {"new", "exists"} & set(tasks) else cfg.tasks_system))
    if cfg.tasks_system not in ("factory", "commands"):
        raise ConfigError(f'{path}: tasks.system must be "factory" or "commands", got "{cfg.tasks_system}"')
    cfg.tasks_id_pattern = str(tasks.get("id_pattern", TASK_ID_PATTERNS[cfg.tasks_system]))
    cfg.new_task = str(tasks.get("new", cfg.new_task))
    cfg.task_exists = str(tasks.get("exists", cfg.task_exists))
    wt = raw.get("worktree", {})
    cfg.worktree_setup = list(wt.get("setup", cfg.worktree_setup))
    cfg.worktree_path = list(wt.get("path", cfg.worktree_path))
    cfg.worktree_envs = _envs(wt.get("env", {}), path)
    agent = raw.get("agent", {})
    cfg.agent_client = str(agent.get("client", "custom" if "command" in agent else "claude"))
    spec = agentclients.CLIENTS.get(cfg.agent_client)
    if spec is None:
        raise ConfigError(f"{path}: agent.client must be one of {', '.join(agentclients.CLIENTS)}")
    if not spec.fenced:
        raise ConfigError(f"{path}: agent.client `{cfg.agent_client}` cannot run a step yet: its commands do not carry "
                          "the deny list")
    _client_keys(cfg, agent, spec, path)
    cfg.agent_allowed_tools = list(agent.get("allowed_tools", cfg.agent_allowed_tools))
    cfg.agent_allowed_tools += [t for t in agent.get("extra_allowed_tools", []) if t not in cfg.agent_allowed_tools]
    cfg.agent_disallowed_tools = list(agent.get("disallowed_tools", cfg.agent_disallowed_tools))
    cfg.agent_disallowed_tools += [t for t in agent.get("extra_disallowed_tools", []) if t not in cfg.agent_disallowed_tools]
    cfg.agent_sandbox = _sandbox(agent.get("sandbox", {}), path)
    cfg.agent_on_denied = str(agent.get("on_denied", cfg.agent_on_denied))
    cfg.agent_attribution = agent.get("attribution", cfg.agent_attribution)
    if not isinstance(cfg.agent_attribution, bool):
        raise ConfigError(f"{path}: agent.attribution must be true or false")
    cfg.report_with = str(raw.get("report", {}).get("with", cfg.report_with))
    for key, value in raw.get("upgrade", {}).items():
        setattr(cfg.upgrade, key, value)
    for key, value in raw.get("merge", {}).items():
        setattr(cfg.merge, key, value)
    for key in ("docs_only", "review_exempt"):
        if not all(isinstance(g, str) and g.strip() for g in getattr(cfg.merge, key)):
            raise ConfigError(f"{path}: merge.{key} must be a list of {'logins' if key == 'review_exempt' else 'path globs'}")
    if cfg.merge.review_block and cfg.merge.review_check:
        raise ConfigError(f"{path}: merge.review_block and merge.review_check are two ways to judge the body: set one")
    for key, value in raw.get("dispatch", {}).items():
        setattr(cfg.dispatch, key, value)
    if cfg.dispatch.max_parallel is not None and (type(cfg.dispatch.max_parallel) is not int
                                                  or cfg.dispatch.max_parallel < 1):
        raise ConfigError(f"{path}: dispatch.max_parallel is a whole number of at least 1")
    if cfg.dispatch.auto_approve not in ("", "simple", "standard"):
        raise ConfigError(f"{path}: dispatch.auto_approve is simple, standard or \"\"")
    for key in ("kinds", "flows", "ask_kinds"):
        if not all(isinstance(v, str) and v.strip() for v in getattr(cfg.dispatch, key)):
            raise ConfigError(f"{path}: dispatch.{key} must be a list of names")
    for key, value in raw.get("limits", {}).items():
        setattr(cfg.limits, key, value)
    if bad := [f.name for f in fields(Limits) if getattr(cfg.limits, f.name) < 1  # source: a percent's whole is 100
               or f.name.endswith("_percent") and getattr(cfg.limits, f.name) > 100]:
        raise ConfigError(f"{path}: limits.{bad[0]} is a whole number of at least 1 (a share: at most 100)")
    for key, value in raw.get("landing", {}).items():
        setattr(cfg.landing, key, value)
    for key, value in raw.get("commits", {}).items():
        setattr(cfg.commits, key, value)
    for key, value in raw.get("logs", {}).items():
        setattr(cfg.logs, key, value)
    if cfg.logs.excerpt_lines < 1:
        raise ConfigError(f"{path}: logs.excerpt_lines is at least 1")
    if cfg.commits.style not in COMMIT_STYLES:
        raise ConfigError(f"{path}: commits.style is {' or '.join(COMMIT_STYLES)}")
    if cfg.landing.candidates < 1:
        raise ConfigError(f"{path}: landing.candidates is at least 1")
    if cfg.landing.ask_after_repair not in ASK_AFTER_REPAIR:
        raise ConfigError(f"{path}: landing.ask_after_repair is {' or '.join(ASK_AFTER_REPAIR)}")
    if not all(isinstance(v, str) and v.strip() for v in cfg.landing.unasked):
        raise ConfigError(f"{path}: landing.unasked must be a list of flow ids")
    for key, value in raw.get("specs", {}).items():
        setattr(cfg.specs, key, value)
    for key, value in raw.get("sdlc", {}).items():
        setattr(cfg.sdlc, key, value)
    for key, value in raw.get("files", {}).items():
        setattr(cfg.files, key, value)
    for key, value in raw.get("review", {}).items():
        setattr(cfg.review, key, value)
    if cfg.review.lenses_at_once is not None and (type(cfg.review.lenses_at_once) is not int
                                                  or cfg.review.lenses_at_once < 1):
        raise ConfigError(f"{path}: review.lenses_at_once is a whole number of at least 1")
    for key, value in raw.get("efficiency", {}).items():
        setattr(cfg.efficiency, key, value)
    for key, value in raw.get("practices", {}).items():
        setattr(cfg.practices, key, value)
    try:
        cfg.cost = costconfig.parse(raw, path, owner_repo=cfg.project)
    except costconfig.CostConfigError as exc:
        raise ConfigError(str(exc)) from None
    try:
        cfg.ci = ci_settings.parse(raw.get("ci"), path, cfg.project)
    except ci_settings.CiSettingsError as exc:
        raise ConfigError(str(exc)) from None
    try:
        cfg.deploy = deploy_settings.parse(raw.get("deploy"), path)
    except deploy_settings.DeploySettingsError as exc:
        raise ConfigError(str(exc)) from None
    try:
        cfg.machine = machine_settings.parse(raw.get("machine"), path)
    except MachineError as exc:
        raise ConfigError(str(exc)) from None
    try:
        cfg.os = oscheck.parse(raw.get("os"), path)
    except oscheck.OsSettingsError as exc:
        raise ConfigError(str(exc)) from None
    try:
        cfg.branches = branches_settings.parse(raw.get("branches"), path)
    except branches_settings.BranchSettingsError as exc:
        raise ConfigError(str(exc)) from None
    try:
        cfg.look = look_settings.parse(raw.get("look"), path)
    except look_settings.LookSettingsError as exc:
        raise ConfigError(str(exc)) from None
    try:
        cfg.support = supportsettings.parse(raw.get("support", {}), str(path))
    except supportsettings.SupportSettingsError as exc:
        raise ConfigError(str(exc)) from None
    return cfg


# What else holds a project's rules besides its skills folders, `.factory.toml` and the SDLC folder: the client's own settings and
# hooks and the MCP servers it starts are never an agent's to write; its commands and subagents are skills in all but name, so
# a block that keeps skills true to the code may write those with the skills folders.
RULE_FILES = (".claude/settings.json", ".claude/settings.local.json", ".claude/hooks", ".mcp.json")
SKILL_LIKE = (".claude/agents", ".claude/commands")


def protected_paths(cfg: "Config", edits_rules: bool = False) -> list[str]:
    """The repo-relative paths that hold the project's rules. An agent step may not write them (a run cannot change what
    judges it), and a change to one is never docs-only to the merge gate. `edits_rules`: a block that keeps skills true to the
    code may write the skills folders (and the commands and subagents beside them), and nothing else of these."""
    skills = [*cfg.sdlc.skills_dirs, *SKILL_LIKE]
    return list(dict.fromkeys([*([] if edits_rules else skills), *RULE_FILES, CONFIG_NAME, cfg.sdlc.dir]))


def origin_head(root: Path) -> str:
    """The remote's default branch as the clone records it (`origin/HEAD`), "" when it records none."""
    done = subprocess.run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"], cwd=root, capture_output=True, text=True)
    return done.stdout.strip().removeprefix("origin/") if done.returncode == 0 else ""


def main_checkout(root: Path) -> Path | None:
    """The repo's main checkout when `root` is a linked worktree of it (a run's worktree): where the project's own word on its
    default branch is, out of reach of the branch being worked on. None when `root` is itself the main checkout."""
    out = subprocess.run(["git", "worktree", "list", "--porcelain"], cwd=root, capture_output=True, text=True)
    first = next((ln.removeprefix("worktree ") for ln in out.stdout.splitlines() if ln.startswith("worktree ")), "")
    return Path(first) if first and Path(first).resolve() != root.resolve() else None


def trusted(root: Path, default_branch: str = "", run: str = "") -> "Config":
    """The project's config as its default branch has it: a pull request, and an agent step working on a branch, cannot change
    the gate it is judged by, the fence it runs in or the reviewers that read it. Which branch is the default is never read from
    the branch's own file: it is given (the engine knows its project's), else the clone's `origin/HEAD`, else the main checkout's
    (for a run's worktree), else this checkout's own word; a checkout with no such branch on the remote reads its own config.
    For a run, it is the commit the run started at."""
    if sha := pinned(root, run or os.environ.get(FLOW_RUN, "")):
        if (text := text_at(root, sha)) is not None:
            return parse(root, text, root / CONFIG_NAME)
    branch = default_branch or origin_head(root)
    if not branch and (main := main_checkout(root)) is not None and (main / CONFIG_NAME).is_file():
        branch = load(main).default_branch  # a run's worktree: the main checkout's file, which the branch cannot write
    here = None
    if not branch:  # the last resort: this checkout's own word names the ref (still read from the remote's copy of it)
        here = load(root)
        branch = here.default_branch
    shown = subprocess.run(["git", "show", f"origin/{branch}:{CONFIG_NAME}"], cwd=root, capture_output=True, text=True)
    if shown.returncode:
        return here or load(root)
    return parse(root, shown.stdout, root / CONFIG_NAME)

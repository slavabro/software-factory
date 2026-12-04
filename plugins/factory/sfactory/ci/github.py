"""GitHub Actions as a CI provider, through the `gh` CLI (its login; no token of the factory's own).

Routing lives in repository variables, because GitHub reads a job's `runs-on` before any runner exists (with no
Actions minutes left, no hosted job could run to make the decision):

    FACTORY_CI_TARGET   the target new runs go to (its name; for people and the Desk)
    FACTORY_CI_LIGHT    JSON runs-on of short, single-threaded jobs on that target
    FACTORY_CI_HEAVY    JSON runs-on of test tiers and multi-threaded jobs on that target
    FACTORY_CI_ORDER    a live order of targets ("pool,hosted"); absent = the project's .factory.toml

The router workflow (`router_files`, written by `factory ci init`) is the first job of every workflow: it reads the
variables once per run, so every job of a run lands on the same target, and a fork's pull request never reaches a
pool. Every other job takes `runs-on: ${{ fromJSON(needs.<router>.outputs.light|heavy) }}`.

A hosted target is down while GitHub's status page reports an Actions outage, or GitHub refused a run of this repo on
billing in the last hour; a pool is down while none of its runners is online.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from .model import Health, Job, Kind, Pipeline, Runner, State, Target
from .providers import Provider, ProviderError
from .settings import CiSettings

GH_TIMEOUT = 20
VAR_TARGET, VAR_LIGHT, VAR_HEAVY, VAR_ORDER = "FACTORY_CI_TARGET", "FACTORY_CI_LIGHT", "FACTORY_CI_HEAVY", "FACTORY_CI_ORDER"
ROUTER_PATH = ".github/workflows/factory-ci-router.yml"
ROUTER_JOB = "Pick runner"  # the router's job name: the check name deployers and gates already know
WORKFLOWS = ".github/workflows/"
STATUS_URL = "https://www.githubstatus.com/api/v2/components.json"
STATUS_FRESH = 60.0  # seconds GitHub's status is kept
DOWN = {"partial_outage", "major_outage"}
REFUSED_WITHIN = 3600.0  # a billing refusal this recent marks hosted down
CANCEL_WAIT = 120.0
# GitHub's annotation on a job it would not start: "…recent account payments have failed or your spending limit
# needs to be increased…" — money, not code.
BILLING = re.compile(r"spending limit|billing|payments? (have )?failed", re.IGNORECASE)
RUNS_ON = re.compile(r"^\s*runs-on:\s*(\S.*)$")

Run = Callable[..., subprocess.CompletedProcess[str]]
_status_cache: dict[str, tuple[float, str]] = {}
# A finished pipeline's jobs never change: kept across reads (by checkout, run and attempt), the oldest dropped first.
FINISHED_KEPT = 2000
_finished: OrderedDict[tuple[str, str, int], tuple[Job, ...]] = OrderedDict()
_finished_lock = threading.Lock()


def iso(stamp: object) -> float | None:
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def state_of(status: object, conclusion: object) -> State:
    if status in ("queued", "waiting", "pending", "requested", "action_required"):
        return State.QUEUED
    if status == "in_progress":
        return State.RUNNING
    return {"success": State.PASSED, "neutral": State.PASSED, "skipped": State.SKIPPED,
            "cancelled": State.CANCELLED}.get(str(conclusion), State.FAILED)


def runs_on_json(target: Target, weight: str) -> str:
    return json.dumps(target.runs_on(weight), separators=(",", ":"))


def actions_status(fetch: Callable[[str], bytes] | None = None, now: float | None = None) -> str:
    """GitHub's own word for Actions (operational, degraded_performance, partial_outage, major_outage), or "" when the
    status page could not be read. Kept a minute."""
    now = time.time() if now is None else now
    kept = _status_cache.get(STATUS_URL)
    if kept and now - kept[0] < STATUS_FRESH:
        return kept[1]
    try:
        raw = (fetch or _fetch)(STATUS_URL)
        components = json.loads(raw).get("components", [])
        word = next((str(c.get("status", "")) for c in components if c.get("name") == "Actions"), "")
    except Exception:  # noqa: BLE001 — the status page is one signal; unread, it says nothing
        word = ""
    _status_cache[STATUS_URL] = (now, word)
    return word


def _fetch(url: str) -> bytes:
    """With curl, which uses the system's certificates (a python.org Python on macOS ships none of its own)."""
    out = subprocess.run(["curl", "-fsS", "--max-time", "10", "--max-filesize", "1000000", url], capture_output=True,
                         timeout=15, stdin=subprocess.DEVNULL)
    if out.returncode:
        raise OSError(out.stderr.decode(errors="replace").strip()[:200] or f"curl exit {out.returncode}")
    return out.stdout


class GitHubActions(Provider):
    name = "github-actions"

    def __init__(self, root: Path, settings: CiSettings, run: Run = subprocess.run,
                 status: Callable[[], str] = actions_status, sleep: Callable[[float], None] = time.sleep) -> None:
        super().__init__(root, settings)
        self._run, self._status, self._sleep = run, status, sleep
        self._pipelines: list[Pipeline] | None = None
        self._jobs: dict[tuple[str, int, float | None], tuple[Job, ...]] = {}

    # ---- gh ----------------------------------------------------------------------------------------------------

    def gh(self, *args: str, method: str = "GET", fields: dict[str, str] | None = None) -> Any:
        """`gh api` in the checkout ({owner}/{repo} filled in by gh from its remote); parsed JSON, None for none."""
        cmd = ["gh", "api", "-X", method, *args]
        for key, value in (fields or {}).items():
            cmd += ["-f", f"{key}={value}"]
        env = dict(os.environ, GH_PROMPT_DISABLED="1", NO_COLOR="1")
        try:
            out = self._run(cmd, cwd=self.root, capture_output=True, text=True, timeout=GH_TIMEOUT,
                            stdin=subprocess.DEVNULL, env=env)
        except FileNotFoundError:
            raise ProviderError("gh is not installed or not on PATH") from None
        except subprocess.TimeoutExpired:
            raise ProviderError(f"GitHub took longer than {GH_TIMEOUT} s") from None
        if out.returncode:
            lines = (out.stderr or out.stdout or "").strip().splitlines()
            raise ProviderError(f"GitHub said: {lines[-1][:200] if lines else f'exit {out.returncode}'}")
        text = (out.stdout or "").strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except ValueError:
            raise ProviderError("GitHub returned something that isn't JSON") from None

    # ---- reads -------------------------------------------------------------------------------------------------

    def pipelines(self, limit: int) -> list[Pipeline]:
        if self._pipelines is not None and len(self._pipelines) >= limit:
            return self._pipelines[:limit]
        data = self.gh(f"repos/{{owner}}/{{repo}}/actions/runs?per_page={min(100, max(1, limit))}") or {}
        out = []
        for r in data.get("workflow_runs", []):
            out.append(Pipeline(
                id=str(r["id"]), workflow=str(r.get("name") or ""), state=state_of(r.get("status"), r.get("conclusion")),
                branch=str(r.get("head_branch") or ""), commit=str(r.get("head_sha") or ""),
                event=str(r.get("event") or ""), title=str(r.get("display_title") or ""),
                created=iso(r.get("run_started_at") or r.get("created_at")), updated=iso(r.get("updated_at")),
                url=str(r.get("html_url") or ""), attempt=int(r.get("run_attempt") or 1)))
        self._pipelines = out
        return out[:limit]

    def jobs(self, pipeline: Pipeline) -> tuple[Job, ...]:
        key = (pipeline.id, pipeline.attempt, pipeline.updated)
        if key in self._jobs:
            return self._jobs[key]
        done = (str(self.root), pipeline.id, pipeline.attempt)
        with _finished_lock:
            kept = _finished.get(done) if pipeline.state.finished else None
        if kept is not None:
            return kept
        data = self.gh(f"repos/{{owner}}/{{repo}}/actions/runs/{pipeline.id}/jobs?per_page=100&filter=latest") or {}
        jobs = tuple(self._job(j) for j in data.get("jobs", []))
        self._jobs[key] = jobs
        if pipeline.state.finished and all(j.state.finished for j in jobs):
            with _finished_lock:
                _finished[done] = jobs
                while len(_finished) > FINISHED_KEPT:
                    _finished.popitem(last=False)
        return jobs

    def _job(self, j: dict[str, Any]) -> Job:
        state = state_of(j.get("status"), j.get("conclusion"))
        refused = ""
        if state is State.FAILED and not j.get("runner_id") and not j.get("steps"):  # never started: ask why
            try:
                notes = self.gh(f"repos/{{owner}}/{{repo}}/check-runs/{j['id']}/annotations") or []
            except ProviderError:
                notes = []
            refused = next((str(n.get("message", ""))[:300] for n in notes if BILLING.search(str(n.get("message")))), "")
        started = iso(j.get("started_at")) if state is not State.QUEUED else None
        return Job(id=str(j["id"]), name=str(j.get("name") or ""), state=state, created=iso(j.get("created_at")),
                   started=started, finished=iso(j.get("completed_at")) if state.finished else None,
                   labels=tuple(str(x) for x in j.get("labels") or ()), runner=str(j.get("runner_name") or ""),
                   url=str(j.get("html_url") or ""), refused=refused)

    def runners(self) -> list[Runner]:
        data = self.gh("repos/{owner}/{repo}/actions/runners?per_page=100") or {}
        return [Runner(name=str(r.get("name") or ""), online=r.get("status") == "online", busy=bool(r.get("busy")),
                       labels=tuple(str(lb.get("name")) for lb in r.get("labels") or ()))
                for r in data.get("runners", [])]

    def health(self, target: Target, runners: list[Runner], now: float) -> Health:
        if target.kind is Kind.POOL:
            mine = [r for r in runners if target.label in r.labels]
            online = [r for r in mine if r.online]
            busy = sum(r.busy for r in online)
            if online:
                return Health(target.name, True, f"{len(online)} runner{'s' if len(online) != 1 else ''} online, "
                                                 f"{busy} busy", len(online), busy)
            why = (f"none of its {len(mine)} runners is online" if mine
                   else f"no runner with the label {target.label} is registered")
            return Health(target.name, False, why)
        word = self._status()
        if word in DOWN:
            return Health(target.name, False, f"GitHub reports Actions: {word.replace('_', ' ')}")
        recent = [p for p in self.pipelines(30) if p.state is State.FAILED and p.created and now - p.created < REFUSED_WITHIN]
        refused = self._refused_on(recent, target)
        if refused:
            return Health(target.name, False, f"GitHub refused {len(refused)} run{'s' if len(refused) > 1 else ''} on "
                                              "billing in the last hour (Actions minutes or the spending limit)")
        say = "GitHub reports Actions: operational" if word == "operational" else (
            f"GitHub reports Actions: {word.replace('_', ' ')}" if word else "GitHub's status page could not be read")
        return Health(target.name, True, say)

    def _refused_on(self, pipelines: list[Pipeline], target: Target) -> list[Pipeline]:
        out = []
        for p in pipelines:
            jobs = self.jobs(p)
            if any(j.refused and (not j.labels or set(j.labels) & set(target.light + target.heavy)) for j in jobs):
                out.append(p)
        return out

    def routes_to(self, live: dict[str, str], target: Target) -> bool:
        return (live.get("target") == target.name and live.get("light") == runs_on_json(target, "light")
                and live.get("heavy") == runs_on_json(target, "heavy"))

    def live(self) -> dict[str, str]:
        data = self.gh("repos/{owner}/{repo}/actions/variables?per_page=30") or {}
        found = {str(v.get("name")): str(v.get("value", "")) for v in data.get("variables", [])}
        return {"order": found.get(VAR_ORDER, ""), "target": found.get(VAR_TARGET, ""),
                "light": found.get(VAR_LIGHT, ""), "heavy": found.get(VAR_HEAVY, "")}

    # ---- changes -----------------------------------------------------------------------------------------------

    def _set(self, name: str, value: str) -> None:
        try:
            self.gh(f"repos/{{owner}}/{{repo}}/actions/variables/{name}", method="PATCH",
                    fields={"name": name, "value": value})
        except ProviderError as e:
            if "404" not in str(e) and "Not Found" not in str(e):
                raise
            self.gh("repos/{owner}/{repo}/actions/variables", method="POST", fields={"name": name, "value": value})

    def route(self, target: Target) -> None:
        now = self.live()
        light, heavy = runs_on_json(target, "light"), runs_on_json(target, "heavy")
        # the labels first, the name last: a reader that sees the new name sees its labels
        for name, key, value in ((VAR_LIGHT, "light", light), (VAR_HEAVY, "heavy", heavy), (VAR_TARGET, "target", target.name)):
            if now.get(key) != value:
                self._set(name, value)

    def set_order(self, order: tuple[str, ...] | None) -> None:
        if order is None:
            try:
                self.gh(f"repos/{{owner}}/{{repo}}/actions/variables/{VAR_ORDER}", method="DELETE")
            except ProviderError as e:
                if "404" not in str(e) and "Not Found" not in str(e):
                    raise
            return
        self._set(VAR_ORDER, ",".join(order))

    def rerun(self, pipeline: Pipeline) -> None:
        base = f"repos/{{owner}}/{{repo}}/actions/runs/{pipeline.id}"
        status = (self.gh(base) or {}).get("status")
        if status != "completed":
            self.gh(f"{base}/cancel", method="POST")
            deadline = time.monotonic() + CANCEL_WAIT
            while (self.gh(base) or {}).get("status") != "completed":
                if time.monotonic() > deadline:
                    raise ProviderError(f"run {pipeline.id} did not stop within {CANCEL_WAIT:.0f} s of its cancel")
                self._sleep(3)
        self.gh(f"{base}/rerun", method="POST")

    def plumbing(self) -> tuple[str, ...]:
        return (ROUTER_JOB, f"* / {ROUTER_JOB}")  # called as a reusable workflow, GitHub prefixes the caller's job

    # ---- the project's files -----------------------------------------------------------------------------------

    def router_files(self) -> dict[str, str]:
        return {ROUTER_PATH: render_router(self.settings)}

    def router_problems(self, files: dict[str, str]) -> list[str]:
        return router_problems(self.settings, files)

    def ci_files(self, ref: str | None) -> dict[str, str]:
        if ref is None:
            folder = self.root / WORKFLOWS
            return ({f"{WORKFLOWS}{p.name}": p.read_text() for p in sorted(folder.iterdir())
                     if p.suffix in (".yml", ".yaml")} if folder.is_dir() else {})
        listed = subprocess.run(["git", "ls-tree", "--name-only", f"{ref}:{WORKFLOWS}"], cwd=self.root,
                                capture_output=True, text=True)
        out = {}
        for name in listed.stdout.split() if listed.returncode == 0 else ():
            if name.endswith((".yml", ".yaml")):
                shown = subprocess.run(["git", "show", f"{ref}:{WORKFLOWS}{name}"], cwd=self.root,
                                       capture_output=True, text=True)
                if shown.returncode == 0:
                    out[WORKFLOWS + name] = shown.stdout
        return out


def _fallbacks(settings: CiSettings) -> tuple[Target, Target]:
    """(where a run goes before the controller first set the variables, where a fork's pull request goes): the
    project's first target, and its first hosted target (GitHub's default labels when it has none: a fork never
    runs on the project's machines)."""
    from .settings import hosted

    first = settings.targets[settings.order[0]]
    fork = next((t for t in settings.targets.values() if t.kind is Kind.HOSTED), hosted())
    return first, fork


def render_router(settings: CiSettings) -> str:
    first, fork = _fallbacks(settings)
    light, heavy = runs_on_json(first, "light"), runs_on_json(first, "heavy")
    fork_light, fork_heavy = runs_on_json(fork, "light"), runs_on_json(fork, "heavy")
    is_fork = "github.event_name == 'pull_request' && github.event.pull_request.head.repo.full_name != github.repository"
    return f"""\
# Generated by `factory ci init` from .factory.toml [ci]; `factory ci check` fails when it differs. Do not edit.
#
# Where this run's jobs go: the target the factory's CI control chose (repository variables FACTORY_CI_*, set from
# the Factory Desk or `factory ci use`), read once so every job of the run lands on the same target. Before the
# control first set them: {first.name}. A fork's pull request always runs on {fork.name}, never on a pool.
# Every other job: runs-on: ${{{{ fromJSON(needs.<this job>.outputs.light) }}}} (or .heavy for multi-threaded jobs).
name: Factory CI router

on:
  workflow_call:
    outputs:
      light:
        description: JSON runs-on for short, single-threaded jobs
        value: ${{{{ jobs.pick.outputs.light }}}}
      heavy:
        description: JSON runs-on for test tiers and multi-threaded jobs
        value: ${{{{ jobs.pick.outputs.heavy }}}}
      target:
        description: the target's name
        value: ${{{{ jobs.pick.outputs.target }}}}

permissions: {{}}

jobs:
  pick:
    name: {ROUTER_JOB}
    runs-on: ${{{{ fromJSON(({is_fork}) && '{fork_light}' || vars.{VAR_LIGHT} || '{light}') }}}}
    timeout-minutes: 5
    outputs:
      light: ${{{{ steps.pick.outputs.light }}}}
      heavy: ${{{{ steps.pick.outputs.heavy }}}}
      target: ${{{{ steps.pick.outputs.target }}}}
    steps:
      - id: pick
        env:
          FORK: ${{{{ {is_fork} }}}}
          LIGHT: ${{{{ vars.{VAR_LIGHT} || '{light}' }}}}
          HEAVY: ${{{{ vars.{VAR_HEAVY} || '{heavy}' }}}}
          TARGET: ${{{{ vars.{VAR_TARGET} || '{first.name}' }}}}
        run: |
          if [ "$FORK" = true ]; then
            LIGHT='{fork_light}' HEAVY='{fork_heavy}' TARGET='{fork.name} (a fork never runs on a pool)'
          fi
          {{ echo "light=$LIGHT"; echo "heavy=$HEAVY"; echo "target=$TARGET"; }} >> "$GITHUB_OUTPUT"
          echo "Runs on: $TARGET" | tee -a "$GITHUB_STEP_SUMMARY"
"""


def router_problems(settings: CiSettings, files: dict[str, str]) -> list[str]:
    """Why the project's jobs would not follow the routing state: the router missing or edited, or a job that names
    its runner itself (it would stay behind when CI moves)."""
    problems = []
    want = render_router(settings)
    have = files.get(ROUTER_PATH)
    if have is None:
        problems.append(f"{ROUTER_PATH} is missing (factory ci init writes it)")
    elif have != want:
        problems.append(f"{ROUTER_PATH} differs from what .factory.toml [ci] gives (factory ci init rewrites it)")
    callers = [p for p in files if p != ROUTER_PATH]
    if not any("uses: ./" + ROUTER_PATH in files[p] for p in callers):
        problems.append(f"no workflow calls the router (a job `uses: ./{ROUTER_PATH}`)")
    for path in sorted(callers):
        for n, line in enumerate(files[path].splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            m = RUNS_ON.match(line)
            if m and "needs." not in m.group(1) and "inputs." not in m.group(1):
                problems.append(f"{path}:{n} names its runner itself ({m.group(1).strip()}): it would not move "
                                "with CI; use the router's light or heavy output")
    return problems

---
name: upgrade
description: Upgrades a repo's dependencies end to end — scans what can move, reads every release note in between, changes the code for breaking changes and deprecations, and leaves one tested change per run on the run's branch for the flow to prove and open as a PR; risky moves and new capabilities become tasks. Use when asked to upgrade or update dependencies, check for new versions, or when a scheduled factory upgrade run starts.
argument-hint: "[package ...] [--report-only]"
metadata:
  department: upkeep
---

# Upgrade

You own this repo's dependencies for one run. Everything repo-specific comes from its `.factory.toml` — read it
first with `factory config`; never assume conventions from another repo that this config doesn't state. An
unattended run sets `$FACTORY_REPORT` (where the digest goes: `.factory-run/report.md`, relative to the worktree root and git-ignored).
Arguments: `$ARGUMENTS` (packages to limit to; `--report-only` = steps 1–3 and the report, no changes).

The full playbook with commands per ecosystem: [references/playbook.md](references/playbook.md).

## 1. The plan

Code has planned the run: your input `plan` (by hand, `factory upgrade plan`). It lists the packages this run's PR
takes, those that wait, those that become tasks, and those an open PR already moves (leave those alone). Each row
gives `current`, `latest`, its class, the advisories on our version, the packages that move with it, `locations`
and `notes` (`plan.json` beside it has every field). These are facts: don't scan, look up advisories or re-class
by version again. A task already open under the same title is skipped when the tasks are filed (section 4).

## 2. Read the notes — every version in between

For each candidate read the release notes from `current` (exclusive) to `latest` (inclusive): the `notes` links,
GitHub releases (`gh api repos/<o>/<r>/releases --paginate`), the CHANGELOG. Record per package: security fixes
(advisory IDs), breaking changes, deprecations (old → new API), new features. Never upgrade on a version number
alone.

Read the notes of the packages in this run's PR and of the tasks; those that wait are for a later run.

## 3. Map to our code

`grep` the repo for every API a breaking change or deprecation names. A runtime image or language (Node, Python,
Postgres) follows its own LTS / support policy, not just the highest tag. Read the repo's vision / roadmap /
backlog (paths from the repo's CLAUDE.md) to see whether a new feature serves something planned or replaces code
we wrote ourselves.

## 4. Decide each package

The plan's classes come from the facts. Yours to judge from the notes: a `safe` move whose notes break an API we use
is breaking (it then waits, unless it is the only move in this run), and a new feature worth adopting is an
opportunity. The plan already applied the one-PR rule below.

| Class | Rule | Outcome |
|-------|------|---------|
| security | any advisory fixed | in this run's change, whatever the bump |
| safe | patch/minor library bump, no breaking change touching our usage | in this run's change, together with the security ones |
| breaking | major, a breaking change we use, or any runtime image / language version (they change what every test runs on) | only when there is no security or safe upgrade, and alone: one package (with those that move with it) and its code changes; else it waits for a later run |
| risky | name matches `[upgrade] risky`, or data/infra whose upgrade needs a migration or downtime | a task in `tasks.json` with the notes and a migration plan — never a PR |
| opportunity | a new feature worth adopting | a task in `tasks.json` with the release-note link and the code it would change |

Do not run `factory task new` or `factory task exists`: your box cannot write the task store. Keep the tasks in `tasks.json` in the folder for kept files (`{"tasks": []}` when there are none); the flow's `file-tasks` step files them, not again under a title already open. Format and titles: playbook → Tasks and PRs.

Never `git push` the default branch and never merge — the tools for both are denied; if a step seems to need
one, stop and say so in the report. One PR per run: what is not in it waits for the next run (say so in the report).

## 5. Change it, on the branch you began on

1. Bump the manifests at every `locations` entry (keep the repo's pin style; a floor or range moves only when the new
   version falls outside it: playbook → Bumping). Packages linked by `required_by` move together: bump the parent,
   let the installer resolve, then re-pin what changed (playbook → Bumping).
   Run `[upgrade] install`.
2. Apply every code change the notes require — breaking changes **and** deprecations the new versions announce
   for APIs we call. Prefer the replacement API the notes name.
3. Run only the tests you name (those that cover the code you changed or that uses a moved package); the full suite is
   CI's, never yours, here or in a subagent. If a package can't be made to work in reasonable effort, take it
   out of the change and file it as *breaking* with what failed.

The flow's next steps prove the change on this branch: the deprecation check, then CI on its pull request. When one
sends you back, read what its paragraph quotes (when it was cut, its note names the whole after `whole:`), then fix what it reports or drop the package and file it.
Fix a deprecation raised **from our code** even when the upgrade didn't introduce it.

## 6. Leave it for the flow to land

Commit nothing to another branch, push nothing and open no PR: the flow commits what you leave and opens one PR from this
branch once the checks pass.

Write the PR's body as `pr.md` in the folder your prompt names for kept files: every package moved, by name (from → to), why it is safe (notes read, usage
checked, tests run by name), the code changes, links to every release note read. Name every package: the next run finds an
open PR by the names in its body. When nothing moves, write "Nothing to upgrade" and why.

## 7. Report

Write one short digest to `.factory-run/report.md` at the worktree root (the `$FACTORY_REPORT` path; never `git add` it) and end your run by printing it — the runner falls back to your last message: what moved, tasks
filed, packages left for the next run, deprecations fixed, lookups that failed. Plain words, no colour-only
signals. This is what the principal reads; the runner delivers it (`[report] with`).

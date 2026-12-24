# Upgrade playbook

Commands per ecosystem for `/factory:upgrade`. The repo's `.factory.toml` wins wherever it says otherwise.

## Contents

- [Bumping](#bumping)
- [Reading release notes](#reading-release-notes)
- [Verifying](#verifying)
- [Deprecations](#deprecations)
- [Tasks and PRs](#tasks-and-prs)

## Bumping

| Ecosystem | Manifest change | Install |
|-----------|-----------------|---------|
| pip, `requirements*.txt`, `requirements/*.txt` or `requirements*.lock` | edit `name==old` → `name==new` (keep extras and markers) | `[upgrade] install`, else `python3 -m pip install -r <file>` in the worktree's own venv |
| pip, `pyproject.toml` | edit the specifier in `[project] dependencies` the same way | as above, or the repo's lock tool if it has one |
| npm | `npm install <name>@<version>` from the manifest's directory (updates the lockfile) | `npm ci` |
| docker | edit the tag in every listed `image:` / `FROM` line, same suffix (`-alpine`, `-slim`) | rebuild if the repo has a build check |

**Floors and ranges** (`>=`, `~=`, `<` beside a pin, in any pip manifest): a `locations` entry that is one moves only
when the new version falls outside it; otherwise leave the line as it is.

**Fully pinned files** (every transitive dependency pinned, as `pip freeze` writes them): never bump a package
whose `required_by` names another candidate on its own — the parent pins its exact version and `pip install -r`
fails. Bump the parent(s), install with the resolver, `pip check`, then copy the resolved versions of everything
that moved back into the file (`python -m pip freeze`, filtered to the names already in it).

A worktree must never share a virtualenv or `node_modules` with another checkout when it upgrades — installing
there would change every other worktree. The repo's `[worktree] setup` creates private ones.

## Reading release notes

- GitHub: `gh api repos/<owner>/<repo>/releases --paginate --jq '.[] | {tag_name, body}'`, then keep the tags
  between current and latest. Tags may be `v1.2.3`, `1.2.3` or `<pkg>@1.2.3` (monorepos).
- CHANGELOG / HISTORY / NEWS files: fetch the raw file and read the sections for the versions in range.
- PyPI / npm pages when the project has neither.
- Note the **advisories** (GHSA / CVE IDs), **breaking** items, **deprecated** items with their replacements, and
  **new** features. Quote the line that justifies each decision in the PR body.

## Verifying

- The flow's steps prove the change on the run's branch: the deprecation check before its PR opens, then CI on the
  PR. You run only the tests you name.
- When a test fails, read whether the failure is ours (fix the code) or the dependency's regression (pin to the
  last good version in range and say why in the PR, or drop the package to a task).
- Frontend: a dependency change also needs the repo's build to pass: name it in `pr.md` when no step of the flow builds it.

## Deprecations

- The flow's deprecation step runs `[upgrade] deprecation_check` (e.g. the tests with warnings shown, a build log) and
  fails while any warning comes from our code, naming `file:line`; its `Full output` file has the messages. To check one
  test you name, pipe it: `<command> 2>&1 | factory upgrade deprecations`. For a tool run in a subfolder (`cd web && npm run build`), add
  `--base web` so its relative paths resolve.
- Fix by calling the replacement the warning or the release notes name. Never silence a warning with a filter.
- Dependency-level deprecations (`npm warn deprecated <pkg>`) become an upgrade or replacement candidate for the
  next run, or a task.

## Tasks and PRs

- Task: Do not run `factory task new` or `factory task exists`: your box cannot write the task store. Keep each task as a `## <title>` section in `tasks.md` in the folder for kept files (or the line `Nothing to file.`); the flow's `file-tasks` step files them, skipping any already open under that title. The format is the `file_tasks` step's (`plugins/factory/sfactory/tasks/steps.py`): the body under
  the heading, an optional first line `Priority: <value>`.
  Title: `Upgrade <name>` (risky) or `Adopt <feature> from <name>` (opportunity), with no version: an open task is
  skipped only under the same title, so a version in it would file the package again at each new release. The
  versions (from → to, or the one that brings the feature) go in the body.
- PR: one per run, opened by the flow from the run's branch; its body is your `pr.md`, which names every package moved.

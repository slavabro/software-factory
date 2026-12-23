# #484: Upgrade scan: minor review findings left from #246

**Design:** awaiting review

## Description

The review gate of #246 left four minor findings in the upgrade scan and its skill. The skill's "bump every `locations` entry" covers floor lines but states the "move a range only when the new version falls outside it" rule in one table row; practices.py keeps its own requirements-file matcher that misses `requirements*.lock`; scan bounds attach to every pin group of a package without saying so; and the inline-pins follow-up of #246 is filed (#483) but not linked. The fix states the rule once for every pip manifest, makes `manifests.py` the one owner of "which files are requirements files", documents and pins the bounds behaviour, and links #483.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/manifests.py` | Modify | `is_requirements_file(path)`: the one owner of requirements-file names, for the scan and for practices |
| 2 | `plugins/factory/sfactory/practices.py` | Modify | the pip requirements matcher in `MANIFESTS` calls it |
| 3 | `plugins/factory/sfactory/upgrade.py` | Modify | comment at the bounds attachment: it lists the floor in every group of the package, on purpose |
| 4 | `plugins/factory/skills/upgrade/references/playbook.md` | Modify | the floor/range rule as a note under the Bumping table, for every pip manifest; drop it from the pyproject row |
| 5 | `plugins/factory/skills/upgrade/SKILL.md` | Modify | step 5.1 points to that note |
| 6 | `docs/designs/246-upgrade-scan-misses-engine-requirements-lock/design.md` | Modify | Follow-up links #483 |
| 7 | `docs/designs/246-upgrade-scan-misses-engine-requirements-lock/REVIEW.md` | Modify | Open Questions links #483 |
| 8 | `tests/test_practices.py` | Modify | a `requirements*.lock` marker case; the old forms still match |
| 9 | `tests/test_sfactory.py` | Modify | a floor beside two pin groups lists its line in both |

## Scope

```toml
files = [
  "plugins/factory/sfactory/manifests.py",
  "plugins/factory/sfactory/practices.py",
  "plugins/factory/sfactory/upgrade.py",
  "plugins/factory/skills/upgrade/references/playbook.md",
  "plugins/factory/skills/upgrade/SKILL.md",
  "docs/designs/246-upgrade-scan-misses-engine-requirements-lock/design.md",
  "docs/designs/246-upgrade-scan-misses-engine-requirements-lock/REVIEW.md",
  "tests/test_practices.py",
  "tests/test_sfactory.py",
]
```

The two skill files are rules files; the build may change exactly them.

## Technical Design

Decisions:

| Decision | Choice | Rationale |
|---|---|---|
| Floor rule | One note under the Bumping table; SKILL 5.1 points to it | One owner per fact (rule 4); the table has per-manifest rows, the rule covers all pip rows |
| Matcher | `manifests.is_requirements_file(path)` takes a repo path; practices keeps matching `.in` files and `requirements/<x>.txt|in`, which the scan does not read | Applicability reads names from declarations too (an `.in` file declares deps); the scan reads only pins. Both lists sit beside each other in manifests.py |
| Bounds | Keep attaching to every group; comment it and test it | Which group a floor "belongs" to cannot be known (one pyproject range may cover two lock files); listing it everywhere is safe because the note says it moves only when the new version falls outside it |
| Inline-pins task | Already filed as #483; link it | No new task |

```python
# plugins/factory/sfactory/manifests.py  (after is_requirements; rest unchanged)
REQUIREMENT_DECLARATIONS = ("requirements*.in", "requirements/*.txt", "requirements/*.in")  # read for names, never bumped


def is_requirements_file(path: str) -> bool:
    """A repo path that lists pip requirements: a pinned file (the scan reads it) or a declaration (only names are read)."""
    if is_requirements(path.rsplit("/", 1)[-1]):
        return True
    return any(fnmatch(path, g) or fnmatch(path, "*/" + g) for g in REQUIREMENT_DECLARATIONS)
```

```python
# plugins/factory/sfactory/practices.py  (import added beside the other relative imports; the first MANIFESTS row replaced)
from . import config as config_mod
from . import manifests

MANIFESTS: list[tuple[str, Callable[[str], bool], Callable[[str], set[str]]]] = [
    ("pip", manifests.is_requirements_file, _requirements),
    # the other rows are unchanged
]
```

```python
# plugins/factory/sfactory/upgrade.py  (in scan(); replaces the comment above `bounds`)
    # The pin is what is installed: a floor beside it is no candidate of its own, but its line stays in the
    # pin's locations, since a bump may have to move that range too (e.g. `>=1.36,<2` for a 2.x pin).
    # It joins every pin group of the package: which one a range serves is unknowable, and the playbook's rule
    # (a range moves only when the new version falls outside it) makes the extra location harmless.
```

```markdown
<!-- plugins/factory/skills/upgrade/references/playbook.md: pyproject row ends "...the same way" (drop "; a range listed beside a pin ... moves too ..."); then, after the table -->
**Floors and ranges** (`>=`, `~=`, `<` beside a pin, in any pip manifest): a `locations` entry that is one moves only
when the new version falls outside it; otherwise leave the line as it is.
```

```markdown
<!-- plugins/factory/skills/upgrade/SKILL.md step 5.1: the first sentence becomes -->
1. Bump the manifests at every `locations` entry (keep the repo's pin style; a floor or range moves only when the new
   version falls outside it: playbook → Bumping).
```

For files 6 and 7, replace "The task is not filed yet because the factory engine was stopped when this was reviewed. Link: to be added when it is filed." with "Filed as #483 (https://github.com/slavabro/solo/issues/483)", and the REVIEW.md Open Questions mention likewise gets the #483 link.

## Principles

- one-owner (rule 4): the floor rule once in the playbook; requirements-file names once in manifests.py.
- fix-the-class: the second matcher is deleted, not patched; the new `.lock` case is tested through practices.
- portable, generic: no project names; standard library only.
- no UI, no flow, no stored data: no page, no migration.

## Constraints & Verification

- No change of scan output: only comments in upgrade.py. `requirements*.in` is never bumped (scan unchanged).
- Do not add `.in` or directory forms to `REQUIREMENTS`.
- Skill files keep their rules (skillcheck strict).

## Testing Approach

| # | Test | File | Kind | Description |
|---|------|------|------|-------------|
| 1 | extend `test_each_ecosystem_reads_its_manifest` | tests/test_practices.py | unit | `engine/requirements.lock` with `widgetlib==1` hits `dep:pip:widgetlib`; the existing `.txt` case stays; add `requirements/dev.in` |
| 2 | new test in the scan class beside line 168 | tests/test_sfactory.py | unit | a `pyproject.toml` floor with two lock files pinning the package: both candidates list the floor line |

Reuse `repo_with` (test_practices) and the scan fixtures `write`/`self.track` (test_sfactory).

## Implementation Checklist

1. Add `REQUIREMENT_DECLARATIONS` and `is_requirements_file` to `plugins/factory/sfactory/manifests.py`.
2. Replace the pip matcher row in `plugins/factory/sfactory/practices.py` with it.
3. Replace the comment in `plugins/factory/sfactory/upgrade.py`.
4. Add the Floors and ranges note and trim the pyproject row in `plugins/factory/skills/upgrade/references/playbook.md`.
5. Point step 5.1 to it in `plugins/factory/skills/upgrade/SKILL.md`.
6. Link #483 in `docs/designs/246-upgrade-scan-misses-engine-requirements-lock/design.md` and `REVIEW.md`.
7. Add the two tests in `tests/test_practices.py` and `tests/test_sfactory.py`.
8. Run the tests named in Testing Approach and fix what they report.

## Acceptance Criteria

- [x] `practices.MANIFESTS` has no requirements regex of its own; `engine/requirements.lock` counts for `dep:pip:` markers (test 1).
- [x] The floor/range rule appears once, in playbook.md, and SKILL.md step 5.1 points to it.
- [x] upgrade.py says that bounds join every pin group; test 2 pins it.
- [x] Both #246 documents link #483.

## Open Questions

- [x] Is the inline-pins task filed? Yes, #483.
- [x] Attach a floor to one group only? Recommended: no, because the owner of a range is unknowable and the rule makes extras harmless.

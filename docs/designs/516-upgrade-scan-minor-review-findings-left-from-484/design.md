# #516: Upgrade scan: minor review findings left from #484

**Design:** awaiting review

## Description

The review gate of #484 left two minor findings in `manifests.py`. `is_requirements_file` matches its declaration globs with `fnmatch` on the whole path, where `*` also crosses `/`, so `requirements/sub/x.txt` or `requirements-tools/x/y.in` count as requirements files and can add `dep:pip:` markers that are not real. And the declaration list calls `requirements/*.txt` "never bumped", yet that layout usually holds `==` pins, so the upgrade scan never reads `requirements/base.txt` (the same kind of gap as #246). The fix matches one path segment at a time with the repo's one glob dialect, and moves `requirements/*.txt` to the pinned side so the scan reads it.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/manifests.py` | Modify | segment-wise globs via `config.glob_match`; `is_pinned_requirements(path)` replaces `is_requirements(name)`; `detect`/`read` use it |
| 2 | `plugins/factory/skills/upgrade/references/playbook.md` | Modify | the pip row lists `requirements/*.txt` beside the other pinned names |
| 3 | `tests/test_practices.py` | Modify | miss cases for `is_requirements_file` |
| 4 | `tests/test_sfactory.py` | Modify | the scan reads `requirements/base.txt` pins and skips `requirements/x.in` |

## Scope

```toml
files = [
  "plugins/factory/sfactory/manifests.py",
  "plugins/factory/skills/upgrade/references/playbook.md",
  "tests/test_practices.py",
  "tests/test_sfactory.py",
]
```

The playbook is a rules file; the build may change exactly it.

## Technical Design

Decisions:

| Decision | Choice | Rationale |
|---|---|---|
| Matching | `config.glob_match` with `**/` prefixes | The repo's one glob dialect: `*` stops at `/`, `**/` allows any depth including none. No new matcher (rule 4). `manifests` may import `config`: `config` does not import it |
| `requirements/*.txt` | pinned side: the scan reads it | That layout holds pins; reading it closes the gap. A file without pins yields no deps, so it is harmless |
| `.in` files | stay declarations: practices reads names, the scan never bumps them | They hold no installed version |
| Old `is_requirements(name)` | deleted, replaced by `is_pinned_requirements(path)` | One owner per fact; both callers (`detect`, `read`) have the path |

```python
# plugins/factory/sfactory/manifests.py  (imports: add `from . import config`; `fnmatch` stays, `detect` still uses it)
from . import config

PINNED_REQUIREMENTS = ("**/requirements*.txt", "**/requirements*.lock", "**/requirements/*.txt")  # pins the scan reads and bumps
REQUIREMENT_DECLARATIONS = ("**/requirements*.in", "**/requirements/*.in")  # read for names, never bumped


def is_pinned_requirements(path: str) -> bool:
    """A repo path of a requirements file the scan reads."""
    return any(config.glob_match(path, g) for g in PINNED_REQUIREMENTS)


def is_requirements_file(path: str) -> bool:
    """A repo path that lists pip requirements: a pinned file (the scan reads it) or a declaration (only names are read)."""
    return is_pinned_requirements(path) or any(config.glob_match(path, g) for g in REQUIREMENT_DECLARATIONS)
```

```python
# plugins/factory/sfactory/manifests.py  (in detect(): the first condition of ok() changes)
    def ok(f: str) -> bool:
        name = f.rsplit("/", 1)[-1]
        return (
            is_pinned_requirements(f) or name in ("pyproject.toml", "package.json")
            or fnmatch(name, "docker-compose*.yml") or fnmatch(name, "docker-compose*.yaml")
            or fnmatch(name, "compose*.yml") or name == "Dockerfile" or fnmatch(name, "*.Dockerfile")
        )
```

```python
# plugins/factory/sfactory/manifests.py  (in read(): the pip branch changes)
        if "pip" in eco and is_pinned_requirements(rel):
            deps += _pip_requirements(root, rel)
```

The module docstring's first line lists `requirements/*.txt` too. The playbook pip row reads: "pip, `requirements*.txt`, `requirements/*.txt` or `requirements*.lock`".

## Principles

- one-owner (fix the class): `manifests.py` stays the one owner of requirements-file names; the glob dialect is `config.glob_match`, not a second matcher.
- root cause: the cause is whole-path `fnmatch` plus a wrong "never bumped" claim, both fixed; no workaround at the callers.
- no page, no setting, no stored data, no flow or model call: a pure function and its tests.

## Constraints & Verification

- No change to `practices.py`: it already calls `manifests.is_requirements_file`.
- A path with a deeper folder (`requirements/sub/x.txt`) matches nothing; do not add `**` after `requirements/`.
- No re-export of `is_requirements`; no other file uses it (checked).
- The scan now also reads `requirements/*.txt` pins: the report may list more deps in repos with that layout, which is the point.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|---|---|
| 1 | `test_requirements_file_names_match_one_segment_at_a_time` | `tests/test_practices.py` | unit | hits: `requirements.txt`, `a/requirements-dev.in`, `requirements/base.txt`, `requirements/dev.in`, `engine/requirements.lock`. misses: `requirements/sub/x.in`, `requirements-tools/x/y.in`, `requirements/sub/x.txt`, `docs/requirements.md`, `requirements.lock.bak`, `notrequirements/x.txt` |
| 2 | `test_reads_requirements_folder_pins` | `tests/test_sfactory.py` | unit | `requirements/base.txt` with `==` pins is detected and read; `requirements/dev.in` is not detected. Reuse `Repo`, `write`, `self.track()` |

## Implementation Checklist

1. Modify `plugins/factory/sfactory/manifests.py`: import `config`, add `PINNED_REQUIREMENTS`, `is_pinned_requirements`, rewrite `REQUIREMENT_DECLARATIONS` and `is_requirements_file`, delete `REQUIREMENTS` and `is_requirements`, update `detect`, `read` and the docstring.
2. Modify `plugins/factory/skills/upgrade/references/playbook.md`: add `requirements/*.txt` to the pip row.
3. Modify `tests/test_practices.py`: add test 1.
4. Modify `tests/test_sfactory.py`: add test 2.
5. Run `python3 -m unittest tests.test_practices tests.test_sfactory` and fix what they report.

## Acceptance Criteria

- [ ] `manifests.is_requirements_file` rejects `requirements/sub/x.in`, `requirements-tools/x/y.in`, `docs/requirements.md`, `requirements.lock.bak`, `notrequirements/x.txt` (test 1).
- [ ] `manifests.detect` and `read` return the pins of `requirements/base.txt` (test 2).
- [ ] `requirements/*.txt` is no longer in `REQUIREMENT_DECLARATIONS` and no comment calls it "never bumped".
- [ ] `manifests.is_requirements` no longer exists and nothing references it.
- [ ] The playbook pip row names `requirements/*.txt`.

## Open Questions

- [x] Which fix for finding 2: move to the pinned side, or file the gap? Moved: it is a few lines and closes the gap now.
- [ ] Should the scan also read declarations (`.in`) for names? Recommended: no, they hold no installed version, so there is nothing to bump.

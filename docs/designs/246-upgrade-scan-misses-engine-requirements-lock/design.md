# #246: Upgrade scan misses engine/requirements.lock

**Design:** approved

## Description

`factory upgrade scan` reads pip pins only from files named `requirements*.txt`, so `engine/requirements.lock` (the engine's real pins) is never read. It also reports a range floor (`temporalio>=1.36`) as if it were the installed version. The fix teaches the one manifest reader that a pinned `requirements*.lock` is a requirements file, and makes the scan call a floor a floor and prefer the pin when both exist.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/sfactory/manifests.py` | Modify | One `is_requirements(name)` test (txt and lock) used by `detect` and `read`; `Dep.floor` |
| 2 | `plugins/factory/sfactory/upgrade.py` | Modify | Drop a floor when the same package is pinned; `Candidate.floor`; show a floor as `>= x` |
| 3 | `tests/test_sfactory.py` | Modify | Tests for lock detection, explicit `[upgrade] manifests`, floors |
| 4 | `docs/factory-toml.md` | Modify | `manifests` line: auto-detect includes `requirements*.lock` |

## Technical Design

Root cause: the reader's notion of "a pip requirements file" is a filename glob that appears twice (`detect`, `read`) and knows only `.txt`; and `Dep.current` means "the number in the manifest" whether that is a pin or a floor, so the scan cannot tell them apart. Fix the class: one predicate for requirements files (a new lock-style name is one entry in one tuple), and the dep records what kind of number it is.

| Decision | Choice | Rationale |
|---|---|---|
| Which lock files | `requirements*.lock` only | `*.lock` also names yarn, poetry and Cargo files in other formats the parser cannot read |
| Configurable | Existing `[upgrade] manifests` already feeds `read`; it now dispatches a listed `engine/requirements.lock` correctly | No new setting (principles.a-setting, reuse) |
| Floor and pin both present | No candidate for the floor; the pin is what is installed. The floor's line joins the pin's `locations` | Reporting it beside the pin duplicates the candidate; keeping its line lets a bump move a capped range (`>=1.36,<2`) with the pin |
| Floor alone | Candidate keeps `current` = floor, adds `floor: true`; markdown shows `>= 1.36` | Honest: the installed version is unknown |
| Inline pins in `ci.yml` / `.factory.toml` | Not done | Needs a new parser per file shape; a separate task (see Follow-up) |

```python
# plugins/factory/sfactory/manifests.py  (changes; rest of file unchanged)
REQUIREMENTS = ("requirements*.txt", "requirements*.lock")  # pinned requirement files, one name per format


def is_requirements(name: str) -> bool:
    return any(fnmatch(name, g) for g in REQUIREMENTS)


@dataclass
class Dep:
    ecosystem: str  # pip | npm | docker
    name: str
    current: str
    manifest: str  # repo-relative
    line: int
    spec: str = "=="  # how it is pinned

    @property
    def floor(self) -> bool:
        """A lower bound, not the installed version."""
        return self.ecosystem == "pip" and self.spec in (">=", "~=")

    def as_dict(self) -> dict:
        return asdict(self)


def detect(root: Path) -> list[str]:
    def ok(f: str) -> bool:
        name = f.rsplit("/", 1)[-1]
        return (
            is_requirements(name) or name in ("pyproject.toml", "package.json")
            or fnmatch(name, "docker-compose*.yml") or fnmatch(name, "docker-compose*.yaml")
            or fnmatch(name, "compose*.yml") or name == "Dockerfile" or fnmatch(name, "*.Dockerfile")
        )

    return sorted(f for f in _tracked(root) if ok(f))

# in read(): replace `fnmatch(name, "requirements*.txt")` with `is_requirements(name)`
```

```python
# plugins/factory/sfactory/upgrade.py  (changes)
# Candidate: add after `required_by`
    floor: bool = False  # `current` is a range's lower bound, not an installed version

# scan(): replace the `deps = [...]` line
    deps = [d for d in manifests.read(cfg.root, up.manifests or None, up.ecosystems) if not _match(d.name, up.ignore)]
    pinned = {(d.ecosystem, d.name) for d in deps if not d.floor}
    bounds = {}  # (ecosystem, name) -> the shadowed floors' manifest:line
    ...          # collect them, then drop the shadowed floor deps
# scan(): the Candidate's locations add bounds.get((eco, name), [])

# scan(): in the Candidate(...) call add
            floor=any(d.floor for d in group),

# markdown(): the Now cell
            f"| {c.name} | {c.ecosystem} | {'>= ' if c.floor else ''}{c.current} | {c.latest} | ..."
```
(Only the Now cell changes in `markdown`; the other cells stay as they are.)

## Principles

- principles.reuse: reuses `manifests.read`/`detect` and the existing `[upgrade] manifests` setting; no new mechanism.
- principles.a-flow: no process change; the upgrade flow calls the same scan.
- principles.generic: names no project; any repo with `requirements*.lock` benefits.
- principles.root-cause: the duplicated `.txt`-only glob and the pin/floor conflation are fixed at the reader, not special-cased for `engine/`.
- principles.simple: one predicate, one boolean, one field; inline-pin parsing is left out.
- principles.prior-art: pip-tools and Dependabot treat compiled `requirements*.txt`/`.lock` pins as the installed truth; taken, without their lock formats for other tools.
- principles.scales: a new requirements filename is one tuple entry.
- principles.a-setting: `[upgrade] manifests` is the existing override.
- principles.one-owner: `manifests.is_requirements` owns "what is a requirements file"; `Dep.floor` owns "is this a floor".
- principles.one-pattern: no page.
- principles.decision-first: the scan table states `>= x` where the version is only a floor.

## Constraints & Verification

- Only `requirements*.lock` is added; other `*.lock` files are never parsed.
- A package pinned (`==`) anywhere in the scanned set hides its floors in the same ecosystem; their lines stay in the pin's `locations`.
- npm and docker behaviour unchanged. The JSON gains `floor`; no field removed.
- Do not add parsers for `ci.yml` or `.factory.toml`.

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|------|-------------|
| 1 | `test_reads_a_requirements_lock` | `tests/test_sfactory.py` | unit | `engine/requirements.lock` is auto-detected and its `==` pins read; `package-lock`-style or `yarn.lock` is not |
| 2 | `test_listed_lock_is_read` | `tests/test_sfactory.py` | unit | `[upgrade] manifests = ["engine/requirements.lock"]` reads it |
| 3 | `test_pin_hides_floor_and_lone_floor_is_marked` | `tests/test_sfactory.py` | unit | fake registries: floor+pin gives one candidate at the pin, `floor` false, both lines in `locations`; a lone `>=` or `~=` gives `floor` true and markdown `>= x`; an npm pin does not hide a pip floor |

Reuse `Repo`, `write`, `track` and the fake `fetch` pattern of `ScanTests`. Write test 1 and 3 first and see them fail.

## Implementation Checklist

1. Modify `plugins/factory/sfactory/manifests.py`: add `REQUIREMENTS`, `is_requirements`, `Dep.floor`; use them in `detect` and `read`.
2. Modify `plugins/factory/sfactory/upgrade.py`: drop shadowed floor candidates and keep their lines in the pin's `locations`, add `Candidate.floor`, mark it in `markdown`.
3. Modify `tests/test_sfactory.py`: add the three tests.
4. Modify `docs/factory-toml.md`: line 120 says auto-detect covers `requirements*.txt` and `requirements*.lock`.
5. Run `python3 -m unittest tests.test_sfactory` and fix what it reports.

## Acceptance Criteria

- [x] `manifests.detect` returns a tracked `engine/requirements.lock` (test 1).
- [x] `[upgrade] manifests` naming a lock file reads its pins (test 2).
- [x] A package with a pin and a floor yields one candidate at the pin version, with both lines in `locations`; a floor alone yields `floor: true` and `>= x` in the table (test 3).
- [x] `docs/factory-toml.md` names the lock pattern.

## Open Questions

None.

## Follow-up

- Inline pins in `.github/workflows/ci.yml` and `.factory.toml` (mypy, types-PyYAML) stay unseen. Decided as a separate task, "Upgrade scan misses tool pins inline in ci.yml and .factory.toml": the person approved this scope. The task is not filed yet because the factory engine was stopped when this was reviewed. Link: to be added when it is filed. Its body:

  > `factory upgrade scan` does not see version pins written inline outside manifest files: `.github/workflows/ci.yml` and `.factory.toml` pin mypy and types-PyYAML (and similar tools) in command lines, so these never show up as upgrade candidates. Split out of #246. Each file shape needs its own parser, or a convention that moves such pins into a requirements file the scan already reads; the choice between those is this task's design. Done when: pins used by CI and factory commands are reported by the scan, with a test.

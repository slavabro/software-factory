# #392: A step's own check is named in its skill, and a no-looks design has one form

**Design:** awaiting review

## Description

A skill that tells an agent how to finish a step does not always name the check the flow runs right after the step
(its `after` hooks), so the agent cannot know it may run that check first; and the design-task skill, the quick flow's
instruction and the `## Looks` reader disagree on how a design says "no looks" (task 380 failed on it). This adds a
skillcheck rule that every command in an agent step's `after` hooks is named in that step's skill, and fixes the
instance it finds: a design with no looks has no `## Looks` section, said once in the skill, with the checker's message
as the contract.

## Files to Create/Modify

| # | File | Action | Description |
|---|------|--------|-------------|
| 1 | `plugins/factory/skillcheck/config.py` | Modify | `flows` setting: globs of flow files (default the shipped ones) |
| 2 | `plugins/factory/skillcheck/checks.py` | Modify | `SC024` entry, `check_step_checks`, the command stem helper |
| 3 | `plugins/factory/skills/skills-review/references/rules.md` | Modify | SC024 row with its source |
| 4 | `tests/test_skillcheck.py` | Modify | SC024 tests on throwaway repos |
| 5 | `plugins/factory/sfactory/look/spec.py` | Modify | A `## Looks` heading with no usable block is a problem that says to omit it |
| 6 | `tests/test_look_spec.py` | Modify | The empty-section and no-table cases |
| 7 | `plugins/factory/skills/design-task/SKILL.md` | Modify | One no-looks form (omit), no restated block rules |
| 8 | `plugins/factory/sdlc/flows/quick-change.json` | Modify | "Declare no looks" becomes "Omit the `## Looks` section" |
| 9 | `plugins/factory/skills/sync-docs/SKILL.md` | Modify | Tell the agent to run `factory skillcheck . --strict` (the step's own check) |
| 10 | `docs/factory-sdlc.md` or `docs/` skillcheck config page | Modify | Name the `[flows]` setting where `.skillcheck.toml` keys are listed |

## Technical Design

**What is wrong.** (a) Nothing ties a skill to the check its step ends with. (b) `spec.read` treats a missing section as
"no looks" but a present heading with no toml block (for example `## Looks` then "None.") as "exactly one toml block",
and one with a block of zero `[[look]]` tables as fine; the skill says "declare no looks", which has three readings.

**Rule SC024** (warning, configurable like every rule): for each flow file matching `[flows] include`, for each step with
`after` hooks whose block resolves to a skill, every hook's command stem must appear in that skill's SKILL.md or one of
its references. Resolution: `skill:NAME` is the skill NAME; `factory:NAME` is `<flow dir>/../blocks/NAME.toml`, and only
a block with `kind = "agent"` and a `skill` counts; anything else (script blocks, unresolved) is skipped. The stem is the
leading plain words of the command (`factory look --check "$(…)"` gives `factory look`; `factory skillcheck . --strict`
gives `factory skillcheck`). The skill points at the command; it does not restate the form: the checker's own message
stays the one owner.

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Where the rule lives | skillcheck, flows read by globs in `.skillcheck.toml` | Generic (CLAUDE.md rule 3); a project's flows are covered by setting `[flows] include` |
| Match | The stem appears as text in the skill or its references | Cheap, no parsing of prose; the aim is "the agent is told it exists" |
| One form for no looks | Omit the section; heading with nothing usable is an error that says so | The absent section already passes everywhere; one form, owned by the checker |
| Cited without a section | Unchanged message | Already clear |

```python
# plugins/factory/skillcheck/config.py  (field in Config, and in load())
    flows_include: list[str] = field(default_factory=lambda: ["plugins/*/sdlc/flows/*.json"])
# in load(), after cfg.scan_include:
    cfg.flows_include = list(raw.get("flows", {}).get("include", cfg.flows_include))
```

```python
# plugins/factory/skillcheck/checks.py  (RULES entry; import json at the top; methods on Checker)
    "SC024": ("warning", "a step's own check (an `after` command) is not named in the step's skill"),

STEM_RE = re.compile(r"^(?:[a-z][a-z0-9-]*)(?: [a-z][a-z0-9-]*)*")


def _stem(command: str) -> str:
    """The leading plain words of a command: `factory look --check "$(x)"` gives `factory look`."""
    found = STEM_RE.match(command.strip())
    return found.group(0) if found else ""

    def _step_skill(self, flow_path: Path, block: str) -> str:
        kind, _, name = block.partition(":")
        if kind == "skill":
            return name
        if kind != "factory":
            return ""
        path = flow_path.parent.parent / "blocks" / f"{name}.toml"
        if not path.is_file():
            return ""
        raw = tomllib.loads(path.read_text())
        return str(raw.get("skill", "")) if raw.get("kind") == "agent" else ""

    def check_step_checks(self, docs: list[Doc]) -> None:
        skills = {d.owner.name: d.owner for d in docs if d.kind == "skill" and d.owner}
        for pattern in self.cfg.flows_include:
            for flow_path in sorted(self.cfg.root.glob(pattern)):
                rel = flow_path.relative_to(self.cfg.root).as_posix()
                try:
                    steps = json.loads(flow_path.read_text()).get("steps", [])
                except (OSError, ValueError):
                    continue
                for step in steps if isinstance(steps, list) else []:
                    skill = self._step_skill(flow_path, str(step.get("block", "")))
                    owner = skills.get(skill)
                    if owner is None:
                        continue
                    text = "\n".join(d.text for d in docs if d.owner == owner)
                    for hook in step.get("after", []):
                        stem = _stem(str(hook.get("run", "")))
                        if stem and stem not in text:
                            self.add("SC024", rel, 0, f"step `{step.get('id')}`: its `after` check `{stem}` is not named in skill `{skill}`; "
                                                      "tell the agent to run it before it finishes")
```

`run()` calls `self.check_step_checks(docs)` after `check_duplicates`; `import tomllib` is guarded the way config.py does
it (3.15 always has it, so a plain import).

```python
# plugins/factory/sfactory/look/spec.py  (replace read()'s opening; HEADING stays)
def read(text: str, defaults: LookSettings) -> tuple[list[Look], list[str]]:
    """(the looks, the problems) of a design's text. No `## Looks` heading: no looks and no problems. A design with no
    looks has no such heading; one with a heading must hold looks."""
    problems: list[str] = []
    looks: list[Look] = []
    if not HEADING.search(text):
        return looks, [f"`look:{c}` is cited but the design has no `## Looks` section" for c in sorted(set(CITE.findall(text)))]
    body = section(text)
    blocks = BLOCK.findall(body)
    if len(blocks) != 1:
        return looks, ["the `## Looks` section holds exactly one ```toml block of [[look]] tables; a design with no looks omits the section"]
    try:
        raw = tomllib.loads(blocks[0])
    except tomllib.TOMLDecodeError as e:
        return looks, [f"the `## Looks` block is not valid toml: {e}"]
    if not raw.get("look"):
        return looks, ["the `## Looks` block has no [[look]] table; a design with no looks omits the section"]
    # the loop over raw["look"] and the citation check stay as they are
```

```markdown
<!-- plugins/factory/skills/design-task/SKILL.md: replace the paragraph "When the project has no `[look] serve` …" and the
     sentence "`factory look --check DESIGN` validates the block." -->
Run `factory look --check DESIGN` before you finish: it validates the block and its message is the contract. A design
with no looks (no page to look at, or the project has no `[look] serve`: `factory config` shows `look.serve` empty) has no
`## Looks` section; put its visual criteria under `## Open Questions` as `- [ ] These criteria cannot be looked at: this
project has no [look] serve. Recommended: add one (docs/factory-toml.md#look in software-factory); a later design or
review can then look at these pages.`
```

Quick-change flow instruction: replace "Declare no looks: this flow takes none." with "Omit the `## Looks` section: this
flow takes none." The sync-docs line 100 "Do not run the project's gate or `skillcheck`: the flow does." becomes "Do not run
the project's gate: the flow does. Run `factory skillcheck . --strict` before you finish, and fix what it reports."
(line 17's remark that the flow runs skillcheck right after stays true: the flow runs it again as the proof).

## Constraints & Verification

- Names: `SC024`, `check_step_checks`, `_stem`, `_step_skill`, config `[flows] include`; no project name in any of them.
- The finding anchors on the flow file, line 0 (no line to suppress: turn the rule `off` or `[exclude]` in `.skillcheck.toml`).
- Errors: unreadable or non-JSON flow file, a block or skill that does not resolve, a flow without `steps`: skipped
  silently (other checks and `factory flow check` own those).
- Do not restate the look block's contract in the skill; do not add a compatibility path accepting an empty section.
- Gate: `factory verify`, then the CLAUDE.md commands including `PYTHONPATH=plugins/factory python3 -m skillcheck . --strict`
  (the repo must be clean under its own new rule; if another shipped step's skill lacks its check, fix that skill in this change).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | an `after` command not in the skill is SC024 | `tests/test_skillcheck.py` | unit, throwaway repo | flow + agent block + skill without the command |
| 2 | named in the skill or in a reference: no finding | same | unit | both places |
| 3 | script block, unresolved block, no `steps`, bad JSON: skipped | same | unit | no crash, no finding |
| 4 | severity `off` and `[flows] include` honoured | same | unit | config |
| 5 | the stem drops flags and substitutions | same | unit | `_stem` cases |
| 6 | empty `## Looks`, prose-only section, block with no `[[look]]` are problems that say "omits the section" | `tests/test_look_spec.py` | unit | the three forms |
| 7 | no heading and no citation: no looks, no problems | same | unit | the one form |
| 8 | the real repo passes SC024 | `tests/test_skillcheck.py` | unit | `check_root(repo root)` has no SC024 finding |

Reuse `write()`/`rules()` in `tests/test_skillcheck.py` and `design()` in `tests/test_look_spec.py` (its `after`
argument; add a small helper for a heading with no block).

## Implementation Checklist

1. [x] Add the failing tests in `tests/test_look_spec.py` and `tests/test_skillcheck.py` (tests 1-8).
2. [x] Modify `plugins/factory/sfactory/look/spec.py` so a heading with no usable block is a problem.
3. [x] Modify `plugins/factory/skillcheck/config.py` with `flows_include`.
4. [x] Modify `plugins/factory/skillcheck/checks.py`: `SC024`, `_stem`, `_step_skill`, `check_step_checks`, the call in `run`.
5. [x] Modify `plugins/factory/skills/skills-review/references/rules.md` with the SC024 row (source: task 392, the 380 failure).
6. [x] Modify `plugins/factory/skills/design-task/SKILL.md` to the one no-looks form.
7. [x] Modify `plugins/factory/sdlc/flows/quick-change.json` instruction to "Omit the `## Looks` section".
8. [x] Modify `plugins/factory/skills/sync-docs/SKILL.md` to tell the agent to run `factory skillcheck . --strict`.
9. [x] Modify the doc that lists `.skillcheck.toml` keys (found by grepping `scan` / `skip_dirs` in `docs/`) with `[flows]`.
10. [x] Run the project's gate (`factory verify`) and fix what it reports.

## Open Questions` as `- [ ] These criteria cannot be looked at: this
project has no [look] serve. Recommended: add one (docs/factory-toml.md#look in software-factory); a later design or
review can then look at these pages.`
```

Quick-change flow instruction: replace "Declare no looks: this flow takes none." with "Omit the `## Looks` section: this
flow takes none." The sync-docs line 100 "Do not run the project's gate or `skillcheck`: the flow does." becomes "Do not run
the project's gate: the flow does. Run `factory skillcheck . --strict` before you finish, and fix what it reports."
(line 17's remark that the flow runs skillcheck right after stays true: the flow runs it again as the proof).

## Constraints & Verification

- Names: `SC024`, `check_step_checks`, `_stem`, `_step_skill`, config `[flows] include`; no project name in any of them.
- The finding anchors on the flow file, line 0 (no line to suppress: turn the rule `off` or `[exclude]` in `.skillcheck.toml`).
- Errors: unreadable or non-JSON flow file, a block or skill that does not resolve, a flow without `steps`: skipped
  silently (other checks and `factory flow check` own those).
- Do not restate the look block's contract in the skill; do not add a compatibility path accepting an empty section.
- Gate: `factory verify`, then the CLAUDE.md commands including `PYTHONPATH=plugins/factory python3 -m skillcheck . --strict`
  (the repo must be clean under its own new rule; if another shipped step's skill lacks its check, fix that skill in this change).

## Testing Approach

| # | Test | File | Kind or tier | Description |
|---|------|------|--------------|-------------|
| 1 | an `after` command not in the skill is SC024 | `tests/test_skillcheck.py` | unit, throwaway repo | flow + agent block + skill without the command |
| 2 | named in the skill or in a reference: no finding | same | unit | both places |
| 3 | script block, unresolved block, no `steps`, bad JSON: skipped | same | unit | no crash, no finding |
| 4 | severity `off` and `[flows] include` honoured | same | unit | config |
| 5 | the stem drops flags and substitutions | same | unit | `_stem` cases |
| 6 | empty `## Looks`, prose-only section, block with no `[[look]]` are problems that say "omits the section" | `tests/test_look_spec.py` | unit | the three forms |
| 7 | no heading and no citation: no looks, no problems | same | unit | the one form |
| 8 | the real repo passes SC024 | `tests/test_skillcheck.py` | unit | `check_root(repo root)` has no SC024 finding |

Reuse `write()`/`rules()` in `tests/test_skillcheck.py` and `design()` in `tests/test_look_spec.py` (its `after`
argument; add a small helper for a heading with no block).

## Implementation Checklist

1. [x] Add the failing tests in `tests/test_look_spec.py` and `tests/test_skillcheck.py` (tests 1-8).
2. [x] Modify `plugins/factory/sfactory/look/spec.py` so a heading with no usable block is a problem.
3. [x] Modify `plugins/factory/skillcheck/config.py` with `flows_include`.
4. [x] Modify `plugins/factory/skillcheck/checks.py`: `SC024`, `_stem`, `_step_skill`, `check_step_checks`, the call in `run`.
5. [x] Modify `plugins/factory/skills/skills-review/references/rules.md` with the SC024 row (source: task 392, the 380 failure).
6. [x] Modify `plugins/factory/skills/design-task/SKILL.md` to the one no-looks form.
7. [x] Modify `plugins/factory/sdlc/flows/quick-change.json` instruction to "Omit the `## Looks` section".
8. [x] Modify `plugins/factory/skills/sync-docs/SKILL.md` to tell the agent to run `factory skillcheck . --strict`.
9. [x] Modify the doc that lists `.skillcheck.toml` keys (found by grepping `scan` / `skip_dirs` in `docs/`) with `[flows]`.
10. [x] Run the project's gate (`factory verify`) and fix what it reports.

## Acceptance Criteria

- [ ] `checks.RULES` has `SC024` (warning), the rules reference has its row, and a test proves it fires and stays quiet.
- [ ] `PYTHONPATH=plugins/factory python3 -m skillcheck . --strict` passes on the repo with SC024 on.
- [ ] `spec.read` returns a problem naming "omits the section" for a heading with no block, no `[[look]]`, or two blocks; none for no heading.
- [ ] `design-task/SKILL.md` and `quick-change.json` say "omit the `## Looks` section" and nowhere "declare no looks".
- [ ] `sync-docs/SKILL.md` names `factory skillcheck`, and `design-task/SKILL.md` names `factory look --check`.

## Open Questions

- [ ] Should SC024 fire when a skill names the command only to say "do not run it"? Recommended: no distinction; the
  rule checks that the skill names the check, and the sync-docs line is changed to tell the agent to run it.
- [ ] Should project flows (`.factory/processes/*.json`) be covered by default? Recommended: no, they are a project's
  to opt into with `[flows] include`; this repo's own flows there can be added to its `.skillcheck.toml` later.
- [ ] Item 9 names `docs/`, but the one place that lists `.skillcheck.toml` keys is `README.md` (its skillcheck
  "Config" line); nothing under `docs/` lists them. Recommended: name `[flows] include` there, done in this build.
- [ ] Item 8 changes only line 100 of `sync-docs/SKILL.md`, but its intro said "It runs no check of its own", which the
  new line makes false. Recommended: drop that clause and keep "The flow runs `skillcheck` right after this step",
  done in this build.

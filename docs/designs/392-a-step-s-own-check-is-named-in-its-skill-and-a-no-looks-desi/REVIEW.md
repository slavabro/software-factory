# Review: #392 — A step's own check is named in its skill, and a no-looks design has one form

**Design:** [design.md](design.md)

## What This Does

Makes sure an agent is told, in its skill, about the check that runs right after its step, and gives a design with no looks exactly one form.

- A new skill check (SC024, a warning) flags a flow step whose `after` command its skill never names.
- A design with no looks leaves out the `## Looks` section; a heading with nothing usable now fails with a message that says so.
- The design-task skill, the quick flow's instruction and the sync-docs skill are corrected to match.

## Modified Files

- `plugins/factory/skillcheck/checks.py`
  New rule SC024 and its method; flows read by globs set in `.skillcheck.toml`.
- `plugins/factory/skillcheck/config.py`
  A `[flows] include` setting, default the shipped flows.
- `plugins/factory/sfactory/look/spec.py`
  An empty or block-less `## Looks` section is a problem that says to omit it.
- `plugins/factory/skills/design-task/SKILL.md`, `plugins/factory/skills/sync-docs/SKILL.md`, `plugins/factory/sdlc/flows/quick-change.json`
  One no-looks wording; the agent is told to run its own check.
- `plugins/factory/skills/skills-review/references/rules.md`, `tests/test_skillcheck.py`, `tests/test_look_spec.py`, one docs page
  The rule's row, its tests, the setting's mention.

Totals: 0 new, 10 modified

## Key Decisions

- The rule only checks that the skill names the command, not what the prose says about it.
  Cheap and stable; the checker's own message stays the owner of the contract.
- No compatibility for an empty `## Looks` section.
  One form, the same everywhere.

## Open Questions

- Does a skill that says "do not run it" count? Recommended: yes it counts as named; sync-docs is changed to say run it.
- Cover a project's own flows by default? Recommended: no, opt in with `[flows] include`.

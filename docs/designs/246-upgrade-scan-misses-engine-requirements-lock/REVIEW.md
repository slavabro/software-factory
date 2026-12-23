# Review: #246 — Upgrade scan misses engine/requirements.lock

**Design:** [design.md](design.md)

## What This Does

Makes the upgrade scan see the engine's real pins and stop passing off range floors as installed versions.

- The scan reads `requirements*.lock` files, found automatically or listed in `[upgrade] manifests`
- When a package is both pinned and given a floor, only the pin is reported; the floor's line stays among its locations
- A package with only a floor is shown as `>= x`, not as installed

## Modified Files

- `plugins/factory/sfactory/manifests.py`
  One rule for what a requirements file is (txt and lock), and a flag for floors.
- `plugins/factory/sfactory/upgrade.py`
  Hides floors shadowed by a pin and marks the rest.
- `tests/test_sfactory.py`
  Three tests for lock reading, the setting, and floors.
- `docs/factory-toml.md`
  Says the auto-detect covers lock files.

Totals: 0 new, 4 modified

## Key Decisions

- Why only `requirements*.lock`? Other `.lock` files (yarn, poetry, Cargo) have different formats the reader cannot parse.

## Open Questions

None. Pins written inline in `ci.yml` and `.factory.toml` remain unseen: a separate task, "Upgrade scan misses tool pins inline in ci.yml and .factory.toml", filed as #483 (https://github.com/slavabro/solo/issues/483) (see the design's Follow-up).

## Approval

- [x] Approved: proceed to implementation
- [ ] Changes requested

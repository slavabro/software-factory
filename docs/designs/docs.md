# Design: maps, docs, release notes and marketing for every project (F-07, F-36, F-37)

Every project the factory maintains, the factory included (F-04), keeps four things true: its **architecture map**,
its **docs**, its **release notes** and, where it wants them, its **marketing materials**. The factory supplies one
generic way to write, check, update and publish them; each project keeps its own content in its own repo (D-18).

## The picture

| In the picture | What it is |
|---|---|
| The house's blueprints on the wall | the project's architecture map (`docs/map/`) |
| The house manual | the project's docs: README, CLAUDE.md files, designs, capability specs |
| The renovation log for residents | release notes: `CHANGELOG.md`, the GitHub release, "What's new" |
| The estate agent's brochure | marketing materials (`docs/marketing/`), only where a project wants them |
| The company's drafting office | the docs department: the agents and checks below |
| The map wall in the office | the Desk's Maps page: every project's map, read-only |

## 1. What every project gets

| Thing | Where it lives | Kept true by | Audience |
|---|---|---|---|
| Architecture map | `docs/map/` (data, no code) | the docs step in every change, the map check in CI, a weekly drift run | the principal, architects, agents |
| Docs | the project's own files | the same docs step; links and freshness checked in CI | developers, agents |
| Release notes | `CHANGELOG.md` and the GitHub release | the release-notes step when a release is published | developers, users |
| Marketing materials | `docs/marketing/` (opt-in) | the marketing step, always approved by a person | users, buyers |

Settings live in `.factory.toml` `[docs]`:

```toml
[docs]
map = "docs/map"                 # the map's folder; "" = no map
changelog = "CHANGELOG.md"       # "" = no changelog
audiences = ["developers"]       # who the notes are written for: developers, users, buyers
marketing = false                # true = draft marketing materials for user-visible releases
publish = []                     # where the built map goes besides the Desk: "artifact", "pages"
```

## 2. The architecture map

**One format, one viewer, each project's own content.** Today's map is one page holding both projects. It splits
into a generic viewer that the factory ships and the data that each project keeps.

- **The data, in the project's repo** (`docs/map/`):
  - `map.json`: views, boxes, arrows, lanes and zones, each box with its status;
  - `briefings.json`: the text behind each view and box;
  - `concepts.json`: the project's glossary, with an everyday analogy per term.
- **The same six lenses for every project:** building blocks, architecture, process flows, sequences, data, and
  infrastructure. They use the picture's words.
- **Status is a word and a shape** (built, partial, not built), never colour alone.
- **One owner per fact.** A box says what something is in a sentence or two and links to the design doc, code path
  or spec that owns the detail. It never copies them.
- **Proofs.** A box may cite what proves it: a code path, a `.factory.toml` command, a test ID. The check resolves
  each one, so a box that points at deleted code fails.

**The viewer** is one generic page in the factory (`plugins/factory/map/`), built from today's map engine. It
reads a project's data at run time: zoom, lens tabs, related views, an ⓘ behind every box, search, and the
reading order.

**Commands** (standard library):

```sh
factory map check            # schema; every view, link, concept and proof resolves; status words; text fits its box
factory map build [--out D]  # a static folder: the viewer plus the data, to open or publish anywhere
factory map open             # build and open it locally
```

`factory map check` runs in CI through the factory's action, like `factory spec check`. Every rule is configurable,
with a severity and budgets, as checks are in skillcheck.

**The office's map wall.** The Desk gets a Maps page:
- each registered project's map, read from its default branch;
- an "All projects" view composed from them, where each map declares its links to other projects (FamilyOffice:
  "installs factory-runtime", "upgraded by the engine").

It is for seeing, never for day-to-day work (D-13).

**Publishing elsewhere** is a setting (`[docs] publish`), private by default: a claude.ai artifact or GitHub Pages.

## 3. Keeping docs and maps true: the docs process

All of it is made from SDLC blocks (F-26), so each project turns steps on, off or to "ask" on the Desk like any
other step.

| Block | Kind | Does |
|---|---|---|
| `factory:docs-sync` | agent | after Build: reads the change and updates, in the same PR, the docs and map views it touches; generalises FamilyOffice's `/sync-docs` (F-11) |
| `factory:docs-check` | check | `factory map check`, broken links, the repo's freshness rules; part of PR checks |
| `factory:docs-drift` | agent | weekly: compares the map and docs with the code, and opens small PRs or tasks for what has drifted |
| `factory:release-notes` | agent | on `release.published`: writes the notes for each audience (section 4) |
| `factory:marketing` | agent | on `release.published` with a user-visible change: drafts the materials (section 5) |

How the templates change:
- **Feature delivery** gets a docs step before Land.
- **PR checks** gets `docs-check`.
- **New templates:** Docs drift (weekly), Release notes and Marketing (both on `release.published`).
- **A rule for the review lens:** a change that alters the architecture and leaves the map unchanged is a finding.

## 4. Release notes

- **When.** The Release process (F-19) emits `release.published` after a production deploy passes its health
  check. software-factory releases on every merge (D-4), so its notes are batched weekly.
- **From.**
  - the PRs merged since the last release;
  - their task records (title and why);
  - capability-spec changes (F-34): promises added, changed or removed;
  - upgrades, breaking changes and migrations.
- **For whom**, one version per audience in `[docs] audiences`:
  - **Developers:** a `CHANGELOG.md` entry in Keep a Changelog form, plus the GitHub release.
  - **Users:** "What's new" in plain words, with no internals, and only behaviour a capability spec promises.
- **Landing.** The agent opens a PR. The project chooses whether that PR asks (the default is *until trusted*,
  D-7).

## 5. Marketing materials

- **Opt-in** per project (`[docs] marketing = true`).
- **Triggered** by a release with a user-visible change.
- **Drafted into `docs/marketing/`:**
  - a feature announcement;
  - landing-page copy;
  - screenshots taken from a real run of the app (the run pattern QA uses, F-18);
  - map excerpts where the audience is technical.
- **Every claim is checked** against the capability specs: only promised behaviour is advertised.
- **Never published outside the repo by the factory.** A new floor (D-11): anything that leaves the repo for an
  outside audience always asks a person.

## 6. Who runs what

All of this is the development side (D-15). The steps run in a developer's session or in the engine, and nothing
touches a product's production. Hosting a published map or site is a target the project chooses; the factory never
runs it.

## 7. How these are written

Release notes, the architecture doc and marketing drafts are ordinary flows with no machinery of their own. A step
fills a template and produces an artifact, a person may decide on it, and `factory:pr` or `factory:release`
delivers it. The factory's default templates and flows, and how a project overrides them: [outputs.md](outputs.md).

## Build order

1. **The map as a product (F-07):**
   - the format, the viewer and `factory map check|build|open`, extracted from today's map;
   - software-factory's and FamilyOffice's maps moved into their own repos;
   - the check in CI.
2. **The Desk's Maps page:** each project's map, plus the composed "All projects" view.
3. **`docs-sync` and `docs-check` in the templates (F-36).** This needs F-26's step types on the engine; until
   then they run as session skills.
4. **Release notes (F-36):** needs `release.published` from the Release process (F-19). software-factory's weekly
   batch comes first.
5. **Docs drift (F-36):** a standing process (F-23's code health).
6. **Marketing (F-37):** opt-in, with its floor.

The primitives these flows are made of (artifacts, templates, delivery, decisions) come first: [outputs.md](outputs.md), F-73.

## Tests

- `factory map check` fails on:
  - a missing view, link, concept or proof;
  - an unknown status word;
  - text that overflows its box.

  Every rule has a test and a severity override.
- The viewer renders every view of both projects' maps, and its ⓘ explanations open.
- A Feature delivery run on a change that renames a module updates the map in the same PR.
- Release notes for users name only behaviour a capability spec promises.
- A marketing draft can't leave the repo without a person's yes (the floor).

## Out of scope

- A general docs-website generator: projects keep their markdown.
- Translations.
- Publishing to social media or ad channels.

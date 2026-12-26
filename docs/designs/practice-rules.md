# Practices: best practice written once by the factory, read by builders and reviewers alike

Status: built, after two design reviews (architecture and rules; future-proofing and project fit), two rounds of research on other
agent systems, and a code and a content review of the build. A follow-up of
F-11, the delivery flow ([delivery-flow.md](delivery-flow.md)). Found moving FamilyOffice onto the shared flow: it kept eight
reviewer skills of 80 to 190 lines. Read against their sources, they are two things in one file: a short **general practice** for
a technology (what good looks like for workflows, a data layer, an LLM path, a UI, tests) and a larger **project fact** half (the
module that owns a rule, the project's own API, its invariants). Only the first belongs in the factory, and it is smaller than the
skills: the facts stay in the project's CLAUDE.md files, which already own them.

## Vocabulary, once

A **practice** is content: a document of rules. A **lens** is its runner: the existing reviewer mechanism (`[[lens]]`). A project's
**addendum** is the part of a practice that is true only there. `factory rules` stays the engineering rules (always read, no
frontmatter, one file); `factory practices` is this.

## Where the line falls (so two implementers draw it the same way)

| Holds | Lives in | Read by |
|---|---|---|
| a fact about the code: what is where, who owns a rule, a name | the project's **CLAUDE.md** files | everyone, always |
| what good looks like for a technology, project-neutral | a shipped **practice** | builders (digest), reviewers (full) |
| a rule only this project adds on a practice's subject, a waiver, an index of rule owners | the project's **addendum** (`<sdlc dir>/practices/<name>.md`) | with the practice |
| a whole area only this project has (FamilyOffice: wealth management) | a project **practice** (same format, own name) | like a shipped one |
| how a reviewer behaves (a severity bar) | guidance for a lens skill: never for `lens-practice`, whose content is the practice | |

**Admission test for the factory** (a practice is lifted only if it passes): a second project that never saw the donor can apply it
with an empty addendum, or one of at most five lines. A practice that is the donor's own API with the names removed fails: it stays
in the project, as a project practice. An addendum longer than 40 lines (`[practices] addendum_lines`) is a project practice
that has not been named.

## The practice file: an Agent Skill

Researched against the other agent systems (AGENTS.md, Claude Code skills and `.claude/rules`, Cursor rules, Copilot path
instructions, Gemini CLI; the agentskills.io spec): they converge on **progressive disclosure** (a one-line description always
loaded, the body when it matches, detail in `references/`), **path or description scoping**, **short files** (Claude Code: under
200 lines for a rules file, 500 for a skill; a 2026 study of AGENTS.md files found long, model-written ones cost over 20% more and
helped little), prose as guidance and checks as enforcement, and packaging that is versioned and namespaced. Nobody offers
dependency-aware applicability, an explicit waiver, or a rule change that the same branch cannot grant itself: those are this
design's additions. So a practice **is** an Agent Skill, in the open format, and carries the factory's extras beside it:

```
plugins/factory/skills/practice-workflows/
  SKILL.md              name, description (<= 1024 chars: what it covers and when to read it); body: ## Digest, ## Why and how
  references/checks.md  ## Design checks, ## Signs in a diff   (what the reviewing lens reads)
  practice.toml         markers (any of), mode, when, when_text, when_added, version, reviewed, fixed
```

Any tool that reads Agent Skills (Claude Code, Cursor, Copilot, Codex, Gemini CLI) can load a practice with no factory;
`factory practices` adds what they cannot know (applicability, the project's addendum, waivers). `## Digest` is one self-contained
imperative per line with a stable id: `- workflows.timeouts: every activity call sets a start-to-close timeout`. Rule ids are public:
a rename keeps an alias for a release. `fixed` lists ids a project may not waive. A practice is at most 160 lines in all (SKILL.md and
checks) and the digest at most 15 rules (chosen by the factory's authors: `practices.Limits`), the addendum 40 lines (a project's
`[practices] addendum_lines`); each practice's fixture (below) is what tests whether the text earns its lines.

Builder and reviewer read different parts of one source: the builder the digest, then "Why and how" for the rule it is acting on; the
reviewer `checks.md` and the digest. Nothing is written twice.

## Which practices apply

`markers` is **any-of**, read by code, once, from the repository: `dep:<ecosystem>:<name>` (a dependency in a manifest:
`requirements*.txt`, `pyproject.toml` (PEP 621, poetry, dependency groups), `package.json` (all four tables), `go.mod`,
`Cargo.toml`, `Gemfile`; names normalised per ecosystem; the manifests searched are every tracked one, any depth, so a monorepo's
sub-project counts), `file:<glob>` (a file exists), `content:<glob>:<regex>` (a tracked file matches). A marker miss means **does not
apply**, said by `factory practices` with the reason; it is never "all". A project adopts a practice its markers cannot see with
`[[lens]] name = "<practice>" enabled = true`. Markers are read from the default branch **and** the work tree (a branch that adds the
dependency gets the practice; one that removes it does not escape it).

**Triggers narrow a change**, as for every lens. A practice's lens runs when a path or an added line hits; for a design, when a path
hits or at least two of its words do (one broad word never loads a practice). Unknown means all, but only among the practices the
markers say apply.

## The lens, and the existing `[[lens]]` model

`lenses.effective` derives one lens per applicable practice (shipped or the project's own) after the factory's three and before the
project's entries: skill `factory:lens-practice`, the practice carried in a new `practice` field of `Lens` (never settable in
`.factory.toml`). A project's `[[lens]]` entry of that name may set only `enabled`, `mode` and the triggers; setting `skill` on it is an
error. An entry naming a known practice that does not apply is accepted and inert (so a template shared across repos is safe).
`problems()` knows practice names, so re-scoping one is no longer "a new lens that names no skill". `lens-practice` reads the digest and
`references/checks.md` per mode, plus the addendum.

## How a project disagrees

Never by silently diverging. **Waive one rule** in the addendum, by id, with a reason: `waive: workflows.patched — greenfield, no
workflow has open runs`. It is listed by `factory practices show`, shown to the reviewer as a standing waiver, and `factory sdlc check`
errors when the id no longer exists ("waiver for a removed rule: delete it"), is a `fixed` rule, or gives no reason, and when a
`waive` line does not parse (it would otherwise relax nothing in silence). The reviewer is handed only the **valid** waivers as a
"Standing waivers" block, never the addendum's raw lines, so a `fixed` rule cannot be waived by a line the reviewer reads, and it
reports `Waived: <ids>` so a person sees what was relaxed.
Free text in an addendum **adds** and never relaxes: the reviewer is told that only a `waive:` line relaxes a shipped rule, and the
check refuses an addendum that holds a code fence or passes its line limit. To drop a whole practice is the visible exception
(`enabled = false`); `factory practices` then says "disabled here: improvements to it do not reach this project". The factory
checks an addendum paragraph that is word for word a shipped one ("restates the factory's rule: delete it"): it catches copying, not
paraphrase, and says so.

## Trust

`<sdlc dir>/practices/` is under the SDLC folder, a protected path (a step may not write it, `edits_rules` does not lift it). **Gates and
reviewers** read the addenda and the project's own practices from the default branch, like guidance, so a branch cannot weaken the
rule it is judged by; the cost is that a rule change is tried only after it lands, and the design says so (Copilot reads the PR head
instead and accepts the opposite trade). The factory's own practices are read from the pinned build.

## What a builder reads

`design-task` and `implement-feature` run `factory practices --applicable` (it calls the same `calls_for` as `factory lenses`, so there
is one answer to "what applies") and read the **digest** of each, and the "Why and how" of a practice only for the rule they are
acting on. `sync-docs` keeps an addendum true. The reviewer's full read stays in the fresh-context lens.

## The five practices now, and what each donor splits into

| Practice | From | General (moves) | Stays in FamilyOffice |
|---|---|---|---|
| `workflows` | temporal-workflows | determinism, no side effects in workflow code, activities and idempotency, timeouts and retries, human input as a validated update, tests, continue-as-new; a Temporal section | module owners (`workflows/CLAUDE.md`), exemplar files, the YAML-process choice, `workflow.patched` waiver, `references/project-patterns.md` to `docs/` |
| `data-layer` | data-access-layer | session scope, DTOs not ORM objects, in-use delete guard, exception to HTTP map, N+1, pagination, reversible and release-compatible migrations, one writer per fact | the ledger as the only writer of holdings, `valuation.py`, the price rules: a project addendum or a project practice |
| `llm` | llm-integration | one path to every model call, tiers by name, stable prompts for caching, retryable versus not, spend control, no credentials in untrusted workers; provider-neutral | `common/llm`'s API, `register_llm_backed`, `llm_context`, the route rule: an addendum pointing at its CLAUDE.md |
| `frontend` | frontend-development | phone first, one component tree, tokens not literals, one formatter per kind of value, missing is not zero, data hooks, tests for figures; framework sections | Pages Router and Tailwind v4 facts, `design-system.js`, `where-to-look.md` |
| `testing` | testing-patterns | one tier per test, no paid calls in CI, invariants not inventory, no "what it returns today", fixture factories, deterministic time | the markers (`standalone`, `temporal`), `make_worker`, `TESTING_GUIDE.md`, `fixture-index.md` |

**Added since:** `principles`, the principal's standing principles drawn from the send-backs: no markers and no triggers, so
it reviews every design in every project; each rule is `fixed`, so a project adds to it and waives none.

**Not practices** (an owner already exists): `architecture` (the general part is `engineering.md` §2 to §4 and the `architect` lens;
the product's critical rules are its CLAUDE.md, handed to that lens by guidance); `data-presentation` (the `designer` lens reviews what
people see, applying the factory's `data-presentation` skill, the one owner of colour and figures; FamilyOffice's token paths are
guidance for that lens). **FamilyOffice's own practice:** `wealth-management`, in `.factory/practices/`. The project facts of the
others (`references/`, exemplar indexes, fixture indexes) move to the project's `docs/` and the addendum points at them.

## What the factory builds

1. `plugins/factory/sfactory/practices.py`: the practice folder reader, the markers (parsers per ecosystem, table-driven tests), applicability,
   `list/show/--applicable`, the addendum merge (shipped text, then "In this project"), waivers and their staleness, the limits.
2. `lenses.effective` and `problems()` derive and know practice lenses; `Lens.practice`; the skill `lens-practice`.
3. `factory practices`; `design-task`, `implement-feature`, `sync-docs` read it; `[practices]` config (`addendum_lines`).
4. Checks, each with a test and a row in the rules reference (`checks.RULES`): practice frontmatter, size and digest limits, no
   consumer name, an addendum names a practice, an addendum's limits, a waiver's staleness, a verbatim-restated paragraph.
5. The five practices, written from the donors by the table above (a design reviewer found the general part is smaller than the
   donors: of eight donor skills five held a general practice, and two of the five were cut to their general rules), each with **a fixture** (`references/fixture.md`: a snippet that
   breaks one digest rule and one that does not, with the finding expected): a test checks that the fixture names real rule ids, and
   running it against `lens-practice` is the eval of the practice, tracked as a follow-up on whether a practice improves outcomes (A/B
   with and without its digest) since rule files can cost more than they help.
6. Docs: factory-sdlc.md, factory-toml.md.

## FamilyOffice after it, and how it is proved

Deletes its seven domain skills and moves their `references/` to `docs/`; adds an addendum per practice (target: a few lines, the
rule-owner index and its waivers), keeps `wealth-management` as its practice, and trims `[[lens]]` to re-scopes it still needs
(`designer`, plus any path the shipped triggers do not match, e.g. `org/*/workflows/**`). **Parity first:** before deleting, the old
and the new lenses run on three recent merged FamilyOffice PRs and the findings are compared; what the old one found and the new
one misses is fixed in an addendum or the practice, and the result is recorded in the migration PR.

## What the second research round changed

Round two (Anthropic's skill-authoring guidance, Codex, Gemini CLI, Cursor, Windsurf, Kiro, Continue; SkillsBench, IFScale and the
AGENTS.md study) confirmed the shape: Agent Skills is cross-vendor (Codex and Gemini CLI read the same SKILL.md), 160 lines is
stricter than any vendor's 500, and accuracy falls with the number of rules, which is why the digest is 15 lines with the highest-risk
rule first. It added: a **description lint** (third person, says when to read it; its length counts toward the whole listing, which
skillcheck holds to its budget, SC019), **a check for every rule** (each digest id is named by a design check or a sign in a diff, so
no rule is unenforceable prose), and `--changed` reading uncommitted work. Left as follow-ups: practice evals with a with/without
baseline (F-82), a changelog, tombstoned ids and waiver expiry (F-83), and installing skills where each vendor's client looks (F-84).

## Not in this change

A registry of practices beyond the factory's repository; per-project versions of a practice (a project pins the factory, as for
everything else); practices as code (a linter): a practice may point at the check that enforces it, which is the project's `[verify]`.

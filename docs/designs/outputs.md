# Design: steps, what they leave, and how you decide on it (F-73)

The basics, in one sentence: **a flow is steps of three kinds (Agent, Script, You decide); each step takes inputs and
leaves a result, repo changes and kept files.** Templates are files given to agents. Delivery (a PR, a release) is a
script. The factory is the operating system: it runs steps, records what they leave and shows it. It never knows what
release notes or a design are.

Mockup: [outputs-mockup.html](outputs-mockup.html), drawn with the Desk's own Flow page code (open it in a browser).

## 1. Three kinds of step

| Kind | What it is | Its settings, besides name and description |
|---|---|---|
| **Agent** | an AI runs a skill | model, budget, extra instructions, inputs |
| **Script** | code runs: a repo script, a shell command or a factory command | if it fails (stop, go back to a step, carry on), announce when done (an event), changes nothing (so CI may run it), inputs |
| **You decide** | a person approves, asks for changes, or rejects | asks (always, until trusted, never), where each answer goes, what you see (section 5) |

Today's `check`, `command` and `event` kinds become Script:
- a check is a Script with "if it fails";
- an event is a Script that announces;
- "changes nothing" is what lets CI run a step.

The factory ships **ready-made steps** of these three kinds: a toolbox, not new kinds.

| Ready-made step | Kind | Does |
|---|---|---|
| Fill a template | Agent | writes a document from a template and the sources it's given |
| Check a document | Script | every section of the template answered |
| Run the repo's checks | Script | the project's `[verify]` commands |
| Open the PR | Script | pushes the run's branch and opens or updates its PR |
| Publish the release | Script | a kept file as the GitHub release's notes |
| Approve | You decide | the standard decision |

## 2. What every step leaves

| It leaves | Examples | Where it goes | Recorded by |
|---|---|---|---|
| **A result** | done, failed, approved, changes asked; a link (the PR) | the run's record | the factory, always |
| **Repo changes** | code, tests, config, and docs anywhere in the repo (`README.md`, `CLAUDE.md`, `CHANGELOG.md`, `specs/…`, `docs/…`) | the run's branch, so they ship in its PR | the factory, as one commit per step |
| **Kept files** | release notes before you approve them, a mockup, a report, a brief | the run's folder | the factory collects them |

- **"Code or doc" is not the line.** A doc that lives with the repo, wherever it is, is a repo change like code, and
  ships in the PR. A kept file is for showing to you or passing to a later step, until a step puts it in the repo or
  sends it somewhere.
- **Nothing to declare.** A step keeps a file by saving it into its output folder (`$FACTORY_OUT`, also named in
  an agent's prompt), and the factory collects whatever is there. A step may declare a file it must always make; if it
  is missing, the step fails.
- **One commit per step.** After each step, the run's branch gets a commit named after the step. Then "what did
  Build change" is a fact: its commit, its files, its diff.
- **Changed files are sorted** into code, tests, docs and config, by the project's globs with defaults (`*.md` and
  `docs/**` are docs; `tests/**` and `*_test.*` are tests; the rest is code; known config files are config). A
  review, a run page and a block can then say "9 code · 4 tests · 1 doc (README.md)".

## 3. Inputs

What a step is given, chosen from lists on the Desk (nobody types addresses):

| Input | Example | How it reaches the step |
|---|---|---|
| a kept file from an earlier step | "notes.md from Write the notes" | its path: in the agent's prompt, or `$IN_NOTES` for a script |
| a template | "Release notes" | its path, resolved as in section 4 |
| sources | merged PRs since the last release, the task, the diff | for skills that ask for them (Fill a template does) |
| plain values | audience: users | as given |

## 4. Templates

A template is a Markdown file:
- the paragraph before the first heading says what it is for;
- each heading is a section to answer, with guidance under it;
- `(optional)` marks a section that may be "Not applicable: why";
- `- [ ]` marks boxes for the person who decides.

**Where they come from.**
- The factory ships defaults: `release-notes`, `changelog`, `whats-new`, `architecture`, `readme`, `design-doc`,
  `decision-record`, `design-review`, `pr-review` and `incident-report`.
- A project overrides one by name, or adds its own, in `.factory/templates/`, beside its flows and blocks. A name
  resolves to the project's file first, then the factory's.

**Templates and docs are separate things.** A template says what a document must contain; where the document lives
is the step's business. The same `architecture` template can write `ARCHITECTURE.md` in one repo and
`docs/system/overview.md` in another.

**Managing them.** The Desk's Templates page lists every template with whose file is used ("factory", "overridden
here", "this project only"). From it you can:
- **Override** a factory template (a copy, through the draft);
- see when the factory's original has changed since you copied it.

The same is available in a terminal: `factory sdlc templates` and `factory sdlc template override NAME`.

## 5. You decide: what you see

A "You decide" step chooses what is shown when it asks. A project sets the default in `.factory.toml` `[review]`, and
the step's panel sets it on the Desk:

- **Starting sets:** Quick look, Document review, Design review, Code review, Everything.
- **Kept files shown in full:** picked from earlier steps' kept files.
- **Views**, toggles in three groups, each shown only where it applies:
  - the change: Summary, Documents (every document the run wrote or changed, titled by its first heading and opened
    from the run's record, never found by file name), Mockup (kept pages and pages written in the repo), Architecture,
    Stored data;
  - the code: Blast radius, Code diff, Tests and CI;
  - judgement and money: Risks, Choices made, Cost.
- **How much:** Short or Everything.
- **Your own form (optional):** a template whose questions are answered for you and whose boxes you tick before
  Approve.

The views are the factory's: a project picks them, and the factory adds new ones for every project. They are made
from what steps left (results, repo changes sorted by kind, kept files) plus one cheap agent pass per commit for the
written ones.

**Where it is shown:** the Desk, and the terminal when you run the flow there (`/factory:run`). `factory inbox` and
`factory brief RUN` list and print what waits. Every answer goes through `factory sdlc run answer`. Other places
(Orca, GitHub, a phone) are later adapters on the same brief and the same command.

## 6. On the Desk

The Flow page stays as it is: stages top to bottom, blocks in each, a block opens its side panel. Changes:
- **A block says what it makes** in one line: "makes code changes", "makes 📄 notes.md", "makes a decision".
- **Its panel gets two parts:**
  - **Inputs:** what it's given, picked from lists.
  - **Output:** what the last run left: the result, repo changes by kind with the files, and kept files to open.
- **Kinds are three words:** Agent, Script, You decide. "Touches production" stays a mark on a Script.
- **A run's page** lists, per step, its result, its commit and its kept files.

## 7. Two flows, the same parts

| Feature delivery | Kind | Leaves |
|---|---|---|
| Design | Agent | 📄 design.md, 📄 mockup.html |
| Approve the design | You decide | a decision (shows the design and mockup) |
| Build | Agent | code changes |
| Run the checks | Script (if it fails: back to Build) | a result |
| Update the docs | Agent | doc changes (`README.md`, `CLAUDE.md`, specs: wherever this repo keeps them) |
| Approve the PR | You decide | a decision (Code review set) |
| Open the PR | Script | a link |

| Release notes | Kind | Leaves |
|---|---|---|
| Write the notes | Agent (Fill a template: `release-notes`) | 📄 notes.md |
| Check the notes | Script (Check a document; if it fails: back once) | a result |
| Approve the notes | You decide | a decision (shows notes.md) |
| Add to the changelog | Script (`CHANGELOG.md` ← notes.md, at the top) | a repo change |
| Open the PR | Script | a link |
| Publish the release | Script (after the merge) | a link |

## 8. Decisions this needs across the system

These are for the principal. Each row says what changes where.

| # | Decision | Recommendation | Touches |
|---|---|---|---|
| 1 | Three kinds: check, command and event become Script | yes; "if it fails", "announce" and "changes nothing" are Script settings | `sdlc.py` kinds and validation, the catalog, factory blocks, every process file, the Desk's words and forms, `/factory:run`, the engine's step runner, CI (runs "changes nothing" scripts) |
| 2 | Every step leaves a result, repo changes and kept files | yes; the factory records them, and steps declare nothing | the run log (a step's commit, files by kind, kept files), the runner, the engine |
| 3 | One commit per step on the run's branch | yes; it makes "what this step changed" exact, and the PR squashes them | the runner and the engine; Land no longer commits |
| 4 | Kept files live in the run's folder, as long as the run log keeps the run | yes; outside the repo, and never committed unless a step puts them there | run storage (`~/.factory/runs/<run>/<step>/`), the Desk's run page |
| 5 | Changed files sorted into code, tests, docs and config by globs | yes, defaults plus `.factory.toml` `[repo] docs, tests, config` | views, run page, block line; FamilyOffice adds its own globs |
| 6 | Templates in `.factory/templates/`, overriding the factory's by name | yes; beside flows and blocks, not under `docs/` | template lookup, the Templates page, `factory sdlc templates` |
| 7 | Inputs picked from lists: earlier kept files, templates, sources | yes; nobody types addresses, and the check rejects a missing source | step settings, the Desk's panel, `factory sdlc check` |
| 8 | Delivery is ready-made Scripts (Open the PR, Publish the release) | yes; the agent no longer opens the PR | Feature delivery's Land step, FamilyOffice's `land` skill moves to the script plus its own gate |
| 9 | What you see: a fixed set of views, starting sets, kept files, a form | yes | `[review]`, the "You decide" panel, briefs |
| 10 | Shown on the Desk and in the terminal now; other surfaces later | yes | the Desk's decision page, `/factory:run`, `factory inbox` and `factory brief` |
| 11 | `before`/`after` actions on an agent step stay | yes, as "checks around it"; each is a small Script attached to the step, not a step in the flow | nothing changes |

## 9. Build order

1. **Three kinds** (decision 1), throughout: catalog, validation, processes, Desk, runner, engine and CI.
2. **What steps leave** (decisions 2 to 5): a commit per step, the output folder and collection, files by kind, the run
   page, and the block's line and Output part.
3. **Inputs and templates** (decisions 6 and 7): lists in the panel, defaults and overrides, the Templates page, and
   the ready-made steps Fill a template and Check a document.
4. **Delivery** (decision 8): Open the PR and Publish the release; Feature delivery and FamilyOffice move onto them.
5. **What you see** (decisions 9 and 10): views, the brief, the Desk and the terminal.
6. **Default flows:** Release notes, Architecture doc.

## Tests

- A process with `check`, `command` or `event` fails `factory sdlc check`; a Script with each setting runs as
  before; CI runs only "changes nothing" scripts.
- Every step leaves a commit (or none, if it changed nothing), files sorted by the globs, and every file it put in
  `$FACTORY_OUT`. A declared file it didn't make fails it.
- An input naming a kept file that no earlier step makes fails `factory sdlc check`.
- A project template overrides the factory's by name. The same template writes to two different paths in two flows.
- A ticked view that doesn't apply makes nothing. The Desk and the terminal show the same brief, and an answer from
  either is recorded once.

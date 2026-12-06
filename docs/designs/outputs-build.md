# Building D-31: where each part lives, and when it is done (F-73)

The design is [outputs.md](outputs.md). This page fixes three things for the build:
- where each part lives: in the factory, in a project or on a machine;
- the names every part uses;
- the definition of done for each step of the build order.

Step 1 (three kinds) is in #74.

## Where each part lives

| Lives in | What | Why there | How it ships |
|---|---|---|---|
| **The factory** (`plugins/factory/`) | catalog (kinds, views, review sets, sources), ready-made blocks, their skills and commands, default templates, starter flows | The same for every project; the factory improves them for everyone | `install.sh` links the plugin; the engine's next build carries it (its Build ID counts `sfactory`) |
| **A project** (its repo, reviewed by PR) | `.factory.toml` (`[files]` globs, `[review]` defaults), `.factory/processes`, `.factory/blocks`, `.factory/templates` (overrides and its own), its deploy scripts | What only this project knows; it changes through the project's own review | Merged on the default branch; runs read only what is merged (D-14) |
| **A machine** (the state folder, `~/.local/state/software-factory`) | the run log (`runs.v<schema>.db`), each step's output folder and kept files, briefs | A run's own record; never committed, kept as long as the run log keeps the run | Written by whichever executor runs the step: the session's CLI or the engine's worker |

**Rules that follow:**
- **Mechanism versus policy.** The factory never names a product's environment, branch policy or document.
  - Deploying is a project's own Script block (`touches = "deploy"`, its `env`).
  - The factory ships the mechanisms every project shares: Open the PR, Publish the release, Add to a file, Check
    a document.
- **Overrides go by name.**
  - A project's `.factory/templates/<name>.md` wins over the factory's.
  - A project block `repo:<id>` sits beside the factory's `factory:<id>`.
  - Both are found by the same lookup, used by the CLI, the Desk and the engine alike.
- **One executor contract.**
  - A step sees the same environment whether a session or the engine runs it: `FACTORY_RUN`, `FACTORY_STEP`,
    `FACTORY_OUT`, `FACTORY_RESULT` and `FACTORY_IN_<NAME>`.
  - An agent gets the same facts in its prompt.
- **Deploying the factory itself** stays as it is:
  - a laptop runs the checkout `install.sh` linked;
  - the engine runs a frozen build per Build ID.

  New templates, blocks and views reach every project on the next build. A project's override keeps the factory
  file's hash it copied, so the Templates page can say when the factory's version has changed since.

## Names

| Thing | Name |
|---|---|
| A step's output folder | `<state>/outputs/<run>/<step>-<attempt>/`, given as `$FACTORY_OUT` |
| A step's result file | `$FACTORY_RESULT`, an optional JSON file the step writes: `{"summary": "…", "links": [{"label": "PR #12", "url": "…"}]}` |
| A file a step must make | the setting `makes` (agent, script): a list of file names in `$FACTORY_OUT` |
| What a step is given | the setting `inputs` (agent, script): `{name: input}`, each input one of the following, else plain text: `{"from": step, "file": name}`, `{"template": name}`, `{"source": name}`, `{"path": "repo/path"}` |
| How changed files are sorted | `.factory.toml` `[files]` `code`, `tests`, `docs`, `config`, `schema`: globs checked before the factory's defaults |
| What a decision shows | the setting `review` (human): `{"set", "views", "files", "detail", "form"}`; defaults from `.factory.toml` `[review]` |
| Document templates | `plugins/factory/templates/<name>.md`, overridden by `.factory/templates/<name>.md`; `factory sdlc templates` |
| Ready-made flows | `plugins/factory/sdlc/processes/<id>.json`, now called **starters**; `factory sdlc starters`, `factory sdlc new ID --from STARTER` |

## Definition of done

Each step is done only when all of its boxes hold, with tests for each in `tests/` or `engine/tests/` and CI green
on its PR.

### 2. What steps leave
- [x] Every agent and script step gets its own output folder. Its path is in `$FACTORY_OUT`, in the agent's
      prompt (engine) and in `begin`'s JSON (session).
- [x] When a step ends:
  - [x] the factory records what changed (the working tree compared before and after, committed or not), with each
        file's kind and added and removed lines;
  - [x] it commits whatever the step left uncommitted, named after the step: only the paths the step touched, so a
        developer's own unrelated edits are never swept in;
  - [x] it records the kept files (name, bytes, sha256) and the result file's summary and links.
- [x] A step that ends ok without a file it `makes` fails, and says which file is missing.
- [x] Files are sorted by `[files]` globs first, then the defaults. `.factory.toml` refuses an unknown key under
      `[files]`.
- [x] The run log keeps the outputs per step attempt. `factory sdlc run status` and `factory sdlc run outputs RUN`
      print them.
- [x] The Desk:
  - [x] the run page shows, per step, its result, summary, links, commit, files by kind and kept files, which open
        in a sandbox;
  - [x] each block on the Flow page has a "makes" line;
  - [x] each block's panel has an Output part with the last run's output.
- [x] The engine, the session CLI and the run skill all go through the same functions. A test runs the same step
      both ways and gets the same record.

### 3. Inputs and templates
- [x] `inputs` is validated by `factory sdlc check`:
  - [x] a `from` must name an earlier step that `makes` that file;
  - [x] a `template` must resolve;
  - [x] a `source` must be one the factory knows;
  - [x] a `path` must stay inside the repo.
- [x] Inputs reach the step:
  - [x] files as absolute paths (`$FACTORY_IN_<NAME>`, and a list in the agent's prompt);
  - [x] sources made into files at the step's start;
  - [x] plain values as is.
- [x] Ten default templates ship. A project template overrides a factory one by name. `factory sdlc templates`
      lists each with whose file is used. `factory sdlc template override NAME` copies it and records the hash it
      copied.
- [x] The ready-made steps:
  - [x] **Fill a template** (agent, skill `fill-template`) writes the document to a kept file, or to a repo path
        when the step gives `write_to`;
  - [x] **Check a document** (script, `factory doc check`) fails on an unanswered section, names each one, and
        accepts "Not applicable: why" for an optional section.
- [x] The Desk:
  - [x] the panel's Inputs part, with each input picked from lists (earlier steps' files, templates, sources),
        saved through the draft;
  - [x] a Templates page with Preview, Override (as a PR) and "changed since you copied".

### 4. Delivery
- [x] **Open the PR** (`factory step open-pr`):
  - [x] pushes the run's branch and opens the PR, or updates it if one is open;
  - [x] the PR body is the run's record (steps, commits, files by kind);
  - [x] the PR's link is the step's result;
  - [x] it refuses to push the default branch.
- [x] **Publish the release** (`factory step publish-release`):
  - [x] waits for the run's PR to merge (with a time limit);
  - [x] creates or updates the release with a kept file as its notes;
  - [x] the tag is from an input, else the run's data `tag`.
- [x] **Add to a file** (`factory step add-to-file`) puts a kept file at the top or bottom of a repo file.
- [x] `factory sdlc init` builds a flow ending in Open the PR (`open-pr`). The unused `[land]` key is gone.
- [ ] FamilyOffice's flows move to the three kinds and to Open the PR, in its own PR.

### 5. What you see
- [x] The catalog lists:
  - [x] the views: the change, the code, judgement and money;
  - [x] the starting sets: Quick look, Document review, Design review, Code review, Everything.
- [x] `review` and `[review]` are validated.
- [x] A brief is built for a waiting decision:
  - [x] fact views come from the record (Code diff, Blast radius, Tests and CI, Stored data, Cost, Mockup files);
  - [x] written views (Summary, Architecture, Risks, Choices made) come from one cheap agent pass per head commit,
        kept with the run;
  - [x] a view that doesn't apply makes nothing;
  - [x] the kept files picked are shown in full;
  - [x] the form's questions are answered and its boxes listed.
- [x] The same brief everywhere:
  - [x] the terminal: `factory brief RUN` (text or JSON);
  - [x] `factory inbox` lists every waiting decision, from sessions and the engine, each with its answer command;
  - [x] the Desk's decision page shows the same brief; a form's boxes must be ticked before Approve, enforced on the
        server.
- [x] The run skill shows the brief before it asks. The engine writes the brief when a run starts waiting.

### 6. Default flows
- [x] Starters:
  - [x] **Release notes**: write → check → approve → add to the changelog → open the PR → publish the release;
  - [x] **Architecture doc**: write → check → approve → open the PR.
- [x] Each passes `factory sdlc check` in a fresh repo after `factory sdlc new`. A test runs each, with a stand-in
      agent, through every step to its end.
- [x] Docs:
  - [x] `docs/factory-sdlc.md` covers kinds, outputs, inputs, templates, delivery, views and the brief;
  - [x] the run skill follows the new contract;
  - [x] the backlog row F-73 is done.

## Not in this build
- "Changes nothing" (so CI may run a script) waits for a CI step runner to read it (D-28).
- Surfaces beyond the Desk and the terminal (Orca, GitHub comments, a phone) are adapters on the same brief, later.

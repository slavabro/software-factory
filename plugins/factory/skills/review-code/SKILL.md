---
name: review-code
description: Reviews a branch's diff through the fresh-context lenses that apply to it, consolidates their findings mechanically, and in gate mode fixes what blocks and writes the pull request's Review gate block. Use before opening a pull request, when asked to review code, or as the flow's review gate (--gate).
argument-hint: "[--gate] [git ref, file path or scope]"
metadata:
  department: quality
  needs: fresh-context-review shell file-edit
---

# Review code

Review a change the way the project's reviewers would at the pull request. Each reviewer is a **lens**: a skill run
as a fresh-context subagent that sees the diff, the CLAUDE.md files and its own skill, never this conversation or the
author's reasoning. This skill chooses the lenses, runs them, consolidates what they return without judgment, and in
gate mode acts on it. Arguments: `$ARGUMENTS`; the scope or subject is the first word, and the rest of the prompt may be
other paragraphs of context.

The project's guidance, if given below or in `<sdlc dir>/guidance/review-code.md`, adds its own bar (for example a
rule every lens must check). Pass it to every lens. A lens may also have its own guidance: `factory lenses --changed
--json` gives each lens a `guidance` path ('' when none).

## 1. Mode and scope

- **Gate mode** is ON when the environment variable `FACTORY_RUN` is set (an unattended run) or when the first word of
  the arguments is `--gate`: the flow's mode, never asks, writes the block (step 7b). Remove `--gate`; the rest is the
  scope.
- Otherwise the mode is **interactive**: it may ask and presents the findings (step 7a).
- Scope: empty means the branch against the default branch; a git ref or range means that range; a file path means that
  file's diff (the whole file when it has no diff); a description means find the files, then review their diff.
- Gate mode takes only the default scope. If `git status --porcelain` is not empty, stop with: "Commit or discard your
  changes first: the gate reviews what will be pushed." Do not stash.

## 2. Prepare the input

The base is the default branch from `factory config`; never a branch name of your own. Run this as one shell call
(shell variables do not survive between calls; later steps read the saved files). Use the default branch's name for
`BASE_BRANCH`:

```sh
git fetch origin "$BASE_BRANCH" --quiet
BASE=$(git merge-base "origin/$BASE_BRANCH" HEAD)
OUT="$(git rev-parse --git-dir)/review-gate"; rm -rf "$OUT"; mkdir -p "$OUT"
git diff "$BASE"...HEAD > "$OUT/diff.patch"
git diff --name-only "$BASE"...HEAD > "$OUT/files.txt"
git rev-parse --short HEAD > "$OUT/head.txt"; git rev-parse --short "$BASE" > "$OUT/base.txt"
git log --format='%s%n%b' "$BASE"..HEAD > "$OUT/log.txt"
echo "$OUT"
```

For another scope write the same files from that range. If `files.txt` is empty, report "nothing to review" and stop.
Whether a change needs the review gate at all (for example a documentation-only change) is the merge gate's decision
(`[merge] docs_only`), not this skill's: review what you are given.

## 3. Choose the lenses

Run `factory lenses --changed --base BASE_BRANCH --json`. It lists the lenses that apply to the diff, in order, each
with why, and those skipped, each with why. Keep the lenses whose mode includes `code`; keep their order. Record both
lists with their reasons: the block states them.

If the answer says it is incomplete (the diff could not be computed, or any note says so), run **every** lens of the
mode, and say in the block that it was incomplete and why. Never skip a lens silently.

## 4. Context for each lens

The CLAUDE.md list is the root `CLAUDE.md` plus every `CLAUDE.md` in a directory that holds a changed file or in any
ancestor of one. A lens reads its own skill for the rest.

## 5. Run the lenses

Launch the chosen lenses in the listed order with the subagent tool, each a general-purpose subagent. **Never a fork**:
a fork inherits this conversation. Independent lenses may be launched in one message. Each prompt is self-contained and
says nothing about why the change was made beyond the commit messages. Fill the `<...>` values (`<practice>` only for a lens whose entry has a `practice`):

> You are a reviewer of a pull request you did not write. Follow the skill `<lens skill>`<, for the practice `<practice>`,> in mode `code`; the input is
> the diff against `<base branch>`, saved in `<OUT>/diff.patch`, with the changed files in `<OUT>/files.txt` and the
> commit messages in `<OUT>/log.txt`. Read the diff in full (a very large one file by file) and any repo file you need.
> Read these project rules: `<CLAUDE.md list>`<, and the project's guidance: `<guidance text or file>`>. <First read
> the lens's own guidance file `<lens guidance path>`.>
> Read only: edit no file and run nothing that changes state.
> Do not report what the repo's own gate already enforces (what `factory verify --list` runs: linters, formatters,
> type checks, tests, invariant checks). Report only problems this diff introduces or makes worse, each with a place.
> Return a markdown list, one finding per item, exactly:
> `- [blocking|major|minor] <path or section>: <finding>. Fix: <what to do>.`
> or the single line `No findings.` End with `Looked at: <what you read>`.

Severity: blocking means it breaks behaviour or violates an explicit rule of the project and must change before merge;
major is real and worth fixing but can merge; minor is a nit or an improvement.

A lens that returns no `Looked at:` line, or findings off the contract, is re-asked once; if it still fails, record the
lens as "returned no usable answer" in the block. A silent lens is not a clean one.

## Capability specs (when the repo has them)

Applies only when the project has a specs folder: `factory config` shows `[specs] dir` and that folder exists. When it
does not, do nothing about specs and do not mention them in your output.

- Add to the architect lens's prompt: a diff that changes what a test cited by a `Proven by:` list in the specs
  folder asserts must update that requirement in the same diff, or say why it need not. Otherwise it is a finding.
- Raise it yourself at gate time too: find the specs that cite a changed test file, and report any that the diff
  leaves unchanged, as a major finding with the requirement's slug.

## 6. Consolidate (mechanical, no judgment)

1. Parse every lens's findings. Merge those with the same place and the same problem: keep the highest severity and
   list every lens that raised it (`code+architect`).
2. Drop findings the lens itself marks as unsure or without a place. Sort blocking first, then major, then minor.
3. Keep each lens's `Looked at:` for the block.

The author must not drop, merge away or downgrade a finding they disagree with. Disagreement is a rebuttal.

## 7a. Interactive mode

Present the findings by severity, each as `[lens] place: finding. Fix: ...`, and the lenses that ran and were skipped
with reasons. If nothing is blocking, say so in one line. Ask whether to fix now, fix later or go on as is. Apply the
requested fixes, then run the tests that cover each fix, by name.

## 7b. Gate mode: no questions

For each blocking finding, in order:

- **Agree**: fix it, commit it with the repo's commit conventions and a subject saying it is a review-gate fix, and
  record `fixed in <short hash>`.
- **Disagree**: record `rebutted: <reason>`, a concrete reason a reader can judge (what the lens missed, with a file
  and line or a test that shows it). "Out of scope" counts only with a pointer to where the work is tracked.
- **Cannot fix** (needs a decision, or a larger change than a fix): record `unresolved: <why>`. State it plainly in the
  block; never hide it.

If you committed any fix, run the tests that cover it, by name; a failure is fixed before you go on. The full suite is a
step of the flow, never yours, here or in a subagent.
If it cannot be fixed, say so in the block under the finding it came from.

Save the block as `review-gate.md` in the folder your prompt names for kept files ("Save any file worth keeping ...
in <folder>"); the flow puts it in the pull request's body. Print it too. Outside a flow also write it to
`<OUT>/review-gate.md`. The section heading is exactly `## Review gate`: a project's `[merge] review_block` or
`review_check` may name it, and the project's merge bar may require it. The block follows
the review template (`plugins/factory/templates/pr-review.md`: verdict, what it changes, must change, should consider,
tests):

```markdown
## Review gate

Reviewed `<head>` against `<base branch>` at `<base>`: <N> files.

**Lenses run:** <lens, lens, ...>
**Lenses skipped:** <lens: reason; lens: reason> (or: none)
<If incomplete: **The lens list was incomplete (<why>): every lens of the mode ran.**>

### Verdict

<Approve | Approve with changes | Request changes>: <one sentence why>. Request changes whenever a blocking finding
is unresolved.

### What it changes

<Two or three sentences, as the reviewers understood it.>

### Must change

**Blocking:** <count>: <x> fixed, <y> rebutted, <z> unresolved

- **[<lens>]** `<place>`: <finding>
  fixed in `<short hash>` | rebutted: <reason> | unresolved: <why>

(or: **Blocking:** none)

### Should consider

- [<lens>, major] `<place>`: <finding>. Fix: <fix>
- [<lens>, minor] `<place>`: <finding>

(or: none)

### Tests

<What proves the change works, from the lenses' findings; what is not covered.>

- tests run for the fixes: <each by name, and its result> (or: no fix was made)
- [x] or [ ] No blocking finding is unresolved
```

Tick boxes honestly; a box is a state in words, never a colour.

## When nobody can answer

In an unattended run (`FACTORY_RUN` is set) and always in gate mode, never ask. A decision you would put to a person
(fix or rebut, whether a finding is in scope, whether a lens applies) is made by your own best judgment and written in
the block with its reason. A finding that needs a person's decision is `unresolved` with that stated. Interactive runs
may ask, as steps 1 and 7a say.

## Result

Print the block (gate mode) or the presented findings (interactive), and the path the block was written to. In
interactive mode finish with how to use it: put the block in the pull request body.

Boundaries: never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder `.factory/`). Lenses
never edit anything; only this skill, in gate mode or on request, fixes code.

---
name: review-code
description: Reviews a branch's diff through the fresh-context lenses that apply to it, consolidates their findings mechanically, and in gate mode fixes what is at its bar, files the rest and writes the pull request's Review gate block. Use before opening a pull request, when asked to review code, or as the flow's review gate (--gate).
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
- **The bar** is which severities the gate fixes: your input `fix` in a flow (the block's default is `blocking major`; a
  flow's step may set its own on the Flows page), `blocking major` outside one. Blocking is always in it, whatever it
  says.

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

## 2b. When this step runs again: review what changed

Your prompt has the paragraph "This step runs again" and names the folder that holds `feedback.md` (that paragraph),
`previous.md` and `changes.md`: read all three first. Review in full (sections 3 to 7 as written) when any of these
holds, and say which:

- `previous.md` lists no `review.json` among its kept files, or says the last attempt did not end ok;
- the person's words in `feedback.md` contain "full review" (in any case), or, when they gave no words, what they wrote
  where the paragraph points (the task's and the pull request's comments) does;
- `changes.md` says the change could not be told;
- `changes.md` shows more changed lines (added plus removed) than half of the branch's own diff.

Otherwise review incrementally: read the earlier `review.json` and `review-gate.md` (in the folder `previous.md` names) and the patch
`changes.md`'s command shows, choose the lenses as in section 3, and run again only a lens that was not in the earlier
block, that had a finding not fixed, or whose area the patch or the person's words touch (its skill's description says
what it judges), or when the patch changes a `CLAUDE.md` or a file of the project's rules or SDLC folder; when unsure,
run it. Carry every other lens forward: its findings stand as the earlier report has them. Say which lenses run and
which are carried forward, each with why, and add to each prompt of section 5:

> This is a re-review. Since the last review the change moved as `<the command changes.md gives>` shows, and the person
> said: <their words, or "nothing">. Your earlier findings: <the lens's findings from the earlier report>. Say for each
> whether the change still resolves it; then review what moved, and report on an untouched part only what the move
> breaks.

When `changes.md` says nothing in the work changed and `feedback.md` holds neither the person's words nor a pointer to
their comments, no lens runs: every lens is carried forward with its findings as they stood.

In both, the person's reasons are a lesson for the bar: record each as the `principles` practice's habit says
(`factory practices show principles`, "The habit"), so a reason given twice is filed or raised as a `The bar:` task.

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
a fork inherits this conversation. Independent lenses may be launched in one message. Run each in the foreground and
wait for every lens's report before you go on: never end your turn while a lens runs. In a flow, ending your turn ends
the step, and a gate whose lenses did not all report has not kept its contract: the step's check (`factory lenses
--check-report`) sends you back to run them. Each prompt is self-contained and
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

A lens that returns no `Looked at:` line, or findings off the contract, is re-asked once; if it still fails, record it
as not reported, with why, in the report and the block. A silent lens is not a clean one: in a flow the step has not
kept its contract while any lens it chose has no report.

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

## 7b. Gate mode: no questions, two rounds at most, and no fix unread

**Round 1.** Note the head the lenses read. For each finding at the bar, in order:

- **Agree**: fix it, commit it with the repo's commit conventions and a subject saying it is a review-gate fix, named
  as your prompt says a commit you make names the run's subject (its subject's start, its body's `Part of` line), and
  record `fixed in <short hash>`.
- **Disagree**: record `rebutted: <reason>`, a concrete reason a reader can judge (what the lens missed, with a file
  and line or a test that shows it). "Out of scope" counts only with a pointer to where the work is tracked.
- **Cannot fix** (needs a decision, or a larger change than a fix): record `unresolved: <why>`. State it plainly in the
  block; never hide it.

If you committed any fix, run the tests that cover it, by name; a failure is fixed before you go on. The full suite is
CI's, never yours, here or in a subagent.

**Round 2**, only when round 1 committed a fix: save the fixes alone (`git diff <the head round 1 read>..HEAD >
<OUT>/fixes.patch`) and run again, as in section 5 with `fixes.patch` in place of `diff.patch`, each lens that had a
finding fixed, adding to its prompt: "This is the second round: the diff holds
only the fixes of your findings <the findings>. Say whether each is resolved and whether the fix broke anything."
Act on its findings at the bar as in round 1. There is no third round.

**The check**, only when round 2 committed a fix: no fix at the bar lands unread. Save those fixes alone (`git diff
<the head round 2 read>..HEAD > <OUT>/check.patch`) and run again, as in section 5 with `check.patch` in place of
`diff.patch`, each lens whose round-2 finding was fixed, adding to its prompt: "This is the check of the last fixes:
the diff holds only the fixes of your findings <the findings>. For each, say `resolved` or `not resolved: <why>`
(a fix that breaks something counts as not resolved). Report nothing else." It is a bounded read, not a round: it
raises no new findings and nothing is fixed after it. A fix it finds not resolved is `unresolved: the fix in <hash>
did not resolve it (re-read: <why>)`, open at the bar like a finding still unresolved after round 2.

Every fixed finding at the bar says who read the fix again: round 2 for round 1's fixes, the check for round 2's.

**What is left is filed.** The findings below the bar, and those at it still unresolved after round 2 or the check, are
left for one task. Do not run `factory task new`: your box cannot write the task store. In a flow the step after you
files them from your report as one task, "Left by the review of <task title> (#<task key>)", kept current if a later
round leaves something else, and names it in the pull request. The block's Left section lists them and says the flow
files them under that title. Outside a flow there is no task to link: present them instead.

**The report** is what the factory reads: save it as `review.json` in the folder your prompt names for kept files
("Save any file worth keeping ... in <folder>"), outside a flow in `<OUT>/review.json`. One entry per lens chosen in
section 3, run or carried forward, and one per consolidated finding of section 6:

```json
{
  "lenses": [
    {"name": "code", "reported": true, "attempt": 2, "looked_at": "<its Looked at>"},
    {"name": "architect", "reported": true, "attempt": 1, "carried": true},
    {"name": "designer", "reported": false, "why": "<why it gave no report>"}
  ],
  "findings": [
    {"lenses": ["code", "architect"], "severity": "major", "place": "<path or section>", "finding": "<what is wrong>",
     "fix": "<what to do>", "outcome": "fixed", "note": "fixed in <short hash>: <what changed>", "reread": "resolved"}
  ]
}
```

`severity` is `blocking`, `major` or `minor`. A finding at the bar has an `outcome`: `fixed` (its `note` says `fixed in
<short hash>` and what changed; `reread` is `resolved` once the lens that raised it read the fix again), `rebutted`
(`note`: the reason) or `unresolved` (`note`: why). A finding below the bar has none: it is left. In a flow the step's
check, `factory lenses --check-report review.json`, fails while a lens it chose, or one a finding names, is not
`reported`, or a fixed finding is not `reread: resolved`, and sends you back to finish it.

Save the block as `review-gate.md` beside it; the flow puts it in the pull request's body. Print it too. Outside a
flow also write it to `<OUT>/review-gate.md`. The section heading is exactly `## Review gate`: a project's `[merge] review_block` or
`review_check` may name it, and the project's merge bar may require it. The block follows
the review template (`plugins/factory/templates/pr-review.md`: verdict, what it changes, must change, reviewers, left,
tests; the block keeps the reviewers at its head):

```markdown
## Review gate

Reviewed `<head>` against `<base branch>` at `<base>`: <N> files. <Full | Incremental>, because <the reason>.
The bar: <the severities fixed>. Rounds: <1 | 2 (the second read only the fixes, `<from>..<to>`)><; the check re-read
round 2's fixes, `<from>..<to>`>.

**Lenses:**
- <lens>: ran at attempt <N> | carried forward from attempt <M, where it last ran>: <verdict>
**Lenses skipped:** <lens: reason; lens: reason> (or: none)
<If incomplete: **The lens list was incomplete (<why>): every lens of the mode ran.**>

### Verdict

<Approve | Approve with changes | Request changes>: <one sentence why>. Request changes whenever a blocking finding
is unresolved.

### What it changes

<Two or three sentences, as the reviewers understood it.>

### Must change

**Blocking:** <count>: <x> fixed, <y> rebutted, <z> unresolved
<One such line for each other severity at the bar, e.g. **Major:** ...>

- **[<lens>, <severity>]** `<place>`: <finding>
  fixed in `<short hash>`: <what changed>; re-read: resolved | rebutted: <reason> | unresolved: <why>

(or: **Blocking:** none)

### Left, filed

<In a flow: filed by the flow after this step as "Left by the review of <task title> (#<task key>)"; outside one:
not filed>, holding:

- [<lens>, <severity>] `<place>`: <finding>. Fix: <fix>

(or: none)

### Tests

<What proves the change works, from the lenses' findings; what is not covered.>

- tests run for the fixes: <each by name, and its result> (or: no fix was made)
- [x] or [ ] No blocking finding is unresolved
```

Each chosen lens has its line, named as `factory lenses` names it, and its verdict is what it reported: `no findings`,
`<n> findings (<b> blocking, <m> major, <k> minor)` (`1 finding` for one), or `no report (<why>)`; a note may follow
after `;`. The block says what the report holds; the flow reads the report, never the block.
Tick boxes honestly; a box is a state in words, never a colour. A lens carried forward keeps its findings in the report
and the block as they stood, so the latest report holds every lens and the next round can carry it forward.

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

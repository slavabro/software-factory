---
name: review-code
description: Reviews a branch's diff through the fresh-context lenses that apply to it, consolidates their findings mechanically, and in gate mode reports them as data and changes nothing. Use before opening a pull request, when asked to review code, or as the flow's review gate (--gate).
argument-hint: "[--gate] [git ref, file path or scope]"
metadata:
  department: quality
  needs: fresh-context-review shell file-edit
---

# Review code

Review a change the way the project's reviewers would at the pull request. Each reviewer is a **lens**: a skill run
as a fresh-context subagent that sees the diff, the CLAUDE.md files and its own skill, never this conversation or the
author's reasoning. This skill chooses the lenses, runs them and consolidates what they return without judgment. In
gate mode it only reports: the author fixes, never the reviewer. Arguments: `$ARGUMENTS`; the scope or subject is the first word, and the rest of the prompt may be
other paragraphs of context.

The project's guidance, if given below or in `<sdlc dir>/guidance/review-code.md`, adds its own bar (for example a
rule every lens must check). Pass it to every lens. A lens may also have its own guidance: `factory lenses --changed
--json` gives each lens a `guidance` path ('' when none).

## 1. Mode and scope

- **Gate mode** is ON when the environment variable `FACTORY_RUN` is set (an unattended run) or when the first word of
  the arguments is `--gate`: the flow's mode, never asks, writes the report and changes nothing (step 7b). Remove `--gate`; the rest is the
  scope.
- Otherwise the mode is **interactive**: it may ask and presents the findings (step 7a).
- Scope: empty means the branch against the default branch; a git ref or range means that range; a file path means that
  file's diff (the whole file when it has no diff); a description means find the files, then review their diff.
- Gate mode takes only the default scope. If `git status --porcelain` is not empty, stop with: "Commit or discard your
  changes first: the gate reviews what will be pushed." Do not stash.
- **The bar** (which severities must change before the merge) is not this skill's: in a flow the step after it holds
  the report to it (`factory:review-bar`, its input `fix`). Report every finding at its severity.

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

Otherwise review incrementally: read the earlier `review.json` (in the folder `previous.md` names), the patch
`changes.md`'s command shows, and, when your input `author` is given, the author's account of the change (the build's
`build.md`): it answers the earlier findings, each fixed or with why it stands. Choose the lenses as in section 3, and
run again only a lens that was not in the earlier report, that had a finding, or whose area the patch or the person's
words touch (its skill's description says what it judges), or when the patch changes a `CLAUDE.md` or a file of the
project's rules or SDLC folder; when unsure, run it. Carry every other lens forward: it had no finding, and it stands
as the earlier report has it. Say which lenses run and which are carried forward, each with why, and add to each
prompt of section 5:

> This is a re-review. Since the last review the change moved as `<the command changes.md gives>` shows, and the person
> said: <their words, or "nothing">. Your earlier findings: <the lens's findings from the earlier report>. The author
> answered them: <the author's words on those findings, or "nothing">. Say for each whether the change resolves it or
> the author's reason holds; report again, at its severity, each that neither does. Then review what moved, and report
> on an untouched part only what the move breaks.

The author's account goes to a lens only here, beside its own earlier findings: a first review never sees it.

When `changes.md` says nothing in the work changed and `feedback.md` holds neither the person's words nor a pointer to
their comments, no lens runs: every lens is carried forward with its findings as they stood.

In both, the person's reasons are a lesson for the bar: record each as the `principles` practice's habit says
(`factory practices show principles`, "The habit"), so a reason given twice is filed or raised as a `The bar:` task.

## 3. Choose the lenses

Run `factory lenses --changed --base BASE_BRANCH --json`. It lists the lenses that apply to the diff, in order, each
with why, and those skipped, each with why. Keep the lenses whose mode includes `code`; keep their order. Record both
lists with their reasons: the report states them.

If the answer says it is incomplete (the diff could not be computed, or any note says so), run **every** lens of the
mode, and say in the report that it was incomplete and why (`complete`: false). Never skip a lens silently.

## 4. Context for each lens

The CLAUDE.md list is the root `CLAUDE.md` plus every `CLAUDE.md` in a directory that holds a changed file or in any
ancestor of one. A lens reads its own skill for the rest.

## 5. Run the lenses

Launch the chosen lenses in the listed order with the subagent tool, each a general-purpose subagent. **Never a fork**:
a fork inherits this conversation. Launch at most `at_once` lenses in one message (the `at_once` of
`factory lenses --changed --json`: the project's `[review] lenses_at_once`, else every lens it chose), and the next
ones once those report. Run each in the foreground and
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
as not reported, with why, in the report. A silent lens is not a clean one: in a flow the step has not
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
3. Keep each lens's `Looked at:` for the report.

Nobody drops, merges away or downgrades a finding they disagree with: the author answers it, and the lens that
raised it judges the answer at the next review.

## 7a. Interactive mode

Present the findings by severity, each as `[lens] place: finding. Fix: ...`, and the lenses that ran and were skipped
with reasons. If nothing is blocking, say so in one line. Ask whether to fix now, fix later or go on as is. Apply the
requested fixes, then run the tests that cover each fix, by name. The full suite is CI's, never yours, here or in
a subagent.

## 7b. Gate mode: report, and change nothing

The gate is a judgment of the head it read, so it changes nothing: no edit, no commit, no test run. What is at the bar
goes back to the build through the flow (the step after you), and the next review reads the build's answer (section 2b).
Do not run `factory task new` either: what is left below the bar is filed by the flow, outside your box; a `The bar:`
task (section 2b) is kept in `tasks.json` beside the report, and the flow files it too.

**The report** is the step's whole result: save it as `review.json` in the folder your prompt names for kept files
("Save any file worth keeping ... in <folder>"), outside a flow in `<OUT>/review.json`. One entry per lens chosen in
section 3, run or carried forward, and one per consolidated finding of section 6:

```json
{
  "head": "<head.txt>", "base": "<base.txt>", "review": "full | incremental", "why": "<the reason>",
  "complete": true, "summary": "<what it changes, two or three sentences, as the reviewers understood it>",
  "lenses": [
    {"name": "code", "reported": true, "attempt": 2, "looked_at": "<its Looked at>"},
    {"name": "architect", "reported": true, "attempt": 1, "carried": true},
    {"name": "designer", "reported": false, "why": "<why it gave no report>"}
  ],
  "skipped": [{"name": "workflows", "why": "<why factory lenses skipped it>"}],
  "findings": [
    {"lenses": ["code", "architect"], "severity": "major", "place": "<path or section>", "finding": "<what is wrong>",
     "fix": "<what to do>"}
  ]
}
```

`severity` is `blocking`, `major` or `minor`; `complete` is false when the lens list was incomplete (section 3). A lens
carried forward keeps its findings as the earlier report had them, so the latest report holds every lens. In a flow
the step's check, `factory lenses --check-report review.json`, fails while a lens it chose, or one a finding names, is
not `reported`, and sends you back to run it.

The `## Review gate` block the pull request carries is rendered from the report by the factory (`factory lenses
--render review.json`; in a flow, the bar step), never written by hand: a project's `[merge] review_block` or
`review_check` may name it. Outside a flow, print it with that command and put it in the pull request's body.

## When nobody can answer

In an unattended run (`FACTORY_RUN` is set) and always in gate mode, never ask. A decision you would put to a person
(whether a lens applies, a finding's severity) is made by your own best judgment and written in the report with its
reason. Whether a finding at the bar may stand is the person's, at the merge question. Interactive runs
may ask, as steps 1 and 7a say.

## Result

Gate mode: the path of `review.json` and one line per lens with its verdict. Interactive: the presented findings, and
how to put the block in the pull request body (`factory lenses --render`).

Boundaries: never edit the project's rules (its skills folders, `.factory.toml`, the SDLC folder `.factory/`). Lenses
never edit anything, and neither does gate mode; only interactive mode, on request, fixes code.

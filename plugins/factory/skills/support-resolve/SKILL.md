---
name: support-resolve
description: Use when a support flow resolves a merge.
disable-model-invocation: true
metadata:
  department: upkeep
---

# Resolve a merge's conflicts

The factory is merging the default branch into a pull request's branch. The merge is open in this worktree, with
conflicts in it. You finish the resolution; the factory checks it, commits it and pushes it.

## 1. See both sides

- `git status` lists the files in conflict. When there are none and the prompt says a check failed, mend what the
  merge broke there, and only that.
- For each file, read what each side changed and why: `git log --merge -p -- FILE`, the branch's own commits and the
  default branch's.

## 2. Resolve

- Keep what both sides meant. Take one side whole only when it holds everything the other one wanted.
- Change nothing the merge does not need: no tidying, no new behaviour.
- A generated file (a lock file, a snapshot) is made again by its tool, never joined by hand.
- Leave no conflict marker. Run no tests: the next step runs the project's checks on the merge and sends a failure
  back to you with its output.

## 3. When you must not

Stop and return the step's result as blocked, naming the file and why as your question, when:

- the two sides want different behaviour and keeping both is not possible: that choice is a person's;
- the conflict is in a file you may not write.

Leave what you could not resolve as it is. Do not commit, push, abort the merge or change the pull request.

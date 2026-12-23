# Review: #519 — Upgrade and efficiency runs can't file their tasks from the agent sandbox

**Design:** [design.md](design.md)

## What This Does

Lets the upgrade and efficiency runs file their tasks, which today fail silently inside the agent's sandbox.

- The agent writes the tasks it wants into a `tasks.md` file instead of filing them.
- A new flow step, run outside the sandbox, files each one once, the way the review gate's leftovers are filed since #518.
- If filing fails, the run stops and names the file that keeps the tasks.

## New Files

- `plugins/factory/sdlc/blocks/task-file.toml`
  The script block for the new step; nothing existing files many tasks from a kept file.

## Behaviour Changes

- The upgrade and efficiency flows each gain a `file-tasks` step right after their agent step.
- A task whose title is already open is skipped, so weekly runs do not pile up duplicates.
- The skills no longer tell the agent to run the task commands.

## Open Questions

- All tasks' creation events: only the last may be delivered today; recommended fix is to deliver them all.

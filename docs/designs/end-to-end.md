# Design: the main workflow end to end, first on FamilyOffice (milestone M1, F-60)

The first time the factory does what the vision promises. The principal says an idea in any window: a chat with
Claude Code, Telegram, or the Desk. The factory then shapes it, designs, builds, reviews and lands it, ships it to
FamilyOffice's production, and reports back. The principal only answers the questions that are theirs, in whichever
window they're in. Everything here is generic; FamilyOffice is the first project to run it.

## The picture

The principal is the client of the construction company. They phone in a request, the company runs the job, and
the client is asked only at the moments a client decides. They can phone in (chat here), text (Telegram) or walk
into the office (the Desk). Whichever way they reply, it's one conversation, not three.

## 1. The experience

| # | What happens | Who acts | Where the principal sees it |
|---|---|---|---|
| 1 | "FamilyOffice: the Costs page should compare last month" | the principal, in any window | — |
| 2 | Recorded verbatim as an idea in FamilyOffice's task system | intake | "Got it: idea 2.61" |
| 3 | Shaped: the product agent reads the repo and asks the few questions only the principal can answer, then proposes a split into small tasks | product agent (engine) | **asks**: the questions, then "approve the split?" |
| 4 | Each task, when ready: designed (FamilyOffice's own design and review skills) | architect and review lenses | **asks** only when the design is large |
| 5 | Built in a fresh worktree; FamilyOffice's `make ci` passes | implementer | progress line |
| 6 | PR opened; CI and the `factory / gate` check pass | lander | progress line with the PR link |
| 7 | Merged by the gate | the tower's gate | **asks** until trusted (D-7) |
| 8 | Released to production by FamilyOffice's own deploy (D-15) | Release process | **asks** every time (the production checkpoint) |
| 9 | Reported: what shipped, the release note, the PRs | docs step | one line, "shipped", with links |

So the principal touches it 3 to 5 times, each a decision with options and a recommendation, and nothing else.

## 2. One inbox, three windows

**The inbox** is the one owner of everything that waits on the principal: ideas recorded, questions, approvals,
incidents, and "shipped" lines. It is the decisions module (F-13) installed in the engine, built to the module
contract (designs/modules.md). Each item has:
- an id and its project;
- what is asked, the options, a recommendation and its reason;
- links: the task, the PR, the run;
- the process run waiting on it.

**Rules every window follows:**
- **The first answer wins.** Any window can answer. The others show "answered on Telegram, 10:42: approve". An item
  is never answered twice: the answer continues the waiting run once, keyed by the item's id.
- **A run never holds a window open.** A process that reaches a human step saves its place and ends. The answer
  starts it again where it stopped (designs/sdlc.md section 5).
- **Same words everywhere.** The windows differ only in shape. Every state is a word and a symbol, never colour
  alone.
- **No secrets in any window.** Items carry IDs and links, never `.env` values or tokens.

**The windows** are bindings of the channels port (D-17), so another window later (email, a phone app) is one more
binding:

| Window | How it feels | Built from |
|---|---|---|
| **Chat here (Claude Code)** | plain words: "build X in FamilyOffice", "what's waiting for me?", "approve the split". Questions appear as choices in the session | the `/factory:inbox` skill on the `factory inbox` CLI (`idea`, `list`, `show`, `answer`, `status`), which goes through the engine's ops layer like the Desk does |
| **Telegram** | one item at a time, phone-sized, numbered options or buttons, "list", "skip", "status" | the format and habits of the tower's needs-you queue, kept as they are (`home/skills/fleet/references/telegram.md`); who owns the bot is D-20 |
| **The Desk** | an Inbox page: items with options as buttons, each idea's progress as a timeline of stages with PR links | server-rendered forms like the rest of the Desk; whether the Desk may carry this is D-19 |

## 3. What runs where

| Piece | Runs | Side (D-15) |
|---|---|---|
| Inbox, intake, process runs, agents in worktrees | the factory engine on the home Mac | development |
| FamilyOffice's rulebook (`.factory/processes/*.json`, `gates.json`) | read from FamilyOffice's default branch | development |
| FamilyOffice's design, build and review skills | agents in worktrees, as FamilyOffice's own blocks (`repo:design-task` …) until F-11 makes them generic | development |
| CI and the gate | GitHub, the tower's gate | development |
| The deploy | FamilyOffice's own deployer, on its production stack | production: FamilyOffice's |

## 4. What has to exist, in order

The critical path, each step landing on its own, each the base for the next (rule 1):

| Step | What | Task | Today |
|---|---|---|---|
| 0 | **Clean base.** Open PRs merged; the run state moves out of `/.factory/` so the rulebook is visible to git; the upgrade team's first run by hand on FamilyOffice, which proves engine → agent → PR on this project | F-26, F-01 | blocker known; upgrade team paused, spend off |
| 1 | **The engine runs processes:** the factory step types (Agent, Script, You decide), long waits that end and resume, and the engine built from the runtime's kit | F-26 step 1b, F-51 | mostly built: FlowWorkflow runs all three kinds, waits and resumes; F-51 left |
| 2 | **The inbox and the chat window:** the decisions module in the engine, `factory inbox`, `/factory:inbox` | F-13, F-43 | the tower's needs-you queue exists in its own notes |
| 3 | **FamilyOffice's rulebook:** its Feature delivery process from its own skills, its gates, `[sdlc]` | F-26 step 5 | its pipeline skills exist, run by hand |
| 4 | **Intake and shaping:** idea → recorded → questions → split into tasks; `task.ready` | F-10 | not built |
| 5 | **Events and the gate:** the engine's GitHub and task reader, PR checks, `factory / gate`, the tower merging by the project's gates | F-26 step 3, F-02 | the tower merges by its own rules |
| 6 | **Release:** the Release process with the production checkpoint, FamilyOffice's deploy as its `[deploy]` command, `release.published`, the "shipped" line | F-19, F-36 (notes) | FamilyOffice's deployer ships every merge to main |
| 7 | **The other windows:** Telegram on the inbox (D-20) and the Desk's Inbox page (D-19) | F-13 | the tower's Telegram works for the fleet today |

Running it costs agent time: the spend switch is on while M1 runs, and the budgets come from F-33.

## 5. Decisions this needs

| ID | Question | Recommendation |
|---|---|---|
| D-19 | **May the Desk carry an Inbox?** D-13 keeps day-to-day work off the Desk, and this asks for a UI | Yes, narrowly. The Desk gets one Inbox page: ideas in, decisions out, each idea's progress. Task boards, code review and agent terminals stay in GitHub, the editor and Orca. D-13 is otherwise unchanged |
| D-20 | **Who owns the Telegram bot?** Today the tower session owns it, so answers arrive only while the tower runs | The engine owns it: always on, long polling (no inbound connection), and it answers inbox items directly from the numbered options. Free text and "do X" go to a Claude session (the tower) as today, which reads the same inbox |
| D-21 | **Merge vs release on FamilyOffice.** Its deployer ships every merge to main within 5 minutes, so a production checkpoint after the merge can't stop anything | Decided 2026-12-06 as configurable CD: each environment's `gate` in `[deploy]` (auto or ask), shipped by the factory's delivery control; the deployer acts on the deployments it is sent (designs/deployments.md §4) |

## Done when

- An idea typed on Telegram for FamilyOffice ends as a change running in FamilyOffice's production.
- The principal answers its 3 to 5 items across at least two windows and types no command in a terminal.
- Each item appears in every window and is answered once.
- The run survives a restart of the engine mid-way.
- The "shipped" line links the release note and the PRs.

## Out of scope

- Many tasks in parallel (F-12), beyond running the split's tasks one after another.
- Generic stage agents (F-11). FamilyOffice's own skills run as its blocks.
- Marketing (F-37), docs drift (F-36), and other projects.

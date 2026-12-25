# CLAUDE.md

Solo: the system that turns the principal's ideas into shipped code, in every repo and on every
laptop. Direction and the big picture (the company, the houses, who runs what): docs/VISION.md; work: docs/BACKLOG.md. Projects consume it: code, skills, hooks and checks
never name a project's domain, paths or people (docs may cite a consumer as an example).

## Rules

1. **Foundation first, no technical debt.** Build the right base before what stands on it, the way it is meant
   to end up: no stopgap, no "for now" version; the generic interface and its contract tests before the first
   implementation; each layer keeps its duty. These are the engineering rules every system the factory builds
   follows: `plugins/factory/rules/engineering.md` (`factory rules`).
2. **Portable.** What differs between macOS and Linux lives only in `plugins/factory/sfactory/hostos.py`
   (`factory os check`, engineering rules §5). Python 3.15 (`.python-version`: the one version we support, test and require at install) standard library only (`runtime/` and `engine/` are the exceptions: Temporal code with its own dependencies and CI job); POSIX `sh` for scripts; no absolute home paths (use `~` or
   resolve from the script). Everything must run on a fresh laptop after `install.sh` and in GitHub Actions.
3. **Generic.** A project-specific rule belongs in that project's `.skillcheck.toml` or skills, not in a check here.
   Every check is configurable (severity override, budgets) and has a test in `tests/`.
4. **One owner per fact.** Skills here point at docs and code; they don't restate them. Rule sources live in
   `plugins/factory/skills/skills-review/references/rules.md`; `checks.RULES` is the code-side list — keep them in step.
5. **Silent when healthy.** Hooks print nothing unless something is wrong, never fail a session, and stay under 1 s.
6. **Red-green safe.** No red-vs-green as the only signal in any output (the user is red-green colour-deficient).
7. **No AI attribution** in commits, PRs or files.
8. **Land through a PR**; CI (`.github/workflows/ci.yml`) must be green.
9. **Every change is a flow run in Temporal.** A face never changes state itself: the service checks and previews,
   then starts the flow bound to the action; reads come from projections flows keep current. The business logic is
   in the flows departments write; code supplies the parts (engineering rules §4).
10. **No magic values.** Behaviour follows state and events. For a value that decides behaviour, try in order: state,
   status or event; a probe that asks the system; a value derived from facts it holds; only then a chosen value, with
   a written reason why none of those works. Settings too: never a default guess, a tuned guess or the same value
   twice; how many run at once is always a setting with a derived default; tests never sleep (engineering rules §6).
11. **Code over agent.** Whatever code can decide or do from state and typed outputs is code, never an agent's work:
   agents are for judgment (designing, writing code, review findings, prose that needs understanding). In flows too, a
   step code can do is a script step or a before/after action, never an agent step (engineering rules §7).
12. **Seen, measured and changed in every face.** Everything the system has (settings and configs, concurrency
   counts, flows, steps and their routes, blocks, rules and practices, limits, causes and the retry record, measures,
   schedules, places and holds) is shown, measured where it is a number, and changed in the Desk, the API and the CLI
   alike, through the one table of reads and actions (`engine/api.py`) and the one service behind it; no face has
   logic or a capability of its own. What must not change from a face says why, and is still shown. Every declared
   setting is held to it by `engine/tests/test_every_face.py` (engineering rules §8).

## Check before you push

The same for work by hand and inside a flow's agent step: the tests that cover what you changed, by name, and the
quick self-checks. CI (`.github/workflows/ci.yml`) is the one full test run: never run a whole suite on the machine.

```sh
python3 -m unittest tests.test_x tests.test_y     # the tests you name; `factory verify --list` says which suites your paths select
PYTHONPATH=plugins/factory python3 -m skillcheck . --strict
PYTHONPATH=plugins/factory python3 -m sfactory os check
PYTHONPATH=plugins/factory python3 -m sfactory sdlc check   # a flow or a block changed
claude plugin validate --strict . && claude plugin validate --strict plugins/factory
# a skill, flow or block changed: its eval cases with a real agent (paid, never in CI; the `evals` tier's command,
#   plugins/factory/evals/README.md), on the engine's machine or here
# runtime/ or engine/ (a virtualenv with: pip install -r engine/requirements.lock -e runtime -e engine mypy):
#   (cd runtime && python -m unittest tests.test_x)    (cd engine && python -m unittest tests.test_x)
#   engine code changed: (cd engine && python -m mypy engine)
```

## Adding

- **A runtime module or a framework binding:** the shape in `docs/designs/modules.md` (framework-free core, ports,
  bindings with their conformance suite); the factory supplies it, the product runs it (D-15).
- **A setting a face saves:** a kind in `plugins/factory/sfactory/settingskinds.py`, saved by the `settings.change` action (`docs/factory-sdlc.md`, "A settings change is a flow run"),
  and named on the read that shows it and the action that changes it (`settings=` in `engine/api.py`; rule 12).
- **A check:** a `RULES` entry + method in `plugins/factory/skillcheck/checks.py`, a test in `tests/test_skillcheck.py`,
  a row in the rules reference with its source.
- **A skill for every repo:** `plugins/factory/skills/<name>/SKILL.md` (invoked as `/factory:<name>`).
- **A user skill that must keep a bare `/name` or fixed paths:** `home/skills/<name>/` (install.sh links it).
- **A Desk page or a UI part:** from `plugins/factory/sfactory/ui/`, as `docs/designs/design-system.md` says; a new component gets a sample on `/design`.
- **A CLI:** `home/bin/<name>` (POSIX sh, resolves the repo from its own real path).

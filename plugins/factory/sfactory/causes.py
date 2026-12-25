"""The run log's own causes of a failed step (`runlog.StepRow.cause`), apart from the run store so `sdlc` can refuse
them as a block's outcome words without loading it. Standard library only, no I/O.

Every failed step records its class where it fails, never read from its words afterwards: `world` (the sandbox, a
network, an agent that crashed, a test server: not the change), `budget` (it ran past its time budget and a person said
stop), `contract` (the agent returned no result, or was refused commands it needed) or `change` (the change itself: a check, a test, a missing file). A
script step may record instead a word its block reports (its `outcomes`, routed by its `exits`): that is the change's.
`class_of` is the one reading of a cause as a class; `stopped` reads an exit code that says a signal from outside ended
the command (a shutdown, a restart, a stop), which is the world's."""

import signal

WORLD = "world"  # a failure class: the world failed (a sandbox, a network, an agent crash, a test server), not the change
BUDGET = "budget"  # a failure class: the step ran past its time budget, and a person said stop
CONTRACT = "contract"  # a failure class: the agent returned no result (agentresult.Answer), asked once more; or it was
# refused commands it needed (`[agent] on_denied = "fail"`): the step's setup, which a person changes
CHANGE = "change"  # a failure class: the change itself failed (a check, a test, its own work)
CLASSES = (WORLD, BUDGET, CONTRACT, CHANGE)
MEANS = {WORLD: "the world failed (a sandbox, a network, an agent that crashed, a test server), not the change: the "
                "same step runs again, once for each cause",
         BUDGET: "the step ran past its time budget, and a person said stop",
         CONTRACT: "the agent returned no result, or was refused commands it needed: the step's setup, which a person "
                   "changes",
         CHANGE: "the change itself failed (a check, a test, its own work): the step's on_fail or exits decide"}

ENGINE = "engine"  # a step failure cause, of the world's class: the engine failed while the step was open
RESUMED = "resumed"  # a step cause's mark: it ended interrupted or failed and a person resumed the run: it runs again.
# The class it failed with stays after the mark ("resumed:change", `resume`), so the ruler still reads it.

# A step that ends with it says the world kept it from its work, not the change: the catalog's reader gives it to every
# script step as its `transient_exits` (sdlc.load_catalog), and merge and look end with it.
TEMPFAIL = 75  # source: sysexits.h, EX_TEMPFAIL ("temporary failure, indicating something that is not really an error")

# The end the factory gives a command it stopped at its time limit, told apart from every code a command ends with: an
# exit status is 0 to 255, and a command a signal ended is minus the signal's number, so it is below minus every
# signal's (the runner's own ends follow it down).
TIMED_OUT = -signal.NSIG - 1


def said(code: int) -> str:
    """How a command ended, in words: `timed out` when the factory stopped it at its limit, else `exit N`."""
    return "timed out" if code == TIMED_OUT else f"exit {code}"


_WORLD_ROWS = (ENGINE, "transient")  # "transient": the world's class in rows written before it had its name


# how the world stops a command from outside: a closed terminal, an interrupt, a kill, a shutdown or a restart. A
# signal the command raises itself (a crash: SIGSEGV, SIGABRT) is the change's.
STOPPING = frozenset({signal.SIGHUP, signal.SIGINT, signal.SIGKILL, signal.SIGTERM})


def stopped(code: int) -> bool:
    """An exit code that says a signal from outside ended the command: negative, as Python reports a process a signal
    ended, or 128 plus the signal's number, as a shell reports its child's. Not the change's failure: the world's."""
    number = -code if code < 0 else code - 128 if code > 128 else 0  # source: POSIX sh, 2.8.2: a command a signal
    # ended exits with 128 plus the signal's number
    return number in STOPPING


def resume(cause: str) -> str:
    """A step's cause once a person resumed the run it ended: marked `RESUMED`, the class it failed with kept."""
    return cause if resumed(cause) else f"{RESUMED}:{cause}" if cause else RESUMED


def resumed(cause: str) -> bool:
    """A person resumed the run this step ended: it runs again, and nothing it said sends work back or counts a try."""
    return cause == RESUMED or cause.startswith(f"{RESUMED}:")


def class_of(cause: str) -> str:
    """The class of a failed step's cause, also after a person resumed its run (`resume`); "" when its row recorded
    none (a row written before every failure had a class, or a resume before the class was kept beside its mark)."""
    if resumed(cause):
        cause = cause.partition(":")[2]
    if cause in CLASSES:
        return cause
    if cause in _WORLD_ROWS:
        return WORLD
    return "" if cause in ("", RESUMED) else CHANGE  # any other word is one a block reports about the change

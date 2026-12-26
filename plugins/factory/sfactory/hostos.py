"""The one place the factory knows which OS it runs on (CLAUDE.md, Portable). Everything that differs between
operating systems is here, once per OS, behind one interface; every other module asks this one and never names an
OS, its tools or its paths. `factory os check` fails CI when one does (sfactory/oscheck.py, `[os]` in .factory.toml).

- Services: a long-running job kept up by this machine's own service manager (`ServiceManager`: launchd on macOS,
  systemd user units on Linux), written, started, stopped, found and read back the same way on each.
- Running a command detached, so it outlives whoever started it (a service restarting itself).
- Keeping the machine awake while a process runs (from a dark wake too), and saying when it can't; this machine's own
  record of its last sleep; this machine's system and memory; a desktop notification;
  opening a file or a link; running a command in a new terminal window; finding a tool an app installed where the shell's PATH does not look.

A new OS is one more entry in each table here (`MANAGERS`, `BOOT_TIMES`, `EXIT_WATCHES`, `KEEP_AWAKE`, `WAKE_UP`, `SLEEPS_ANYWAY`, `SLEEP_RECORD`, `AWAKE_WRAPPERS`, `NOTIFIERS`, `MEMORY`, `OPENERS`, `TERMINALS`, `TOOL_DIRS`, `BROWSERS`), with its contract
test in tests/test_hostos.py; nothing else changes.
"""

from __future__ import annotations

import os
import platform
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Protocol

PLATFORM = sys.platform  # the one read of it

Runner = Callable[[list[str]], tuple[int, str]]  # argv -> (exit code, its output's last words)


def _home() -> Path:
    """Where a user's service files go from (tests point it at a temp dir)."""
    return Path.home()


def _bound() -> float:
    """How long an OS query may go unanswered before it is taken as gone: the one liveness bound
    (runner.liveness_bound, engine.toml `heartbeat_timeout_seconds`)."""
    from . import runner

    return runner.liveness_bound()


def run_here(argv: list[str]) -> tuple[int, str]:
    """A Runner on this machine: never raises; a missing program reads as exit 127, one unanswered for the liveness
    bound as gone."""
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=_bound())
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, str(exc)
    return proc.returncode, (proc.stderr or proc.stdout or "").strip()[-300:]


# ---- services -------------------------------------------------------------------------------------------------------

class Restart(Enum):
    ALWAYS = "always"  # brought back whenever it stops
    ON_FAILURE = "on-failure"  # brought back only when it fails


@dataclass(frozen=True)
class Service:
    """A long-running job, in words no service manager owns."""

    label: str  # its name in the service manager, e.g. com.solo.engine.desk
    description: str
    argv: list[str]
    cwd: Path
    log: Path  # stdout and stderr, appended
    env: dict[str, str] = field(default_factory=dict)
    restart: Restart = Restart.ALWAYS  # brought back at the manager's own pace, which throttles a crash loop
    stop_timeout: int | None = None  # seconds it gets to stop before it is killed (None: the manager's default)
    stop_main_only: bool = False  # the stop signal reaches the main process alone, which stops its children itself
    background: bool = False  # a low-priority helper the OS may throttle


class ServiceManager(Protocol):
    """One OS's service manager. Files are written under `folder(home)`; a Runner runs its commands."""

    name: str
    suffixes: tuple[str, ...]  # its files' suffixes (a label's files are <label><suffix>)

    def folder(self, home: Path) -> Path: ...

    def render(self, svc: Service) -> dict[str, bytes]: ...  # file name -> content

    def start(self, label: str, folder: Path, run: Runner, restart: bool = True) -> str: ...
    # "" when up, else why; restart=False leaves one already running alone where the manager can tell

    def stop_commands(self, label: str, suffix: str) -> list[list[str]]: ...  # stop the job of one of its files

    def after_stop(self) -> list[list[str]]: ...  # once, after one or more were stopped

    def running(self, label: str, run: Runner) -> bool: ...

    def env(self, label: str, folder: Path) -> dict[str, str]: ...  # what an installed one runs with ({}: unread)

    def keep_after_logout(self, run: Runner) -> str: ...  # "" when its services outlive the login, else what to do

    def detached(self, name: str, argv: list[str], cwd: Path, log: Path, env: dict[str, str],
                 run: Runner) -> str | None: ...  # how, in words; None: run it in a session of its own

    def main_pid(self, unit: str, run: Runner) -> int: ...  # the process of a unit `detached` started; 0: none runs


# An answer asked again at this pace is never noticed late by whoever waits on it.
# source: Nielsen, Usability Engineering (1993), ch. 5: 0.1 s is the limit for a reaction to feel instantaneous
PACE = 0.1


def until(deadline: float | None, done: Callable[[], bool], clock: Callable[[], float] = time.monotonic,
          sleep: Callable[[float], None] = time.sleep) -> bool:
    """Ask `done` until it says yes or `deadline` (`clock`'s; None: none) passes: whether it said yes. For an answer
    no event gives (a service manager's, Temporal's registering a worker, an app starting to listen on its port): looks
    again at PACE, the one pace of those asynchronous answers."""
    while not done():
        if deadline is not None and clock() >= deadline:
            return False
        sleep(PACE)
    return True


def _domain() -> str:
    return f"gui/{os.getuid()}"


class Launchd:
    """macOS: a user LaunchAgent per service."""

    name = "launchd"
    suffixes = (".plist",)
    # source: launchctl(1), "Bootstrap failed: 5: Input/output error": launchd is still tearing the old job down
    tearing_down = 5

    def folder(self, home: Path) -> Path:
        return home / "Library" / "LaunchAgents"

    def render(self, svc: Service) -> dict[str, bytes]:
        spec: dict = {
            "Label": svc.label, "ProgramArguments": list(svc.argv), "WorkingDirectory": str(svc.cwd),
            # launchd starts with a bare PATH: the service gets the installing shell's
            "EnvironmentVariables": dict(svc.env), "RunAtLoad": True,
            "KeepAlive": True if svc.restart is Restart.ALWAYS else {"SuccessfulExit": False},
            # Background would throttle the agents and test suites a worker starts
            "ProcessType": "Background" if svc.background else "Standard",
            "StandardOutPath": str(svc.log), "StandardErrorPath": str(svc.log),
        }  # fmt: skip
        if svc.stop_timeout is not None:
            spec["ExitTimeOut"] = svc.stop_timeout
        return {f"{svc.label}.plist": plistlib.dumps(spec)}

    def start(self, label: str, folder: Path, run: Runner, restart: bool = True) -> str:
        """Boot the job out, wait until launchd no longer has it, then bootstrap it. bootout returns before the job is
        gone, and launchd answers a bootstrap meanwhile that it is still tearing it down (`tearing_down`): that
        answer, and only it, is waited out. No time of ours bounds either: the job's own ExitTimeOut is launchd's
        bound on its stop."""
        run(["launchctl", "bootout", f"{_domain()}/{label}"])
        until(None, lambda: not self.running(label, run))
        said: list[tuple[int, str]] = []

        def started() -> bool:
            said.append(run(["launchctl", "bootstrap", _domain(), str(folder / f"{label}.plist")]))
            return said[-1][0] != self.tearing_down  # it took, or it failed for another reason: no use waiting
        until(None, started)
        code, out = said[-1]
        if code == 0:
            return ""
        error = out.splitlines()[-1] if out else f"exit {code}"
        return f"launchd could not start {label} ({error})"

    def stop_commands(self, label: str, suffix: str) -> list[list[str]]:
        return [["launchctl", "bootout", f"{_domain()}/{label}"]]

    def after_stop(self) -> list[list[str]]:
        return []

    def running(self, label: str, run: Runner) -> bool:
        return run(["launchctl", "print", f"{_domain()}/{label}"])[0] == 0

    def env(self, label: str, folder: Path) -> dict[str, str]:
        try:
            env = plistlib.loads((folder / f"{label}.plist").read_bytes()).get("EnvironmentVariables", {})
        except (OSError, ValueError, plistlib.InvalidFileException):
            return {}
        return {str(k): str(v) for k, v in env.items()}

    def keep_after_logout(self, run: Runner) -> str:
        return ""  # a LaunchAgent runs while its user is logged in; the factory's machines stay logged in

    def detached(self, name: str, argv: list[str], cwd: Path, log: Path, env: dict[str, str],
                 run: Runner) -> str | None:
        return None  # a session of its own is outside the process group launchd stops with a job

    def main_pid(self, unit: str, run: Runner) -> int:
        return 0  # it starts no unit of its own (`detached`)


def _sd_quote(value: str) -> str:
    """A systemd unit value: double-quoted, with backslash, quote and % escaped."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


class Systemd:
    """Linux: a systemd user unit per service, kept running after logout by lingering."""

    name = "systemd"
    suffixes = (".service", ".timer")

    def folder(self, home: Path) -> Path:
        return home / ".config" / "systemd" / "user"

    def render(self, svc: Service) -> dict[str, bytes]:
        env = " ".join(_sd_quote(f"{k}={v}") for k, v in svc.env.items())
        log = str(svc.log).replace("%", "%%")
        policy = f"Restart={svc.restart.value}\n"
        if svc.stop_main_only:  # the stop signal to the main process alone; what is left after the timeout is killed
            policy = "KillMode=mixed\n" + policy
        if svc.stop_timeout is not None:
            policy += f"TimeoutStopSec={svc.stop_timeout}\n"
        unit = (
            f"[Unit]\nDescription={svc.description}\n\n[Service]\n"
            f"WorkingDirectory={_sd_quote(str(svc.cwd))}\n" + (f"Environment={env}\n" if env else "")
            + f"ExecStart={' '.join(_sd_quote(a) for a in svc.argv)}\n{policy}"
            f"StandardOutput=append:{log}\nStandardError=append:{log}\n\n[Install]\nWantedBy=default.target\n"
        )
        return {f"{svc.label}.service": unit.encode()}

    def start(self, label: str, folder: Path, run: Runner, restart: bool = True) -> str:
        last = ["restart", f"{label}.service"] if restart else ["start", f"{label}.service"]  # start: a running one stays
        for step in (["daemon-reload"], ["enable", f"{label}.service"], last):
            code, said = run(["systemctl", "--user", *step])
            if code:
                return f"systemctl {step[0]} failed ({said or f'exit {code}'})"
        return ""

    def stop_commands(self, label: str, suffix: str) -> list[list[str]]:
        return [["systemctl", "--user", "disable", "--now", f"{label}{suffix}"]]

    def after_stop(self) -> list[list[str]]:
        return [["systemctl", "--user", "daemon-reload"]]

    def running(self, label: str, run: Runner) -> bool:
        return run(["systemctl", "--user", "is-active", "--quiet", f"{label}.service"])[0] == 0

    def env(self, label: str, folder: Path) -> dict[str, str]:
        try:
            for line in (folder / f"{label}.service").read_text().splitlines():
                if line.startswith("Environment="):
                    pairs = shlex.split(line.removeprefix("Environment=").replace("%%", "%"))
                    return dict(p.partition("=")[::2] for p in pairs)
        except (OSError, ValueError):
            pass
        return {}

    def keep_after_logout(self, run: Runner) -> str:
        code, _ = run(["sh", "-c", 'loginctl show-user "$USER" -p Linger | grep -q =yes || loginctl enable-linger'])
        return "" if code == 0 else "run `sudo loginctl enable-linger $USER` so the services keep running after logout"

    def detached(self, name: str, argv: list[str], cwd: Path, log: Path, env: dict[str, str],
                 run: Runner) -> str | None:
        """A transient user unit of its own, outside the starter's control group, so stopping the starter's unit
        (KillMode=mixed) never reaches it."""
        target = str(log).replace("%", "%%")
        code, said = run(["systemd-run", "--user", f"--unit={name}", "--collect", "--quiet",
                          f"--working-directory={cwd}", "-p", f"StandardOutput=append:{target}",
                          "-p", f"StandardError=append:{target}", *[f"--setenv={k}={v}" for k, v in env.items()],
                          "--", *argv])  # fmt: skip
        if code:
            raise RuntimeError(f"systemd-run failed: {said}")
        return f"systemd unit {name}"

    def main_pid(self, unit: str, run: Runner) -> int:
        code, said = run(["systemctl", "--user", "show", "-p", "MainPID", "--value", f"{unit}.service"])
        return int(said.strip()) if code == 0 and said.strip().isdigit() else 0


MANAGERS: dict[str, ServiceManager] = {"darwin": Launchd(), "linux": Systemd()}
_NEEDS = {"launchd": "launchctl", "systemd": "systemctl"}


def manager() -> ServiceManager | None:
    """This OS's service manager; None where it has none the factory knows, or it is not installed."""
    found = MANAGERS.get(PLATFORM)
    return found if found is not None and shutil.which(_NEEDS[found.name]) else None


def install(svc: Service, run: Runner = run_here, *, home: Path | None = None,
            unchanged_ok: bool = False, restart: bool = True) -> str | None:
    """Write `svc`'s files and (re)start it. Returns how it runs, in words; None when `unchanged_ok` and it already
    runs exactly this. `restart=False`: one already running is left running where the manager can tell (a worker
    holding runs). Raises RuntimeError with the reason when it could not start."""
    sm = manager()
    if sm is None:
        raise RuntimeError(f"no service manager the factory knows on {PLATFORM}; run it yourself: "
                           + " ".join(svc.argv))
    folder = sm.folder(home or _home())
    files = sm.render(svc)
    if unchanged_ok and all((folder / n).is_file() and (folder / n).read_bytes() == c for n, c in files.items()) \
            and sm.running(svc.label, run):
        return None
    svc.log.parent.mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (folder / name).write_bytes(content)
    error = sm.start(svc.label, folder, run, restart)
    if error:
        raise RuntimeError(error)
    lingering = sm.keep_after_logout(run)
    if lingering:
        print(f"factory: {lingering}", file=sys.stderr)
    return f"{sm.name} {svc.label}"


def remove(label: str, run: Runner = run_here, *, home: Path | None = None) -> str:
    """Stop `label` and delete its files; what was done, in words."""
    sm = manager()
    if sm is None:
        return "no service manager here"
    folder = sm.folder(home or _home())
    for i, suffix in enumerate(sm.suffixes):
        if i == 0 or (folder / f"{label}{suffix}").exists():  # its main file's job is stopped even when the file is gone
            for cmd in sm.stop_commands(label, suffix):
                run(cmd)
        (folder / f"{label}{suffix}").unlink(missing_ok=True)
    for cmd in sm.after_stop():
        run(cmd)
    return f"stopped {sm.name} {label}"


def running(label: str, run: Runner = run_here) -> bool:
    sm = manager()
    return sm is not None and sm.running(label, run)


def installed(prefix: str, home: Path | None = None) -> list[str]:
    """The labels of every installed service whose label starts with `prefix`, from their files."""
    sm = manager()
    if sm is None:
        return []
    folder = sm.folder(home or _home())
    found = {p.name[: -len(p.suffix)] for s in sm.suffixes for p in folder.glob(f"{prefix}*{s}")}
    return sorted(found)


def service_env(label: str, home: Path | None = None) -> dict[str, str]:
    sm = manager()
    return sm.env(label, sm.folder(home or _home())) if sm else {}


@dataclass(frozen=True)
class Spawned:
    """What `spawn_detached` started, kept so that whether it still runs is asked of it (`spawned_pid`), never timed:
    a unit of the service manager's, or a process with the boot it started in (a pid a reboot handed on is not it)."""
    how: str
    pid: int = 0
    unit: str = ""
    boot: float = 0.0

    def to_json(self) -> dict[str, object]:
        return {"how": self.how, "pid": self.pid, "unit": self.unit, "boot": self.boot}

    @classmethod
    def from_json(cls, data: object) -> Spawned:
        d = data if isinstance(data, dict) else {}
        return cls(str(d.get("how") or ""), int(d.get("pid") or 0), str(d.get("unit") or ""), float(d.get("boot") or 0))


def spawn_detached(name: str, argv: list[str], cwd: Path, log: Path, env: dict[str, str],
                   run: Runner = run_here) -> Spawned:
    """Run `argv` so that it outlives whoever started it, even a service being restarted, with stdin closed and its
    output appended to `log`. What it started; RuntimeError with the reason when it could not start."""
    sm = manager()
    how = sm.detached(name, argv, cwd, log, env, run) if sm else None
    if how is not None:
        return Spawned(how, unit=name)
    with open(log, "a") as out:
        child = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                 start_new_session=True, close_fds=True, env={**os.environ, **env})
    # Reaped by a thread while this process lives; once it is gone (a restarted desk), init reaps it.
    threading.Thread(target=child.wait, name=f"reap-{name}", daemon=True).start()
    return Spawned(f"its own session (pid {child.pid})", pid=child.pid, boot=boot_time())


def spawned_pid(spawned: Spawned, run: Runner = run_here) -> int:
    """The process of what `spawn_detached` started while it runs; 0 once it has ended (or nothing was recorded)."""
    if spawned.unit:
        sm = manager()
        return sm.main_pid(spawned.unit, run) if sm else 0
    if not spawned.pid or not spawned.boot or boot_time() != spawned.boot:
        return 0
    try:
        os.kill(spawned.pid, 0)
    except ProcessLookupError:
        return 0
    except PermissionError:
        pass  # it runs, as someone else
    return spawned.pid


def _darwin_boot() -> float:
    code, said = run_here(["sysctl", "-n", "kern.boottime"])  # "{ sec = 1735100000, usec = 12 } Wed ..."
    found = re.search(r"sec = (\d+)", said) if code == 0 else None
    return float(found.group(1)) if found else 0.0


def _linux_boot() -> float:
    try:
        line = next(x for x in Path("/proc/stat").read_text().splitlines() if x.startswith("btime "))
    except (OSError, StopIteration):
        return 0.0
    return float(line.split()[1])


BOOT_TIMES: dict[str, Callable[[], float]] = {"darwin": _darwin_boot, "linux": _linux_boot}


def boot_time() -> float:
    """When this machine last booted (epoch seconds), fixed until the next boot; 0 where it can't be read."""
    read = BOOT_TIMES.get(PLATFORM)
    return read() if read else 0.0


class Exit:
    """A process's exit, watched by the OS: `wait` returns once it has exited, with no look again. Given `within`
    seconds, it says whether the exit came in that time. Either way the watch is over: one wait per watch."""

    def __init__(self, wait: Callable[[float | None], bool], close: Callable[[], None]) -> None:
        self._wait, self.close = wait, close

    def wait(self, within: float | None = None) -> bool:
        try:
            return self._wait(within)
        finally:
            self.close()


def _darwin_exit(pid: int) -> Exit | None:
    import select

    kq = select.kqueue()
    event = select.kevent(pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                          fflags=select.KQ_NOTE_EXIT)
    try:
        kq.control([event], 0, 0)
    except OSError:  # no such process: it has ended
        kq.close()
        return None
    return Exit(lambda within: bool(kq.control(None, 1, within)), kq.close)


def _linux_exit(pid: int) -> Exit | None:
    import select

    try:
        fd = os.pidfd_open(pid)
    except OSError:  # no such process: it has ended
        return None
    return Exit(lambda within: bool(select.select([fd], [], [], within)[0]), lambda: os.close(fd))


EXIT_WATCHES: dict[str, Callable[[int], Exit | None]] = {"darwin": _darwin_exit, "linux": _linux_exit}


def watch_exit(pid: int) -> Exit | None:
    """The exit of `pid`, watched from now; None when no such process runs. Ask again whether it is still the process
    you meant after this returns: a pid is only reused once the process that had it is gone."""
    watch = EXIT_WATCHES.get(PLATFORM)
    if watch is None:
        raise RuntimeError(f"no way to watch a process end on {PLATFORM}: add one to hostos.EXIT_WATCHES")
    return watch(pid)


# ---- the machine ----------------------------------------------------------------------------------------------------

KEEP_AWAKE: dict[str, Callable[[int], list[str]]] = {  # pid -> a command that holds off sleep while it lives
    # -i: no idle sleep from a full wake. -s: no sleep at all, even from a dark wake (a Mac that went to sleep anyway
    # wakes for maintenance and goes straight back, whatever -i says); macOS honours it on AC only, and from the moment
    # the power is plugged in, so it is asked for on battery too.
    "darwin": lambda pid: ["caffeinate", "-s", "-i", "-w", str(pid)],
    "linux": lambda pid: ["systemd-inhibit", "--what=idle:sleep", "--who=solo", "--why=agent session",
                          "tail", f"--pid={pid}", "-f", "/dev/null"],
}

# A command that brings a machine that is only half awake (a Mac's dark wake: no display, and back to sleep in
# seconds) to a full wake, where the hold above keeps it; None where a machine that runs code is simply awake.
WAKE_UP: dict[str, list[str] | None] = {
    "darwin": ["caffeinate", "-u", "-t", "1"],  # declares a user active
    "linux": None,
}


def _darwin_on_battery(run: Runner) -> str:
    code, said = run(["pmset", "-g", "batt"])
    if code == 0 and "'Battery Power'" in said:
        return ("on battery: macOS lets a laptop on battery sleep whatever a program asks (its lid closed, or after "
                "it slept anyway), and holds it only once it is plugged in")
    return ""


# Why this machine may sleep now even while it is held, in words; "" when the hold holds.
SLEEPS_ANYWAY: dict[str, Callable[[Runner], str]] = {
    "darwin": _darwin_on_battery,
    "linux": lambda run: "",  # systemd-inhibit holds off sleep on battery too
}

@dataclass(frozen=True)
class LastSleep:
    """The machine's last sleep, as the OS itself keeps it. `mark` changes exactly when the machine sleeps again (two
    readers of one sleep read the same mark); `began` and `ended` are wall-clock seconds where the OS records them."""
    mark: str
    began: float | None = None
    ended: float | None = None


def _darwin_last_sleep(run: Runner) -> LastSleep | None:
    code, said = run(["sysctl", "-n", "kern.sleeptime", "kern.waketime"])
    times = re.findall(r"sec = (\d+), usec = (\d+)", said)
    if code or len(times) != 2 or times[1][0] == "0":
        return None  # unreadable, or no wake since boot
    (slept, slept_us), (woke, woke_us) = times
    return LastSleep(f"{slept}.{slept_us}-{woke}.{woke_us}", int(slept) + int(slept_us) / 1e6,
                     int(woke) + int(woke_us) / 1e6)


def _linux_last_sleep(run: Runner) -> LastSleep | None:
    """The kernel counts the suspends since boot; when one was is not kept."""
    code, said = run(["cat", "/proc/sys/kernel/random/boot_id", "/sys/power/suspend_stats/success"])
    lines = said.split()
    if code or len(lines) != 2 or not lines[1].isdigit() or lines[1] == "0":
        return None
    return LastSleep(f"{lines[0]}:{lines[1]}")


# This machine's own record of its last sleep (None: it has not slept since boot, or the record can't be read). An OS
# with no entry keeps none: whether it slept is unknown there, and nothing guesses it from clocks (`knows_sleep`).
SLEEP_RECORD: dict[str, Callable[[Runner], LastSleep | None]] = {
    "darwin": _darwin_last_sleep,
    "linux": _linux_last_sleep,
}


def knows_sleep() -> bool:
    """Whether this OS keeps a record of the machine's sleep (`last_sleep`)."""
    return PLATFORM in SLEEP_RECORD


def last_sleep(run: Runner = run_here) -> LastSleep | None:
    """The machine's last sleep, as this OS records it; None when it has not slept since boot or keeps no record."""
    read = SLEEP_RECORD.get(PLATFORM)
    return read(run) if read else None


# The programs that keep the machine awake while the command after them runs -> their options that take a value.
# Whoever reads a command line looks through them to the program that does the work.
AWAKE_WRAPPERS: dict[str, dict[str, tuple[str, ...]]] = {
    "darwin": {"caffeinate": ("-t",)},
    "linux": {"systemd-inhibit": ("--what", "--who", "--why", "--mode")},
}


def keep_awake(pid: int) -> subprocess.Popen[bytes] | None:
    """Hold off sleep while `pid` lives (a full wake stays one; on a Mac on AC, a dark wake too); None where this OS
    has no way here. It wakes nothing: a machine that was taken to sleep anyway is woken apart (`wake_up`)."""
    make = KEEP_AWAKE.get(PLATFORM)
    cmd = make(pid) if make else None
    if not cmd or not shutil.which(cmd[0]):
        return None
    return _start(cmd)


def wake_up() -> None:
    """From a dark wake to a full wake, where this OS has the difference (it lights a Mac's display); it returns at
    once."""
    cmd = WAKE_UP.get(PLATFORM)
    if not cmd or not shutil.which(cmd[0]):
        return
    child = _start(cmd)
    if child is not None:
        threading.Thread(target=child.wait, name="reap-wake-up", daemon=True).start()


def _start(cmd: list[str]) -> subprocess.Popen[bytes] | None:
    """The one door through which a hold or a wake starts (tests/isolation.py records what reaches it instead)."""
    try:
        return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None


def sleeps_anyway(run: Runner = run_here) -> str:
    """Why this machine may sleep now even while held (on battery, a Mac), in words; "" when a hold holds."""
    read = SLEEPS_ANYWAY.get(PLATFORM)
    return read(run) if read else ""


def _meminfo() -> int | None:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemTotal:"):
            return int(line.split()[1]) * 1024
    return None


def _sysctl() -> int | None:
    out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=_bound())
    return int(out.stdout.strip()) if out.returncode == 0 else None


MEMORY: dict[str, Callable[[], int | None]] = {"darwin": _sysctl, "linux": _meminfo}


def memory_bytes() -> int | None:
    try:
        read = MEMORY.get(PLATFORM)
        return read() if read else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def system() -> str:
    """This machine's OS and release, in words (`Darwin 25.6.0`, `Linux 6.8.0`)."""
    return f"{platform.system()} {platform.release()}"


def platform_key() -> str:
    """The OS family and CPU alone (`Darwin arm64`): what a built dependency depends on, not the release."""
    return f"{platform.system()} {platform.machine()}"


def hostname() -> str:
    """This machine's short name."""
    return platform.node().split(".")[0]


def _osascript(title: str, message: str) -> list[str]:
    quote = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')  # noqa: E731
    return ["osascript", "-e", f'display notification "{quote(message)}" with title "{quote(title)}"']


NOTIFIERS: dict[str, Callable[[str, str], list[str]]] = {  # (title, message) -> a desktop notification
    "darwin": _osascript,
    "linux": lambda title, message: ["notify-send", title, message],
}


def notify(title: str, message: str, run: Runner = run_here) -> bool:
    """A desktop notification where this machine can show one (True); else it is printed (False)."""
    make = NOTIFIERS.get(PLATFORM)
    cmd = make(title, message) if make else None
    if cmd and shutil.which(cmd[0]) and run(cmd)[0] == 0:
        return True
    print(f"{title}: {message}")
    return False


OPENERS: dict[str, list[str]] = {"darwin": ["open"], "linux": ["xdg-open"]}  # + a link or a file: its own app


def open_target(target: str, run: Runner = run_here) -> bool:
    """Open a link or a file in this machine's own app for it; False where it has no opener or it failed (a machine
    without a desktop: say so, never a text browser in the terminal)."""
    opener = OPENERS.get(PLATFORM)
    return bool(opener) and shutil.which(opener[0]) is not None and run([*opener, target])[0] == 0


def _applescript(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


@dataclass(frozen=True)
class Terminal:
    argv: Callable[[str], list[str]]  # a shell line -> the command that runs it in a new window
    window: bool = False  # the command is the window, living as long as it (else it returns once the window opens)


TERMINALS: dict[str, Terminal] = {
    "darwin": Terminal(lambda line: ["osascript", "-e", f'tell application "Terminal" to do script {_applescript(line)}',
                                     "-e", 'tell application "Terminal" to activate']),
    "linux": Terminal(lambda line: ["x-terminal-emulator", "-e", "sh", "-c", line], window=True),
}


def _in_window(terminal: Terminal, line: str) -> bool:
    """Start a window's command in a session of its own and return once the line has begun (it writes to a pipe this
    reads: the event) or the command has ended (well: it handed the line on; else it failed), never waiting it out."""
    import select
    import tempfile

    with tempfile.TemporaryDirectory(prefix="factory-window-") as tmp:
        began = Path(tmp) / "began"
        os.mkfifo(began)
        reader = os.open(began, os.O_RDONLY | os.O_NONBLOCK)
        holder = os.open(began, os.O_WRONLY | os.O_NONBLOCK)  # a writer of ours: the pipe is never at its end
        ended_r, ended_w = os.pipe()
        try:
            try:
                child = subprocess.Popen(terminal.argv(f"printf . > {shlex.quote(str(began))}; {line}"),
                                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError:
                os.close(ended_w)
                return False

            def reap() -> None:
                child.wait()
                os.close(ended_w)  # its end: the pipe below is at its end, the event that the command ended
            threading.Thread(target=reap, name="reap-terminal", daemon=True).start()
            ready = select.select([reader, ended_r], [], [])[0]
            return reader in ready or child.returncode == 0
        finally:
            for fd in (reader, holder, ended_r):
                os.close(fd)


def open_terminal(line: str, run: Runner | None = None) -> bool:
    """Run a shell line in a new terminal window of this machine; False where it has none or it failed."""
    terminal = TERMINALS.get(PLATFORM)
    if terminal is None:
        return False
    cmd = terminal.argv(line)
    if shutil.which(cmd[0]) is None:
        return False
    if run is None and terminal.window:
        return _in_window(terminal, line)
    return (run or run_here)(cmd)[0] == 0


# Where apps put their command-line tools without every shell's PATH naming the folder (a service manager's PATH is
# bare too): searched after PATH, in order. `~` is the user's home.
TOOL_DIRS: dict[str, list[str]] = {
    "darwin": ["~/.docker/bin", "/Applications/Docker.app/Contents/Resources/bin", "/opt/homebrew/bin", "/usr/local/bin"],
    "linux": ["/usr/local/bin", "/snap/bin"],
}


def find_tool(name: str) -> str | None:
    """The path of a command: on PATH, else in this OS's usual app folders (TOOL_DIRS); None when it is nowhere."""
    found = shutil.which(name)
    if found:
        return found
    for folder in TOOL_DIRS.get(PLATFORM, []):
        path = _home() / folder[2:] if folder.startswith("~/") else Path(folder)
        candidate = path / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


# Where a Chrome-family browser lives: absolute paths (macOS apps) and command names (searched on PATH, then TOOL_DIRS),
# in the order tried. A new OS is one more entry. Looks (sfactory/look) and the machine's `chrome` tool use this.
BROWSERS: dict[str, list[str]] = {
    "darwin": ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
               "/Applications/Chromium.app/Contents/MacOS/Chromium",
               "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"],
    "linux": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"],
}


def find_browser(override: str = "") -> str | None:
    """The browser to drive: `override` (a path or a command) when given, else the first of this OS's BROWSERS that exists;
    None when there is none."""
    for name in [override] if override else BROWSERS.get(PLATFORM, []):
        if os.path.isabs(name):
            if os.access(name, os.X_OK):
                return name
        elif found := find_tool(name):
            return found
    return None

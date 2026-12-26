"""The machine's sleeps, one record per machine (`<state>/sleeps.jsonl`), read from the OS's own record of its last
sleep (sfactory/hostos.py `last_sleep`): never guessed from clocks, and with no threshold. It is read again at every
activity start and every heartbeat the worker relays (engine/awake.py), and by every reader before it reads, so a
sleep is in the record before anything asks about it. Each line is one sleep, named by the OS's mark of it, so two
workers that read the same sleep write it once between them (and a reader keeps one of each): {"mark", "began",
"ended", "awake_at": when this machine was last seen awake before it, "power": why a hold may not have held it}.

Where the OS keeps the sleep's times (macOS), they are its own; where it keeps only a count (Linux), the sleep is
known to lie between the last reading and the one that saw it. An OS that keeps no record says so (`known`): whether
the machine slept there is unknown, and nothing reads it as a sleep.

Every question about sleep is asked here: whether a step the machine slept through ends interrupted (activities/
flows.py), and the run page's "Machine slept" (ops.run_slept)."""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from engine import process
from engine.factory import hostos

NAME = "sleeps.jsonl"
_writing = threading.Lock()  # one process's readers append one at a time


@dataclass(frozen=True)
class Sleep:
    mark: str
    began: float  # wall-clock seconds: when it began, or, where the OS keeps no times, the last reading awake before it
    ended: float  # when it ended, or the reading that saw it
    power: str = ""  # why a hold may not have held it (on battery, a Mac), as said when it was seen; "" none

    @property
    def seconds(self) -> float:
        return max(0.0, self.ended - self.began)

    def within(self, start: float, end: float) -> float:
        """Seconds of it between `start` and `end`."""
        return max(0.0, min(self.ended, end) - max(self.began, start))


class Record:
    def __init__(self, state: Path, retention_days: int) -> None:
        self.path = Path(state) / NAME
        self.retention = retention_days * 86400  # a sleep is read only for a run Temporal still keeps: no longer kept
        self._seen_at: float | None = None  # this reader's last reading
        self._last: str | None = None  # the mark it last saw (or wrote)

    @property
    def known(self) -> bool:
        """Whether this OS keeps a record of the machine's sleep."""
        known: bool = hostos.knows_sleep()
        return known

    def tick(self) -> Sleep | None:
        """Read the OS's record now; a sleep not yet in this record is added. It, or None."""
        now, last = time.time(), hostos.last_sleep()
        seen_at, self._seen_at = self._seen_at, now
        if last is None or last.mark == self._last:
            return None
        self._last = last.mark
        with _writing:
            if any(s.mark == last.mark for s in self._read()):
                return None
            began = last.began if last.began is not None else (seen_at if seen_at is not None else now)
            ended = last.ended if last.ended is not None else now
            sleep = Sleep(last.mark, began, ended, process.sleeps_anyway())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps({"mark": sleep.mark, "began": sleep.began, "ended": sleep.ended, "awake_at": seen_at,
                               "power": sleep.power}) + "\n"
            kept = self._kept(now)
            if kept is None:
                with open(self.path, "a") as out:
                    out.write(line)
                    out.flush()
                    os.fsync(out.fileno())
            else:  # a sleep older than the retention is let go as the new one is written: the file stays that long
                part = self.path.with_name(self.path.name + ".part")
                with open(part, "w") as out:
                    out.writelines([*kept, line])
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(part, self.path)
        return sleep

    def _kept(self, now: float) -> list[str] | None:
        """The record's lines without the sleeps that ended before the retention; None when none is that old."""
        try:
            lines = self.path.read_text().splitlines(keepends=True)
        except OSError:
            return None
        cutoff, kept = now - self.retention, []
        for line in lines:
            try:
                if float(json.loads(line)["ended"]) < cutoff:
                    continue
            except (ValueError, KeyError, TypeError):
                continue  # a line cut short by a crash: dropped with the rewrite
            kept.append(line if line.endswith("\n") else line + "\n")
        return None if len(kept) == len(lines) else kept

    def between(self, start: float, end: float | None = None) -> list[Sleep]:
        """The sleeps that overlap [start, end] (end: now), read after the OS's record is read again."""
        self.tick()
        end = time.time() if end is None else end
        return [s for s in self._read() if s.within(start, end) > 0 or s.began >= start and s.ended <= end]

    def slept(self, start: float, end: float | None = None) -> float:
        """Seconds the machine slept between `start` and `end` (now)."""
        end = time.time() if end is None else end
        return sum(s.within(start, end) for s in self.between(start, end))

    def _read(self) -> list[Sleep]:
        try:
            lines = self.path.read_text().splitlines()
        except OSError:
            return []
        seen: dict[str, Sleep] = {}
        for line in lines:
            try:
                got = json.loads(line)
                seen.setdefault(str(got["mark"]), Sleep(str(got["mark"]), float(got["began"]), float(got["ended"]),
                                                        str(got.get("power") or "")))
            except (ValueError, KeyError, TypeError):
                continue  # a line cut short by a crash: the others stand
        return list(seen.values())

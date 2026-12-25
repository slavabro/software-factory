"""The part of a long output a reader is told, one owner for every one: a step's failed command, a stopped agent's
commands, a failed CI log, what support reads about a case. The lines that name a failure come first, then the end
(where a run says how it ended); a note says how much there was and where the whole is. How many lines is the
project's `[logs] excerpt_lines` (.factory.toml): an output that fits is told whole, with no note."""

from __future__ import annotations

import re

# A line that names what failed, in the words of the tools that print it (each one's own output format):
# source: unittest ("FAIL: test_x (mod.Class)", "ERROR: ..."), pytest's short summary ("FAILED path::test - why"),
# go test ("--- FAIL: TestX"), cargo test and unittest -v ("test x ... FAILED"), jest/vitest ("● Suite › test",
# "✕ test", "FAIL path"), mypy/gcc/tsc ("path:line: error: ..."), GitHub Actions ("##[error]...").
FAILURE_LINE = re.compile(r"(?:^|\s)(?:FAIL|ERROR|FAILED):? \S|--- FAIL: |\.\.\. (?:FAIL|FAILED|ERROR)\s*$"
                          r"|^\s*[●✕×] \S|:\d+(?::\d+)?:? error\b|##\[error\]")
GAP = "…"  # between the lines that name a failure and the end


def excerpt(text: str, lines: int, whole: str = "") -> str:
    """At most `lines` lines of `text`: every line that names a failure (the first ones, when they are more), then the
    last lines in the room left; `whole` is where the reader finds all of it (a path, a link)."""
    every = text.splitlines()
    if len(every) <= lines:
        return text
    named = [i for i, line in enumerate(every) if FAILURE_LINE.search(line)]
    where = f"; whole: {whole}" if whole else ""
    if not named:
        return "\n".join([f"(last {lines} of {len(every)} lines{where})", *every[-lines:]])
    if len(named) >= lines:
        note = f"({lines} of {len(every)} lines: the first {lines} of the {len(named)} that name a failure{where})"
        return "\n".join([note, *(every[i] for i in named[:lines])])
    picked, last = set(named), []
    for i in range(len(every) - 1, -1, -1):  # the end, a line at a time, in the room the named ones leave
        if len(picked) == lines:
            break
        if i not in picked:
            picked.add(i)
            last.append(i)
    start = min(last)
    note = f"({lines} of {len(every)} lines: the {len(named)} that name a failure, then the last {len(last)}{where})"
    head = [every[i] for i in named if i < start]
    gap = [GAP] if head else []
    return "\n".join([note, *head, *gap, *(every[i] for i in range(start, len(every)) if i in picked)])

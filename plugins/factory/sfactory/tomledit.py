"""One key changed in a TOML file's text, keeping everything else as written: its comments, its order, its spacing.

A change is checked by reading the new text back: it must read as the old text with that one key changed, or nothing
is written (TomlEditError). Only a key that sits in a `[table]` of its own, on one line, can be changed this way.
"""

from __future__ import annotations

import copy
import re
import tomllib
from typing import Any

HEADER = re.compile(r"^\s*\[\s*([^\[\]]+?)\s*\]\s*(#.*)?$")
KEYLINE = re.compile(r'^(\s*)("(?:[^"\\]|\\.)*"|[A-Za-z0-9_-]+)(\s*=\s*)(.*?)\s*$')


class TomlEditError(ValueError):
    pass


def value(v: str | int | bool | list[str]) -> str:
    """A scalar, or a list of text on one line, as TOML writes it."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(value(item) for item in v) + "]"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _name(raw: str) -> tuple[str, ...]:
    return tuple(p.strip().strip('"') for p in raw.split("."))


def _comment(rest: str) -> str:
    """A key line's trailing comment, when its # is outside the value."""
    if "#" not in rest:
        return ""
    head, _, comment = rest.rpartition("#")
    try:
        tomllib.loads(f"x = {head}")
    except tomllib.TOMLDecodeError:
        return ""
    return "#" + comment


def _expected(whole: dict[str, Any], table: tuple[str, ...], key: str,
              new: str | int | bool | list[str] | None) -> dict[str, Any]:
    out = copy.deepcopy(whole)
    node = out
    for part in table:
        node = node[part]
    if new is None:
        node.pop(key, None)
    else:
        node[key] = new
    return out


def set_key(text: str, table: tuple[str, ...], key: str, new: str | int | bool | list[str] | None,
            create: bool = False) -> str:
    """`text` with `key` in `[table]` set to `new`, or removed when None; the same text when nothing changes.
    `create`: a file without the table gets it at its end."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if (m := HEADER.match(line)) and _name(m.group(1)) == table), None)
    if start is None:
        if not create or new is None:
            raise TomlEditError(f"no [{'.'.join(table)}] table to change")
        eol = "\r\n" if "\r\n" in text else "\n"
        lead = text if not text or text.endswith("\n") else text + eol
        return set_key(f"{lead}{eol if lead else ''}[{'.'.join(table)}]{eol}", table, key, new)
    stop = next((i for i in range(start + 1, len(lines)) if HEADER.match(lines[i]) or lines[i].lstrip().startswith("[[")),
                len(lines))
    at = next((i for i in range(start + 1, stop) if (m := KEYLINE.match(lines[i])) and m.group(2).strip('"') == key), None)
    whole = tomllib.loads(text)
    eol = "\r\n" if "\r\n" in text else "\n"
    if at is None:
        if new is None:
            return text
        # after the table's last line of content (the end of a value that spans lines, too), before the blank lines
        # and comments that lead into the next table
        last = max(i for i in range(start, stop) if i == start or (lines[i].strip()
                                                                    and not lines[i].lstrip().startswith("#")))
        if not lines[last].endswith("\n"):
            lines[last] += eol
        lines.insert(last + 1, f"{key} = {value(new)}{eol}")
    elif new is None:
        del lines[at]
    else:
        m = KEYLINE.match(lines[at].rstrip("\r\n"))
        assert m is not None
        comment = _comment(m.group(4))
        newline = eol if lines[at].endswith("\n") else ""
        body = f"{m.group(1)}{m.group(2)}{m.group(3)}{value(new)}"
        if comment:
            pad = max(1, len(m.group(1) + m.group(2) + m.group(3) + m.group(4)) - len(comment) - len(body))
            body += " " * pad + comment
        lines[at] = body + newline
    out = "".join(lines)
    try:
        got = tomllib.loads(out)
    except tomllib.TOMLDecodeError as e:
        raise TomlEditError(f"{key} in [{'.'.join(table)}] can't be written in place ({e}): change it by hand") from None
    if got != _expected(whole, table, key, new):
        raise TomlEditError(f"{key} in [{'.'.join(table)}] can't be written in place (it spans lines or is set "
                            "elsewhere): change it by hand")
    return out

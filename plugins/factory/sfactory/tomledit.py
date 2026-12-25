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


def value(v: str | int | float | bool | list[str]) -> str:
    """A scalar, or a list of text on one line, as TOML writes it."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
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


def set_key(text: str, table: tuple[str, ...], key: str, new: str | int | float | bool | list[str] | None,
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


ARRAY_HEADER = re.compile(r"^\s*\[\[\s*([^\[\]]+?)\s*\]\]\s*(#.*)?$")
BARE = re.compile(r"[A-Za-z0-9_-]+")


def _key(k: str) -> str:
    return k if BARE.fullmatch(k) else '"' + k.replace("\\", "\\\\").replace('"', '\\"') + '"'


def inline(v: Any) -> str:
    """Any value TOML reads, on one line: text, a number, true or false, a list, an inline table."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(inline(item) for item in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_key(k)} = {inline(x)}" for k, x in v.items()) + " }" if v else "{}"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def table_text(path: tuple[str, ...], v: Any) -> str:
    """A table (`[a.b]`, its own tables under it) or an array of tables (`[[a.b]]`) as a file would write it: what a
    form shows to be changed, and what `set_table` takes back."""
    name = ".".join(_key(p) for p in path)
    if isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
        return "\n".join(f"[[{name}]]\n" + "".join(f"{_key(k)} = {inline(x)}\n" for k, x in item.items()) for item in v)
    if not isinstance(v, dict):
        raise TomlEditError(f"{'.'.join(path)} is not a table")
    flat = "".join(f"{_key(k)} = {inline(x)}\n" for k, x in v.items() if not isinstance(x, dict))
    nested = "".join("\n" + table_text((*path, k), x) for k, x in v.items() if isinstance(x, dict))
    return f"[{name}]\n{flat}{nested}"


def _at(data: dict[str, Any], path: tuple[str, ...]) -> Any:
    for part in path:
        if not isinstance(data, dict) or part not in data:
            return None
        data = data[part]
    return data


def _replaced(whole: dict[str, Any], path: tuple[str, ...], v: Any) -> dict[str, Any]:
    out = copy.deepcopy(whole)
    node = out
    for part in path[:-1]:
        node = node.setdefault(part, {})
    if v is None:
        node.pop(path[-1], None)
    else:
        node[path[-1]] = v
    return out


def _pruned(data: Any) -> Any:
    """Without the tables left empty: a table only its sub-table named ([a] of [a.b]) goes with it."""
    if not isinstance(data, dict):
        return data
    out = {k: _pruned(v) for k, v in data.items()}
    return {k: v for k, v in out.items() if v != {} or not isinstance(data[k], dict)}


def set_table(text: str, path: tuple[str, ...], fragment: str) -> str:
    """`text` with the table (or array of tables) at `path` replaced by `fragment`, its TOML with its own header(s),
    and taken out when `fragment` is empty: wherever the file had it ([a.b], [[a.b]], or `b = {…}` on one line in
    [a]), what else the file says kept as written. Read back as the old text with that one table changed, or
    TomlEditError."""
    name = ".".join(path)
    try:
        given = tomllib.loads(fragment) if fragment.strip() else {}
    except tomllib.TOMLDecodeError as e:
        raise TomlEditError(f"{name}: not TOML ({e})") from None
    new = _at(given, path)
    if given and (new is None or given != _replaced({}, path, new)):
        raise TomlEditError(f"{name}: give only {name}, under its own header ([{name}] or [[{name}]])")
    whole = tomllib.loads(text) if text.strip() else {}
    eol = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    heads = [i for i, line in enumerate(lines) if HEADER.match(line) or ARRAY_HEADER.match(line)]

    def named(i: int) -> tuple[str, ...]:
        m = ARRAY_HEADER.match(lines[i]) or HEADER.match(lines[i])
        assert m is not None
        return _name(m.group(1))

    drop: set[int] = set()
    for n, i in enumerate(heads):
        if named(i)[:len(path)] == path:
            drop.update(range(i, heads[n + 1] if n + 1 < len(heads) else len(lines)))
    parent = path[:-1]
    start = -1 if not parent else next((i for i in heads if not ARRAY_HEADER.match(lines[i]) and named(i) == parent), None)
    if start is not None:
        stop = next((i for i in heads if i > start), len(lines))
        for i in range(start + 1, stop):
            if (m := KEYLINE.match(lines[i].rstrip("\r\n"))) and m.group(2).strip('"') == path[-1]:
                drop.add(i)
    kept = "".join(line for i, line in enumerate(lines) if i not in drop).rstrip()
    body = fragment.strip()
    out = (kept + eol + eol if kept and body else kept + eol if kept else "") + (body + eol if body else "")
    try:
        got = tomllib.loads(out)
    except tomllib.TOMLDecodeError as e:
        raise TomlEditError(f"{name} can't be written in place ({e}): change it by hand") from None
    if _pruned(got) != _pruned(_replaced(whole, path, new)):
        raise TomlEditError(f"{name} can't be written in place (it spans lines or is set elsewhere): change it by hand")
    return out

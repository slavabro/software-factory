"""Files the factory ships and a project may override by name: one resolver for every kind of them (document templates,
report templates). Standard library only.

A *kind* says where its factory files live, which subfolder of the project's SDLC folder holds the project's own, which
suffixes count, and the one-line marker an override starts with. A name (the file's stem) resolves to the project's file
first, then the factory's; a project file with a factory name is an *override* and carries the hash of the factory file it
was copied from, so a page can say when the factory's has moved on. The hash is over the raw text of the factory file.

    files(kind, project_dir) -> {name: Found}     every file a project can use, each with whose it is
    override_text(kind, name) -> str               the factory's file with the marker, for a project to commit
    split_marker(kind, text) -> (hash, text)       an override's marker and the text without it

A new kind is one `Kind`, registered with `register`; tests/test_overlay.py runs the contract suite once per registered kind
and fails on a `Kind` that nobody registered, so a kind cannot skip it.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

NAME = re.compile(r"[a-z][a-z0-9-]*")


@dataclass(frozen=True)
class Kind:
    label: str  # for messages: "document template"
    factory_dir: Path
    folder: str  # under the project's SDLC folder: "templates", "reports"
    suffixes: tuple[str, ...]  # in preference order when one project holds the same name twice
    marker: str  # the line an override starts with: {name} and {hash}

    def __post_init__(self) -> None:
        if "{name}" not in self.marker or "{hash}" not in self.marker:
            raise ValueError(f"the marker of {self.label} needs {{name}} and {{hash}}: {self.marker!r}")

    def marker_pattern(self) -> re.Pattern[str]:
        escaped = re.escape(self.marker).replace(re.escape("{name}"), r"([a-z][a-z0-9-]*)").replace(re.escape("{hash}"), r"([0-9a-f]{12})")
        return re.compile(r"\A" + escaped + r"\n?")


KINDS: list[Kind] = []


def register(kind: Kind) -> Kind:
    """Put a kind under the shared contract suite; returns it, so a definition reads `KIND = overlay.register(Kind(...))`."""
    KINDS.append(kind)
    return kind


@dataclass(frozen=True)
class Found:
    name: str
    path: Path
    source: str  # factory · overridden (a project's file with the factory's name) · project (the project's own)
    copied: str = ""  # an override: the hash of the factory file it was copied from
    factory_changed: bool = False  # an override whose factory file has changed since it was copied


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _by_name(folder: Path, kind: Kind) -> dict[str, Path]:
    """The files of a folder by name; where one name has several suffixes, the kind's first suffix wins."""
    out: dict[str, Path] = {}
    if not folder.is_dir():
        return out
    for suffix in reversed(kind.suffixes):
        for path in sorted(folder.glob(f"*{suffix}")):
            if NAME.fullmatch(path.stem):
                out[path.stem] = path
    return dict(sorted(out.items()))


def factory_files(kind: Kind) -> dict[str, Path]:
    return _by_name(kind.factory_dir, kind)


def project_folder(kind: Kind, project_dir: Path) -> Path:
    return project_dir / kind.folder


def split_marker(kind: Kind, text: str) -> tuple[str, str]:
    """(the hash an override was copied from, the text without the marker); ("", text) when there is none."""
    found = kind.marker_pattern().match(text)
    return (found.group(2), text[found.end():]) if found else ("", text)


def files(kind: Kind, project_dir: Path | None) -> dict[str, Found]:
    """Every file a project can use, by name: its own win over the factory's."""
    shipped = factory_files(kind)
    out = {name: Found(name, path, "factory") for name, path in shipped.items()}
    for name, path in (_by_name(project_folder(kind, project_dir), kind) if project_dir else {}).items():
        source = "overridden" if name in shipped else "project"
        copied, _ = split_marker(kind, path.read_text(errors="replace"))
        changed = source == "overridden" and bool(copied) and copied != digest(shipped[name].read_text(errors="replace"))
        out[name] = Found(name, path, source, copied if source == "overridden" else "", changed)
    return dict(sorted(out.items()))


def override_text(kind: Kind, name: str) -> str:
    """The factory's file with the marker an override keeps: which file and which version it was copied from."""
    path = factory_files(kind).get(name)
    if path is None:
        raise KeyError(name)
    text = path.read_text()
    return kind.marker.format(name=name, hash=digest(text)) + "\n" + text

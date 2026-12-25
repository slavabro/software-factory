"""`factory os check`: what differs between operating systems lives only in a project's own owner of it, so every
other file runs the same on macOS and Linux (engineering rules, Portable; the factory's own owner is
sfactory/hostos.py). It reads `[os]` in .factory.toml:

    [os]
    owners = ["scripts/host_platform.py"]              # where OS-specific code belongs (globs)
    [os.exempt]                                         # files that target one OS on purpose, each with why
    "Dockerfile" = "the image is Debian whatever the host"

and fails on any tracked file outside them that names an OS, its service manager, its package manager or one of its
desktop tools (`MARKERS`). A repo with no `[os]` section is not checked.
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


KEYS = ("owners", "exempt")  # [os]: every key it takes


class OsSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class OsSettings:
    enabled: bool = False  # the repo has an [os] section
    owners: tuple[str, ...] = ()
    exempt: dict[str, str] = field(default_factory=dict)  # glob -> why


MARKERS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern))
    for name, pattern in (
        ("the OS's name", r"sys\.platform|from sys import platform|platform\.(system|mac_ver)\(|os\.uname\(|"
                          r"\bos\.name\b|process\.platform|\buname\b|\bOSTYPE\b|\bDarwin\b|[\"']darwin[\"']"),
        ("a service manager", r"\b(launchctl|systemctl|loginctl|systemd-run|systemd-inhibit)\b|LaunchAgents|plistlib"),
        ("a package manager", r"\b(brew (install|bundle|--prefix|upgrade)|apt-get|apt install|dnf install|pacman -S)\b"),
        ("an OS's own file or tool", r"/proc/|/sys/class/|\bshasum\b|\bsysctl -n\b"),
        ("a desktop tool", r"\b(osascript|notify-send|xdg-open|caffeinate|pbcopy|pbpaste|sw_vers|pmset)\b|\bopen -a\b|"
                           r"\bdefaults (read|write)\b|\bsecurity \w+-generic-password\b"),
    )
)
GENERATED = {"package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock",
             "Cargo.lock", "Gemfile.lock", "composer.lock"}  # lockfiles list each OS's builds; nobody writes them
# Tables of a project's .factory.toml that are install recipes, data naming each package manager on purpose
# (engineering rules §5: installing a tool is data); every other line of the file is checked.
DATA_TABLES = ("machine.tools",)
_TABLE = re.compile(r"^\s*\[+\s*([^\]]+?)\s*\]+")
# Markdown is not scanned: docs and skills may say how each OS does it.
TEXT_SUFFIXES = {".py", ".sh", ".bash", ".zsh", ".toml", ".yml", ".yaml", ".json", ".js", ".mjs", ".cjs", ".ts",
                 ".tsx", ".jsx", ".mk", ".cfg", ".ini", ".service", ".plist", ""}  # "": Makefile, a bin script


def parse(raw: object, where: Path | str) -> OsSettings:
    if raw is None:
        return OsSettings()
    if not isinstance(raw, dict):
        raise OsSettingsError(f"{where}: [os] must be a table")
    unknown = sorted(set(raw) - set(KEYS))
    if unknown:
        raise OsSettingsError(f"{where}: unknown key os.{unknown[0]} (known: {', '.join(KEYS)})")
    owners = raw.get("owners", [])
    if not isinstance(owners, list) or not all(isinstance(o, str) and o.strip() for o in owners):
        raise OsSettingsError(f"{where}: os.owners must be a list of repo-relative globs")
    exempt = raw.get("exempt", {})
    if not isinstance(exempt, dict) or not all(isinstance(v, str) and v.strip() for v in exempt.values()):
        raise OsSettingsError(f"{where}: [os.exempt] maps each glob to why it targets one OS on purpose")
    return OsSettings(True, tuple(owners), dict(exempt))


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    what: str
    text: str


def _matches(path: str, globs) -> bool:
    return any(fnmatch.fnmatchcase(path, g) or path.startswith(g.rstrip("/") + "/") for g in globs)


def tracked(root: Path) -> list[str]:
    got = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, text=True)
    if got.returncode:
        raise OsSettingsError(f"{root} is not a git checkout: the check reads its tracked files")
    return [p for p in got.stdout.split("\0") if p]


def scan(root: Path, settings: OsSettings, files: list[str] | None = None) -> list[Finding]:
    found = []
    for rel in tracked(root) if files is None else files:
        if Path(rel).suffix not in TEXT_SUFFIXES or Path(rel).name in GENERATED or _matches(rel, settings.owners) or _matches(rel, settings.exempt):
            continue
        try:
            lines = (root / rel).read_text().splitlines()
        except (OSError, UnicodeDecodeError):
            continue  # a binary or unreadable file says nothing about the OS
        table = ""
        for n, line in enumerate(lines, 1):
            if Path(rel).name == ".factory.toml" and (header := _TABLE.match(line)):
                table = header.group(1).replace('"', "")
            if table.startswith(DATA_TABLES):
                continue
            for what, pattern in MARKERS:
                if pattern.search(line):
                    found.append(Finding(rel, n, what, line.strip()[:120]))
                    break
    return found


def check(root: Path, settings: OsSettings) -> int:
    if not settings.enabled:
        print("factory os check: no [os] section in .factory.toml, nothing to check")
        return 0
    try:
        found = scan(root, settings)
    except OsSettingsError as exc:
        print(f"factory os check: {exc}")
        return 2
    owners = ", ".join(settings.owners) or "the project's OS owner (os.owners)"
    for f in found:
        print(f"{f.path}:{f.line}: names {f.what}: {f.text}")
    if found:
        print(f"factory os check: {len(found)} OS-specific line(s) outside {owners}. Move the difference there behind "
              "one interface, or exempt a file that targets one OS on purpose in [os.exempt] with why.")
        return 1
    print(f"factory os check: no OS-specific code outside {owners}")
    return 0

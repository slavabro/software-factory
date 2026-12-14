"""`.factory.toml` `[branches]`: what `factory branches tidy` may delete, and which system holds the remote.

    [branches]
    host = "auto"               # the system that holds the remote's pull requests (sfactory/branches/hosts.py HOSTS):
                                # "github", "none" (plain git: nothing is asked of a host), or "auto": GitHub when
                                # the remote's URL says github.com, else none
    remote = "origin"           # the git remote that holds the project's branches
    keep = ["release/*"]        # branch globs never deleted, besides the default branch
    delete_local = true         # delete merged branches in this clone
    delete_remote = true        # delete merged branches on the remote (and ask the host to do it on merge)

Without `[branches]` all of it is on, with the defaults above; reference: docs/factory-toml.md#branches.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

HOSTS = ("auto", "github", "none")  # the names accepted; hosts.py maps the real ones to classes (a test keeps them equal)
KEYS = ("host", "remote", "keep", "delete_local", "delete_remote")


class BranchSettingsError(ValueError):
    pass


@dataclass(frozen=True)
class BranchSettings:
    host: str = "auto"
    remote: str = "origin"
    keep: tuple[str, ...] = ()
    delete_local: bool = True
    delete_remote: bool = True


def parse(raw: object, where: Path | str) -> BranchSettings:
    if raw is None:
        return BranchSettings()
    if not isinstance(raw, dict):
        raise BranchSettingsError(f"{where}: [branches] must be a table")
    unknown = sorted(set(raw) - set(KEYS))
    if unknown:
        raise BranchSettingsError(f"{where}: unknown key branches.{unknown[0]} (known: {', '.join(KEYS)})")
    d = BranchSettings()
    host = raw.get("host", d.host)
    if host not in HOSTS:
        raise BranchSettingsError(f"{where}: branches.host {host!r} is not one of {', '.join(HOSTS)}")
    remote = raw.get("remote", d.remote)
    if not isinstance(remote, str) or not remote.strip() or remote.startswith("-"):
        raise BranchSettingsError(f"{where}: branches.remote must be the name of a git remote")
    keep = raw.get("keep", [])
    if not isinstance(keep, list) or not all(isinstance(k, str) and k.strip() for k in keep):
        raise BranchSettingsError(f"{where}: branches.keep must be a list of branch globs")
    flags = {}
    for key in ("delete_local", "delete_remote"):
        flags[key] = raw.get(key, getattr(d, key))
        if not isinstance(flags[key], bool):
            raise BranchSettingsError(f"{where}: branches.{key} must be true or false")
    return BranchSettings(host, remote.strip(), tuple(keep), **flags)

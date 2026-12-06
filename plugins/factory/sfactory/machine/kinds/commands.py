"""`commands`: a project's own commands, per stage, run in its checkout with `sh -c`. What no kind covers, and
whatever the product owns itself (its backup with a restore drill, its smoke test, its deployer's timer)."""

from __future__ import annotations

from typing import Any

from ..core import SETUP, Host, MachineError, Part, Piece, Step, StepFailed, known, strings

STAGE_KEYS = {SETUP: ("install", "start"), "teardown": ("backup", "stop", "remove")}


class Commands:
    name = "commands"
    keys = {
        "install": "run once the checkout is there (setup)",
        "start": "start what it runs, check it (setup)",
        "backup": "back up its data (teardown, before anything stops)",
        "stop": "stop what it runs (teardown)",
        "remove": "remove what it installed on this machine (teardown)",
    }

    def parse(self, raw: dict[str, Any], where: str, before: dict[str, Piece]) -> dict[str, Any]:
        known(raw, self.keys, where)
        got = {k: strings(raw, k, where) for k in self.keys}
        if not any(got.values()):
            raise MachineError(f"{where}: no commands (give at least one of {', '.join(self.keys)})")
        return got

    def steps(self, piece: Piece, direction: str, part: Part, host: Host) -> list[Step]:
        out = []
        for stage in STAGE_KEYS[direction]:
            for command in piece.settings.get(stage, []):
                out.append(Step(stage, f"run `{command}` in {part.checkout}", _runner(command, part), piece.name))
        return out


def _runner(command: str, part: Part):
    def run(host: Host) -> None:
        done = host.sh(command, cwd=part.checkout, env=part.env())
        if done.code:
            raise StepFailed(f"`{command}` failed (exit {done.code})")
    return run

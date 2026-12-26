"""Images a person adds to an action (an `images` input): sent with it, read by the run's agent, and forgotten.

The field's value is a JSON list of `{"name", "type", "data"}` (data: base64). The action's check opens it (type, size);
starting the run writes each image to a folder of its own under the state and puts only `{"name", "type", "size",
"path"}` in the run's data and the action log; the folder goes when the run closes, however it ends (`forget`), and
any a closed run left is removed by the upkeep pass (`sweep`: the run log says which run closed). A folder no run
holds is a start's: it carries the workflow id and the time it was staged (`START`), and the pass asks Temporal whether
that start still may make a run (`sweep`'s `may_begin`); when it can't, the folder goes. Nothing else keeps an image."""
from __future__ import annotations

import base64
import binascii
import json
import os
import shutil
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path

from engine import hooks
from engine.factory import runlog, sdlc
from engine.settings import EngineSettings

KIND = sdlc.IMAGES_KIND  # the catalog's input type (the SDLC's vocabulary owns the word)
SIGNATURES = {  # each type the agent can read, and how a file of it begins
    "image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",), "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",)}
START = "start.json"  # in each folder: {"workflow", "staged", "pending"}: the start the files were written for;
# "pending" is the pid of the process still making that start (gone once `settle` says the start is over)
EXTENSION = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}


def encode(items: list[tuple[str, str, bytes]]) -> str:
    """The field's value for (name, type, bytes) images."""
    return json.dumps([{"name": n, "type": t, "data": base64.b64encode(b).decode()} for n, t, b in items])


def from_files(paths: list[str]) -> str:
    """The field's value for image files on disk (the CLI's --image); SystemExit names a file that is no image."""
    items = []
    for path in paths:
        try:
            raw = Path(path).expanduser().read_bytes()
        except OSError as e:
            raise SystemExit(f"factory engine: {path}: {e.strerror or e}") from None
        kind = next((t for t, starts in SIGNATURES.items() if raw.startswith(starts)
                     and (t != "image/webp" or raw[8:12] == b"WEBP")), "")
        if not kind:
            raise SystemExit(f"factory engine: {path}: not a PNG, JPEG, GIF or WebP image")
        items.append((Path(path).name, kind, raw))
    return encode(items)


def read(value: str) -> list[tuple[str, str, bytes]]:
    """The images a field's value holds; ValueError says what is wrong with it (its type, its size, its form)."""
    try:
        listed = json.loads(value)
    except ValueError:
        raise ValueError("the images are not a list of {name, type, data}") from None
    if not isinstance(listed, list) or not all(isinstance(i, dict) for i in listed):
        raise ValueError("the images are not a list of {name, type, data}")
    out = []
    for item in listed:
        name, kind, data = item.get("name"), item.get("type"), item.get("data")
        if not (isinstance(name, str) and name.strip() and isinstance(kind, str) and isinstance(data, str)):
            raise ValueError("each image has a name, a type and its data")
        if kind not in SIGNATURES:
            raise ValueError(f"{name}: an image of {', '.join(sorted(SIGNATURES))}, not {kind}")
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError(f"{name}: its data is not an image's") from None
        if not raw:
            raise ValueError(f"{name}: it is empty")
        if not raw.startswith(SIGNATURES[kind]) or (kind == "image/webp" and raw[8:12] != b"WEBP"):
            raise ValueError(f"{name}: it is not {kind}")
        out.append((name, kind, raw))
    if sum(len(raw) for _, _, raw in out) > hooks.BODY_LIMIT:  # a request holding more is refused before this
        raise ValueError("the images are more than a request holds")
    return out


def stage(settings: EngineSettings, value: str, workflow: str = "") -> str:
    """Write the images to a folder of their own, marked with the `workflow` id they are staged for (and when), and
    return what the run's data keeps of them: a JSON list of `{"name", "type", "size", "path"}` (no bytes)."""
    images = read(value)
    folder = settings.state / "attachments" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    _mark(folder, {"workflow": workflow, "staged": time.time(), "pending": os.getpid()})
    kept = []
    for n, (name, kind, raw) in enumerate(images, 1):
        path = folder / f"{n}{EXTENSION[kind]}"
        path.write_bytes(raw)
        kept.append({"name": name, "type": kind, "size": len(raw), "path": str(path)})
    return json.dumps(kept)


def _mark(folder: Path, mark: Mapping[str, object]) -> None:
    """Write a folder's mark whole or not at all: to a file beside it, swapped in, so a sweep reading it meanwhile sees
    the old mark or the new one, never a part."""
    part = folder / (START + ".part")
    part.write_text(json.dumps(mark))
    os.replace(part, folder / START)


def listed(kept: str) -> list[dict[str, object]]:
    """What a run's data keeps of its images (stage's value); empty when it holds none or can't be read."""
    try:
        got = json.loads(kept) if kept else []
    except ValueError:
        return []
    return [i for i in got if isinstance(i, dict) and isinstance(i.get("path"), str)] if isinstance(got, list) else []


def forget(settings: EngineSettings, data: Mapping[str, str], names: list[str]) -> None:
    """Remove the folders of the images a run's data (under the input `names` that are images) kept. Only a folder
    directly under the state's attachments is removed, whatever the data says."""
    root = (settings.state / "attachments").resolve()
    for name in names:
        for image in listed(data.get(name, "")):
            if (folder := _folder(image, root)) is not None:
                shutil.rmtree(folder, ignore_errors=True)


def _folder(image: Mapping[str, object], root: Path) -> Path | None:
    folder = Path(str(image["path"])).resolve().parent
    return folder if folder.parent == root else None


def forget_unheld(settings: EngineSettings, data: Mapping[str, str], names: list[str]) -> None:
    """`forget` for a start Temporal refused: the folders no run in the run log holds. A refusal that came after an
    earlier try of the same start began its run (a retried call) leaves that run its files."""
    root = (settings.state / "attachments").resolve()
    for name in names:
        for image in listed(data.get(name, "")):
            if (folder := _folder(image, root)) is not None and not runlog.holding(str(folder) + "/"):
                shutil.rmtree(folder, ignore_errors=True)


def settle(settings: EngineSettings, data: Mapping[str, str], names: list[str]) -> None:
    """Say the start the images were staged for is over (Temporal answered, or the call ended): from then on Temporal's
    word on the workflow id decides whether the folder may still be needed. Until then `sweep` leaves it be."""
    root = (settings.state / "attachments").resolve()
    for name in names:
        for image in listed(data.get(name, "")):
            if (folder := _folder(image, root)) is None:
                continue
            try:
                mark = json.loads((folder / START).read_text())
                mark.pop("pending", None)
                _mark(folder, mark)
            except (OSError, ValueError, AttributeError):
                continue


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:  # exists, not ours to signal
        return True
    return True


def _start(folder: Path) -> tuple[str, float, bool] | None:
    """The (workflow, staged time, start still being made) a folder was marked with; None when it has no readable
    mark. A start is being made while the process that staged it lives and has not settled it."""
    try:
        mark = json.loads((folder / START).read_text())
        pending = mark.get("pending")
        return str(mark["workflow"]), float(mark["staged"]), isinstance(pending, int) and _alive(pending)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def sweep(settings: EngineSettings, may_begin: Callable[[str, float], bool]) -> list[str]:
    """Remove each folder that no run can need. One a run holds goes when every run holding it has closed (the net
    for a close that could not remove it). One no run holds is a start's: `may_begin(workflow, staged)` says whether
    that start (the workflow id, staged at that time) may still make a run (Temporal has an open run of the id that
    began after the folder was staged); when it can't (it was never made, or it ended with no run holding the files),
    the folder goes. A start still being made (marked pending by a live process; `settle`) is not asked: Temporal can't
    tell "not made yet" from "never made". A folder with no mark is held to the same: nothing says its start may begin. Returns what went."""
    root = settings.state / "attachments"
    went = []
    for folder in sorted(root.iterdir()) if root.is_dir() else []:
        held = runlog.holding(str(folder.resolve()) + "/")
        if held:
            gone = all(run.ended for run in held)
        else:
            mark = _start(folder)
            gone = mark is None or (not mark[2] and not may_begin(mark[0], mark[1]))
        if gone:
            shutil.rmtree(folder, ignore_errors=True)
            went.append(folder.name)
    return went

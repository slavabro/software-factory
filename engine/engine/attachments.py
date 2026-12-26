"""Images a person adds to an action (an `images` input): sent with it, read by the run's agent, and forgotten.

The field's value is a JSON list of `{"name", "type", "data"}` (data: base64). The action's check opens it (type, size);
starting the run writes each image to a folder of its own under the state and puts only `{"name", "type", "size",
"path"}` in the run's data and the action log; the folder goes when the run closes, however it ends (`forget`), and
any a closed run left is removed by the upkeep pass (`sweep`: the run log says which run closed). Nothing else keeps an
image."""
from __future__ import annotations

import base64
import binascii
import json
import shutil
import uuid
from collections.abc import Mapping
from pathlib import Path

from engine import hooks
from engine.factory import runlog, sdlc
from engine.settings import EngineSettings

KIND = sdlc.IMAGES_KIND  # the catalog's input type (the SDLC's vocabulary owns the word)
SIGNATURES = {  # each type the agent can read, and how a file of it begins
    "image/png": (b"\x89PNG\r\n\x1a\n",), "image/jpeg": (b"\xff\xd8\xff",), "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",)}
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


def stage(settings: EngineSettings, value: str) -> str:
    """Write the images to a folder of their own and return what the run's data keeps of them: a JSON list of
    `{"name", "type", "size", "path"}` (no bytes)."""
    images = read(value)
    folder = settings.state / "attachments" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    kept = []
    for n, (name, kind, raw) in enumerate(images, 1):
        path = folder / f"{n}{EXTENSION[kind]}"
        path.write_bytes(raw)
        kept.append({"name": name, "type": kind, "size": len(raw), "path": str(path)})
    return json.dumps(kept)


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


def sweep(settings: EngineSettings) -> list[str]:
    """Remove each folder whose run the run log shows closed (the one net for a close that could not remove it); a
    folder no run holds yet is a start still being made, and one a run still has open is that run's. Returns what
    went."""
    root = settings.state / "attachments"
    went = []
    for folder in sorted(root.iterdir()) if root.is_dir() else []:
        held = runlog.holding(str(folder.resolve()) + "/")
        if held and all(run.ended for run in held):
            shutil.rmtree(folder, ignore_errors=True)
            went.append(folder.name)
    return went

"""Notes the user pins to a sprite. An append-only log, because the page and agents both write it."""
from __future__ import annotations

import json
import os
import time
import zlib
from pathlib import Path

from . import store
from .doc import GridError, Sprite, is_int

MAX_TEXT = 2000
MAX_BATCH = 50


def log_path(path: Path, create=False) -> Path:
    return store.cache_dir(path, create) / "notes.jsonl"


def _fingerprint(sprite: Sprite, index: int, box) -> int:
    return zlib.crc32(sprite.rgba(index, box).tobytes())


def _sound(event: dict) -> bool:
    """Whether a line has what the rest of this file relies on; a damaged one is left out."""
    def ints(value, count):
        return isinstance(value, list) and len(value) == count and all(map(is_int, value))

    if not is_int(event.get("id")):
        return False
    if event.get("event") == "response":
        return isinstance(event.get("by"), str) and isinstance(event.get("text", ""), str)
    if event.get("event") != "note" or not isinstance(event.get("text"), str) or not ints(event.get("box"), 4):
        return False
    if event.get("ref") is not None:
        return isinstance(event["ref"], str) and "crop" in event
    return isinstance(event.get("frame"), str) and ints(event.get("origin"), 2) and "seen" in event


def _events(path: Path) -> list[dict]:
    try:
        with os.fdopen(store.patiently(store.open_plain, log_path(path), os.O_RDONLY), "rb") as log:
            lines = log.read().decode("utf-8", "replace").split("\n")
    except FileNotFoundError:
        return []
    found = []
    for line in lines:
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue  # a line cut short by a crash loses only itself
        if isinstance(event, dict) and _sound(event):
            found.append(event)
    return found


def _append(path: Path, events: list[dict]) -> None:
    # Escaped to ASCII, so no character in a note can look like a line break. The leading newline
    # closes off a line cut short by a crash; empty lines are ignored.
    data = "\n" + "".join(json.dumps(e) + "\n" for e in events)
    with os.fdopen(store.open_plain(log_path(path, True), os.O_WRONLY | os.O_APPEND | os.O_CREAT), "ab") as out:
        out.write(data.encode("ascii"))


def _text(value) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GridError("a note needs some text")
    if len(value) > MAX_TEXT:
        raise GridError(f"note text is over {MAX_TEXT} characters")
    return value.strip().encode("utf-8", "replace").decode()


def _box(value, width, height) -> list[int]:
    if not (isinstance(value, list) and len(value) == 4 and all(map(is_int, value))):
        raise GridError("a note needs a box [x, y, width, height]")
    x, y, w, h = value
    if x < 0 or y < 0 or w < 1 or h < 1 or x + w > width or y + h > height:
        raise GridError(f"box {value} is off the {width}x{height} picture")
    return value


def add(path: Path, items: list, ref_size=None) -> list[int]:
    """Record a batch of the user's notes. `ref_size(name)` gives a reference's shown size."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH:
        raise GridError(f"send 1 to {MAX_BATCH} notes at a time")
    with store.locked(path):
        sprite = store.read(path)
        last = max((e["id"] for e in _events(path) if e.get("event") == "note"), default=0)
        events = []
        for number, item in enumerate(items, last + 1):
            if not isinstance(item, dict):
                raise GridError("each note must be an object")
            event = {"event": "note", "id": number, "time": time.time(), "text": _text(item.get("text")), "rev": sprite.rev}
            if item.get("ref") is not None:
                link = next((r for r in sprite.references if r["name"] == item["ref"]), None)
                if link is None or ref_size is None:
                    raise GridError(f"no reference {item['ref']!r}")
                event.update(ref=link["name"], file=link["file"], crop=link["crop"], box=_box(item.get("box"), *ref_size(link["name"])))
            else:
                index = next((i for i, f in enumerate(sprite.frames) if f.id == item.get("frame")), None)
                if index is None:
                    raise GridError("that frame no longer exists")
                box, was = item.get("box"), item.get("origin", list(sprite.origin))
                if isinstance(box, list) and len(box) == 4 and isinstance(was, list) and len(was) == 2 and all(map(is_int, box + was)):
                    # The canvas may have been resized between marking and sending.
                    box = [box[0] + sprite.origin[0] - was[0], box[1] + sprite.origin[1] - was[1], *box[2:]]
                box = _box(box, sprite.width, sprite.height)
                event["late"] = item.get("rev", sprite.rev) != sprite.rev
                event.update(frame=item["frame"], box=box, origin=list(sprite.origin),
                             seen=_fingerprint(sprite, index, box))
                mask = item.get("mask")
                if mask is not None:
                    good = isinstance(mask, list) and len(mask) == box[3] and all(
                        isinstance(r, str) and len(r) == box[2] and set(r) <= {"#", "."} for r in mask)
                    if not good:
                        raise GridError("mask must have one row of # and . per row of the box")
                    event["mask"] = mask
            events.append(event)
        _append(path, events)
    return [e["id"] for e in events]


def respond(path: Path, number: int, by: str, text=None, status=None) -> None:
    """Reply to a note, resolve it or reopen it."""
    with store.locked(path):
        if not is_int(number) or number not in {n["id"] for n in listing(path, store.read(path))}:
            raise GridError(f"no note #{number}")
        event = {"event": "response", "id": number, "time": time.time(), "by": by}
        if text is not None:
            event["text"] = _text(text)
        if status is not None:
            event["status"] = status
        _append(path, [event])


def listing(path: Path, sprite: Sprite) -> list[dict]:
    """Every note as it stands now, placed on the current canvas."""
    found: dict[int, dict] = {}
    for e in _events(path):
        if e.get("event") == "note":
            found[e["id"]] = {**e, "open": True, "waiting": True, "thread": []}
        elif e.get("event") == "response" and e.get("id") in found:
            note = found[e["id"]]
            if "text" in e:
                note["thread"].append({"by": e["by"], "text": e["text"]})
            if "status" in e:
                note["open"] = e["status"] == "open"
            note["waiting"] = note["open"] and e["by"] == "user"  # the agent owes the next move
    for note in found.values():
        note["problem"] = None
        if note.get("ref") is not None:
            link = next((r for r in sprite.references if r["name"] == note["ref"]), None)
            if link is None:
                note["problem"] = "that reference was removed"
            elif link["file"] != note.get("file", link["file"]):
                note["problem"] = "that reference name now belongs to another picture"
            elif link["crop"] != note["crop"]:
                note["problem"] = "the reference was cropped differently since"
            continue
        index = next((i for i, f in enumerate(sprite.frames) if f.id == note["frame"]), None)
        note["index"] = index
        x, y, w, h = note["box"]
        x, y = x + sprite.origin[0] - note["origin"][0], y + sprite.origin[1] - note["origin"][1]
        note["box"] = [x, y, w, h]
        if index is None:
            note["problem"] = "its frame was deleted"
        elif x < 0 or y < 0 or x + w > sprite.width or y + h > sprite.height:
            note["problem"] = "part of its area is no longer on the canvas"
        elif _fingerprint(sprite, index, note["box"]) != note["seen"]:
            note["problem"] = "the pixels there have changed since it was written"
        elif note.get("late"):
            note["problem"] = "the sprite changed while the user was writing this"
    return list(found.values())


def describe(note: dict) -> str:
    x, y, w, h = note["box"]
    where = f"reference {note['ref']}" if note.get("ref") is not None else (
        f"frame {note['index']}" if note["index"] is not None else "deleted frame")
    text = f"#{note['id']} {where}, x {x}..{x + w - 1}, y {y}..{y + h - 1}: {note['text']}"
    text += "".join(f"\n    {t['by']}: {t['text']}" for t in note["thread"])
    return text + (f"\n    ({note['problem']})" if note["problem"] else "")


def reminder(path: Path, sprite: Sprite) -> str:
    """Appended to what agents see after drawing or looking."""
    waiting = [n for n in listing(path, sprite) if n["waiting"]]
    if not waiting:
        return ""
    lines = [describe(n) for n in waiting[:5]]
    more = f"\n(and {len(waiting) - 5} more; use notes list)" if len(waiting) > 5 else ""
    return "\nNOTES FROM THE USER waiting for you (reply or resolve with notes):\n" + "\n".join(lines) + more

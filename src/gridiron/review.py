"""Looking before shipping: facts for a review, and a record of exactly which pixels were reviewed."""
from __future__ import annotations

import json
import zlib
from pathlib import Path

import numpy as np

from . import store
from .doc import Sprite, bounds

KEEP = 500

QUESTIONS = """Judge it as a critic, not as its author:
- Does the silhouette alone say what this is? Do the main shapes separate in the brightness row?
- What are the three weakest things here? Name them with coordinates.
Fix those, a few at a time, looking after each edit, then review again. Export when a fresh look finds nothing you would change."""
MOTION = """- In the blue-ghost row, does each frame move where it should and nowhere else? Is the jump from the last frame to the first as smooth as the others?
- Does the planted foot stay on the pink line, and does the head or a limb change size between frames?"""


def _print(sprite: Sprite, index: int) -> int:
    return zlib.crc32(sprite.rgba(index).tobytes(), sprite.width)


def _group_print(sprite: Sprite, indexes) -> int:
    return zlib.crc32(json.dumps([[_print(sprite, i), sprite.frames[i].duration] for i in indexes]).encode())


def _drawing_print(sprite: Sprite) -> int:
    """All the pictures, whatever their order or timing."""
    return zlib.crc32(json.dumps(sorted({_print(sprite, i) for i in range(len(sprite.frames))})).encode())


def _load(path: Path) -> dict:
    try:
        data = json.loads(store.patiently((store.cache_dir(path, create=False) / "reviewed.json").read_bytes))
        reviews = [r for r in data["reviews"] if isinstance(r, dict) and all(isinstance(r.get(k), list) for k in ("codes", "frames")) and "group" in r]
        return {"reviews": reviews, "count": int(data["count"]), "first": data["first"], "rev": int(data["rev"])}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {"reviews": [], "count": 0, "first": None, "rev": 0}


def record(path: Path, sprite: Sprite, indexes: list[int], codes: list[str]) -> None:
    """Remember what the pictures with these codes showed. Call inside store.locked()."""
    seen = _load(path)
    if not seen["count"]:
        seen["first"], seen["rev"] = _drawing_print(sprite), sprite.rev
    seen["count"] += 1
    entry = {"codes": [store._digest(path, code) for code in codes], "frames": [_print(sprite, i) for i in indexes], "group": _group_print(sprite, indexes)}
    seen["reviews"] = [*seen["reviews"][1 - KEEP:], entry]
    store.write_atomic(store.cache_dir(path) / "reviewed.json", json.dumps(seen).encode())


def story(path: Path, sprite: Sprite) -> str:
    """How much looking and revising went into this, for the agent's user to see."""
    seen = _load(path)
    if not seen["count"]:
        return "never reviewed"
    after = 0 if seen["first"] == _drawing_print(sprite) else sprite.rev - seen["rev"]
    text = f"{sprite.rev} saved change(s), {seen['count']} review(s), {after} change(s) made after the first review"
    return text if after else text + ". Nothing was revised after looking: say so to the user, or look again for what is weak"


def unreviewed(path: Path, sprite: Sprite, indexes: list[int], codes) -> list[str]:
    """What the reviews with these codes did not show, of the frames to be exported."""
    digests = {store._digest(path, code) for code in store.split_codes(codes)}
    used = [r for r in _load(path)["reviews"] if set(r.get("codes") or ["none"]) <= digests]  # every page must be seen
    seen = {"frames": {f for r in used for f in r["frames"]}, "groups": {r["group"] for r in used}}
    missing, done = [], set()
    for i in indexes:
        group = [j for j in sprite.group(i) if j in indexes] if len(indexes) > 1 else [i]
        if group[0] in done:
            continue
        done.add(group[0])
        name = sprite.frames[i].animation
        if len(group) == 1:
            if _print(sprite, i) not in seen["frames"]:
                missing.append(f"frame {i} (view with mode review, frame {i})")
        elif _group_print(sprite, group) not in seen["groups"]:
            missing.append(f"animation {name} (view with mode review, animation {name})" if name
                           else f"unnamed frames {', '.join(map(str, group))} (view with mode review, frame {group[0]})")
    return missing


def facts(sprite: Sprite, indexes: list[int]) -> str:
    """Things a picture hides. Observations, not verdicts."""
    lines, looks = [], [sprite.looks(i) for i in indexes]
    for n, i in enumerate(indexes):
        look = looks[n]
        box = bounds(look != 0)
        if box is None:
            lines.append(f"frame {i}: empty")
            continue
        x, y, w, h = box
        said = [f"drawn x {x}..{x + w - 1}, y {y}..{y + h - 1}"]
        edges = [name for name, hit in (("left", x == 0), ("top", y == 0), ("right", x + w == sprite.width),
                                        ("bottom", y + h == sprite.height)) if hit]
        if edges:
            said.append(f"touches the {', '.join(edges)} edge")
        tile = bool((look != 0).all())  # a filled canvas is probably a tile, whose edges meet
        padded = np.pad(look, 1, mode="wrap" if tile else "constant")
        alone = look != 0
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx or dy:
                    alone &= padded[1 + dy : 1 + dy + look.shape[0], 1 + dx : 1 + dx + look.shape[1]] != look
        ys, xs = np.nonzero(alone)
        if len(ys):
            some = " ".join(f"[{a},{b}]" for a, b in list(zip(xs.tolist(), ys.tolist()))[:12])
            said.append(f"{len(ys)} pixel(s) unlike all their neighbours: {some}{' ...' if len(ys) > 12 else ''}")
        if len(indexes) > 1:
            said.append(f"{int((look != looks[n - 1]).sum())} pixels differ from frame {indexes[n - 1]}")
            twins = [indexes[m] for m in range(n) if (looks[m] == look).all()]
            if twins:
                said.append(f"identical to frame {twins[0]}")
        lines.append(f"frame {i}: " + "; ".join(said))
    return "\n".join(lines)

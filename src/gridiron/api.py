"""What agents can do. The MCP server and the command line are both thin wrappers over this."""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from . import ops as drawing
from . import notes as notebook
from . import refs, render, review, store
from .doc import GridError, Sprite, bounds, check_animation_name, check_duration, format_color, is_int, parse_palette

FULL_VIEW = 64  # canvases up to this size are always shown whole
TEXT_CELLS = 64 * 64


@dataclass
class Result:
    text: str
    image: bytes | None = None
    more: list[bytes] = field(default_factory=list)  # further pictures, for long reviews

    @property
    def images(self) -> list[bytes]:
        return ([] if self.image is None else [self.image]) + self.more


def _describe(sprite: Sprite) -> str:
    colors = " ".join(f"{k}={format_color(v)}" for k, v in sprite.palette.items()) or "empty"
    text = f"{sprite.width}x{sprite.height}, {len(sprite.frames)} frame(s), rev {sprite.rev}"
    if named := sprite.animations():
        text += "\nanimations: " + ", ".join(f"{name} = frames {at[0]}..{at[-1]}" for name, at in named.items())
    if len(sprite.parts) > 1:
        text += f"\nparts, back to front: {', '.join(sprite.parts)}"
    text += f"\npalette: {colors}"
    if sprite.references:
        text += "\nreferences: " + ", ".join(r["name"] for r in sprite.references)
    return text


def _text_rows(sprite: Sprite, frame: int, region, part=None) -> str:
    x, y, w, h = region
    if w * h > TEXT_CELLS:
        return f"(rows omitted: {w}x{h} is over {TEXT_CELLS} cells; view a smaller region as text)"
    pad = " " * 5
    lines = [f"x {x}..{x + w - 1}, y {y}..{y + h - 1} (column numbers read downwards)"]
    for unit in (1000, 100, 10):  # the first column is always labelled in full
        if x + w > unit:
            lines.append(pad + "".join(str(i // unit % 10) if i % 10 == 0 or i == x else " " for i in range(x, x + w)))
    lines.append(pad + "".join(str(i % 10) for i in range(x, x + w)))
    lines += [f"{y + i:4d} {row}" for i, row in enumerate(sprite.rows(frame, region, part))]
    return "\n".join(lines)


def _focus(sprite: Sprite, box) -> tuple[int, int, int, int]:
    """The part of the canvas worth showing after changing `box`."""
    if max(sprite.width, sprite.height) <= FULL_VIEW or box is None:
        return 0, 0, sprite.width, sprite.height

    def span(start, size, limit):
        want = min(limit, max(32, size + 8))
        return max(0, min(limit - want, start + size // 2 - want // 2)), want

    (x, w), (y, h) = span(box[0], box[2], sprite.width), span(box[1], box[3], sprite.height)
    return x, y, w, h


def _region(sprite: Sprite, region):
    if region is None:
        return 0, 0, sprite.width, sprite.height
    if not (isinstance(region, (list, tuple)) and len(region) == 4 and all(map(is_int, region))):
        raise GridError("region must be [x, y, width, height]")
    x, y, w, h = region
    if x < 0 or y < 0 or w < 1 or h < 1 or x + w > sprite.width or y + h > sprite.height:
        raise GridError(f"region {list(region)} does not fit the {sprite.width}x{sprite.height} canvas")
    return x, y, w, h


def create(path: Path, width: int, height: int, palette=None, large=False, parts=None) -> Result:
    sprite = Sprite.new(width, height, parse_palette(palette), bool(large), parts)
    with store.locked(path, new=True):
        if path.exists():
            raise GridError(f"{path.name} already exists; draw on it or choose another name")
        store.forget(path)
        store.save(path, sprite)
    return Result(f"created {path.name}: {_describe(sprite)}")


def _hand_over(result: Result, codes: list[str] | None) -> Result:
    """Print the codes in the pictures. The text never repeats them, so they can only be learnt by looking."""
    if codes and result.images:
        first, *rest = [render.with_code(picture, code) for picture, code in zip(result.images, codes, strict=True)]
        result.image, result.more = first, rest
        result.text += "\nThe picture has a code printed at the bottom: give it as seen with your next step."
        if rest:
            result.text += " Each picture has its own; any one will do for an edit, but export needs all of them."
    return result


def _ids(sprite: Sprite, indexes) -> list[str]:
    return [sprite.frames[i].id for i in indexes]


def draw(path: Path, ops: list | None = None, frame=0, palette=None, mirror=False, onion=False, part=None, seen=None) -> Result:
    frames_ = list(dict.fromkeys(frame)) if isinstance(frame, list) and all(map(is_int, frame)) else [frame]
    if frame == []:
        raise GridError("give at least one frame")
    ops = [] if ops is None else ops
    with store.locked(path):
        store.check_seen(path, seen)
        sprite = store.read(path)
        named = [op["frame"] for op in ops if isinstance(op, dict) and "frame" in op] if isinstance(ops, list) else []
        targets = []
        for index in [*frames_, *named]:
            sprite.frame(index)
            if index not in targets:
                targets.append(index)
        if named and all(isinstance(op, dict) and "frame" in op for op in ops):
            targets = [t for t in targets if t in named]
        targets.sort()
        before, keys = {i: sprite.looks(i) for i in targets}, dict(sprite.palette)
        old = {i: {name: cel.copy() for name, cel in sprite.frame(i).cels.items()} for i in targets}
        recolored = 0
        for key, rgba in parse_palette(palette, sprite.palette).items():
            recolored += key in sprite.palette and sprite.palette[key] != rgba
            sprite.palette[key] = rgba
        drawing.apply(sprite, frames_, ops, bool(mirror), part)
        heads, boxes, touched_any, lone_part = [], {}, False, None
        for i in targets:
            head, boxes[i], touched_parts = _what_changed(sprite, i, before[i], old[i])
            heads.append(head)
            touched_any |= bool(touched_parts)
            lone_part = touched_parts[0] if len(sprite.parts) > 1 and len(touched_parts) == 1 else None
        if len(targets) == 1:
            box = boxes[targets[0]]
            region = _focus(sprite, box)
            result = _picture(sprite, targets[0], region, onion)
            label = f"\npart {lone_part} alone:\n" if lone_part else "\nall parts together:\n" if len(sprite.parts) > 1 else "\n"
            rows = (label + _text_rows(sprite, targets[0], box, lone_part)) if box else ""
        else:
            (result, shown), rows, region = _frames_picture(sprite, targets), "", None
        # Codes before saving, here and below: if one of the two fails, it is safe to look and try again.
        changes = touched_any or keys != sprite.palette
        if changes:
            store.check_writable(path)
        code = store.issue_codes(path, True, _ids(sprite, targets if len(targets) == 1 else shown), region)
        if changes:
            store.save(path, sprite)
    if recolored and len(sprite.frames) > 1:
        heads.append(f"{recolored} palette color(s) changed in every frame")
    result.text = "\n".join(heads) + f"\n{_describe(sprite)}{rows}{result.text}{notebook.reminder(path, sprite)}"
    return _hand_over(result, code)


def _what_changed(sprite: Sprite, frame: int, before, old):
    changed = sprite.looks(frame) != before
    box = bounds(changed)
    top, drawn, erased, rekeyed = sprite.frame(frame).pixels, 0, 0, 0
    parts_touched, hidden = [], {}
    for name, cel in sprite.frame(frame).cels.items():
        touched = cel != old[name]
        if touched.any():
            parts_touched.append(name)
            gone, new = int((touched & (cel == 0)).sum()), int((touched & (old[name] == 0)).sum())
            erased, drawn, rekeyed = erased + gone, drawn + new, rekeyed + int(touched.sum()) - gone - new
            if covered := int((touched & (cel != 0) & (top != cel)).sum()):
                hidden[name] = covered
    if box:
        x, y, w, h = box
        head = f"frame {frame}: {int(changed.sum())} pixel(s) changed in x {x}..{x + w - 1}, y {y}..{y + h - 1}"
    elif parts_touched:
        head = (f"frame {frame}: nothing looks different, but on {', '.join(parts_touched)} {drawn} pixel(s) were drawn, "
                f"{erased} erased and {rekeyed} given another key")
    else:
        head = f"frame {frame}: no pixels changed"
    for name, covered in hidden.items():
        head += f"; {covered} of the pixels drawn on {name} are hidden behind parts in front of it"
    return head, box, parts_touched


def _frames_picture(sprite: Sprite, indexes: list[int], onion=False) -> tuple[Result, list[int]]:
    """A picture of whole frames, and which of them it managed to show."""
    full = 0, 0, sprite.width, sprite.height
    if len(indexes) == 1:
        return _picture(sprite, indexes[0], full, onion and sprite.before(indexes[0]) is not None), indexes
    try:
        return Result(f"\nshowing frames {', '.join(map(str, indexes))}", render.png(render.strip_view(sprite, indexes))), indexes
    except GridError:
        result = _picture(sprite, indexes[0], full)
        result.text += f"\nshowing only frame {indexes[0]}: the {len(indexes)} frames are too large for one picture; view the others"
        return result, indexes[:1]


def _picture(sprite: Sprite, frame: int, region, onion=False) -> Result:
    ghost = sprite.before(frame) if onion else None
    image = render.grid_view(sprite, frame, region, onion=ghost)
    note = image.info.get("note")
    if onion and not note:
        note = f"blue ghost: frame {ghost}, the one before" if ghost is not None else (
            "no ghost: this frame has no other frame to follow in its animation")
    return Result(f"\n{note}" if note else "", render.png(image))


def view(path: Path, frame: int = 0, region=None, mode: str = "grid", text=False, onion=False,
         animation=None, part=None) -> Result:
    for _ in range(4):
        sprite = store.read(path)
        rev, reminder = sprite.rev, notebook.reminder(path, sprite)  # worked out before parts are taken away
        if part is not None:
            if mode not in ("grid", "strip"):
                raise GridError(f"part only works with mode grid or strip, not {mode}")
            name = sprite.part(part)
            for item in sprite.frames:
                item.cels = {name: item.cels[name]}
        if mode == "review":
            result, codes = _review(path, sprite, frame, region, text, onion, animation)
        else:
            result = _view(sprite, frame, region, mode, text, onion, animation)
            shown = _chosen(sprite, animation) if mode == "strip" else [frame]
            codes = store.code_for_look(path, rev, _ids(sprite, shown), region) if result.images else []
        if codes is not None:
            break  # otherwise the sprite changed while this was being drawn: show it as it is now
    else:
        raise GridError("this sprite keeps changing while it is being drawn for you; another agent may be editing it. Try again")
    result.text += reminder
    return _hand_over(result, codes)


def _review(path: Path, sprite: Sprite, frame, region, text, onion, animation) -> tuple[Result, list[str] | None]:
    if region is not None or text or onion:
        raise GridError("review shows whole frames with ghosts already; it takes only frame or animation")
    indexes = _chosen(sprite, animation) if animation is not None else sprite.group(frame)
    pages = render.review_view(sprite, indexes)
    note = f"\n{pages[0].info['note']}" + (f", on {len(pages)} pictures: look at all of them" if len(pages) > 1 else "")
    try:
        with store.locked(path):
            if store.read(path).rev != sprite.rev:
                return Result(""), None
            codes = store.issue_codes(path, False, _ids(sprite, indexes), count=len(pages))
            review.record(path, sprite, indexes, codes)
    except OSError:
        codes = []
        note += "\nTHIS REVIEW COULD NOT BE RECORDED: the folder is read-only, so it cannot be used for export. Copy the sprite somewhere writable"
    motion = f"\n{review.MOTION}" if len(indexes) > 1 else ""
    rows = "Top to bottom: plain, previous frame as a blue ghost, silhouette, brightness" if motion else \
        "Left to right: plain, silhouette, brightness"
    return Result(
        f"review of frame(s) {', '.join(map(str, indexes))}. {rows}. Below: true size on dark, middle and light.{note}\n"
        f"{review.facts(sprite, indexes)}\n{review.QUESTIONS}{motion}\n{_describe(sprite)}", render.png(pages[0]), [render.png(p) for p in pages[1:]]), codes


def _chosen(sprite: Sprite, animation) -> list[int]:
    if animation is None:
        return list(range(len(sprite.frames)))
    named = sprite.animations()
    if animation not in named:
        raise GridError(f"no animation {animation!r}; there are: {', '.join(named) or 'none yet'}")
    return named[animation]


def _view(sprite: Sprite, frame, region, mode, text, onion, animation) -> Result:
    sprite.frame(frame)
    if mode not in ("grid", "strip", "tile"):
        raise GridError("mode must be grid, strip (all frames), tile (repeated 3x3) or review")
    if mode != "grid" and (region is not None or text):
        raise GridError(f"region and text only work with mode grid, not {mode}")
    if onion and (mode != "grid" or text):
        raise GridError("onion only works with the grid picture")
    if animation is not None and mode != "strip":
        raise GridError("animation chooses the frames for mode strip; use frame here")
    if mode == "strip":
        return Result(_describe(sprite), render.png(render.strip_view(sprite, _chosen(sprite, animation))))
    if mode == "tile":
        return Result(_describe(sprite), render.png(render.tile_view(sprite, frame)))
    area = _region(sprite, region)
    if text:
        return Result(f"frame {frame} of {_describe(sprite)}\n{_text_rows(sprite, frame, area)}")
    result = _picture(sprite, frame, area, onion)
    result.text = f"frame {frame} of {_describe(sprite)}{result.text}"
    return result


def frames(path: Path, action: str, frame=None, to=None, duration=None, name=None, count=1) -> Result:
    if not is_int(count) or not 1 <= count <= 64:
        raise GridError("count must be 1 to 64")
    if count > 1 and action not in ("add", "copy"):
        raise GridError("count only goes with add or copy")
    if name:
        check_animation_name(name)
    with store.locked(path):
        sprite = store.read(path)
        if action == "add":
            made = [sprite.add_frame(at=None if to is None else to + n, duration=duration, animation=name or None) for n in range(count)]
            said = f"added empty frame(s) {', '.join(map(str, made))}"
        elif action == "copy":
            source, made = sprite.frame(_need(frame, "frame")), []
            for n in range(count):
                at = sprite.add_frame(copy_from=sprite.frames.index(source), at=None if to is None else to + n,
                                      duration=duration, animation=name)
                sprite.frames[at].animation = sprite.frames[at].animation or None  # an empty name means none
                made.append(at)
            said = f"copied frame {frame} to new frame(s) {', '.join(map(str, made))}"
        elif action == "remove":
            sprite.frame(_need(frame, "frame"))
            if len(sprite.frames) == 1:
                raise GridError("a sprite needs at least one frame")
            del sprite.frames[frame]
            said = f"removed frame {frame}"
        elif action == "move":
            sprite.frame(_need(frame, "frame"))
            sprite.frame(_need(to, "to"))
            sprite.frames.insert(to, sprite.frames.pop(frame))
            said = f"moved frame {frame} to {to}"
        elif action == "duration":
            chosen = sprite.frames if frame is None else [sprite.frame(frame)]
            for item in chosen:
                item.duration = check_duration(duration)
            said = f"set {'every frame' if frame is None else f'frame {frame}'} to {duration} ms"
        elif action == "name":
            first, last = _need(frame, "frame"), frame if to is None else to
            sprite.frame(first), sprite.frame(last)
            if last < first:
                raise GridError("to must not be before frame")
            for item in sprite.frames[first : last + 1]:
                item.animation = _need(name, "name") or None
            said = f"frames {first}..{last} are now {name}" if name else f"frames {first}..{last} have no animation name"
        else:
            raise GridError("action must be add, copy, remove, move, duration or name")
        sprite.check_animations()
        store.save(path, sprite)
    times = ", ".join(f"{i} {f.animation or '(unnamed)'} {f.duration}ms" for i, f in enumerate(sprite.frames))
    return Result(f"{said}; frames now {times}")


def _need(value, name):
    if value is None:
        raise GridError(f"this action needs {name}")
    return value


def parts(path: Path, action: str, names=None, part=None, behind=None, frame=None, region=None, rows=None,
          seen=None) -> Result:
    """Divide a sprite into named pieces that can be drawn and moved separately in each frame."""
    def only():
        if not isinstance(names, list) or len(names) != 1:
            raise GridError("names must hold exactly one new name")
        return names[0]

    with store.locked(path):
        store.check_seen(path, seen)
        sprite = store.read(path)
        at = None if behind is None else sprite.parts.index(sprite.part(behind))
        if action == "add":
            sprite.add_parts(names, at)
            said = f"added {', '.join(names)}"
        elif action == "remove":
            name = sprite.part(_need(part, "part"))
            if len(sprite.parts) == 1:
                raise GridError("a sprite needs at least one part")
            sprite.parts.remove(name)
            said = f"removed {name} from every frame"
        elif action == "rename":
            name, new = sprite.part(part), only()
            Sprite.new(1, 1, parts=[new])  # checks the name
            if new in sprite.parts:
                raise GridError(f"there is already a part called {new}")
            sprite.parts[sprite.parts.index(name)] = new
            for item in sprite.frames:
                item.cels[new] = item.cels.pop(name)
            said = f"renamed {name} to {new}"
        elif action == "order":
            if not isinstance(names, list) or sorted(map(str, names)) != sorted(sprite.parts):
                raise GridError(f"names must list every part once, back to front; now: {', '.join(sprite.parts)}")
            sprite.parts, said = list(names), "reordered"
        elif action == "split":
            source, new = sprite.part(part), only()
            x, y, w, h = _region(sprite, region)
            mask = _mask(rows, w, h)
            chosen = sprite.frames if frame is None else [sprite.frame(frame)]
            sprite.add_parts([new], sprite.parts.index(source) + 1 if at is None else at)
            counts = []
            for item in chosen:
                old = item.cels[source][y : y + h, x : x + w]
                take = mask & (old != 0)
                item.cels[new][y : y + h, x : x + w][take] = old[take]
                old[take] = 0
                counts.append(int(take.sum()))
            if not any(counts):
                raise GridError(f"nothing is drawn on {source} there")
            each = ", ".join(f"frame {sprite.frames.index(item)}: {n}" for item, n in zip(chosen, counts))
            said = (f"moved pixels from {source} to {new} ({each}). {source} now has a hole behind {new}; "
                    "draw what should show there when it moves")
        else:
            raise GridError("action must be add, remove, rename, order or split")
        sprite.arrange()
        everywhere = action == "split" and frame is None and len(sprite.frames) > 1
        result, shown = _frames_picture(sprite, list(range(len(sprite.frames))) if everywhere else [frame or 0])
        store.check_writable(path)
        code = store.issue_codes(path, True, _ids(sprite, shown))
        store.save(path, sprite)
    result.text = f"{said}\n{_describe(sprite)}{result.text}"
    return _hand_over(result, code)


def _mask(rows, w, h) -> np.ndarray:
    if rows is None:
        return np.ones((h, w), bool)
    good = isinstance(rows, list) and len(rows) == h and all(isinstance(r, str) and len(r) == w and set(r) <= {"#", "."} for r in rows)
    if not good:
        raise GridError(f"rows must be {h} strings of {w} characters: # takes the pixel, . leaves it")
    return np.array([[c == "#" for c in r] for r in rows])


def pose(path: Path, moves: list, seen=None) -> Result:
    """Shift parts, each by its own amount, in one or more frames. All or nothing."""
    if not isinstance(moves, list) or not moves:
        raise GridError('moves must be a list like {"frame": 1, "part": "head", "by": [0, -1]}')
    with store.locked(path):
        store.check_seen(path, seen)
        sprite, touched = store.read(path), []
        for i, move in enumerate(moves):
            if not isinstance(move, dict) or not {"part", "by"} <= set(move) <= {"frame", "part", "by"}:
                raise GridError(f"nothing was moved: move {i} needs part and by, and may have frame")
            frame = move.get("frame", 0)
            try:
                drawing.apply(sprite, [frame], [{"op": "move", "by": move["by"]}], part=move["part"])
            except GridError as e:
                raise GridError(f"nothing was moved: move {i}: {str(e).replace('nothing was drawn: operation 0 (move): ', '').replace('; move less, or set clip=true to lose them', '')}") from None
            touched.append(frame)
        result, shown = _frames_picture(sprite, sorted(set(touched)), onion=True)  # before saving, in case it cannot be made
        store.check_writable(path)
        code = store.issue_codes(path, True, _ids(sprite, shown))
        store.save(path, sprite)
    result.text = f"moved {len(moves)} part(s)\n{_describe(sprite)}{result.text}{notebook.reminder(path, sprite)}"
    return _hand_over(result, code)


def resize(path: Path, left=0, right=0, top=0, bottom=0, clip=False, seen=None) -> Result:
    if not any((left, right, top, bottom)):
        raise GridError("say how many pixels to add on the left, right, top or bottom (negative cuts off)")
    with store.locked(path):
        store.check_seen(path, seen)
        sprite = store.read(path)
        sprite.resize(left, right, top, bottom, bool(clip))
        store.check_writable(path)
        code = store.issue_codes(path, True, _ids(sprite, [0]), _focus(sprite, None))
        store.save(path, sprite)
    result = _picture(sprite, 0, _focus(sprite, None))
    moved = f"; what was at x 0, y 0 is now at x {left}, y {top}" if left or top else ""
    result.text = f"every frame resized{moved}\n{_describe(sprite)}{result.text}"
    return _hand_over(result, code)


def undo(path: Path, steps: int = 1, seen=None) -> Result:
    if not is_int(steps) or steps < 1:
        raise GridError("steps must be 1 or more")
    def changed(sprite, before):
        old = {f.id: i for i, f in enumerate(before.frames)}
        if (before.width, before.height) == (sprite.width, sprite.height):  # otherwise frames cannot be compared
            for i, item in enumerate(sprite.frames):
                if item.id in old and (diff := sprite.looks(i) != before.looks(old[item.id])).any():
                    return i, bounds(diff)
        return 0, None

    def showing(sprite, before):
        index, box = changed(sprite, before)
        return _ids(sprite, [index]), _focus(sprite, box)

    sprite, done, before, code = store.undo(path, steps, seen, showing)
    shown, box = changed(sprite, before)
    result = _picture(sprite, shown, _focus(sprite, box))
    result.text = f"undid {done} step(s). Frame {shown} of {_describe(sprite)}{result.text}"
    return _hand_over(result, code)


def export(path: Path, output: Path, kind: str = "png", frame: int = 0, scale: int = 1, overwrite=False,
           animation=None, reviewed=True, seen=None) -> Result:
    def load():
        sprite = store.read(path)
        sprite.frame(frame)
        return sprite, [frame] if kind == "png" else _chosen(sprite, animation)

    sprite, wanted = load()
    missing = review.unreviewed(path, sprite, wanted, seen) if reviewed else []
    if missing:
        raise GridError(f"not exported: {', '.join(missing)} has not been reviewed as it is now, or seen does not "
                        "hold the code printed in that review. Judge the review honestly, fix what is weak, review again, then "
                        "export with seen set to the code on every picture of it")
    if animation is not None:
        if kind == "png":
            raise GridError("animation goes with kind gif or sheet; for one png give frame")
        sprite = replace(sprite, frames=[sprite.frames[i] for i in _chosen(sprite, animation)])
    if not is_int(scale) or not 1 <= scale <= 64:
        raise GridError("scale must be a whole number from 1 to 64")
    if kind not in ("png", "sheet", "gif"):
        raise GridError("kind must be png (one frame), sheet (all frames plus JSON) or gif")
    suffix = ".gif" if kind == "gif" else ".png"
    if output.suffix.lower() != suffix:
        raise GridError(f"a {kind} export must be named *{suffix}")
    count = 1 if kind == "png" else len(sprite.frames)
    if sprite.width * sprite.height * scale * scale * count > 100_000_000:
        raise GridError("that export would be over 100 million pixels; use a smaller scale")
    if kind == "gif" and max(sprite.width, sprite.height) * scale > 65_535:
        raise GridError("a GIF can be at most 65535 pixels wide or high; use a smaller scale")
    if not output.parent.is_dir():
        raise GridError(f"folder {output.parent} does not exist")
    if kind == "png":
        files = {output: render.export_png(sprite, frame, scale)}
    elif kind == "gif":
        files = {output: render.export_gif(sprite, scale)}
    else:
        image, meta = render.export_sheet(sprite, scale, output.name)
        files = {output: image, output.with_suffix(".json"): meta.encode()}
    linked = {store.real(path.parent / r["file"]) for r in sprite.references}
    taken = [f for f in files if f.exists()]
    for f in taken:  # overwrite only ever replaces an untouched earlier export, never someone's art or a sprite
        if f.is_dir() or store.real(f) in linked or not store.is_unchanged_export(f):
            raise GridError(f"{f.name} already exists and is not an unchanged earlier export, so it will not be replaced; choose another name")
    if taken and not overwrite:
        raise GridError(f"{', '.join(f.name for f in taken)} already exists; set overwrite=true to replace it")
    for file, data in files.items():
        store.exported(file, data)
    said = "wrote " + ", ".join(str(f) for f in files)
    if kind == "gif" and len(sprite.animations()) > 1:
        said += f"\nthis GIF plays every animation in a row ({', '.join(sprite.animations())}); give animation to export one"
    if kind == "gif":
        w, h = sprite.width * scale, sprite.height * scale
        clear = "transparent background" if any((f.pixels == 0).any() for f in sprite.frames) else "opaque"
        said += f"\n{w}x{h}, {len(sprite.frames)} frames, loops forever, {clear}"
        rounded = [i for i, f in zip(wanted, sprite.frames) if render.gif_time(f.duration) != f.duration]
        if rounded:
            said += f"\nGIF times are in steps of 10 ms, at least 20: frame(s) {rounded} were rounded"
        if any(0 < c[3] < 255 for c in sprite.palette.values()):
            said += "\nGIF has no partial transparency: see-through colors became solid or clear"
    return Result(f"{said}\nhistory: {review.story(path, sprite)}")


def open_reference(path: Path, item: dict, root: Path | None = None) -> refs.Reference:
    target = store.real(path.parent / item["file"])
    if root is not None and not target.is_relative_to(store.real(root)):
        raise GridError(f"reference {item['name']} points outside {root}")
    return refs.Reference(target, item["crop"])


def reference(path: Path, action: str, name=None, file: Path | None = None, region=None, new_name=None,
              root: Path | None = None, by_user=False) -> Result:
    """Link, look at and crop reference art. With `root`, pictures outside it are refused."""
    if action not in ("add", "view", "crop", "colors", "remove", "list"):
        raise GridError("action must be add, view, crop, colors, remove or list")
    if region is not None and not (
        isinstance(region, (list, tuple)) and len(region) == 4 and all(map(is_int, region))
    ):
        raise GridError("region must be [x, y, width, height] in pixels of the picture as shown")

    def find(sprite):
        if not sprite.references:
            raise GridError("this sprite has no references; use action add with a picture file")
        if name is None and len(sprite.references) == 1:
            return sprite.references[0]
        for item in sprite.references:
            if item["name"] == name:
                return item
        raise GridError(f"no reference {name!r}; there are: {', '.join(r['name'] for r in sprite.references)}")

    def open_(item):
        return open_reference(path, item, root)

    def check_name(sprite, wanted):
        if not re.fullmatch(r"[\w -]{1,40}", wanted):
            raise GridError(f"name {wanted!r} must be 1 to 40 letters, digits, spaces, - or _")
        if any(r["name"] == wanted for r in sprite.references):
            raise GridError(f"there is already a reference called {wanted}")

    def shown(ref, item):
        w, h = ref.shown
        return f"{item['name']}: shown at {w}x{h}; give regions in these pixels"

    if action in ("view", "colors", "list"):
        sprite = store.read(path)
        if action == "list":
            lines = [f"{r['name']}: {r['file']}" + (f", crop {r['crop']}" if r["crop"] else "") for r in sprite.references]
            return Result("\n".join(lines) or "no references")
        item = find(sprite)
        ref = open_(item)
        if action == "colors":
            found = "\n".join(f"{color} {share:.1f}%" for color, share in ref.colors(region))
            return Result(f"main colors of {item['name']}{f' in {list(region)}' if region else ''} (suggestions only):\n{found}")
        note = shown(ref, item) if region is None else (
            f"{item['name']}, zoomed to {list(region)}. Regions are still in pixels of the full {ref.shown[0]}x{ref.shown[1]} view")
        return Result(note, render.png(ref.picture(region)))  # no code: seeing the art is not seeing the sprite

    with store.locked(path):
        sprite = store.read(path)
        if action == "remove":
            item = find(sprite)
            sprite.references.remove(item)
            result = Result(f"unlinked {item['name']}; the picture file is untouched")
        elif action == "add":
            source = Path(_need(file, "file"))
            wanted = name or re.sub(r"[^\w -]", "-", source.stem)[:40]
            check_name(sprite, wanted)
            try:
                relative = Path(os.path.relpath(store.real(source), store.real(path.parent))).as_posix()
            except ValueError:
                raise GridError("the picture is on another drive; copy it into the sprite's folder first") from None
            item = {"name": wanted, "file": relative, "crop": None}
            ref = open_(item)
            sprite.references.append(item)
            result = Result(f"linked {shown(ref, item)}\n{refs.ADVICE}", render.png(ref.picture()))
        else:
            item = find(sprite)
            if region is None:
                crop = None
            else:
                crop = open_(item).saved_crop(region)
            if new_name is not None:
                check_name(sprite, new_name)
                item = {"name": new_name, "file": item["file"], "crop": crop}
                sprite.references.append(item)
            else:
                item["crop"] = crop
            ref = open_(item)
            result = Result(f"cropped {shown(ref, item)}", render.png(ref.picture()))
        store.check_writable(path)
        # New art to work from cancels earlier codes, so that nothing is drawn before it has been seen.
        # When the user adds it, no agent was sent the picture: a note tells them about it instead.
        code = store.issue_codes(path, True) if result.images and not by_user else None
        store.save(path, sprite, remember=False, drawing=False)
    return _hand_over(result, code)


def notes(path: Path, action: str, id=None, text=None, seconds: int = 45, root: Path | None = None,
          seen=None) -> Result:
    """The agent's side of the conversation about a sprite."""
    if action not in ("list", "show", "reply", "resolve", "wait"):
        raise GridError("action must be list, show, reply, resolve or wait")
    if action in ("reply", "resolve"):
        if action == "reply":
            _need(text, "text")
        else:  # saying it is fixed comes after seeing that it is
            with store.locked(path):
                sprite = store.read(path)
                about = next((n for n in notebook.listing(path, sprite) if n["id"] == id), None)
                place = None, None
                if about and about.get("index") is not None:
                    x, y, w, h = about["box"]  # part of it may have been cropped away since
                    left, top = min(max(x, 0), sprite.width), min(max(y, 0), sprite.height)
                    right, bottom = max(left, min(x + w, sprite.width)), max(top, min(y + h, sprite.height))
                    gone = right == left or bottom == top
                    place = about["frame"], None if gone else [left, top, right - left, bottom - top]
                store.check_seen(path, seen, *place)
        notebook.respond(path, _need(id, "id"), "agent", text, "resolved" if action == "resolve" else None)
        sprite = store.read(path)
        note = next(n for n in notebook.listing(path, sprite) if n["id"] == id)
        others = "\nThis sprite has other frames. If the comment applies to them too, fix them or tell the user you left them." \
            if len(sprite.frames) > 1 else ""
        return Result(f"note #{id} {'resolved' if action == 'resolve' else 'answered'}. The whole conversation, "
                      f"in case the user added something:\n{notebook.describe(note)}{others}")
    if action == "wait":
        if not is_int(seconds) or not 0 <= seconds <= 86_400:
            raise GridError("seconds must be 0 to 86400")
        end = time.monotonic() + seconds
        while True:
            sprite = store.read(path)
            waiting = [n for n in notebook.listing(path, sprite) if n["waiting"]]
            if waiting:
                return Result("\n".join(map(notebook.describe, waiting)))
            if time.monotonic() >= end:
                return Result(f"no new notes in {seconds} seconds; wait again or carry on")
            time.sleep(min(0.5, max(0.0, end - time.monotonic())))
    sprite = store.read(path)
    every = notebook.listing(path, sprite)
    if action == "list":
        return Result("\n".join(notebook.describe(n) for n in every if n["open"]) or "no open notes")
    note = next((n for n in every if n["id"] == _need(id, "id")), None)
    if note is None:
        raise GridError(f"no note #{id}")
    if note.get("ref") is not None:
        if note["problem"]:
            return Result(notebook.describe(note))
        picture = reference(path, "view", note["ref"], region=note["box"], root=root)
        return Result(f"{notebook.describe(note)}\n{picture.text}", picture.image)
    x, y, w, h = note["box"]
    if note["index"] is None or x < 0 or y < 0 or x + w > sprite.width or y + h > sprite.height:
        return Result(notebook.describe(note))
    region = _focus(sprite, note["box"])
    picture = render.grid_view(sprite, note["index"], region, marks=_cells(note))
    said = notebook.describe(note) + "\n(the marked pixels are ringed in yellow)"
    return _hand_over(Result(said, render.png(picture)), store.code_for_look(path, sprite.rev, [note["frame"]], region))


def _cells(note):
    x, y, w, h = note["box"]
    mask = note.get("mask") or ["#" * w] * h
    return {(x + i, y + j) for j, row in enumerate(mask) for i, c in enumerate(row) if c == "#"}

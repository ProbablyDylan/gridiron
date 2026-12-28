"""Drawing operations. Each produces a patch: an origin plus codes, where -1 leaves a pixel alone."""
from __future__ import annotations

import unicodedata

import numpy as np

from .doc import CLEAR, KEEP, GridError, Sprite, is_int

FIELDS = {  # op -> (required, optional)
    "rows": ({"x", "y", "rows"}, {"clip"}),
    "pixels": ({"color", "at"}, {"clip"}),
    "line": ({"color", "from", "to"}, {"clip"}),
    "rect": ({"color", "x", "y", "w", "h"}, {"fill", "clip"}),
    "fill": ({"color", "at"}, set()),
    "clear": (set(), {"x", "y", "w", "h"}),
    "tint_outline": ({"from", "to"}, {"x", "y", "w", "h"}),
    "move": ({"by"}, {"x", "y", "w", "h", "copy", "clip"}),
}


def _int(op, name, low=None):
    value = op[name]
    if not is_int(value):
        raise GridError(f"{name} must be a whole number, not {value!r}")
    if low is not None and value < low:
        raise GridError(f"{name} must be at least {low}, not {value}")
    return value


def _point(value, name="point"):
    if not (isinstance(value, (list, tuple)) and len(value) == 2 and all(map(is_int, value))):
        raise GridError(f"{name} must be [x, y] whole numbers, not {value!r}")
    return value[0], value[1]


def _points_patch(points, code, sprite, clip):
    on = [p for p in points if 0 <= p[0] < sprite.width and 0 <= p[1] < sprite.height]
    if len(on) < len(points) and not clip:
        off = next(p for p in points if not (0 <= p[0] < sprite.width and 0 <= p[1] < sprite.height))
        raise GridError(f"{list(off)} is off the {sprite.width}x{sprite.height} canvas (set clip=true to allow it)")
    points = on
    if not points:
        return 0, 0, np.full((0, 0), -1, np.int16)
    xs, ys = zip(*points)
    x0, y0 = min(xs), min(ys)
    patch = np.full((max(ys) - y0 + 1, max(xs) - x0 + 1), -1, np.int16)
    patch[np.array(ys) - y0, np.array(xs) - x0] = code
    return x0, y0, patch


def _rows(op, sprite, pixels):
    rows = op["rows"]
    if isinstance(rows, str):
        rows = rows.strip("\n").split("\n")
    if not isinstance(rows, list) or not rows or not all(isinstance(r, str) for r in rows):
        raise GridError("rows must be a non-empty list of strings")
    rows = ["".join(r.split()) for r in rows]
    width = max(set(map(len, rows)), key=[len(r) for r in rows].count)
    wrong = [f"row {i} has {len(r)}" for i, r in enumerate(rows) if len(r) != width]
    if wrong:
        raise GridError(f"rows must all be the same width; most have {width} but " + ", ".join(wrong[:8]))
    if not width:
        raise GridError("rows are empty")
    codes = {CLEAR: 0, KEEP: -1, **{k: i for i, k in enumerate(sprite.palette, 1)}}
    for i, row in enumerate(rows):
        for j, char in enumerate(row):
            if char not in codes:
                raise GridError(f"rows: row {i}, column {j}: " + _unknown(sprite, char))
    return _int(op, "x"), _int(op, "y"), np.array([[codes[c] for c in r] for r in rows], np.int16)


def _unknown(sprite, char):
    if not char.isascii():
        name = unicodedata.name(char, "an unnamed character").lower()
        return f"{char!r} is not a plain letter but {name}, which can look the same; retype it with an ordinary keyboard letter"
    return f"color key {char!r} is not in the palette (keys: {' '.join(sprite.palette) or 'none yet'})"


def _pixels(op, sprite, pixels):
    at = op["at"]
    if isinstance(at, (list, tuple)) and len(at) == 2 and all(map(is_int, at)):
        at = [at]
    if not isinstance(at, list) or not at:
        raise GridError("at must be a list of [x, y] points")
    return _points_patch([_point(p) for p in at], sprite.index(op["color"]), sprite, op.get("clip"))


def _line(op, sprite, pixels):
    (x, y), (x1, y1) = _point(op["from"], "from"), _point(op["to"], "to")
    limit = 4 * (sprite.width + sprite.height)
    if max(abs(v) for v in (x, y, x1, y1)) > limit:
        raise GridError(f"line ends are too far off the canvas (limit {limit})")
    dx, dy = abs(x1 - x), -abs(y1 - y)
    sx, sy, err, points = 1 if x < x1 else -1, 1 if y < y1 else -1, dx + dy, []
    while True:
        points.append((x, y))
        if (x, y) == (x1, y1):
            break
        twice = 2 * err
        if twice >= dy:
            err, x = err + dy, x + sx
        if twice <= dx:
            err, y = err + dx, y + sy
    return _points_patch(points, sprite.index(op["color"]), sprite, op.get("clip"))


def _rect(op, sprite, pixels):
    x, y, w, h = _int(op, "x"), _int(op, "y"), _int(op, "w", 1), _int(op, "h", 1)
    code = sprite.index(op["color"])
    if w > 4 * sprite.width or h > 4 * sprite.height:
        raise GridError(f"a {w}x{h} rect is far larger than the canvas")
    patch = np.full((h, w), code, np.int16)
    if not op.get("fill", True):
        patch[1:-1, 1:-1] = -1
    return x, y, patch


def _fill(op, sprite, pixels):
    x, y = _point(op["at"], "at")
    if not (0 <= x < sprite.width and 0 <= y < sprite.height):
        raise GridError(f"[{x}, {y}] is off the {sprite.width}x{sprite.height} canvas")
    match = pixels == pixels[y, x]
    patch = np.full(pixels.shape, -1, np.int16)
    code, stack = sprite.index(op["color"]), [(x, y)]
    while stack:  # scanline fill, 4-connected
        cx, cy = stack.pop()
        if not match[cy, cx]:
            continue
        left, right = cx, cx
        while left > 0 and match[cy, left - 1]:
            left -= 1
        while right < sprite.width - 1 and match[cy, right + 1]:
            right += 1
        match[cy, left : right + 1] = False
        patch[cy, left : right + 1] = code
        for ny in (cy - 1, cy + 1):
            if 0 <= ny < sprite.height:
                span = match[ny, left : right + 1]
                starts = np.flatnonzero(span & ~np.concatenate(([False], span[:-1])))
                stack.extend((left + int(s), ny) for s in starts)
    return 0, 0, patch


def _area(op, sprite):
    corners = {"x", "y", "w", "h"} & set(op)
    if corners and len(corners) < 4:
        raise GridError("give all of x, y, w and h, or none of them for the whole canvas")
    if not corners:
        return 0, 0, sprite.width, sprite.height
    x, y, w, h = _int(op, "x"), _int(op, "y"), _int(op, "w", 1), _int(op, "h", 1)
    if x < 0 or y < 0 or x + w > sprite.width or y + h > sprite.height:
        raise GridError(f"the area x {x}..{x + w - 1}, y {y}..{y + h - 1} is not all on the {sprite.width}x{sprite.height} canvas")
    return x, y, w, h


def _clear(op, sprite, pixels):
    x, y, w, h = _area(op, sprite)
    return x, y, np.zeros((h, w), np.int16)


def _tint_outline(op, sprite, pixels):
    """Recolour an outline to suit what it borders, leaving it alone where different materials meet."""
    line, groups = sprite.index(op["from"]), op["to"]
    if not isinstance(groups, dict) or not groups or not all(isinstance(v, str) and v for v in groups.values()):
        raise GridError('to must look like {"q": "sS", "D": "Rrd"}: new outline key -> the keys it borders')
    members = {}
    for key, inside in groups.items():
        for char in inside:
            if sprite.index(char) in members or char in (CLEAR, op["from"]):
                raise GridError(f"{char!r} cannot be listed there, or is listed twice")
            members[sprite.index(char)] = sprite.index(key)
    x, y, w, h = _area(op, sprite)
    patch = np.full(pixels.shape, -1, np.int16)
    height, width = pixels.shape
    for py, px in zip(*np.nonzero(pixels[y : y + h, x : x + w] == line)):
        py, px = int(py) + y, int(px) + x
        for steps in (((1, 0), (-1, 0), (0, 1), (0, -1)), ((1, 1), (1, -1), (-1, 1), (-1, -1))):
            near = {int(pixels[py + b, px + a]) for a, b in steps if 0 <= px + a < width and 0 <= py + b < height} - {0, line}
            if near:  # corners only matter where no side touches a colour
                wanted = {members.get(code) for code in near}
                if len(wanted) == 1 and None not in wanted:
                    patch[py, px] = wanted.pop()
                break
    if (patch < 0).all():
        raise GridError(f"no {op['from']!r} pixel there borders only one of those groups")
    return 0, 0, patch


def _move(op, sprite, pixels):
    """Lift the drawn pixels in an area and set them down shifted, on top of what is there."""
    dx, dy = _point(op["by"], "by")
    x, y, w, h = _area(op, sprite)
    ys, xs = np.nonzero(pixels[y : y + h, x : x + w])
    ys, xs = ys + y, xs + x
    if not len(ys):
        raise GridError("there is nothing drawn in that area to move")
    nx, ny = xs + dx, ys + dy
    on = (nx >= 0) & (ny >= 0) & (nx < sprite.width) & (ny < sprite.height)
    if not on.all() and not op.get("clip"):
        raise GridError(f"{int((~on).sum())} drawn pixel(s) would go off the canvas; move less, or set clip=true to lose them")
    patch = np.full(pixels.shape, -1, np.int16)
    if not op.get("copy"):
        patch[ys, xs] = 0
    patch[ny[on], nx[on]] = pixels[ys[on], xs[on]]
    return 0, 0, patch


HANDLERS = {"rows": _rows, "pixels": _pixels, "line": _line, "rect": _rect, "fill": _fill, "move": _move, "clear": _clear, "tint_outline": _tint_outline}


def _stamp(pixels, x, y, patch, clip):
    height, width = pixels.shape
    h, w = patch.shape
    if not clip and h and (x < 0 or y < 0 or x + w > width or y + h > height):
        raise GridError(
            f"covers x {x}..{x + w - 1}, y {y}..{y + h - 1}, but the canvas is x 0..{width - 1}, "
            f"y 0..{height - 1} (set clip=true to allow it)"
        )
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, width), min(y + h, height)
    if x0 < x1 and y0 < y1:
        part = patch[y0 - y : y1 - y, x0 - x : x1 - x]
        target = pixels[y0:y1, x0:x1]
        target[part >= 0] = part[part >= 0]


def _check_halves(x, patch, twin):
    left, right = max(x, twin[0]), min(x, twin[0]) + patch.shape[1]
    if left < right:
        a, b = patch[:, left - x : right - x], twin[2][:, left - twin[0] : right - twin[0]]
        if ((a != b) & (a >= 0) & (b >= 0)).any():
            raise GridError("the mirrored copy would overwrite part of these rows; with mirror, give only one half")


def apply(sprite: Sprite, frames: list[int], ops: list, mirror: bool = False, part: str | None = None) -> None:
    """Apply ops in order, each to its own frame and part or else to `frames` and `part`. Callers must discard the sprite if this raises."""
    if not isinstance(ops, list):
        raise GridError("ops must be a list of operations")
    for i, op in enumerate(ops):
        try:
            if not isinstance(op, dict) or not isinstance(op.get("op"), str) or op["op"] not in FIELDS:
                raise GridError(f"each operation needs \"op\": one of {', '.join(FIELDS)}")
            needed, optional = FIELDS[op["op"]]
            given = set(op) - {"op", "part", "frame"}
            if needed - given:
                raise GridError(f"missing {', '.join(sorted(needed - given))}")
            if given - needed - optional:
                raise GridError(
                    f"unknown field {', '.join(sorted(given - needed - optional))}; "
                    f"it takes {', '.join(sorted(needed | optional))}"
                )
            for flag in ("fill", "clip", "copy"):
                if flag in op and not isinstance(op[flag], bool):
                    raise GridError(f"{flag} must be true or false, not {op[flag]!r}")
            targets = [op["frame"]] if "frame" in op else frames
            for index in targets:
                cel = sprite.frame(index).cels[sprite.part(op.get("part", part))]
                try:
                    _one(op, sprite, cel, mirror)
                except GridError as e:
                    raise GridError(f"frame {index}: {e}" if len(targets) > 1 else str(e)) from None
                except OverflowError:
                    raise GridError("a number in it is far too large") from None
        except GridError as e:
            kind = op.get("op", "?") if isinstance(op, dict) else "?"
            raise GridError(f"nothing was drawn: operation {i} ({kind}): {e}") from None


def _one(op, sprite, pixels, mirror) -> None:
    x, y, patch = HANDLERS[op["op"]](op, sprite, pixels)
    twin = None
    if mirror and op["op"] in ("move", "tint_outline"):
        raise GridError(f"{op['op']} cannot be mirrored; send it in a draw without mirror")
    if mirror and op["op"] == "fill":  # flood from the mirrored point; a flipped flood could cover other art
        px, py = op["at"]
        if pixels[py, px] != pixels[py, sprite.width - 1 - px]:
            raise GridError(f"[{px}, {py}] and its mirrored point hold different colors, so one flood could run over the wrong area; "
                            "fill each side separately without mirror")
        twin = _fill({**op, "at": [sprite.width - 1 - px, py]}, sprite, pixels)
    elif mirror:
        twin = sprite.width - x - patch.shape[1], y, patch[:, ::-1]
        if op["op"] == "rows":
            _check_halves(x, patch, twin)
    _stamp(pixels, x, y, patch, op.get("clip"))
    if twin:
        _stamp(pixels, *twin, op.get("clip"))

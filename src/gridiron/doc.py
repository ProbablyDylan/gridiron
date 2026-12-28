"""The sprite document: an indexed-colour, multi-frame grid stored as readable JSON."""
from __future__ import annotations

import json
import re
import string
from dataclasses import dataclass, field

import numpy as np

FORMAT = "gridiron/1"
MAIN = "main"  # the only part of a sprite that has not been divided
MAX_PARTS = 40
CLEAR = "."  # transparent
KEEP = "_"  # in rows ops: leave the pixel alone
LETTERS = string.ascii_lowercase + string.ascii_uppercase + string.digits
EXTRA = "!#$%&*+-/:;<=>?@^~|"  # only once the 62 letters and digits are used
KEYS = LETTERS + EXTRA
MAX_PIXELS = 4_000_000  # width * height * frames, unless the sprite is marked large
HARD_LIMIT = 100_000_000  # even then; beyond this a machine can run out of memory

PALETTES = {
    "pico8": "000000 1d2b53 7e2553 008751 ab5236 5f574f c2c3c7 fff1e8 "
    "ff004d ffa300 ffec27 00e436 29adff 83769c ff77a8 ffccaa",
    "sweetie16": "1a1c2c 5d275d b13e53 ef7d57 ffcd75 a7f070 38b764 257179 "
    "29366f 3b5dc9 41a6f6 73eff7 f4f4f4 94b0c2 566c86 333c57",
}


class GridError(ValueError):
    """A mistake in the request. The message is written for the agent that made it."""


def is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_color(text) -> tuple[int, int, int, int]:
    raw = str(text).strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{3}", raw):
        raw = "".join(c * 2 for c in raw)
    if not re.fullmatch(r"[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", raw):
        raise GridError(f"color {text!r} is not #rgb, #rrggbb or #rrggbbaa")
    raw = raw if len(raw) == 8 else raw + "ff"
    return tuple(int(raw[i : i + 2], 16) for i in range(0, 8, 2))


def format_color(rgba) -> str:
    text = "#" + "".join(f"{int(v):02x}" for v in rgba)
    return text[:7] if text.endswith("ff") else text


def parse_palette(value, existing=None) -> dict[str, tuple]:
    """Accept a built-in name, a list of colours (keys assigned a, b, c...) or {key: colour}.

    Listed colours that `existing` already has keep the key they have.
    """
    existing = existing or {}
    if value is None:
        return {}
    if isinstance(value, str):
        if value not in PALETTES:
            raise GridError(f"no built-in palette {value!r}; there are: {', '.join(PALETTES)}")
        value = PALETTES[value].split()
    if isinstance(value, list):
        have = set(existing.values())
        value = [c for c in value if parse_color(c) not in have]
        free = [k for k in KEYS if k not in existing]
        if len(value) > len(free):
            raise GridError(f"too many colors: {len(value)} given, {len(free)} keys free")
        value = dict(zip(free, value))
    if not isinstance(value, dict):
        raise GridError("palette must be a built-in name, a list of colors, or {key: color}")
    for key in value:
        if len(key) != 1 or key not in KEYS:
            raise GridError(
                f"palette key {key!r} must be one character from a-z A-Z 0-9 {EXTRA} "
                f"('{CLEAR}' is transparent and '{KEEP}' means unchanged)"
            )
    return {key: parse_color(color) for key, color in value.items()}


@dataclass
class Frame:
    id: str
    duration: int
    cels: dict[str, np.ndarray]  # part name -> uint8, height x width; 0 = clear, n = nth palette key
    animation: str | None = None  # frames of one animation are always next to each other

    @property
    def pixels(self) -> np.ndarray:
        """What the frame looks like: parts stacked in order, the first at the back."""
        layers = list(self.cels.values())
        if len(layers) == 1:
            return layers[0]
        seen = layers[0].copy()
        for layer in layers[1:]:
            np.copyto(seen, layer, where=layer != 0)
        return seen


@dataclass
class Sprite:
    width: int
    height: int
    palette: dict[str, tuple] = field(default_factory=dict)
    frames: list[Frame] = field(default_factory=list)
    rev: int = 0
    next_frame: int = 1
    large: bool = False
    origin: tuple[int, int] = (0, 0)  # total shift from resizes, so notes can follow their pixels
    parts: list[str] = field(default_factory=lambda: [MAIN])  # back to front, the same in every frame
    references: list[dict] = field(default_factory=list)  # {"name", "file" relative to the sprite, "crop"}

    @classmethod
    def new(cls, width, height, palette=None, large=False, parts=None) -> "Sprite":
        sprite = cls(width, height, palette or {}, large=large)
        if parts:
            sprite.parts = []
            sprite.add_parts(parts)
        sprite.check_size(1)
        sprite.add_frame()
        return sprite

    def check_size(self, frames: int) -> None:
        if not (is_int(self.width) and is_int(self.height) and self.width > 0 and self.height > 0):
            raise GridError("width and height must be whole numbers above 0")
        total = self.width * self.height * frames * max(1, len(self.parts))
        if total > HARD_LIMIT:
            raise GridError(f"{total:,} pixels is over the hard limit of {HARD_LIMIT:,}")
        if total > MAX_PIXELS and not self.large:
            raise GridError(
                f"{self.width}x{self.height} x {frames} frame(s) x {len(self.parts)} part(s) is {total:,} pixels, over the "
                f"{MAX_PIXELS:,} safety limit; create the sprite with large=true (--large on the command line) if that is intended"
            )

    # frames
    def frame(self, index) -> Frame:
        if not is_int(index) or not 0 <= index < len(self.frames):
            raise GridError(f"no frame {index!r}; this sprite has frames 0 to {len(self.frames) - 1}")
        return self.frames[index]

    # parts
    def blank(self) -> np.ndarray:
        return np.zeros((self.height, self.width), np.uint8)

    def part(self, name=None) -> str:
        if name is None:
            if len(self.parts) > 1:
                raise GridError(f"say which part; back to front they are: {', '.join(self.parts)}")
            return self.parts[0]
        if name not in self.parts:
            raise GridError(f"no part {name!r}; back to front they are: {', '.join(self.parts)}")
        return name

    def add_parts(self, names, at=None) -> None:
        if not isinstance(names, list) or not names:
            raise GridError("parts must be a list of names, back to front")
        for name in names:
            if not isinstance(name, str) or not re.fullmatch(r"[\w-]{1,40}", name):
                raise GridError(f"part name {name!r} must be 1 to 40 letters, digits, - or _")
            if name in self.parts or names.count(name) > 1:
                raise GridError(f"there is already a part called {name}")
        if len(self.parts) + len(names) > MAX_PARTS:
            raise GridError(f"a sprite can have at most {MAX_PARTS} parts")
        at = len(self.parts) if at is None else at
        self.parts[at:at] = names
        self.check_size(max(1, len(self.frames)))
        self.arrange()

    def arrange(self) -> None:
        """Make every frame hold exactly the parts of the sprite, in order."""
        for frame in self.frames:
            frame.cels = {p: frame.cels[p] if p in frame.cels else self.blank() for p in self.parts}

    def animations(self) -> dict[str, list[int]]:
        found: dict[str, list[int]] = {}
        for i, frame in enumerate(self.frames):
            if frame.animation is not None:
                found.setdefault(frame.animation, []).append(i)
        return found

    def check_animations(self) -> None:
        for name, at in self.animations().items():
            if at[-1] - at[0] != len(at) - 1:
                raise GridError(f"the frames of {name} would no longer be next to each other (they would be {at})")

    def group(self, index: int) -> list[int]:
        """The frames that play together with this one."""
        name = self.frame(index).animation
        return [i for i, f in enumerate(self.frames) if f.animation == name]

    def before(self, index: int) -> int | None:
        """The frame shown just before this one when its animation loops."""
        group = self.group(index)
        return group[group.index(index) - 1] if len(group) > 1 else None

    def add_frame(self, copy_from=None, at=None, duration=None, animation=None) -> int:
        self.check_size(len(self.frames) + 1)
        source = self.frame(copy_from) if copy_from is not None else None
        cels = {p: source.cels[p].copy() if source else self.blank() for p in self.parts}
        if duration is None:
            duration = source.duration if source else 100
        if animation is None and source:
            animation = source.animation
        if at is None:
            same = self.animations().get(animation)
            at = same[-1] + 1 if same else len(self.frames)
        if not is_int(at) or not 0 <= at <= len(self.frames):
            raise GridError(f"cannot insert at {at!r}; use 0 to {len(self.frames)}")
        self.frames.insert(at, Frame(f"f{self.next_frame}", check_duration(duration), cels, animation))
        self.next_frame += 1
        return at

    def resize(self, left=0, right=0, top=0, bottom=0, clip=False) -> None:
        """Add (or with negative numbers cut off) pixels on each side, in every frame."""
        if not all(map(is_int, (left, right, top, bottom))):
            raise GridError("left, right, top and bottom must be whole numbers")
        if max(map(abs, (left, right, top, bottom))) > HARD_LIMIT:
            raise GridError("that is far too many pixels to add or cut off")
        width, height = self.width + left + right, self.height + top + bottom
        if width < 1 or height < 1:
            raise GridError(f"that would leave a {width}x{height} canvas")
        grown = Sprite(width, height, large=self.large, parts=self.parts)
        grown.check_size(len(self.frames))
        x0, y0 = max(0, -left), max(0, -top)
        x1, y1 = min(self.width, self.width + right), min(self.height, self.height + bottom)
        made = []
        for i, frame in enumerate(self.frames):
            cels = {}
            for part, old in frame.cels.items():
                kept = old[y0:max(y0, y1), x0:max(x0, x1)]
                lost = int((old != 0).sum() - (kept != 0).sum())
                if lost and not clip:
                    raise GridError(f"frame {i} would lose {lost} drawn pixel(s); cut off less, or set clip=true to lose them")
                cels[part] = np.zeros((height, width), np.uint8)
                cels[part][y0 + top : y0 + top + kept.shape[0], x0 + left : x0 + left + kept.shape[1]] = kept
            made.append(cels)
        for frame, cels in zip(self.frames, made):
            frame.cels = cels
        self.width, self.height = width, height
        self.origin = (self.origin[0] + left, self.origin[1] + top)

    # palette
    @property
    def keys(self) -> list[str]:
        return list(self.palette)

    def index(self, key) -> int:
        if key == CLEAR:
            return 0
        try:
            return self.keys.index(key) + 1
        except ValueError:
            known = " ".join(self.palette) or "none yet"
            raise GridError(f"color key {key!r} is not in the palette (keys: {known})") from None

    def lut(self) -> np.ndarray:
        table = np.zeros((256, 4), np.uint8)
        for i, rgba in enumerate(self.palette.values(), 1):
            table[i] = rgba
        return table

    def rgba(self, index: int, region=None) -> np.ndarray:
        x, y, w, h = region or (0, 0, self.width, self.height)
        return self.lut()[self.frame(index).pixels[y : y + h, x : x + w]]

    def looks(self, index: int) -> np.ndarray:
        """One number per pixel for its colour, to compare frames across palette changes."""
        table = self.lut()
        table[table[:, 3] == 0] = 0
        return table.view(np.uint32)[:, 0][self.frame(index).pixels]

    def rows(self, index: int, region=None, part=None) -> list[str]:
        x, y, w, h = region or (0, 0, self.width, self.height)
        chars = np.array([CLEAR, *self.palette])
        frame = self.frame(index)
        pixels = frame.pixels if part is None else frame.cels[self.part(part)]
        return ["".join(chars[row]) for row in pixels[y : y + h, x : x + w]]

    # storage
    def dumps(self) -> str:
        data = {
            "format": FORMAT,
            "rev": self.rev,
            "width": self.width,
            "height": self.height,
            "palette": {k: format_color(v) for k, v in self.palette.items()},
            "next_frame": self.next_frame,
            "origin": list(self.origin),
        }
        if self.large:
            data["large"] = True
        if self.parts != [MAIN]:
            data["parts"] = self.parts
        if self.references:
            data["references"] = self.references
        data["frames"] = []
        for i, frame in enumerate(self.frames):
            layers = {}
            for part, pixels in frame.cels.items():
                if box := bounds(pixels != 0):
                    layers[part] = {"x": box[0], "y": box[1], "rows": self.rows(i, box, part)}
            named = {} if frame.animation is None else {"animation": frame.animation}
            data["frames"].append({"id": frame.id, "duration": frame.duration, **named, "layers": layers})
        return json.dumps(data, indent=1) + "\n"

    @classmethod
    def loads(cls, text: str, name="sprite") -> "Sprite":
        try:
            data = json.loads(text)
            if data.get("format") != FORMAT:
                raise GridError(f"{name} is not a {FORMAT} file")
            sprite = cls(
                data["width"], data["height"], parse_palette(dict(data["palette"])),
                rev=data["rev"], next_frame=data["next_frame"], large=data.get("large", False),
            )
            ox, oy = data.get("origin", [0, 0])
            if not (is_int(ox) and is_int(oy) and is_int(sprite.rev) and is_int(sprite.next_frame)):
                raise GridError(f"{name}: rev, next_frame and origin must be whole numbers")
            sprite.origin = (ox, oy)
            sprite.references = [check_reference(r, name) for r in data.get("references", [])]
            if "parts" in data:
                sprite.parts = []
                sprite.add_parts(list(data["parts"]))
            sprite.check_size(len(data["frames"]))
            codes = {CLEAR: 0, **{k: i for i, k in enumerate(sprite.palette, 1)}}
            for item in data["frames"]:
                cels = {part: sprite.blank() for part in sprite.parts}
                for part, cel in item["layers"].items():
                    if part not in cels:
                        raise GridError(f"{name}: frame {item['id']} has a part {part!r} that the sprite does not list")
                    x, y = cel["x"], cel["y"]
                    if min(x, y) < 0:
                        raise GridError(f"{name}: frame {item['id']} starts off the canvas")
                    for dy, row in enumerate(cel["rows"]):
                        if x + len(row) > sprite.width or y + dy >= sprite.height:
                            raise GridError(f"{name}: frame {item['id']} row {dy} does not fit the canvas")
                        cels[part][y + dy, x : x + len(row)] = [codes[c] for c in row]
                name_ = item.get("animation")
                if name_ is not None:
                    check_animation_name(name_)
                sprite.frames.append(Frame(str(item["id"]), check_duration(item["duration"]), cels, name_))
            if not sprite.frames:
                raise GridError(f"{name} has no frames")
            sprite.check_animations()
            return sprite
        except GridError:
            raise
        except (ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, MemoryError) as e:
            raise GridError(f"{name} is damaged or not a sprite file ({type(e).__name__}: {e})") from e


def check_reference(item, name) -> dict:
    crop = item["crop"]
    fits = crop is None or (len(crop) == 4 and all(map(is_int, crop)) and min(crop) >= 0 and min(crop[2:]) > 0)
    if not (isinstance(item["name"], str) and isinstance(item["file"], str) and "\0" not in item["file"] and fits):
        raise GridError(f"{name}: damaged reference entry {item!r}")
    return {"name": item["name"], "file": item["file"], "crop": crop}


def check_animation_name(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[\w -]{1,40}", value):
        raise GridError(f"animation name {value!r} must be 1 to 40 letters, digits, spaces, - or _")
    return value


def check_duration(value) -> int:
    if not is_int(value) or not 10 <= value <= 60_000:
        raise GridError(f"duration {value!r} must be 10 to 60000 milliseconds")
    return value


def bounds(mask: np.ndarray):
    """Bounding box (x, y, w, h) of True cells, or None."""
    ys, xs = np.flatnonzero(mask.any(axis=1)), np.flatnonzero(mask.any(axis=0))
    if not len(ys):
        return None
    return int(xs[0]), int(ys[0]), int(xs[-1] - xs[0] + 1), int(ys[-1] - ys[0] + 1)

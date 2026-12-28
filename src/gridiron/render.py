"""Pictures for looking at, sized so a vision model sees every pixel, and files for shipping."""
from __future__ import annotations

import io
import json

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from PIL.GifImagePlugin import getdata

from .doc import GridError, Sprite, bounds

PATCH = 28  # vision models read images in 28 px patches: one sprite pixel per patch is ideal
MAX_PATCHES = 1500  # stay under 1568, past which images are shrunk and grid lines blur
MAX_SIDE = 1540
PAPER, INK, FAINT, HEAVY = (246, 246, 246), (40, 40, 40), (150, 150, 150), (214, 40, 120)
GHOST = (70, 120, 255)
MAX_PAGES = 8
MOST_PAGES = 16  # frames too large to share a picture may need more, up to this
NOT_GREY = (92, 106, 160)
CHECK = ((204, 204, 208), (188, 188, 192))  # neither shade reads as a white highlight
FLAT = (CHECK[0], CHECK[0])  # for judging the silhouette


def png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def with_code(picture: bytes, code: str) -> bytes:
    """Print the code on a strip below the picture."""
    image = Image.open(io.BytesIO(picture)).convert("RGB")
    out = Image.new("RGB", (max(image.width, 110), image.height + 26), PAPER)
    out.paste(image, (0, 0))
    ImageDraw.Draw(out).text((8, image.height + 13), f"seen: {code}", INK, ImageFont.load_default(18), anchor="lm")
    return png(out)


def on_checks(rgba: np.ndarray, shades=CHECK) -> np.ndarray:
    """Composite over a checkerboard with one square per sprite pixel."""
    h, w = rgba.shape[:2]
    odd = (np.add.outer(np.arange(h), np.arange(w)) % 2)[..., None]
    back = np.where(odd, shades[1], shades[0])
    alpha = rgba[..., 3:].astype(float) / 255
    return (rgba[..., :3] * alpha + back * (1 - alpha)).round().astype(np.uint8)


def enlarge(rgb: np.ndarray, k: int) -> Image.Image:
    return Image.fromarray(np.repeat(np.repeat(rgb, k, 0), k, 1))


def shrink(rgb: np.ndarray, side: int) -> Image.Image:
    """Whole-canvas thumbnail: integer enlargement if it fits, otherwise reduced."""
    longest = max(rgb.shape[:2])
    if longest <= side:
        return enlarge(rgb, min(4, side // longest))
    image = Image.fromarray(rgb)
    image.thumbnail((side, side), Image.Resampling.BOX)
    return image


def _patches(w, h):
    return -(-w // PATCH) * -(-h // PATCH)


def _fits(w, h):
    return max(w, h) <= MAX_SIDE and _patches(w, h) <= MAX_PATCHES


def grid_view(sprite: Sprite, frame: int, region, marks=frozenset(), onion=None) -> Image.Image:
    """The region enlarged with rulers and grid lines, beside a plain small view of the canvas."""
    x, y, w, h = region
    pixels = sprite.frame(frame).pixels
    step = max(1, max(sprite.width, sprite.height) // 1024)  # sample huge canvases for the small view
    side = shrink(on_checks(sprite.lut()[pixels[::step, ::step]], FLAT), 112)
    margin = PATCH
    cell = PATCH
    while cell > 1 and not _fits(w * cell + 3 * margin + side.width, max(h * cell + margin, side.height + margin)):
        cell -= 1
    if cell == 1:  # too large to enlarge: a plain, possibly reduced, picture
        step = max(1, max(w, h) // 4096)
        image = shrink(on_checks(sprite.lut()[pixels[y : y + h : step, x : x + w : step]], FLAT), 1024)
        image.info["note"] = (
            f"picture: x {x}..{x + w - 1}, y {y}..{y + h - 1} at {image.width / w:.3g} times actual size, without "
            "rulers because it is too large; view a smaller region for coordinates")
        return image
    rgba = sprite.rgba(frame, region)
    if onion is not None:  # the other frame shows as a blue ghost wherever this one is empty
        ghost = sprite.rgba(onion, region)
        empty = (rgba[..., 3] == 0) & (ghost[..., 3] > 0)
        rgba[empty, :3] = (ghost[empty][:, :3] * 0.35 + np.array(GHOST) * 0.65).astype(np.uint8)
        rgba[empty, 3] = 170
    crop = on_checks(rgba)
    width = w * cell + 3 * margin + side.width
    height = max(h * cell, side.height) + margin
    image = Image.new("RGB", (width, height), PAPER)
    image.paste(enlarge(crop, cell), (margin, margin))
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(11)
    step = 1 if cell >= 20 else 5 if cell >= 8 else 10
    right, bottom = margin + w * cell, margin + h * cell
    for i in range(w + 1):
        at = margin + i * cell
        if (x + i) % 8 == 0 or cell >= 6:
            draw.line([(at, margin), (at, bottom)], HEAVY if (x + i) % 8 == 0 else FAINT)
        if i < w and (x + i) % step == 0:
            draw.text((at + cell / 2, margin - 4), str(x + i), INK, font, anchor="ms")
    for i in range(h + 1):
        at = margin + i * cell
        if (y + i) % 8 == 0 or cell >= 6:
            draw.line([(margin, at), (right, at)], HEAVY if (y + i) % 8 == 0 else FAINT)
        if i < h and (y + i) % step == 0:
            draw.text((margin - 4, at + cell / 2), str(y + i), INK, font, anchor="rm")
    for mx, my in marks:  # outline the marked area, not every cell in it
        if x <= mx < x + w and y <= my < y + h:
            a, b = margin + (mx - x) * cell, margin + (my - y) * cell
            for dx, dy, edge in ((-1, 0, (a, b, a, b + cell)), (1, 0, (a + cell, b, a + cell, b + cell)),
                                 (0, -1, (a, b, a + cell, b)), (0, 1, (a, b + cell, a + cell, b + cell))):
                if (mx + dx, my + dy) not in marks:
                    draw.line(edge, INK, 5)
                    draw.line(edge, (255, 225, 0), 3)
    left = right + margin
    image.paste(side, (left, margin))
    if (w, h) != (sprite.width, sprite.height):
        k = side.width / sprite.width
        draw.rectangle([left + x * k, margin + y * k, left + (x + w) * k, margin + (y + h) * k], outline=HEAVY)
    return image


def strip_view(sprite: Sprite, indexes: list[int]) -> Image.Image:
    """Frames in reading order, numbered, at one integer scale with no grid lines."""
    count = len(indexes)
    best = None
    for cols in range(1, count + 1):
        rows = -(-count // cols)
        for k in range(8, 0, -1):
            w = cols * (sprite.width * k + 8) + 8
            h = rows * (sprite.height * k + 22) + 4
            if _fits(w, h):
                if best is None or k > best[0] or (k == best[0] and cols > best[1]):
                    best = (k, cols, w, h)
                break
    if best is None and count == 1:
        return shrink(on_checks(sprite.rgba(indexes[0])), 1024)
    if best is None:
        raise GridError("too many or too large frames for one picture; view them one at a time")
    k, cols, w, h = best
    image = Image.new("RGB", (w, h), PAPER)
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(11)
    for i, index in enumerate(indexes):
        px = 8 + (i % cols) * (sprite.width * k + 8)
        py = 18 + (i // cols) * (sprite.height * k + 22)
        draw.text((px, py - 4), str(index), INK, font, anchor="ls")
        image.paste(enlarge(on_checks(sprite.rgba(index), FLAT), k), (px, py))
    return image


def review_view(sprite: Sprite, indexes: list[int]) -> list[Image.Image]:
    """Frames the way a player and a critic would see them, on as many pictures as it takes to see them well.

    One column per frame, with rows: plain; the previous frame as a blue ghost; silhouette; brightness.
    A single frame has no ghost, and its views run left to right instead. Below: true size on dark,
    middle and light. The pink line is the lowest drawn row.
    """
    boxes = [bounds(sprite.frame(i).pixels != 0) for i in indexes]
    ground = max((b[1] + b[3] for b in boxes if b), default=0)
    if len(indexes) == 1:
        return [_review_page(sprite, indexes, [None], ground, _review_scale(sprite, 3, 1, 1) or 1)]
    before = [indexes[n - 1] for n in range(len(indexes))]
    per = 1
    for wanted in range(min(4, _review_scale(sprite, 1, 4)), 0, -1):  # smaller only to keep the number of pictures sane
        per = 1
        while per < len(indexes) and _review_scale(sprite, per + 1, 4) >= wanted:
            per += 1
        if -(-len(indexes) // per) <= MAX_PAGES:
            break
    if -(-len(indexes) // per) > MOST_PAGES:
        raise GridError(f"{len(indexes)} frames of this size are too many to review at once; divide them into shorter named animations")
    k = _review_scale(sprite, per, 4) or 1  # one scale throughout, or sizes would seem to change between pictures
    return [_review_page(sprite, indexes[n : n + per], before[n : n + per], ground, k) for n in range(0, len(indexes), per)]


def _review_size(sprite, across, down, small_down, k):
    w, h, gap = sprite.width, sprite.height, 8
    return across * (w * k + gap) + gap + 14, down * (h * k + gap) + gap + 14 + small_down * (h + gap)


def _review_scale(sprite, across, down, small_down=3) -> int:
    return next((k for k in range(12, 0, -1) if _fits(*_review_size(sprite, across, down, small_down, k))), 0)


def _review_page(sprite, indexes, before, ground, k):
    w, h, gap = sprite.width, sprite.height, 8
    alone = before[0] is None
    across, down, small = (3, 1, 1) if alone else (len(indexes), 4, 3)
    size = _review_size(sprite, across, down, small, k)
    image = Image.new("RGB", size, PAPER)
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(11)
    for c, (index, previous) in enumerate(zip(indexes, before)):
        rgba = sprite.rgba(index)
        draw.text((14 + c * (w * k + gap), 12), str(index), INK, font, anchor="ls")
        solid = rgba[..., 3:] > 0
        looks = [on_checks(rgba, FLAT)]
        if previous is not None:
            mixed = rgba.copy()
            mixed[(rgba[..., 3] == 0) & (sprite.rgba(previous)[..., 3] > 0)] = (*GHOST, 150)
            looks.append(on_checks(mixed, FLAT))
        looks.append(np.where(solid, 30, 204).astype(np.uint8).repeat(3, axis=2))
        grey = (rgba[..., :3] @ np.array([0.3, 0.59, 0.11])).astype(np.uint8)[..., None].repeat(3, axis=2)
        looks.append(np.where(solid, grey, np.array(NOT_GREY)).astype(np.uint8))  # so that no shade can vanish into it
        for r, look in enumerate(looks):
            col, row = (r, 0) if alone else (c, r)
            x, y = 14 + col * (w * k + gap), 16 + row * (h * k + gap)
            image.paste(enlarge(look, k), (x, y))
            if ground and r < len(looks) - 1:
                draw.line([(x, y + ground * k), (x + w * k - 1, y + ground * k)], HEAVY)
        for r, tone in enumerate(((24, 26, 34), (110, 128, 110), (236, 236, 230))):
            col, row = (r, 0) if alone else (c, r)
            at = 14 + col * (w + gap), 16 + down * (h * k + gap) + row * (h + gap)
            image.paste(enlarge(on_checks(rgba, (tone, tone)), 1), at)
    image.info["note"] = f"shown at {k} times actual size"
    if not _fits(*size):
        shrink_by = min(MAX_SIDE / max(size), (MAX_PATCHES * PATCH * PATCH * 0.95 / (size[0] * size[1])) ** 0.5)
        image = image.resize((max(1, int(size[0] * shrink_by)), max(1, int(size[1] * shrink_by))), Image.Resampling.BOX)
        image.info["note"] = "these pictures had to be reduced below actual size; also look at regions of each frame with mode grid"
    return image


def tile_view(sprite: Sprite, frame: int) -> Image.Image:
    """The frame repeated 3x3, to show seams and obvious repetition."""
    tiled = np.tile(on_checks(sprite.rgba(frame), FLAT), (3, 3, 1))
    k = next((k for k in range(8, 0, -1) if _fits(tiled.shape[1] * k, tiled.shape[0] * k)), 0)
    if not k:
        return shrink(tiled, 1024)
    return enlarge(tiled, k)


# shipping

def _scaled(sprite, frame, scale) -> Image.Image:
    return enlarge(sprite.rgba(frame), scale)


def export_png(sprite: Sprite, frame: int, scale: int) -> bytes:
    return png(_scaled(sprite, frame, scale))


def export_sheet(sprite: Sprite, scale: int, image_name: str) -> tuple[bytes, str]:
    """A horizontal sheet and its metadata in Aseprite's JSON array format."""
    w, h, n = sprite.width * scale, sprite.height * scale, len(sprite.frames)
    sheet = Image.new("RGBA", (w * n, h))
    stem, frames = image_name.rsplit(".", 1)[0], []
    for i, frame in enumerate(sprite.frames):
        sheet.paste(_scaled(sprite, i, scale), (w * i, 0))
        frames.append({
            "filename": f"{stem} {i}",
            "frame": {"x": w * i, "y": 0, "w": w, "h": h},
            "rotated": False,
            "trimmed": False,
            "spriteSourceSize": {"x": 0, "y": 0, "w": w, "h": h},
            "sourceSize": {"w": w, "h": h},
            "duration": frame.duration,
        })
    tags = [
        {"name": name, "from": at[0], "to": at[-1], "direction": "forward", "color": "#000000ff"}
        for name, at in sprite.animations().items()
    ]
    meta = {
        "app": "gridiron", "version": "1.0", "image": image_name, "format": "RGBA8888",
        "size": {"w": w * n, "h": h}, "scale": str(scale), "frameTags": tags, "layers": [], "slices": [],
    }
    return png(sheet), json.dumps({"frames": frames, "meta": meta}, indent=1) + "\n"


def export_gif(sprite: Sprite, scale: int) -> bytes:
    """An endless GIF. It has no partial transparency: under half opaque becomes clear, the rest solid.

    Assembled here because Pillow's own writer corrupts files with an empty frame after a drawn one.
    """
    lut = sprite.lut()
    remap = np.arange(256, dtype=np.uint8)
    remap[lut[:, 3] < 128] = 0
    colors = lut[:, :3].tobytes()
    bits = max(1, len(sprite.palette).bit_length())

    def word(value):
        return int(value).to_bytes(2, "little")

    out = [
        b"GIF89a", word(sprite.width * scale), word(sprite.height * scale), bytes([0xF0 | bits - 1, 0, 0]),
        colors[: 3 * 2**bits], b"!\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00",
    ]
    for frame in sprite.frames:
        image = enlarge(remap[frame.pixels], scale)
        image.putpalette(colors)
        out += getdata(image, (0, 0), duration=gif_time(frame.duration), disposal=2, transparency=0)
    return b"".join(out) + b";"


def gif_time(duration: int) -> int:
    """GIF counts in hundredths of a second, and browsers slow down anything under two."""
    return max(20, round(duration / 10) * 10)

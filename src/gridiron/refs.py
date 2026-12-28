"""Reference art: pictures linked to a sprite for the agent and user to work from. Never modified."""
from __future__ import annotations

import io
import warnings
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .doc import GridError, format_color
from .render import FLAT, MAX_PATCHES, MAX_SIDE, PATCH, on_checks

FORMATS = ["PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF"]
MAX_SOURCE = 80_000_000

ADVICE = """Working from a reference:
- Name the 3 to 5 things that make this character recognisable (hair shape, hat, colors, a prop). Zoom in to check them.
- Redraw for the sprite's size; do not trace or copy proportions. Small sprites usually need a bigger head and simpler hands. Exaggerate those few things and drop the rest.
- Pick colors with action colors, giving a small region for eyes, trim and other accents. Then merge them into a few shades.
- Compare again at the silhouette stage and before finishing."""


def load(file: Path) -> Image.Image:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(file, formats=FORMATS) as image:
                if image.width * image.height > MAX_SOURCE:
                    raise GridError(f"{file.name} is {image.width}x{image.height}; the limit is {MAX_SOURCE:,} pixels")
                return ImageOps.exif_transpose(image).convert("RGBA")
    except GridError:
        raise
    except FileNotFoundError:
        raise GridError(f"reference picture {file} does not exist") from None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        raise GridError(f"cannot read {file.name} as a picture (use {', '.join(FORMATS)}): {e}") from None


def store_upload(folder: Path, name: str, data: bytes) -> Path:
    """Save a picture sent from the live page, unaltered, under a new file name."""
    try:
        with Image.open(io.BytesIO(data), formats=FORMATS) as image:
            kind = {"JPEG": ".jpg", "TIFF": ".tif"}.get(image.format, f".{image.format.lower()}")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        raise GridError(f"that is not a picture this can read (use {', '.join(FORMATS)})") from e
    if folder.is_symlink():
        raise GridError(f"{folder} is a link; remove it")
    folder.mkdir(exist_ok=True)
    for n in range(1, 1000):
        file = folder / f"{name}{'' if n == 1 else f'-{n}'}{kind}"
        try:
            out = open(file, "xb")  # never replaces a file
        except FileExistsError:
            continue
        try:
            with out:
                out.write(data)
            load(file)
        except BaseException:
            file.unlink(missing_ok=True)
            raise
        return file
    raise GridError(f"there are too many files called {name}")


def _fit(w: int, h: int, most: float) -> tuple[int, int]:
    """The largest size with this shape, up to `most` times, that a vision model sees without shrinking."""
    scale = min(most, MAX_SIDE / max(w, h), (MAX_PATCHES * PATCH * PATCH / (w * h)) ** 0.5)
    while True:
        size = max(1, round(w * scale)), max(1, round(h * scale))
        if -(-size[0] // PATCH) * -(-size[1] // PATCH) <= MAX_PATCHES and max(size) <= MAX_SIDE:
            return size
        scale *= 0.99


class Reference:
    """One picture, cropped. `shown` is its size as displayed; regions are given in those pixels."""

    def __init__(self, file: Path, crop=None):
        image = load(file)
        self.full = image.size
        if crop:
            x, y, w, h = crop
            if x + w > image.width or y + h > image.height:
                raise GridError(f"{file.name} is now {image.width}x{image.height}, too small for the saved crop; crop it again")
            image = image.crop((x, y, x + w, y + h))
        self.image, self.offset = image, (crop[0], crop[1]) if crop else (0, 0)
        self.shown = _fit(*image.size, 1)

    def source_box(self, region):
        """Turn a region of the shown picture into (left, top, right, bottom) of the cropped original."""
        if region is None:
            return 0, 0, *self.image.size
        x, y, w, h = region
        if x < 0 or y < 0 or w < 1 or h < 1 or x + w > self.shown[0] or y + h > self.shown[1]:
            raise GridError(f"region {list(region)} does not fit; as shown this picture is {self.shown[0]}x{self.shown[1]}")
        fx, fy = self.image.width / self.shown[0], self.image.height / self.shown[1]
        left, top = int(x * fx), int(y * fy)
        return left, top, max(left + 1, round((x + w) * fx)), max(top + 1, round((y + h) * fy))

    def saved_crop(self, region) -> list[int]:
        left, top, right, bottom = self.source_box(region)
        return [self.offset[0] + left, self.offset[1] + top, right - left, bottom - top]

    def picture(self, region=None) -> Image.Image:
        part = self.image.crop(self.source_box(region))
        size = self.shown if region is None else _fit(*part.size, 8)
        if size != part.size:
            part = part.resize(size, Image.Resampling.LANCZOS)
        return Image.fromarray(on_checks(np.array(part), FLAT))

    def colors(self, region=None, count=12, apart=45) -> list[tuple[str, float]]:
        """Distinct colours taken from real pixels, largest area first.

        Near shades are merged, so a painting yields its materials and not many versions of one shadow.
        """
        part = self.image.crop(self.source_box(region))
        part.thumbnail((400, 400), Image.Resampling.NEAREST)
        pixels = np.array(part).reshape(-1, 4)
        pixels = pixels[pixels[:, 3] >= 128][:, :3]
        if not len(pixels):
            raise GridError("that area is fully transparent")
        groups = np.array(Image.fromarray(pixels[None]).quantize(128, Image.Quantize.MEDIANCUT))[0]
        found = []
        for group in np.unique(groups):
            members = pixels[groups == group].astype(int)
            middle = np.median(members, axis=0)
            found.append([members[np.abs(members - middle).sum(axis=1).argmin()], len(members)])
        found.sort(key=lambda item: -item[1])
        kept = []
        for color, size in found:
            gaps = [np.linalg.norm(color - k[0]) for k in kept]
            if gaps and min(gaps) < apart:
                kept[int(np.argmin(gaps))][1] += size
            else:
                kept.append([color, size])
        kept.sort(key=lambda item: -item[1])
        return [(format_color((*color, 255)), 100 * size / len(pixels)) for color, size in kept[:count]]

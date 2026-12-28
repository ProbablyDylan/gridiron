import io

import pytest
from PIL import Image, ImageDraw

from gridiron import api, store
from gridiron.doc import GridError


@pytest.fixture
def setup(tmp_path):
    """A 3000x2000 cast sheet: a red figure at left, a blue one at right with a small green eye."""
    (tmp_path / "art").mkdir()
    (tmp_path / "sprites").mkdir()
    art = tmp_path / "art" / "cast.png"
    image = Image.new("RGB", (3000, 2000), "#ffffff")
    draw = ImageDraw.Draw(image)
    draw.rectangle([300, 400, 899, 1799], fill="#c02020")
    draw.rectangle([1800, 400, 2399, 1799], fill="#2040c0")
    draw.rectangle([2000, 600, 2059, 659], fill="#20e040")
    image.save(art)
    sprite = tmp_path / "sprites" / "hero.grid.json"
    api.create(sprite, 32, 32, ["#111", "#eee"])
    return sprite, art


def size(result):
    w, h = result.text.split("shown at ")[1].split(";")[0].split("x")
    return int(w), int(h)


def test_add_crop_zoom_and_colors(setup):
    sprite, art = setup
    original = art.read_bytes()
    r = api.reference(sprite, "add", file=art)
    w, h = size(r)
    assert f"{w}x{h}" in r.text and max(w, h) <= 1568
    assert store.read(sprite).references == [{"name": "cast", "file": "../art/cast.png", "crop": None}]
    k = w / 3000
    api.reference(sprite, "crop", "cast", region=[round(v * k) for v in (1800, 400, 600, 1400)], new_name="blue")
    x, y, cw, ch = store.read(sprite).references[1]["crop"]
    assert all(abs(a - b) <= 3 for a, b in zip((x, y, cw, ch), (1800, 400, 600, 1400)))
    colors = api.reference(sprite, "colors", "blue").text
    assert "#2040c0" in colors and "#c02020" not in colors
    bw, bh = size(api.reference(sprite, "view", "blue"))
    eye = [round(bw * 210 / 600), round(bh * 210 / 1400), round(bw * 40 / 600), round(bh * 40 / 1400)]
    assert "#20e040 100.0%" in api.reference(sprite, "colors", "blue", region=eye).text
    zoom = Image.open(io.BytesIO(api.reference(sprite, "view", "blue", region=eye).image))
    assert zoom.getpixel((zoom.width // 2, zoom.height // 2)) == (0x20, 0xE0, 0x40)
    assert art.read_bytes() == original


def test_undo_keeps_references_and_reference_changes_are_not_undo_steps(setup):
    sprite, art = setup
    api.draw(sprite, [{"op": "pixels", "color": "a", "at": [[0, 0]]}])
    r = api.reference(sprite, "add", file=art, name="cast")
    assert "references: cast" in api.undo(sprite).text
    assert store.read(sprite).rows(0)[0][0] == "."
    api.reference(sprite, "remove")
    assert art.exists() and api.reference(sprite, "list").text == "no references"


def test_bad_requests(setup, tmp_path):
    sprite, art = setup
    (tmp_path / "x.svg").write_text("<svg/>")
    for kw in ({"file": tmp_path / "none.png"}, {"file": tmp_path / "x.svg"}, {},
               {"file": art, "root": sprite.parent}, {"file": art, "name": "a/b"}):
        with pytest.raises(GridError):
            api.reference(sprite, "add", **kw)
    api.reference(sprite, "add", file=art)
    for kw in ({"region": [0, 0, 9999, 5]}, {"region": [-1, 0, 5, 5]}, {"region": "all"}, {"name": "no"},
               {"root": sprite.parent}):  # a sprite file from elsewhere cannot point outside the root
        with pytest.raises(GridError):
            api.reference(sprite, "view", **kw)
    with pytest.raises(GridError, match="already"):
        api.reference(sprite, "add", file=art)


@pytest.mark.parametrize("dims", [(1, 1), (5000, 10), (10, 5000), (1700, 1700)])
def test_shown_size_is_always_seen_unshrunk(setup, tmp_path, dims):
    sprite, _ = setup
    Image.new("RGBA", dims, "#abc").save(tmp_path / "o.png")
    w, h = Image.open(io.BytesIO(api.reference(sprite, "add", file=tmp_path / "o.png").image)).size
    assert max(w, h) <= 1568 and -(-w // 28) * -(-h // 28) <= 1568


def test_photo_rotation_is_applied(setup, tmp_path):
    sprite, _ = setup
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (60, 30), "#abc").save(tmp_path / "r.jpg", exif=exif)
    assert size(api.reference(sprite, "add", file=tmp_path / "r.jpg")) == (30, 60)

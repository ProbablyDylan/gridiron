import io
import json
import threading

import numpy as np
import pytest
from PIL import Image

from gridiron import api, doc, render, store
from gridiron.cli import main
from gridiron.doc import GridError, Sprite

PAL = {"a": "#102030", "b": "#ff0000", "c": "#00ff0080"}


@pytest.fixture
def f(tmp_path):
    path = tmp_path / "s.grid.json"
    api.create(path, 8, 6, PAL)
    return path


def rows(path, frame=0):
    return store.read(path).rows(frame)


def test_rows_are_literal_and_underscore_keeps(f):
    api.draw(f, [{"op": "rect", "color": "a", "x": 0, "y": 0, "w": 8, "h": 6}])
    api.draw(f, [{"op": "rows", "x": 1, "y": 1, "rows": ["b._", "_ b b"]}])
    assert rows(f)[1] == "ab.aaaaa" and rows(f)[2] == "aabbaaaa"


def test_wrong_row_is_named_and_nothing_changes(f):
    before = f.read_bytes()
    with pytest.raises(GridError, match="row 1 has 2"):
        api.draw(f, [{"op": "pixels", "color": "a", "at": [[0, 0]]},
                     {"op": "rows", "x": 0, "y": 0, "rows": ["aaa", "aa", "aaa"]}])
    assert f.read_bytes() == before


@pytest.mark.parametrize("op", [
    {"op": "nope"}, {"op": "rect", "color": "a"}, {"op": "fill", "color": "a", "at": [99, 0]},
    {"op": "pixels", "color": "z", "at": [[0, 0]]}, {"op": "pixels", "color": "a", "at": [[8, 0]]},
    {"op": "pixels", "color": "a", "at": [[-1, 0]]}, {"op": "line", "color": "a", "from": [0, 0], "to": [10**9, 0]},
    {"op": "rect", "color": "a", "x": 0, "y": 0, "w": 10**9, "h": 1}, {"op": "rows", "x": 0, "y": 0, "rows": []},
    {"op": "rows", "x": 7, "y": 0, "rows": ["aa"]}, {"op": "rows", "x": True, "y": 0, "rows": ["a"]},
    {"op": "pixels", "color": "a", "at": [[0, 0]], "colour": "b"}, "text", None,
])
def test_bad_ops_rejected(f, op):
    with pytest.raises(GridError, match="nothing was drawn"):
        api.draw(f, [op])


def test_line_fill_outline_clip_mirror(f):
    api.draw(f, [{"op": "rect", "color": "a", "x": 1, "y": 1, "w": 5, "h": 4, "fill": False},
                 {"op": "fill", "color": "b", "at": [2, 2]}])
    assert rows(f) == ["........", ".aaaaa..", ".abbba..", ".abbba..", ".aaaaa..", "........"]
    api.draw(f, [{"op": "rect", "color": ".", "x": 0, "y": 0, "w": 8, "h": 6}])
    api.draw(f, [{"op": "line", "color": "a", "from": [-2, 0], "to": [2, 0], "clip": True}], mirror=True)
    assert rows(f)[0] == "aaa..aaa"


def test_fill_matches_brute_force():
    rng = np.random.default_rng(1)
    for _ in range(30):
        s = Sprite.new(17, 13, doc.parse_palette(PAL))
        s.frames[0].pixels[:] = rng.integers(0, 2, (13, 17))
        start = s.frames[0].pixels.copy()
        want, todo, seen = start.copy(), [(5, 5)], set()
        while todo:
            x, y = todo.pop()
            if (x, y) in seen or not (0 <= x < 17 and 0 <= y < 13) or start[y, x] != start[5, 5]:
                continue
            seen.add((x, y)); want[y, x] = 3
            todo += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]
        render_ops([{"op": "fill", "color": "c", "at": [5, 5]}], s)
        assert (s.frames[0].pixels == want).all()


def render_ops(ops, sprite):
    from gridiron.ops import apply
    apply(sprite, [0], ops)


def test_file_round_trip_and_damage(f):
    api.draw(f, [{"op": "rows", "x": 3, "y": 2, "rows": ["ab", "c."]}])
    s = store.read(f)
    assert Sprite.loads(s.dumps()).dumps() == s.dumps()
    for bad in ["", "[]", "{}", s.dumps().replace('"ab"', '"az"'), s.dumps().replace('"x": 3', '"x": 7'),
                s.dumps().replace('"x": 3', '"x": -1')]:
        with pytest.raises(GridError):
            Sprite.loads(bad)


def test_undo_restores_and_revision_rises(f):
    api.draw(f, [{"op": "pixels", "color": "a", "at": [[0, 0]]}])
    api.draw(f, [{"op": "pixels", "color": "b", "at": [[0, 0]]}])
    rev = store.read(f).rev
    api.undo(f)
    assert rows(f)[0][0] == "a" and store.read(f).rev > rev
    api.undo(f, 50)
    assert rows(f)[0][0] == "."
    with pytest.raises(GridError, match="nothing to undo"):
        api.undo(f)


def test_frames(f):
    api.draw(f, [{"op": "pixels", "color": "a", "at": [[0, 0]]}])
    api.frames(f, "copy", frame=0)
    api.draw(f, [{"op": "pixels", "color": "b", "at": [[0, 0]]}], frame=1)
    api.frames(f, "move", frame=1, to=0)
    s = store.read(f)
    assert [x.id for x in s.frames] == ["f2", "f1"] and rows(f, 0)[0][0] == "b" and rows(f, 1)[0][0] == "a"
    api.frames(f, "remove", frame=0)
    api.frames(f, "add")
    assert [x.id for x in store.read(f).frames] == ["f1", "f3"]
    with pytest.raises(GridError):
        api.frames(f, "remove", frame=-1)


def test_exports_are_pixel_exact(f, tmp_path):
    api.draw(f, [{"op": "rows", "x": 0, "y": 0, "rows": ["ab.c", "c.ba"]}])
    api.frames(f, "copy", frame=0, duration=250)
    api.draw(f, [{"op": "rect", "color": ".", "x": 0, "y": 0, "w": 2, "h": 2}], frame=1)
    s = store.read(f)
    api.export(f, tmp_path / "o.png", reviewed=False)
    assert (np.array(Image.open(tmp_path / "o.png")) == s.rgba(0)).all()
    api.export(f, tmp_path / "sheet.png", "sheet", scale=2, reviewed=False)
    sheet = np.array(Image.open(tmp_path / "sheet.png"))
    meta = json.loads((tmp_path / "sheet.json").read_text())
    for i, item in enumerate(meta["frames"]):
        r = item["frame"]
        assert (sheet[r["y"]:r["y"] + r["h"]:2, r["x"]:r["x"] + r["w"]:2] == s.rgba(i)).all()
    assert meta["frames"][1]["duration"] == 250
    api.export(f, tmp_path / "o.gif", "gif", reviewed=False)
    gif = Image.open(tmp_path / "o.gif")
    assert gif.n_frames == 2
    for i in range(2):
        gif.seek(i)
        got, want = np.array(gif.convert("RGBA")), s.rgba(i)
        solid = want[..., 3] >= 128
        assert ((got[..., 3] == 255) == solid).all() and (got[solid][:, :3] == want[solid][:, :3]).all()
    with pytest.raises(GridError, match="overwrite=true"):
        api.export(f, tmp_path / "o.png", reviewed=False)


@pytest.mark.parametrize("size", [(1, 1), (16, 16), (32, 32), (48, 48), (64, 64), (300, 20), (1000, 1000), (2000, 3)])
def test_pictures_stay_under_the_vision_limit(tmp_path, size):
    path = tmp_path / "s.json"
    api.create(path, *size, PAL)
    results = [api.draw(path, [{"op": "pixels", "color": "a", "at": [[size[0] - 1, 0]]}]), api.view(path),
               api.view(path, mode="tile"), api.view(path, mode="strip")]
    for r in results:
        im = Image.open(io.BytesIO(r.image))
        assert max(im.size) <= 1568 and -(-im.width // 28) * -(-im.height // 28) <= 1568


def test_size_guard(tmp_path):
    with pytest.raises(GridError, match="--large"):
        api.create(tmp_path / "x", 3000, 3000)
    with pytest.raises(GridError):
        api.create(tmp_path / "x", 0, 4)
    api.create(tmp_path / "y", 2500, 2000, large=True)


def test_parallel_writers_lose_nothing(f):
    def go(y):
        for x in range(8):
            api.draw(f, [{"op": "pixels", "color": "a", "at": [[x, y]]}])
    threads = [threading.Thread(target=go, args=(y,)) for y in range(6)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert rows(f) == ["a" * 8] * 6


def test_command_line(tmp_path, monkeypatch, capsys):
    path = str(tmp_path / "c.json")
    assert main(["create", path, "4x4", "--palette", "#111,#eee"]) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO('[{"op":"rows","x":0,"y":0,"rows":["ab"]}]'))
    assert main(["draw", path]) == 0
    preview = capsys.readouterr().out.strip().rsplit(": ", 1)[1]
    Image.open(preview).verify()
    monkeypatch.setattr("sys.stdin", io.StringIO("nope"))
    assert main(["draw", path]) == 1


def test_move(f):
    api.draw(f, [{"op": "rows", "x": 1, "y": 1, "rows": ["ab", "a."]}, {"op": "pixels", "color": "c", "at": [[3, 3], [7, 5]]}])
    api.draw(f, [{"op": "move", "x": 1, "y": 1, "w": 2, "h": 2, "by": [1, 1]}])  # overlaps itself
    assert rows(f)[1:4] == ["........", "..ab....", "..ac...."]  # the empty corner did not erase c
    api.draw(f, [{"op": "move", "x": 2, "y": 2, "w": 2, "h": 1, "by": [3, -2], "copy": True}])
    assert rows(f)[0] == ".....ab." and rows(f)[2] == "..ab...."
    before = rows(f)
    for bad in ({"by": [1, 0]}, {"by": [0, 0], "x": 1}, {"by": [0, 0], "x": 7, "y": 0, "w": 2, "h": 1},
                {"by": [1, 1], "x": 0, "y": 5, "w": 1, "h": 1}, {"by": 3}, {"by": [0, 0], "copy": "yes"}):
        with pytest.raises(GridError):
            api.draw(f, [{"op": "move", **bad}])
    with pytest.raises(GridError, match="mirror"):
        api.draw(f, [{"op": "move", "by": [0, 0]}], mirror=True)
    assert rows(f) == before
    api.draw(f, [{"op": "move", "by": [1, 0], "clip": True}])
    assert rows(f) == ["." + r[:-1] for r in before]


def test_named_animations(f, tmp_path):
    api.frames(f, "name", frame=0, name="idle")
    api.frames(f, "copy", frame=0)
    api.frames(f, "copy", frame=0, name="walk")
    api.frames(f, "copy", frame=0)  # joins the end of idle, not the end of the file
    api.frames(f, "copy", frame=3)
    s = store.read(f)
    assert s.animations() == {"idle": [0, 1, 2], "walk": [3, 4]} and Sprite.loads(s.dumps()).dumps() == s.dumps()
    assert (s.before(0), s.before(1), s.before(3)) == (2, 0, 4)
    before = f.read_bytes()
    for bad in ({"action": "move", "frame": 0, "to": 4}, {"action": "add", "to": 1}, {"action": "name", "frame": 1, "name": "x"},
                {"action": "name", "frame": 0, "name": "a/b"}, {"action": "name", "frame": 0}, {"action": "add", "name": "idle", "to": 5}):
        with pytest.raises(GridError):
            api.frames(f, **bad)
    assert f.read_bytes() == before
    api.export(f, tmp_path / "all.png", "sheet", reviewed=False)
    tags = json.loads((tmp_path / "all.json").read_text())["meta"]["frameTags"]
    assert [(t["name"], t["from"], t["to"]) for t in tags] == [("idle", 0, 2), ("walk", 3, 4)]
    api.export(f, tmp_path / "walk.png", "sheet", animation="walk", reviewed=False)
    meta = json.loads((tmp_path / "walk.json").read_text())
    assert len(meta["frames"]) == 2 and meta["meta"]["frameTags"][0]["from"] == 0
    assert "every animation" in api.export(f, tmp_path / "a.gif", "gif", reviewed=False).text
    api.export(f, tmp_path / "w.gif", "gif", animation="walk", reviewed=False)
    api.view(f, mode="strip", animation="walk")
    for bad in (lambda: api.view(f, mode="strip", animation="no"), lambda: api.view(f, animation="walk")):
        with pytest.raises(GridError):
            bad()
    api.frames(f, "name", frame=3, to=4, name="")
    assert store.read(f).animations() == {"idle": [0, 1, 2]}


def test_onion_shows_the_previous_frame_only_where_empty(f):
    api.draw(f, [{"op": "pixels", "color": "b", "at": [[1, 1], [3, 1]]}])
    api.frames(f, "copy", frame=0)
    api.draw(f, [{"op": "pixels", "color": ".", "at": [[1, 1]]}], frame=1)

    def cell(result, x, y):
        return Image.open(io.BytesIO(result.image)).getpixel((28 + 28 * x + 14, 28 + 28 * y + 14))
    plain, onion = api.view(f, 1), api.view(f, 1, onion=True)
    assert "blue ghost: frame 0" in onion.text
    assert cell(plain, 1, 1) != cell(onion, 1, 1) and cell(onion, 1, 1)[2] > 150
    assert cell(onion, 3, 1) == (255, 0, 0) and cell(onion, 5, 1) == cell(plain, 5, 1)
    api.frames(f, "remove", frame=1)
    assert "no ghost" in api.view(f, onion=True).text


def test_resize(f):
    from gridiron import notes
    api.draw(f, [{"op": "rows", "x": 1, "y": 1, "rows": ["ab"]}])
    api.frames(f, "copy", frame=0)
    notes.add(f, [{"frame": "f2", "box": [1, 1, 2, 1], "text": "here"}])
    api.resize(f, left=2, right=1, top=3, bottom=-1)
    s = store.read(f)
    assert (s.width, s.height) == (11, 8) and s.rows(1)[4] == "...ab......" and s.rows(0) == s.rows(1)
    note = notes.listing(f, s)[0]
    assert note["box"] == [3, 4, 2, 1] and note["problem"] is None
    before = f.read_bytes()
    for bad in ({"left": -4}, {"left": -20}, {"top": -5}, {}, {"left": 1.5}, {"right": 10**7}):
        with pytest.raises(GridError):
            api.resize(f, **bad)
    assert f.read_bytes() == before
    api.resize(f, left=-4, clip=True)
    assert store.read(f).rows(0)[4] == "b......"
    api.undo(f, 2)
    s = store.read(f)
    assert (s.width, s.height) == (8, 6) and notes.listing(f, s)[0]["box"] == [1, 1, 2, 1]

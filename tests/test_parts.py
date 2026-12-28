import io
import json

import pytest
from PIL import Image

from gridiron import api, doc, review, store
from gridiron.doc import GridError, Sprite

PAL = {"o": "#111111", "s": "#dd9c76", "q": "#6e3a34", "r": "#e8691c", "D": "#6b2a1a"}


@pytest.fixture
def f(tmp_path):
    path = tmp_path / "p.json"
    api.create(path, 10, 8, PAL, parts=["back", "body", "arm"])
    api.draw(path, [{"op": "rect", "color": "r", "x": 2, "y": 2, "w": 5, "h": 5}], part="body")
    api.draw(path, [{"op": "rect", "color": "s", "x": 4, "y": 3, "w": 2, "h": 3}], part="arm")
    return path


def rows(f, frame=0, part=None):
    return store.read(f).rows(frame, None, part)


def test_parts_stack_and_keep_their_own_pixels(f):
    assert rows(f)[3] == "..rrssr..." and rows(f, part="body")[3] == "..rrrrr..."
    r = api.draw(f, [{"op": "pixels", "color": "o", "at": [[4, 3], [0, 0]]}], part="back")
    assert "1 of the pixels drawn on back are hidden" in r.text and rows(f)[3] == "..rrssr..."
    with pytest.raises(GridError, match="say which part"):
        api.draw(f, [{"op": "pixels", "color": "o", "at": [[0, 0]]}])
    s = store.read(f)
    assert Sprite.loads(s.dumps()).dumps() == s.dumps() and s.parts == ["back", "body", "arm"]


def test_pose_moves_parts_in_several_frames_or_not_at_all(f):
    api.frames(f, "copy", frame=0, count=2)
    api.pose(f, [{"frame": 1, "part": "arm", "by": [2, 0]}, {"frame": 1, "part": "body", "by": [0, -1]}, {"frame": 2, "part": "arm", "by": [-3, 0]}])
    assert rows(f)[3] == "..rrssr..." and rows(f, 1)[3] == "..rrrrss.." and rows(f, 2)[3] == ".ssrrrr..."
    before = f.read_bytes()
    for bad in ([{"frame": 0, "part": "arm", "by": [1, 0]}, {"frame": 0, "part": "arm", "by": [99, 0]}],
                [{"part": "leg", "by": [0, 0]}], [{"frame": 7, "part": "arm", "by": [0, 0]}], [], [{"part": "arm"}], [{"part": "back", "by": [1, 1]}]):
        with pytest.raises(GridError):
            api.pose(f, bad)
    assert f.read_bytes() == before


def test_split_rename_order_remove(tmp_path):
    path = tmp_path / "s.json"
    api.create(path, 6, 4, PAL)
    api.draw(path, [{"op": "rows", "x": 0, "y": 0, "rows": ["ssrr..", "ssrr.."]}])
    api.frames(path, "copy", frame=0)
    before = rows(path)
    api.parts(path, "split", ["head"], region=[0, 0, 3, 2], rows=["###", "##."])
    assert rows(path) == before == rows(path, 1) and rows(path, part="head")[:2] == ["ssr...", "ss...."]
    api.parts(path, "rename", ["body"], part="main")
    api.parts(path, "split", ["leg"], part="body", region=[3, 0, 1, 2], behind="body")
    assert store.read(path).parts == ["leg", "body", "head"] and rows(path) == before
    api.parts(path, "order", ["head", "body", "leg"])
    api.parts(path, "remove", part="head")
    assert rows(path)[0] == "...r.."
    api.undo(path)
    assert rows(path) == before
    saved = path.read_bytes()
    for bad in ({"action": "add", "names": ["body"]}, {"action": "add", "names": ["a/b"]}, {"action": "rename", "part": "body", "names": ["leg"]},
                {"action": "order", "names": ["body"]}, {"action": "split", "part": "body", "names": ["x"], "region": [5, 3, 1, 1]},
                {"action": "split", "part": "body", "names": ["x"], "region": [0, 0, 2, 1], "rows": ["#"]}, {"action": "add"}):
        with pytest.raises(GridError):
            api.parts(path, **bad)
    assert path.read_bytes() == saved


def test_older_files_still_load():
    s = Sprite.new(3, 2, doc.parse_palette(PAL))
    text = s.dumps()
    data = json.loads(text)
    data["frames"][0]["layers"] = {"main": {"x": 0, "y": 0, "rows": ["os"]}}
    assert "parts" not in data and Sprite.loads(json.dumps(data)).rows(0)[0] == "os."
    data["frames"][0]["layers"]["ghost"] = {"x": 0, "y": 0, "rows": ["o"]}
    with pytest.raises(GridError, match="does not list"):
        Sprite.loads(json.dumps(data))


def test_tint_outline_is_only_applied_where_one_material_borders(tmp_path):
    path = tmp_path / "t.json"
    api.create(path, 7, 3, PAL)
    api.draw(path, [{"op": "rows", "x": 0, "y": 0, "rows": ["ooooooo", "ossorro", "ooooooo"]}])
    api.draw(path, [{"op": "tint_outline", "from": "o", "to": {"q": "s", "D": "r"}}])
    assert rows(path) == ["qqqoDDD", "qssorrD", "qqqoDDD"]
    for bad in ({"to": {}}, {"to": {"q": "o"}}, {"to": {"q": "s", "D": "s"}}, {"to": "q"}, {"to": {"q": "z"}}):
        with pytest.raises(GridError):
            api.draw(path, [{"op": "tint_outline", "from": "o", **bad}])


def test_nothing_ships_without_a_review_of_those_exact_pixels(f, tmp_path):
    from conftest import latest_code
    api.frames(f, "copy", frame=0, name="walk")
    api.frames(f, "copy", frame=1)
    gif, png = tmp_path / "w.gif", tmp_path / "w.png"

    def refused(code, match="reviewed", **kw):
        with pytest.raises(GridError, match=match):
            api.export(f, **{"output": gif, "kind": "gif", "animation": "walk", "overwrite": True, "seen": code, **kw})
    refused(None, "animation walk")
    text = api.view(f, 1, mode="review").text  # reviews the whole animation the frame belongs to
    assert "frame(s) 1, 2" in text and "identical to frame 1" in text
    code = latest_code(f)
    refused(None)
    refused("ZZZZ")
    api.export(f, gif, "gif", animation="walk", seen=f"seen: {code.lower()}")
    api.export(f, png, frame=2, seen=code)
    api.draw(f, [{"op": "pixels", "color": "o", "at": [[9, 7]]}], part="body")
    refused(code, "frame 0", output=tmp_path / "x.png", kind="png", animation=None)
    api.pose(f, [{"frame": 2, "part": "arm", "by": [1, 0]}])
    refused(code)
    api.view(f, 2, mode="strip")  # a look at it, but not a review
    refused(latest_code(f))
    api.view(f, animation="walk", mode="review")
    walk = latest_code(f)
    refused(walk, "frame 0", output=png, kind="sheet", animation=None)
    api.view(f, 0, mode="review")
    api.export(f, png, "sheet", overwrite=True, seen=f"{walk} {latest_code(f)}")
    api.frames(f, "duration", frame=1, duration=300)  # timing is part of an animation
    refused(walk)


def test_review_facts(tmp_path):
    path = tmp_path / "r.json"
    api.create(path, 8, 8, PAL)
    api.draw(path, [{"op": "rect", "color": "r", "x": 2, "y": 3, "w": 4, "h": 5}, {"op": "pixels", "color": "s", "at": [[3, 5]]}])
    said = review.facts(store.read(path), [0])
    assert "touches the bottom edge" in said and "[3,5]" in said and "1 pixel(s)" in said


@pytest.mark.parametrize("size,frames", [((16, 16), 1), ((48, 52), 8), ((64, 64), 4), ((8, 8), 12), ((256, 256), 1), ((1200, 900), 1), ((64, 64), 30)])
def test_review_picture_fits_the_vision_limit(tmp_path, size, frames):
    path = tmp_path / "v.json"
    api.create(path, *size, PAL)
    if frames > 1:
        api.frames(path, "copy", frame=0, count=frames - 1)
    im = Image.open(io.BytesIO(api.view(path, mode="review").image))
    assert max(im.size) <= 1568 and -(-im.width // 28) * -(-im.height // 28) <= 1568


def test_one_edit_can_draw_on_several_parts(f):
    said = api.draw(f, [{"op": "pixels", "color": "o", "at": [[0, 0]], "part": "back"}, {"op": "pixels", "color": "o", "at": [[4, 4], [9, 7]], "part": "body"},
                        {"op": "pixels", "color": "q", "at": [[5, 3]]}], part="arm").text
    assert (rows(f, part="back")[0][0], rows(f, part="body")[7][9], rows(f, part="arm")[3][5]) == ("o", "o", "q")
    assert "1 of the pixels drawn on body are hidden" in said and "alone" not in said
    before = f.read_bytes()
    with pytest.raises(GridError, match="no part"):
        api.draw(f, [{"op": "pixels", "color": "o", "at": [[1, 0]], "part": "back"}, {"op": "pixels", "color": "o", "at": [[1, 0]], "part": "leg"}])
    assert f.read_bytes() == before


def test_one_edit_can_draw_on_several_frames(f):
    api.frames(f, "copy", frame=0, count=2)
    said = api.draw(f, [{"op": "clear", "part": "arm"}, {"op": "pixels", "color": "o", "at": [[0, 0]], "part": "body"},
                        {"op": "pixels", "color": "q", "at": [[9, 7]], "part": "arm", "frame": 2}], frame=[0, 1])
    assert "frame 0:" in said.text and "frame 1:" in said.text and "frame 2: 1 pixel(s)" in said.text
    assert rows(f, 0) == rows(f, 1) and rows(f, 0)[0][0] == "o" and rows(f, 0, "arm")[3] == "." * 10
    assert rows(f, 2)[7][9] == "q" and rows(f, 2)[0][0] == "." and rows(f, 2, "arm")[3] != "." * 10
    before = f.read_bytes()
    for bad in ({"frame": [0, 9]}, {"frame": []}, {"ops": [{"op": "clear", "part": "arm", "frame": 7}]}):
        with pytest.raises(GridError):
            api.draw(f, **{"ops": [{"op": "clear", "part": "arm"}], **bad})
    assert f.read_bytes() == before
    api.draw(f, palette={"z": "#123456"})  # colors alone
    assert "z" in store.read(f).palette


def test_tiles_are_not_told_off_for_their_edges(tmp_path):
    path = tmp_path / "t.json"
    api.create(path, 4, 4, PAL)
    api.draw(path, [{"op": "rect", "color": "r", "x": 0, "y": 0, "w": 4, "h": 4}, {"op": "pixels", "color": "s", "at": [[0, 1], [3, 1]]}])
    assert "unlike all" not in review.facts(store.read(path), [0])

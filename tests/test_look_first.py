import io
import threading

import pytest
from conftest import latest_code, latest_codes
from PIL import Image

from gridiron import api, notes, render, store
from gridiron.cli import main
from gridiron.doc import GridError

DOT = [{"op": "pixels", "color": "a", "at": [[1, 1]]}]


@pytest.fixture
def f(tmp_path, monkeypatch):
    path = tmp_path / "s.json"
    api.create(path, 8, 8, ["#111", "#eec39a"], parts=["body", "arm"])
    monkeypatch.setattr(store, "CODES_NEEDED", True)
    return path


def test_every_step_needs_the_code_from_the_latest_picture(f, tmp_path):
    Image.new("RGB", (20, 20)).save(tmp_path / "art.png")
    first = api.draw(f, DOT, part="body")  # nothing to look at before the first picture
    old = latest_code(f)
    assert old not in first.text and "printed at the bottom" in first.text
    api.draw(f, DOT, part="arm", seen=old)
    now = latest_code(f)
    before = f.read_bytes()
    notes.add(f, [{"frame": "f1", "box": [0, 0, 1, 1], "text": "x"}])
    steps = (lambda s: api.draw(f, DOT, part="body", seen=s), lambda s: api.pose(f, [{"part": "body", "by": [1, 0]}], s),
             lambda s: api.parts(f, "remove", part="arm", seen=s), lambda s: api.resize(f, left=1, seen=s),
             lambda s: api.undo(f, seen=s), lambda s: api.notes(f, "resolve", 1, "done", seen=s))
    for act in steps:
        for wrong in (None, old, "", "9999", 5):
            with pytest.raises(GridError, match="Nothing was done"):
                act(wrong)
    assert f.read_bytes() == before
    api.notes(f, "reply", 1, "working on it")  # talking is always allowed
    api.view(f)  # another look adds a code and keeps the last one good
    assert latest_code(f) != now
    api.draw(f, DOT, part="body", seen=now)
    api.reference(f, "add", file=tmp_path / "art.png")  # new art has to be looked at first
    code = latest_code(f)
    for act in steps:
        act(code)
        code = latest_code(f)


def test_a_batch_only_does_its_first_edit(f):
    api.draw(f, DOT, part="body")
    code, done = latest_code(f), []

    def go(x):
        try:
            api.draw(f, [{"op": "pixels", "color": "a", "at": [[x, 0]]}], part="body", seen=code)
            done.append(x)
        except GridError:
            pass
    threads = [threading.Thread(target=go, args=(x,)) for x in range(6)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert len(done) == 1


def test_the_code_is_really_in_the_picture_and_not_in_the_files(f):
    plain = render.png(Image.new("RGB", (300, 200), "white"))
    a, b = render.with_code(plain, "ACEF"), render.with_code(plain, "HJKL")
    assert a != b and Image.open(io.BytesIO(a)).size == (300, 226)
    api.draw(f, DOT, part="body")
    code = latest_code(f)
    for file in store.cache_dir(f).iterdir():
        assert code.encode() not in file.read_bytes()


def test_command_line(f, capsys, monkeypatch):
    def draw(*more):
        monkeypatch.setattr("sys.stdin", io.StringIO('[{"op":"pixels","color":"a","at":[[1,1]]}]'))
        return main(["draw", str(f), "--part", "body", *more])
    assert draw() == 0 and draw() == 1 and draw("--seen", latest_code(f)) == 0
    assert "Open the latest one" in capsys.readouterr().err


def test_history_is_told(tmp_path):
    f = tmp_path / "s.json"
    api.create(f, 4, 4, ["#111"])
    for x in range(12):
        api.draw(f, [{"op": "pixels", "color": "a", "at": [[x % 4, x // 4]]}])
        api.view(f, mode="review")
        said = api.export(f, tmp_path / "o.png", overwrite=True, seen=latest_code(f)).text
    assert "12 review(s), 11 change(s) made after the first review" in said


def test_pose_with_frames_too_big_to_show_still_answers(tmp_path):
    f = tmp_path / "big.json"
    api.create(f, 512, 512, ["#111"])
    api.draw(f, DOT)
    api.frames(f, "copy", frame=0, count=5)
    said = api.pose(f, [{"frame": i, "part": "main", "by": [1, 0]} for i in range(6)])
    assert said.image and "showing only frame 0" in said.text


def test_review_is_large_enough_and_keeps_skin_visible(tmp_path):
    f = tmp_path / "s.json"
    api.create(f, 64, 64, ["#eec39a"])
    api.draw(f, [{"op": "rect", "color": "a", "x": 0, "y": 0, "w": 64, "h": 64}])
    api.frames(f, "copy", frame=0, count=11)
    r = api.view(f, mode="review")
    assert len(r.images) > 1 and "look at all of them" in r.text
    assert int(r.text.split("shown at ")[1].split()[0]) >= 3
    r, g, b = render.NOT_GREY
    assert max(r, g, b) - min(r, g, b) > 50


def test_plain_words_about_hidden_changes(tmp_path):
    f = tmp_path / "s.json"
    api.create(f, 8, 8, ["#111"], parts=["body", "arm"])
    for part in ("body", "arm"):
        api.draw(f, [{"op": "rect", "color": "a", "x": 0, "y": 0, "w": 4, "h": 4}], part=part)
    said = api.draw(f, [{"op": "rect", "color": ".", "x": 0, "y": 0, "w": 2, "h": 2}], part="body").text
    assert "4 erased" in said
    api.frames(f, "copy", frame=0)
    api.pose(f, [{"frame": 1, "part": "arm", "by": [4, 0]}])
    assert "frame 0: 16, frame 1: 0" in api.parts(f, "split", ["hand"], part="arm", region=[0, 0, 4, 4]).text


def test_a_draft_follows_a_resize(tmp_path):
    from gridiron import notes
    f = tmp_path / "s.json"
    api.create(f, 8, 8, ["#111"])
    draft = {"frame": "f1", "box": [4, 2, 1, 1], "text": "x", "rev": 1, "origin": [0, 0]}
    api.resize(f, left=8, top=1)
    notes.add(f, [draft])
    assert notes.listing(f, store.read(f))[0]["box"] == [12, 3, 1, 1]


def test_history_is_not_fooled(tmp_path):
    f = tmp_path / "s.json"
    for _ in range(2):  # the second time round, the sprite is remade under the same name
        api.create(f, 4, 4, ["#111"])
        api.draw(f, [{"op": "pixels", "color": "a", "at": [[0, 0]]}])
        api.view(f, mode="review")
        api.frames(f, "duration", duration=300)
        said = api.export(f, tmp_path / "o.png", overwrite=True, seen=latest_code(f)).text
        assert "1 review(s), 0 change(s)" in said and "Nothing was revised" in said
        f.unlink()


@pytest.mark.parametrize("size,count", [((16, 16), 22), ((256, 256), 5), ((64, 64), 64), ((48, 52), 7)])
def test_review_pages_share_one_scale_and_stay_few(tmp_path, size, count):
    f = tmp_path / "s.json"
    api.create(f, *size, ["#111"])
    api.draw(f, DOT)
    api.frames(f, "copy", frame=0, count=count - 1)
    pages = render.review_view(store.read(f), list(range(count)))
    assert len({p.info["note"] for p in pages}) == 1 and len(pages) <= 8
    if size == (256, 256):
        assert len(pages) == count


def test_a_reference_from_the_user_does_not_cancel_the_agents_code(f, tmp_path):
    Image.new("RGB", (20, 20)).save(tmp_path / "art.png")
    api.draw(f, DOT, part="body")
    code = latest_code(f)
    api.reference(f, "add", file=tmp_path / "art.png", by_user=True)
    api.draw(f, DOT, part="arm", seen=code)


def test_too_many_huge_frames_are_refused_with_a_way_out(tmp_path):
    f = tmp_path / "s.json"
    api.create(f, 256, 256, ["#111"])
    api.frames(f, "copy", frame=0, count=16)
    with pytest.raises(GridError, match="shorter named animations"):
        api.view(f, mode="review")
    api.frames(f, "name", frame=0, to=7, name="a")
    assert len(api.view(f, animation="a", mode="review").images) == 8


def test_every_page_of_a_review_must_be_seen(tmp_path):
    f = tmp_path / "s.json"
    api.create(f, 64, 64, ["#111"])
    api.draw(f, DOT)
    api.frames(f, "copy", frame=0, count=11)
    pages = len(api.view(f, mode="review").images)
    codes = latest_codes(f, pages)
    assert pages > 1 and len(set(codes)) == pages
    for some in (codes[0], " ".join(codes[:-1])):
        with pytest.raises(GridError, match="reviewed"):
            api.export(f, tmp_path / "o.gif", "gif", seen=some)
    api.export(f, tmp_path / "o.gif", "gif", seen=" ".join(codes))


def test_an_outdated_picture_never_gets_a_code(f):
    api.draw(f, DOT, part="body")
    rev = store.read(f).rev
    api.draw(f, [{"op": "pixels", "color": "a", "at": [[3, 3]]}], part="body", seen=latest_code(f))
    good = latest_code(f)
    assert store.code_for_look(f, rev, ["f1"]) is None and latest_code(f) == good


def test_looking_at_something_else_does_not_count(f, tmp_path):
    Image.new("RGB", (20, 20)).save(tmp_path / "art.png")
    api.reference(f, "add", file=tmp_path / "art.png")
    notes.add(f, [{"frame": "f1", "box": [5, 5, 2, 2], "text": "fix this"}])
    api.draw(f, DOT, part="body", seen=latest_code(f))
    before = latest_code(f)
    assert "printed at the bottom" not in api.reference(f, "view").text and latest_code(f) == before
    api.view(f, region=[0, 0, 1, 1])
    with pytest.raises(GridError, match="did not show the place"):
        api.notes(f, "resolve", 1, "done", seen=latest_code(f))
    api.view(f, region=[4, 4, 4, 4])
    api.notes(f, "resolve", 1, "done", seen=latest_code(f))


def test_codes_are_read_kindly_but_not_in_bulk(f):
    assert store.split_codes("seen: ab3k") == store.split_codes("A B 3 K") == store.split_codes("AB-3K") == ["AB3K"]
    assert store.split_codes("AB3K CDEF") == ["AB3K", "CDEF"] and store.split_codes("AB3") == store.split_codes("A" * 2400) == []
    assert not any(store.new_code().isdigit() for _ in range(3000))
    api.draw(f, DOT, part="body")
    with pytest.raises(GridError):
        api.draw(f, DOT, part="body", seen=f"CCCC {latest_code(f)}")


def test_a_repeated_frame_is_drawn_once(tmp_path):
    f = tmp_path / "s.json"
    api.create(f, 8, 8, ["#111"])
    api.draw(f, DOT)
    api.draw(f, [{"op": "move", "by": [3, 0]}], frame=[0, 0])
    assert store.read(f).rows(0)[1] == "....a..."


@pytest.mark.parametrize("crop", [{"left": -4}, {"top": -4}, {"right": -4}, {"bottom": -4}, {"left": -2}])
@pytest.mark.parametrize("box", [[0, 0, 3, 3], [5, 5, 3, 3], [0, 0, 8, 8]])
def test_a_note_can_be_resolved_after_its_place_is_cropped(tmp_path, monkeypatch, crop, box):
    f = tmp_path / "s.json"
    api.create(f, 8, 8, ["#111"])
    monkeypatch.setattr(store, "CODES_NEEDED", True)
    notes.add(f, [{"frame": "f1", "box": box, "text": "crop this"}])
    api.resize(f, **crop)
    api.view(f)
    api.notes(f, "resolve", 1, "done", seen=latest_code(f))

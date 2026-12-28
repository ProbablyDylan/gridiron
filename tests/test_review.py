"""Regressions from the first independent review."""
import io
import json

import numpy as np
import pytest
from PIL import Image, ImageSequence

from gridiron import api, notes, render, store
from gridiron.cli import main
from gridiron.doc import KEYS, GridError, Sprite


@pytest.fixture
def f(tmp_path):
    path = tmp_path / "s.json"
    api.create(path, 12, 4, ["#111", "#eee"])
    return path


def rows(f, frame=0):
    return store.read(f).rows(frame)


PIN = {"frame": "f1", "box": [0, 0, 2, 2], "text": "hi"}


def test_mirrored_fill_spares_other_art(f):
    api.draw(f, [{"op": "rect", "color": "a", "x": 1, "y": 1, "w": 3, "h": 2}])
    api.draw(f, [{"op": "fill", "color": "b", "at": [11, 0]}], mirror=True)
    with pytest.raises(GridError, match="each side separately"):
        api.draw(f, [{"op": "fill", "color": "a", "at": [2, 1]}], mirror=True)
    assert rows(f)[1] == "baaabbbbbbbb"


def test_full_width_mirrored_rows_are_refused(f):
    with pytest.raises(GridError, match="one half"):
        api.draw(f, [{"op": "rows", "x": 0, "y": 0, "rows": ["ab.........."]}], mirror=True)
    api.draw(f, [{"op": "rows", "x": 0, "y": 0, "rows": ["ab"]}], mirror=True)
    assert rows(f)[0] == "ab........ba"


def test_export_never_replaces_art_or_sprites(f, tmp_path):
    Image.new("RGB", (30, 30), "red").save(tmp_path / "art.png")
    Image.new("RGB", (30, 30), "red").save(tmp_path / "loose.png")
    api.reference(f, "add", file=tmp_path / "art.png")
    api.create(tmp_path / "walk.json", 4, 4)
    for name, kind in (("art.png", "png"), ("loose.png", "png"), ("walk.png", "sheet"), ("s.png", "sheet")):
        with pytest.raises(GridError, match="not an unchanged earlier export"):
            api.export(f, tmp_path / name, kind, overwrite=True, reviewed=False)
    for name, kind in (("o.png", "png"), ("o2.png", "sheet"), ("o.gif", "gif")):
        api.export(f, tmp_path / name, kind, reviewed=False)
        with pytest.raises(GridError, match="overwrite=true"):
            api.export(f, tmp_path / name, kind, reviewed=False)
        api.export(f, tmp_path / name, kind, overwrite=True, reviewed=False)


def test_gif_is_well_formed_for_any_animation():
    rng = np.random.default_rng(3)
    for t in range(300):
        n = int(rng.integers(0, len(KEYS) + 1)) if t % 3 == 0 else int(rng.integers(0, 5))
        s = Sprite.new(int(rng.integers(1, 14)), int(rng.integers(1, 14)),
                       {KEYS[i]: tuple(int(v) for v in rng.integers(0, 256, 4)) for i in range(n)})
        for _ in range(int(rng.integers(0, 5))):
            s.add_frame()
        for frame in s.frames:
            if n and rng.random() > 0.3:
                frame.pixels[:] = rng.integers(0, n + 1, frame.pixels.shape)
        data = render.export_gif(s, 2)
        assert data.count(b"GIF89a") == 1
        got = [np.array(i.convert("RGBA"))[::2, ::2] for i in ImageSequence.Iterator(Image.open(io.BytesIO(data)))]
        assert len(got) == len(s.frames)
        for i, a in enumerate(got):
            w = s.rgba(i)
            solid = w[..., 3] >= 128
            assert ((a[..., 3] == 255) == solid).all() and (a[solid][:, :3] == w[solid][:, :3]).all()


@pytest.mark.parametrize("text", ["a\u2028b", "a\u2029b\x85c", "a\ud800b", "a\r\nb"])
def test_any_text_survives_in_a_note(f, text):
    notes.add(f, [{**PIN, "text": text}])
    assert notes.add(f, [PIN]) == [2]
    assert len(json.dumps(notes.listing(f, store.read(f)), ensure_ascii=False).encode()) > 0


def test_log_torn_inside_a_character(f):
    notes.add(f, [PIN])
    with open(notes.log_path(f), "ab") as log:
        log.write(b'{"text": "\xe2\x80')
    api.view(f)
    assert notes.add(f, [PIN]) == [2]


def test_links_in_the_cache_cannot_reach_outside(tmp_path):
    root, victim = tmp_path / "root", tmp_path / "victim"
    victim.write_text("keep")
    root.mkdir()
    sprite = root / "h.json"
    api.create(sprite, 4, 4)
    log = root / ".gridiron" / "h.json" / "notes.jsonl"
    log.symlink_to(victim)
    for attempt in (lambda: notes.add(sprite, [PIN]), lambda: api.view(sprite)):
        with pytest.raises(GridError, match="link"):
            attempt()
    log.unlink()
    lock = root / ".gridiron" / "h.json" / "lock"
    lock.unlink()
    lock.symlink_to(victim)
    with pytest.raises(GridError, match="link"):
        api.draw(sprite, [])
    (tmp_path / "out").mkdir()
    (root / ".gridiron" / "z.json").symlink_to(tmp_path / "out")
    with pytest.raises(GridError):
        api.create(root / "z.json", 4, 4)
    assert victim.read_text() == "keep" and not list((tmp_path / "out").iterdir())
    with pytest.raises(GridError, match="folder"):
        api.create(root, 4, 4)


def test_frame_ids_are_never_reused_after_undo(f):
    api.frames(f, "copy", frame=0)
    notes.add(f, [{**PIN, "frame": "f2"}])
    api.undo(f)
    api.frames(f, "add", to=0)
    assert "deleted" in notes.listing(f, store.read(f))[0]["problem"]


def test_resolving_shows_what_the_user_added(f):
    notes.add(f, [PIN])
    notes.respond(f, 1, "user", "make it blue instead")
    assert "blue instead" in api.notes(f, "resolve", 1, "done").text


def test_text_columns_are_labelled(tmp_path):
    api.create(tmp_path / "w.json", 200, 8)
    text = api.view(tmp_path / "w.json", region=[121, 5, 8, 2], text=True).text
    lines = text.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("x 121..128, y 5..6"))
    assert [line[5] for line in lines[at + 1 : at + 4]] == ["1", "2", "1"]


def test_undo_shows_the_changed_frame_and_empty_draws_do_not_count(f):
    api.frames(f, "copy", frame=0)
    api.draw(f, [{"op": "pixels", "color": "a", "at": [[0, 0]]}], frame=1)
    rev = store.read(f).rev
    api.draw(f, [{"op": "pixels", "color": "a", "at": [[0, 0]]}], frame=1)
    assert store.read(f).rev == rev
    assert "Frame 1" in api.undo(f).text and rows(f, 1)[0][0] == "."


def test_repeating_a_palette_adds_nothing(f):
    api.draw(f, [], palette=["#111", "#eee", "#f00"])
    api.draw(f, [], palette=["#111", "#eee", "#f00"])
    assert list(store.read(f).palette) == ["a", "b", "c"]


def test_undo_refuses_a_damaged_file_and_leaves_it_alone(f):
    api.draw(f, [{"op": "pixels", "color": "a", "at": [[0, 0]]}])
    good = f.read_text()
    for bad in ("garbage", good.replace("gridiron/1", "gridiron/2")):
        f.write_text(bad)
        with pytest.raises(GridError, match="earlier versions are in"):
            api.undo(f)
        assert f.read_text() == bad
    f.write_text(good)
    history = sorted(store.cache_dir(f).glob("undo-*.gz"))[-1]
    history.write_bytes(history.read_bytes()[:-12])
    with pytest.raises(GridError, match="damaged"):
        api.undo(f)
    f.unlink()
    with pytest.raises(GridError, match="no sprite"):
        api.undo(f)


def test_an_edited_export_is_not_replaced(f, tmp_path):
    out = tmp_path / "o.png"
    api.export(f, out, reviewed=False)
    Image.open(out).resize((5, 5)).save(out)
    edited = out.read_bytes()
    with pytest.raises(GridError, match="not an unchanged earlier export"):
        api.export(f, out, overwrite=True, reviewed=False)
    assert out.read_bytes() == edited


def test_drawing_with_a_twin_color_is_saved(f):
    api.draw(f, [{"op": "pixels", "color": "a", "at": [[0, 0]]}], palette={"b": "#111"})
    assert "given another key" in api.draw(f, [{"op": "pixels", "color": "b", "at": [[0, 0]]}]).text
    assert rows(f)[0][0] == "b"


def test_reference_notes_from_the_first_version_still_load(f, tmp_path):
    Image.new("RGB", (30, 30)).save(tmp_path / "one.png")
    api.reference(f, "add", "cast", tmp_path / "one.png")
    notes.add(f, [{"ref": "cast", "box": [0, 0, 2, 2], "text": "x"}], lambda name: (30, 30))
    log = notes.log_path(f)
    log.write_text(log.read_text().replace('"file": "one.png", ', ""))
    assert '"file"' not in log.read_text() and "x" in api.view(f).text


def test_reused_reference_name_is_flagged(f, tmp_path):
    for name in ("one", "two"):
        Image.new("RGB", (30, 30)).save(tmp_path / f"{name}.png")
    api.reference(f, "add", "cast", tmp_path / "one.png")
    notes.add(f, [{"ref": "cast", "box": [0, 0, 2, 2], "text": "x"}], lambda name: (30, 30))
    api.reference(f, "remove", "cast")
    api.reference(f, "add", "cast", tmp_path / "two.png")
    assert "another picture" in notes.listing(f, store.read(f))[0]["problem"]


def test_odd_requests_get_a_plain_answer(f, tmp_path):
    for op in ({"op": []}, {"op": "rect", "color": "a", "x": 0, "y": 0, "w": 3, "h": 3, "fill": "false"}):
        with pytest.raises(GridError):
            api.draw(f, [op])
    with pytest.raises(GridError, match="hard limit"):
        api.create(tmp_path / "x", 1_000_000, 1_000_000, large=True)
    with pytest.raises(GridError):
        Sprite.loads("[" * 200_000)


def test_large_views_say_so(tmp_path):
    api.create(tmp_path / "b.json", 1100, 1100)
    assert "without rulers" in api.view(tmp_path / "b.json").text


def test_cli_pictures_are_separate_and_links_are_one_sprite(f, tmp_path, capsys, monkeypatch):
    (tmp_path / "link.json").symlink_to(f)
    monkeypatch.setattr("sys.stdin", io.StringIO('[{"op":"pixels","color":"a","at":[[0,0]]}]'))
    assert main(["draw", str(tmp_path / "link.json")]) == 0 and main(["view", str(f)]) == 0
    seen = [line.split(": ", 1)[1] for line in capsys.readouterr().out.splitlines() if line.startswith("picture (")]
    assert len(set(seen)) == 2 and (tmp_path / "link.json").is_symlink() and rows(f)[0][0] == "a"


def test_lookalike_letters_are_explained(f):
    with pytest.raises(GridError, match="cyrillic small letter o"):
        api.draw(f, [{"op": "rows", "x": 0, "y": 0, "rows": ["a\u043e"]}])


def test_pictures_saved_together_keep_their_own_names(tmp_path, capsys):
    path = tmp_path / "many.json"
    api.create(path, 64, 64, ["#111"])
    api.frames(path, "copy", frame=0, count=11)
    assert main(["view", str(path), "--mode", "review"]) == 0
    seen = [line for line in capsys.readouterr().out.splitlines() if line.startswith("picture (")]
    assert len(seen) == len(set(seen)) > 1

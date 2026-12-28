"""Odd files, odd numbers and other programs getting in the way."""
import json
import os
import socket
import stat
import threading
import time

import pytest

from gridiron import api, cli, notes, page, store
from gridiron.doc import GridError

DOT = [{"op": "pixels", "color": "a", "at": [[1, 1]]}]


@pytest.fixture
def art(tmp_path):
    path = tmp_path / "a.json"
    api.create(path, 8, 8, "pico8")
    api.draw(path, DOT)
    return path


def cache(path, name):
    return path.parent / ".gridiron" / path.name / name


@pytest.mark.parametrize("ops", [[{"op": "move", "by": [10**30, 0], "clip": True}], [{"op": "move", "by": [0, 2**63], "clip": True}]])
def test_huge_numbers_are_refused(art, ops):
    before = art.read_bytes()
    with pytest.raises(GridError, match="too large"):
        api.draw(art, ops)
    with pytest.raises(GridError, match="too many"):
        api.resize(art, left=10**30, right=-(10**30), clip=True)
    assert art.read_bytes() == before


def test_gif_has_a_largest_size(tmp_path):
    path = tmp_path / "w.json"
    api.create(path, 2000, 1)
    with pytest.raises(GridError, match="65535"):
        api.export(path, tmp_path / "w.gif", "gif", scale=64, reviewed=False)


def test_byte_order_mark_is_ignored(art):
    art.write_bytes(b"\xef\xbb\xbf" + art.read_bytes())
    api.draw(art, [{"op": "pixels", "color": "b", "at": [[2, 2]]}])
    assert not art.read_bytes().startswith(b"\xef")


def test_mistyped_name_leaves_nothing_behind(tmp_path):
    with pytest.raises(GridError, match="no sprite"):
        api.draw(tmp_path / "typo.json", DOT)
    assert not list(tmp_path.iterdir())


def test_damaged_note_lines_lose_only_themselves(art):
    sprite = store.read(art)
    notes.add(art, [{"frame": sprite.frames[0].id, "box": [0, 0, 1, 1], "text": "keep me"}])
    with open(cache(art, "notes.jsonl"), "a") as log:
        for bad in ({"event": "note"}, {"event": "note", "id": 7, "text": "x"}, {"event": "note", "id": 8, "text": "x", "box": [0, 0, 1, 1]},
                    {"event": "response", "id": 1}, {"event": "note", "id": "9"}, [1], 5):
            log.write(json.dumps(bad) + "\n")
    assert [n["text"] for n in notes.listing(art, sprite)] == ["keep me"]
    assert "keep me" in api.view(art).text


def test_damaged_reviews_mean_not_reviewed(art):
    cache(art, "reviewed.json").write_text('{"reviews":[5,{"codes":null}],"count":1,"first":1,"rev":1}')
    with pytest.raises(GridError, match="not been reviewed"):
        api.export(art, art.with_name("a.png"), seen="AAAA")


@pytest.mark.parametrize("damage", ["garbage", "", "null", "[]", "{}", "[1, 2]", '[{"code": "x"}]'])
def test_damaged_codes_do_not_allow_blind_edits(art, monkeypatch, damage):
    monkeypatch.setattr(store, "CODES_NEEDED", True)
    cache(art, "seen.json").write_text(damage)
    with pytest.raises(GridError, match="seen"):
        api.draw(art, DOT, seen="AAAA")
    with store.locked(art):
        code, = store.issue_codes(art, False)
        store.check_seen(art, code)


def test_sync_copies_of_undo_steps_are_ignored(art):
    copy = cache(art, "undo-000000001.sync-conflict-20260101-ABC.gz")
    copy.write_bytes(b"x")
    api.draw(art, [{"op": "pixels", "color": "b", "at": [[2, 2]]}])
    api.undo(art)
    assert copy.exists()


def test_empty_ignore_file_is_repaired(art):
    ignore = art.parent / ".gridiron" / ".gitignore"
    ignore.write_bytes(b"")
    api.draw(art, [{"op": "pixels", "color": "b", "at": [[2, 2]]}])
    assert ignore.read_bytes() == b"*\n"


def test_read_only_sprite_is_left_alone(art):
    before = art.read_bytes()
    art.chmod(stat.S_IREAD)
    try:
        if os.access(art, os.W_OK):
            pytest.skip("this user can write anything")
        with pytest.raises(GridError, match="read-only"):
            api.draw(art, [{"op": "pixels", "color": "b", "at": [[2, 2]]}])
        assert art.read_bytes() == before
        assert [p.name for p in art.parent.iterdir() if p.is_file()] == ["a.json"]
    finally:
        art.chmod(stat.S_IREAD | stat.S_IWRITE)


@pytest.mark.parametrize("change", [
    lambda p: api.draw(p, [{"op": "move", "by": [1, 0]}]), lambda p: api.pose(p, [{"part": "main", "by": [1, 0]}]),
    lambda p: api.resize(p, left=1), lambda p: api.parts(p, "add", ["hat"]), lambda p: api.undo(p),
])
def test_a_failed_edit_changes_nothing(art, monkeypatch, change):
    before, write = art.read_bytes(), store.write_atomic

    def full(path, data):
        if path.name == "seen.json":
            raise OSError("disk full")
        write(path, data)

    monkeypatch.setattr(store, "write_atomic", full)
    with pytest.raises(OSError):
        change(art)
    assert art.read_bytes() == before


def test_picture_survives_a_clock_set_back(art, capsys, monkeypatch):
    for n in range(45):
        cache(art, f"view-9{n:018d}-00.png").write_bytes(b"old")
    monkeypatch.setattr(time, "time_ns", lambda: 1)
    shown = []
    for _ in range(2):  # the same moment twice, too
        assert cli.main(["view", str(art)]) == 0
        shown.append(capsys.readouterr().out.strip().split("going on): ")[1])
        assert os.path.exists(shown[-1])
    assert shown[0] != shown[1]


def test_old_picture_open_elsewhere_does_not_matter(art, capsys):
    held = [cache(art, f"view-0{n:018d}-00.png") for n in range(45)]
    for file in held:
        file.write_bytes(b"old")
    with open(held[0], "rb"):  # Windows will not delete it now
        assert cli.main(["view", str(art)]) == 0
    assert "going on): " in capsys.readouterr().out


def test_taken_port_is_explained(tmp_path, capsys):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert cli.main(["serve", str(tmp_path), "--no-open", "--port", str(s.getsockname()[1])]) == 1
    assert "cannot open the live page" in capsys.readouterr().err


def test_page_does_not_search_the_folder_for_a_sprite_it_knows(art, monkeypatch):
    library = page.Library(art.parent)
    key, = library.scan()
    later = art.with_name("later.json")
    api.create(later, 4, 4)
    assert library.find(key).name == "a.json"
    monkeypatch.setattr(library, "scan", lambda: pytest.fail("searched again"))
    assert library.find(key).name == "a.json"
    monkeypatch.undo()
    art.unlink()
    with pytest.raises(GridError, match="gone"):
        library.find(key)


def test_reading_while_someone_saves(art):
    """On Windows, opening a file at the moment it is replaced is refused; nobody should notice."""
    problems, done = [], threading.Event()
    library = page.Library(art.parent)
    key, = library.scan()

    def look():
        while not done.is_set():
            try:
                store.read(library.find(key))
                assert key in library.scan()
                api.notes(art, "wait", seconds=0)
            except Exception as e:
                problems.append(repr(e))
                return

    readers = [threading.Thread(target=look) for _ in range(3)]
    for r in readers:
        r.start()
    try:
        for n in range(60):
            api.draw(art, [{"op": "pixels", "color": "bc"[n % 2], "at": [[2, 2]]}])
    finally:
        done.set()
        for r in readers:
            r.join()
    assert not problems


@pytest.mark.skipif(os.name != "nt", reason="only Windows drops them")
@pytest.mark.parametrize("name", ["a.json.", "a.json "])
def test_names_windows_would_change(tmp_path, name):
    with pytest.raises(GridError):
        api.create(tmp_path / name, 8, 8)

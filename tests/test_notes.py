import threading
import time

import pytest
from PIL import Image
from starlette.testclient import TestClient

from gridiron import api, notes, page, store
from gridiron.doc import GridError


@pytest.fixture
def f(tmp_path):
    path = tmp_path / "s.grid.json"
    api.create(path, 16, 16, ["#111", "#eee"])
    api.draw(path, [{"op": "rect", "color": "a", "x": 2, "y": 2, "w": 6, "h": 6}])
    return path


def pin(f, **kw):
    return notes.add(f, [{"frame": "f1", "box": [2, 2, 3, 3], "text": "too dark", **kw}])[0]


def listed(f):
    return notes.listing(f, store.read(f))


def test_conversation(f):
    n = pin(f, mask=["#..", "##.", "###"])
    assert "too dark" in api.view(f).text and "too dark" in api.draw(f, []).text
    assert api.notes(f, "show", n).image
    api.notes(f, "reply", n, "how much lighter?")
    assert "too dark" not in api.view(f).text  # the user has the next move
    notes.respond(f, n, "user", "a lot")
    assert "a lot" in api.view(f).text
    api.notes(f, "resolve", n, "done")
    assert api.notes(f, "list").text == "no open notes"
    notes.respond(f, n, "user", status="open")
    assert listed(f)[0]["waiting"]


def test_notes_follow_frames_and_flag_changes(f):
    pin(f)
    api.frames(f, "add", to=0)
    assert listed(f)[0]["index"] == 1 and listed(f)[0]["problem"] is None
    api.draw(f, [{"op": "pixels", "color": "b", "at": [[2, 2]]}], frame=1)
    assert "changed" in listed(f)[0]["problem"]
    api.undo(f)
    assert listed(f)[0]["problem"] is None
    api.frames(f, "remove", frame=1)
    assert "deleted" in listed(f)[0]["problem"] and api.notes(f, "show", 1).image is None


def test_wait_wakes_on_a_note_and_times_out(f):
    assert "no new notes" in api.notes(f, "wait", seconds=0).text
    threading.Timer(0.3, pin, [f]).start()
    start = time.monotonic()
    assert "too dark" in api.notes(f, "wait", seconds=20).text and time.monotonic() - start < 5


def test_bad_notes_store_nothing(f):
    good = {"frame": "f1", "box": [0, 0, 1, 1], "text": "x"}
    for bad in ({"text": " "}, {"box": [0, 0, 17, 1]}, {"box": [-1, 0, 1, 1]}, {"box": None}, {"frame": "f9"},
                {"mask": ["##"]}, {"ref": "nope"}, {"text": "x" * 2001}):
        with pytest.raises(GridError):
            notes.add(f, [good, {**good, **bad}])
    assert listed(f) == []
    with pytest.raises(GridError):
        api.notes(f, "resolve", 1)


def test_a_torn_line_loses_only_itself(f):
    pin(f)
    with open(notes.log_path(f), "a") as log:
        log.write('{"event": "resp')
    assert pin(f) == 2 and [n["id"] for n in listed(f)] == [1, 2]


def test_recreated_sprite_starts_without_old_notes(f):
    pin(f)
    f.unlink()
    api.create(f, 4, 4)
    assert listed(f) == [] and list(store.cache_dir(f).glob("notes-*.jsonl"))


@pytest.fixture
def web(f):
    client = TestClient(page.build(f.parent, "secret", 5000), base_url="http://127.0.0.1:5000")
    client.headers["origin"] = "http://127.0.0.1:5000"
    return client


def test_page_requires_the_token_host_and_origin(web, f):
    for url in ("/", "/web/app.js", "/api/sprites", "/?token=wrong", "/api/sprites/x/frames/0"):
        assert web.get(url).status_code == 403
    assert web.get("/?token=secret").status_code == 200  # follows the redirect with the cookie set
    assert web.get("/api/sprites", headers={"host": "evil.example"}).status_code == 403
    key = web.get("/api/sprites").json()[0]["id"]
    url, body = f"/api/sprites/{key}/notes", {"notes": [{"frame": "f1", "box": [0, 0, 1, 1], "text": "<b>hi</b>"}]}
    assert web.post(url, json=body, headers={"origin": "http://evil.example"}).status_code == 403
    assert web.post(url, content="{}", headers={"content-type": "text/plain"}).status_code == 415
    assert web.post(url, content=b"1" * 4_000_001, headers={"content-type": "application/json"}).status_code == 413
    assert listed(f) == []
    assert web.post(url, json=body).json() == {"ids": [1]}
    assert web.post(f"/api/sprites/{key}/respond", json={"id": 1, "status": "resolved"}).json() == {"ok": True}
    assert not web.get(f"/api/sprites/{key}").json()["notes"][0]["open"]


def test_page_serves_only_sprites_inside_the_folder(web, f, tmp_path_factory):
    outside = tmp_path_factory.mktemp("out")
    api.create(outside / "o.json", 4, 4)
    (f.parent / "link.json").symlink_to(outside / "o.json")
    (f.parent / "other.json").write_text('{"secret": 1}')
    Image.new("RGB", (9, 9)).save(outside / "art.png")
    Image.new("RGB", (9, 9)).save(f.parent / "in.png")
    api.reference(f, "add", file=outside / "art.png")
    api.reference(f, "add", file=f.parent / "in.png")
    web.get("/?token=secret")
    found = web.get("/api/sprites").json()
    assert [s["name"] for s in found] == ["s.grid.json"]
    base = f"/api/sprites/{found[0]['id']}"
    assert web.get(base + "/frames/0").headers["content-type"] == "image/png"
    assert web.get(base + "/frames/7").status_code == 400
    assert web.get(base + "/reference?name=art").status_code == 400
    assert web.get(base + "/reference?name=in").status_code == 200
    r = web.post(base + "/notes", json={"notes": [{"ref": "in", "box": [1, 1, 3, 3], "text": "this eye"}]})
    assert r.json() == {"ids": [1]} and "this eye" in api.view(f).text


def test_adding_a_reference_from_the_page(web, f):
    import base64
    import io
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(out, "JPEG")
    data = base64.b64encode(out.getvalue()).decode()
    web.get("/?token=secret")
    base = f"/api/sprites/{web.get('/api/sprites').json()[0]['id']}"
    r = web.post(base + "/reference/add", json={"name": "../Cool pose!", "text": "Copy the arms", "data": data})
    assert r.json() == {"name": "Cool pose"}
    saved = f.parent / "refs" / "Cool pose.jpg"
    assert saved.read_bytes() == out.getvalue()
    assert store.read(f).references[0]["file"] == "refs/Cool pose.jpg"
    assert "Copy the arms" in api.notes(f, "wait", seconds=0).text and api.notes(f, "show", 1).image
    assert web.post(base + "/reference/add", json={"name": "Cool pose", "data": data}).status_code == 400
    for bad in ({"name": "x", "data": base64.b64encode(b"<svg/>").decode()}, {"name": "x", "data": "%%"}, {"name": "x"},
                {"name": "x", "data": data[:200]}):
        assert web.post(base + "/reference/add", json=bad).status_code == 400
    assert [p.name for p in saved.parent.iterdir()] == ["Cool pose.jpg"]
    assert web.post(base + "/reference/add", json={"name": "y", "data": data}, headers={"origin": "http://evil.example"}).status_code == 403
    assert web.post(base + "/reference/remove", json={"name": "Cool pose"}).json() == {"ok": True}
    assert saved.exists() and not store.read(f).references
    assert api.notes(f, "list").text == "no open notes"  # the message about it goes with it
    web.post(base + "/reference/add", json={"name": "Cool pose", "data": data})  # the old file is kept
    assert store.read(f).references[0]["file"] == "refs/Cool pose-2.jpg"


def test_the_page_really_starts_and_answers(f):
    import subprocess
    import sys
    import urllib.request
    from http.cookiejar import CookieJar
    server = subprocess.Popen([sys.executable, "-m", "gridiron.cli", "serve", str(f.parent), "--no-open"],
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
    try:
        lines = [server.stdout.readline() for _ in range(2)]
        address = lines[1].split("Open ", 1)[1].strip()
        web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        for _ in range(50):
            try:
                assert b"Gridiron" in web.open(address, timeout=5).read()
                break
            except ConnectionError:
                time.sleep(0.1)
            except urllib.error.URLError:
                time.sleep(0.1)
        found = web.open(address.split("?")[0] + "api/sprites", timeout=5).read()
        assert b"s.grid.json" in found
    finally:
        server.terminate()
        server.wait(10)

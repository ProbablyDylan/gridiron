"""The live page: a small local web server that watches sprite files and takes the user's notes."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import socket
import threading
import webbrowser
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

from . import api, notes, refs, render, store
from .doc import FORMAT, GridError

ADDED = "I added this as a reference."
MAX_BODY = 4_000_000
MAX_UPLOAD = 60_000_000  # base64, so pictures up to about 45 MB
SKIP = {"node_modules", "__pycache__", "venv"}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
ASSETS = {"app.js": "text/javascript", "app.css": "text/css"}


class Library:
    """Sprites under one folder. The browser only ever names them by id, never by path."""

    def __init__(self, root: Path):
        self.root = store.real(root)
        self.known: dict[str, tuple[int, bool]] = {}
        self.last: dict[str, Path] = {}

    def scan(self) -> dict[str, Path]:
        found = {}
        for folder, folders, files in os.walk(self.root):
            folders[:] = sorted(d for d in folders if not d.startswith(".") and d not in SKIP)
            for name in files:
                path = Path(folder, name)
                if name.endswith(".json") and self._is_sprite(path):
                    path = store.real(path)  # a link and the file it names are one sprite
                    found[hashlib.sha256(str(path).encode()).hexdigest()[:16]] = path
        self.last = found
        return found

    def _is_sprite(self, path: Path) -> bool:
        try:
            if not store.real(path).is_relative_to(self.root):
                return False
            stamp = path.stat().st_mtime_ns
            if self.known.get(str(path), (None,))[0] != stamp:
                with open(path, "rb") as f:
                    self.known[str(path)] = stamp, f'"{FORMAT}"'.encode() in f.read(200)
            return self.known[str(path)][1]
        except PermissionError:  # on Windows, perhaps being saved right now: it is still what it was
            return self.known.get(str(path), (None, False))[1]
        except OSError:
            return False

    def find(self, key: str) -> Path:
        known = self.last.get(key)  # looking through the whole folder for every request is slow in a big project
        if known and self._is_sprite(known):
            return known
        try:
            return self.scan()[key]
        except KeyError:
            raise GridError("that sprite is gone") from None


def build(root: Path, token: str, port: int):
    library = Library(root)
    cookie = f"gridiron_{port}"
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def ref_size(path):
        def size(name):
            sprite = store.read(path)
            item = next(r for r in sprite.references if r["name"] == name)
            return api.open_reference(path, item, library.root).shown
        return size

    def guard(handler, public=False, limit=MAX_BODY):
        async def wrapped(request: Request):
            if request.headers.get("host") not in hosts:
                return PlainTextResponse("wrong host", 403, HEADERS)
            if not secrets.compare_digest(request.cookies.get(cookie, "").encode(), token.encode()):
                given = request.query_params.get("token", "")
                if public and secrets.compare_digest(given.encode(), token.encode()):
                    reply = RedirectResponse("/", 303, HEADERS)
                    reply.set_cookie(cookie, token, httponly=True, samesite="strict")
                    return reply
                return PlainTextResponse("Open the address that gridiron serve printed.", 403, HEADERS)
            body = None
            if request.method == "POST":
                if request.headers.get("origin") not in {f"http://{h}" for h in hosts}:
                    return PlainTextResponse("wrong origin", 403, HEADERS)
                if request.headers.get("content-type", "").split(";")[0] != "application/json":
                    return PlainTextResponse("send JSON", 415, HEADERS)
                raw = bytearray()
                async for chunk in request.stream():
                    raw += chunk
                    if len(raw) > limit:
                        return PlainTextResponse("too large", 413, HEADERS)
                try:
                    body = json.loads(bytes(raw))
                except ValueError:
                    body = None
                if not isinstance(body, dict):
                    return JSONResponse({"error": "that is not a JSON object"}, 400, HEADERS)
            try:
                reply = await run_in_threadpool(handler, request, body)
            except (GridError, OSError) as e:
                reply = JSONResponse({"error": str(e)}, 400)
            for name, value in HEADERS.items():
                reply.headers[name] = value
            return reply
        return wrapped

    def home(request, body):
        return Response((Path(__file__).parent / "web" / "index.html").read_bytes(), media_type="text/html")

    def asset(request, body):
        name = request.path_params["name"]
        if name not in ASSETS:
            return PlainTextResponse("not found", 404)
        return Response((Path(__file__).parent / "web" / name).read_bytes(), media_type=ASSETS[name])

    def sprites(request, body):
        paths = library.scan()
        items = []
        for k, p in paths.items():
            try:
                items.append({"id": k, "name": p.relative_to(library.root).as_posix(), "time": p.stat().st_mtime})
            except OSError:
                pass  # deleted a moment ago
        return JSONResponse(sorted(items, key=lambda i: i["name"]))

    def state(request, body):
        path = library.find(request.path_params["key"])
        stamp = path.stat().st_mtime_ns  # before reading: a remade sprite can repeat a revision number
        sprite = store.read(path)
        return JSONResponse({
            "version": f"{sprite.rev}-{stamp}", "rev": sprite.rev, "origin": list(sprite.origin), "width": sprite.width, "height": sprite.height,
            "frames": [{"id": f.id, "duration": f.duration, "animation": f.animation} for f in sprite.frames],
            "references": [{"name": r["name"], "crop": r["crop"]} for r in sprite.references],
            "notes": notes.listing(path, sprite),
        })

    def frame(request, body):
        sprite = store.read(library.find(request.path_params["key"]))
        return Response(render.export_png(sprite, int(request.path_params["index"]), 1), media_type="image/png")

    def ref(request, body):
        path = library.find(request.path_params["key"])
        name = request.query_params.get("name")
        item = next((r for r in store.read(path).references if r["name"] == name), None)
        if item is None:
            raise GridError(f"no reference {name!r}")
        picture = api.open_reference(path, item, library.root).picture()
        return Response(render.png(picture), media_type="image/png")

    def add(request, body):
        path = library.find(request.path_params["key"])
        return JSONResponse({"ids": notes.add(path, body.get("notes"), ref_size(path))})

    def respond(request, body):
        path = library.find(request.path_params["key"])
        status = body.get("status")
        if status not in (None, "open", "resolved") or (status is None and body.get("text") is None):
            raise GridError("send text, or a status of open or resolved")
        notes.respond(path, body.get("id"), "user", body.get("text"), status)
        return JSONResponse({"ok": True})

    def add_reference(request, body):
        path = library.find(request.path_params["key"])
        name, text, data = body.get("name"), body.get("text") or "", body.get("data")
        if not (isinstance(name, str) and isinstance(text, str) and isinstance(data, str)):
            raise GridError("send name, text and data")
        name = re.sub(r"[^\w -]+", "-", name).strip(" -")[:40] or "reference"
        if any(r["name"] == name for r in store.read(path).references):
            raise GridError(f"there is already a reference called {name}; choose another name")
        try:
            picture = base64.b64decode(data, validate=True)
        except ValueError:
            raise GridError("the picture did not arrive in one piece; try again") from None
        file = refs.store_upload(path.parent / "refs", name, picture)
        try:
            api.reference(path, "add", name, file, root=library.root, by_user=True)
        except GridError:
            file.unlink()
            raise
        # A note, so that the agent is told, and woken if it is waiting.
        size = ref_size(path)
        told = f"{ADDED} {text.strip()}".strip()
        notes.add(path, [{"ref": name, "box": [0, 0, *size(name)], "text": told}], size)
        return JSONResponse({"name": name})

    def drop_reference(request, body):
        path = library.find(request.path_params["key"])
        name = body.get("name")
        if not isinstance(name, str):
            raise GridError("send the name of the reference")
        for note in notes.listing(path, store.read(path)):
            if note["open"] and note.get("ref") == name and note["text"].startswith(ADDED):
                notes.respond(path, note["id"], "user", status="resolved")
        api.reference(path, "remove", name)
        return JSONResponse({"ok": True})

    base = "/api/sprites/{key:str}"
    return Starlette(routes=[
        Route("/", guard(home, public=True)),
        Route("/web/{name:str}", guard(asset)),
        Route("/api/sprites", guard(sprites)),
        Route(base, guard(state)),
        Route(base + "/frames/{index:int}", guard(frame)),
        Route(base + "/reference", guard(ref)),
        Route(base + "/reference/add", guard(add_reference, limit=MAX_UPLOAD), methods=["POST"]),
        Route(base + "/reference/remove", guard(drop_reference), methods=["POST"]),
        Route(base + "/notes", guard(add), methods=["POST"]),
        Route(base + "/respond", guard(respond), methods=["POST"]),
    ])


def serve(root: Path, port: int = 0, open_browser=True) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":  # there it would let another program share the port
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    port, token = sock.getsockname()[1], secrets.token_urlsafe(32)
    url = f"http://127.0.0.1:{port}/?token={token}"
    print(f"Watching {store.real(root)}\nOpen {url}\nPress Ctrl+C to stop.", flush=True)
    if open_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    config = uvicorn.Config(build(root, token, port), log_level="warning", access_log=False)
    uvicorn.Server(config).run(sockets=[sock])

"""Command line front end."""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from pathlib import Path

from . import api, store
from .doc import GridError
from .guide import GUIDE, OPS


KEEP_VIEWS = 40


def _json(text: str, what: str):
    try:
        return json.loads(text)
    except (ValueError, RecursionError) as e:
        raise GridError(f"{what} is not valid JSON: {e}") from None


def _palette(text):
    if text is None:
        return None
    if text.lstrip()[:1] in ("{", "["):
        return _json(text, "palette")
    return text.replace(",", " ").split() if "#" in text or "," in text else text


def _names(text):
    return [n.strip() for n in text.split(",")] if text else None


def _frames(text):
    try:
        return [int(v) for v in text.split(",")]
    except ValueError:
        raise GridError(f"frame {text!r} should be a number, or several such as 1,2,3") from None


def _size(text):
    try:
        width, height = text.lower().split("x")
        return int(width), int(height)
    except ValueError:
        raise GridError(f"size {text!r} should look like 32x32") from None


def _region(text):
    try:
        return [int(v) for v in text.split(",")] if text else None
    except ValueError:
        raise GridError(f"region {text!r} should look like x,y,width,height") from None


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="gridiron", description="A pixel canvas for agents.")
    sub = top.add_subparsers(dest="command", required=True)

    def add(name, help, **kw):
        p = sub.add_parser(name, help=help, **kw)
        p.add_argument("file", type=Path)
        return p

    p = add("create", "make a new sprite")
    p.add_argument("size", help="e.g. 32x32")
    p.add_argument("--palette", help='pico8, sweetie16, "#111,#222", or JSON {"a":"#111"}')
    p.add_argument("--large", action="store_true", help="allow more than 4 million pixels")
    p.add_argument("--parts", help="separate pieces, back to front, e.g. far_arm,body,head,near_arm")

    p = add("draw", "draw operations read as JSON from standard input", epilog=OPS,
            formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--frame", default="0", help="one frame, or several such as 1,2,3")
    p.add_argument("--palette")
    p.add_argument("--mirror", action="store_true")
    p.add_argument("--part", help="needed when the sprite has more than one part")
    p.add_argument("--onion", action="store_true", help="show the previous frame as a blue ghost")

    p = add("view", "write a picture of the sprite, or print it as text")
    p.add_argument("--frame", type=int, default=0)
    p.add_argument("--region", help="x,y,width,height")
    p.add_argument("--mode", choices=["grid", "strip", "tile", "review"], default="grid")
    p.add_argument("--text", action="store_true")
    p.add_argument("--onion", action="store_true", help="show the previous frame as a blue ghost")
    p.add_argument("--animation", help="for strip or review: only this animation")
    p.add_argument("--part", help="for grid or strip: this part alone")

    p = add("pose", 'shift parts, read as JSON from standard input: [{"frame":1,"part":"head","by":[0,-1]}]')

    p = add("parts", "divide the sprite into pieces that can be drawn and posed separately")
    p.add_argument("action", choices=["add", "remove", "rename", "order", "split"])
    p.add_argument("names", nargs="?", help="comma separated: new names, or for order every name, back to front")
    p.add_argument("--part", help="the part to remove, rename or split from")
    p.add_argument("--behind", help="put the new part just behind this one")
    p.add_argument("--frame", type=int, help="for split: only this frame")
    p.add_argument("--region", help="for split: x,y,width,height")
    p.add_argument("--rows", help="for split: comma separated rows, # takes a pixel and . leaves it")

    p = add("frames", "add, copy, remove, move or time frames")
    p.add_argument("action", choices=["add", "copy", "remove", "move", "duration", "name"])
    p.add_argument("--frame", type=int)
    p.add_argument("--to", type=int)
    p.add_argument("--duration", type=int)
    p.add_argument("--name", help="animation name, e.g. walk")
    p.add_argument("--count", type=int, default=1, help="for add or copy: how many")

    p = add("resize", "add or cut off canvas on any side, in every frame")
    for side in ("left", "right", "top", "bottom"):
        p.add_argument(f"--{side}", type=int, default=0, help="pixels to add; negative cuts off")
    p.add_argument("--clip", action="store_true", help="allow drawn pixels to be cut off")

    p = add("undo", "take back changes")
    p.add_argument("--steps", type=int, default=1)

    p = add("export", "write PNG, sprite sheet or GIF")
    p.add_argument("output", type=Path)
    p.add_argument("--kind", choices=["png", "sheet", "gif"])
    p.add_argument("--frame", type=int, default=0)
    p.add_argument("--scale", type=int, default=1)
    p.add_argument("--overwrite", action="store_true")
    p.add_argument("--animation", help="for gif or sheet: only this animation")

    p = add("reference", "link, look at, crop or pick colors from reference art")
    p.add_argument("action", choices=["add", "view", "crop", "colors", "remove", "list"])
    p.add_argument("picture", nargs="?", type=Path, help="for add: the picture file")
    p.add_argument("--name")
    p.add_argument("--region", help="x,y,width,height in pixels of the picture as shown")
    p.add_argument("--new-name", help="for crop: save as a separate reference")

    p = add("notes", "read and answer the notes the user pinned on the live page")
    p.add_argument("action", choices=["list", "show", "reply", "resolve", "wait"])
    p.add_argument("id", nargs="?", type=int)
    p.add_argument("--text")
    p.add_argument("--seconds", type=int, default=1800, help="for wait")

    p = sub.add_parser("serve", help="open the live page, to watch sprites being drawn and pin notes")
    p.add_argument("folder", nargs="?", type=Path, default=Path("."))
    p.add_argument("--port", type=int, default=0, help="default: any free port")
    p.add_argument("--no-open", action="store_true", help="print the address without opening a browser")

    for name in ("draw", "pose", "parts", "resize", "undo", "export", "notes"):
        sub.choices[name].add_argument("--seen", help="the code printed at the bottom of the latest picture")

    sub.add_parser("guide", help="how to draw well with this tool")
    p = sub.add_parser("mcp", help="run the MCP server on standard input and output")
    p.add_argument("--root", type=Path, default=Path("."), help="the only folder it may read or write")
    return top


def run(args) -> api.Result:
    c = args.command
    if c == "create":
        return api.create(args.file, *_size(args.size), _palette(args.palette), args.large, _names(args.parts))
    if c == "draw":
        ops = _json(sys.stdin.read(), "standard input")
        return api.draw(args.file, ops, _frames(args.frame), _palette(args.palette), args.mirror, args.onion, args.part, args.seen)
    if c == "view":
        return api.view(args.file, args.frame, _region(args.region), args.mode, args.text, args.onion, args.animation, args.part)
    if c == "pose":
        return api.pose(args.file, _json(sys.stdin.read(), "standard input"), args.seen)
    if c == "parts":
        return api.parts(args.file, args.action, _names(args.names), args.part, args.behind, args.frame,
                         _region(args.region), _names(args.rows), args.seen)
    if c == "frames":
        return api.frames(args.file, args.action, args.frame, args.to, args.duration, args.name, args.count)
    if c == "resize":
        return api.resize(args.file, args.left, args.right, args.top, args.bottom, args.clip, args.seen)
    if c == "undo":
        return api.undo(args.file, args.steps, args.seen)
    if c == "notes":
        return api.notes(args.file, args.action, args.id, args.text, args.seconds, seen=args.seen)
    if c == "reference":
        return api.reference(args.file, args.action, args.name, args.picture, _region(args.region), args.new_name)
    kind = args.kind or ("gif" if args.output.suffix.lower() == ".gif" else "png")
    return api.export(args.file, args.output, kind, args.frame, args.scale, args.overwrite, args.animation, seen=args.seen)


def main(argv=None) -> int:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # Windows consoles default to an older character set
            # PowerShell may put an invisible mark in front of piped text; "-sig" drops it.
            stream.reconfigure(encoding="utf-8-sig" if stream is sys.stdin else "utf-8", errors="replace")
    args = parser().parse_args(argv)
    if args.command == "guide":
        print(GUIDE + "\n\n" + OPS)
        return 0
    if args.command == "serve":
        from .page import serve

        if not args.folder.is_dir():
            print(f"error: {args.folder} is not a folder", file=sys.stderr)
            return 1
        try:
            serve(args.folder, args.port, not args.no_open)
        except (OSError, OverflowError) as e:  # usually a port that is taken
            print(f"error: cannot open the live page on port {args.port}: {e}", file=sys.stderr)
            return 1
        return 0
    if args.command == "mcp":
        from .server import build

        if not args.root.is_dir():
            print(f"error: {args.root} is not a folder", file=sys.stderr)
            return 1
        build(args.root).run("stdio")
        return 0
    try:
        args.file = store.real(args.file)  # a link and the file it names are one sprite
        result = run(args)
        print(result.text)
        folder, fresh = store.cache_dir(args.file, create=False), []
        run_id = f"{time.time_ns()}-{secrets.token_hex(3)}"  # two views at the same moment must not share a name
        for number, data in enumerate(result.images):
            try:
                folder = store.cache_dir(args.file)
                preview = folder / f"view-{run_id}-{number:02d}.png"
                store.write_atomic(preview, data)
            except OSError as e:
                print(f"(the picture could not be saved: {e}; use view --text)")
                return 0
            print(f"picture (look at it before going on): {preview}")
            fresh.append(preview)
        for old in sorted(set(folder.glob("view-*.png")) - set(fresh))[:-KEEP_VIEWS] if fresh else []:
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass  # open in another program; a later run will clear it
        return 0
    except (GridError, OSError, MemoryError) as e:
        print(f"error: {e or type(e).__name__}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

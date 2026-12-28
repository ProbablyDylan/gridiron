"""MCP front end."""
from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from . import api, store
from .doc import GridError
from .guide import GUIDE, OPS

File = Annotated[str, Field(description="Sprite file, relative to the server's folder, e.g. knight.grid.json")]
Palette = Annotated[
    Any,
    Field(description='{"a":"#1a1c2c","b":"#5d275d"}, or a list of colors (keys a, b, c... are assigned), or "pico8" or "sweetie16"'),
]


Seen = Annotated[str | None, Field(description="The code printed at the bottom of the latest picture of this sprite. Needed for every step after the first picture")]


def _reply(result: api.Result):
    return [result.text, *(Image(data=data, format="png") for data in result.images)]


def _decoded(value):
    """Some clients send nested JSON as a string."""
    if isinstance(value, str) and value.lstrip()[:1] in ("[", "{"):
        try:
            return json.loads(value)
        except (ValueError, RecursionError) as e:
            raise GridError(f"that is not valid JSON: {e}") from None
    return value


def build(root: Path) -> MCPServer:
    root = store.real(root)
    server = MCPServer("gridiron", instructions=GUIDE)

    def locate(file: str) -> Path:
        if "\0" in file:
            raise GridError("file names cannot contain a null character")
        path = store.real(root / file)
        if path == root:
            raise GridError("that is the server's folder; name a file in it")
        if not path.is_relative_to(root):
            raise GridError(f"{file} is outside {root}")
        return path

    def tool(description=None):
        """Register a tool whose GridErrors reach the agent word for word; the SDK hides other exceptions."""
        def register(fn):
            @functools.wraps(fn)
            def wrapped(*args, **kwargs):
                try:
                    return fn(*args, **kwargs)
                except (GridError, OSError, MemoryError) as e:
                    raise ToolError(str(e) or type(e).__name__) from None
            return server.tool(description=description, structured_output=False)(wrapped)
        return register

    @tool()
    def create(
        file: File, width: int, height: int, palette: Palette = None, large: bool = False,
        parts: Annotated[list[str] | None, Field(description="Names of separate pieces, back to front, e.g. far_arm, far_leg, body, near_leg, head, near_arm")] = None,
    ):
        """Make a new, empty, one-frame sprite of any size. Give parts for anything that will be animated. Set large=true only for canvases over 4 million pixels."""
        return _reply(api.create(locate(file), width, height, _decoded(palette), large, parts))

    @tool((
        "Draw on one or more frames and parts, in one edit. Look at the picture it returns before the next edit, and give the code printed in it as seen. Replies with the changed area as text rows and an enlarged picture with "
        "coordinates. palette adds or changes colors first; mirror repeats every operation flipped left "
        "to right; onion shows the previous frame as a blue ghost.\n" + OPS))
    def draw(
        file: File, ops: Annotated[Any, Field(description="List of operations; leave out to change only colors")] = None,
        frame: Annotated[int | list[int], Field(description="Frame or frames to draw on, for operations that do not name their own")] = 0,
        seen: Seen = None, palette: Palette = None, mirror: bool = False, onion: bool = False,
        part: Annotated[str | None, Field(description="The part to draw on, for operations that do not name their own")] = None,
    ):
        return _reply(api.draw(locate(file), _decoded(ops), frame, _decoded(palette), mirror, onion, part, seen))

    @tool()
    def pose(file: File, moves: Annotated[Any, Field(description='[{"frame": 1, "part": "head", "by": [0, -1]}, ...]')], seen: Seen = None):
        """Shift whole parts, each by its own [x, y], in one or more frames at once. Use it to set up the poses of an animation, then redraw with draw the limbs that bend."""
        return _reply(api.pose(locate(file), _decoded(moves), seen))

    @tool()
    def parts(
        file: File, action: Literal["add", "remove", "rename", "order", "split"],
        names: Annotated[list[str] | None, Field(description="add: new names, back to front. order: every name, back to front. rename, split: the one new name")] = None,
        part: Annotated[str | None, Field(description="The part to remove, rename or split from")] = None,
        behind: Annotated[str | None, Field(description="add, split: put the new part just behind this one (default: in front)")] = None,
        frame: Annotated[int | None, Field(description="split: only this frame (default: every frame)")] = None,
        region: Annotated[list[int] | None, Field(description="split: [x, y, width, height] to take")] = None,
        rows: Annotated[list[str] | None, Field(description="split: within region, # takes a pixel and . leaves it")] = None,
        seen: Seen = None,
    ):
        """Divide a sprite into named pieces, such as a head or a near arm, that keep their own pixels and can be drawn and posed separately in every frame. split moves pixels that are already drawn into a new part."""
        return _reply(api.parts(locate(file), action, names, part, behind, frame, region, rows, seen))

    @tool()
    def view(
        file: File, frame: int = 0,
        region: Annotated[list[int] | None, Field(description="[x, y, width, height]")] = None,
        mode: Literal["grid", "strip", "tile", "review"] = "grid", text: bool = False, onion: bool = False,
        animation: Annotated[str | None, Field(description="For strip or review: only this animation")] = None,
        part: Annotated[str | None, Field(description="For grid or strip: this part alone")] = None,
    ):
        """Look at a sprite. grid: enlarged with coordinates. strip: frames side by side. onion=true adds the previous frame of the animation as a blue ghost, to judge movement. tile: repeated 3x3 to show seams. review: the frame, or its whole animation, as a critic would check it; needed before export. text=true gives exact palette keys instead of a picture."""
        return _reply(api.view(locate(file), frame, region, mode, text, onion, animation, part))

    @tool()
    def frames(
        file: File, action: Literal["add", "copy", "remove", "move", "duration", "name"],
        frame: int | None = None, to: int | None = None, duration: int | None = None,
        name: Annotated[str | None, Field(description="Animation name, e.g. idle or walk")] = None,
        count: Annotated[int, Field(description="For add or copy: how many")] = 1,
    ):
        """Manage animation frames, numbered from 0. One sprite can hold several named animations, each a run of neighbouring frames. add: empty frame. copy: duplicate `frame`; it joins the same animation, or give name to put it in another or start a new one. `to` is the new position (default: end of its animation). duration: milliseconds for `frame`, or for all if omitted. name: put frames `frame`..`to` in animation `name` (empty name removes them from it)."""
        return _reply(api.frames(locate(file), action, frame, to, duration, name, count))

    @tool()
    def resize(file: File, left: int = 0, right: int = 0, top: int = 0, bottom: int = 0, clip: bool = False, seen: Seen = None):
        """Change the canvas size of every frame by adding pixels on any side; negative numbers cut off. Drawings keep their place relative to each other. Refuses to cut off drawn pixels unless clip=true."""
        return _reply(api.resize(locate(file), left, right, top, bottom, clip, seen))

    @tool()
    def undo(file: File, steps: int = 1, seen: Seen = None):
        """Take back the last change or changes to a sprite."""
        return _reply(api.undo(locate(file), steps, seen))

    @tool()
    def export(
        file: File, output: Annotated[str, Field(description="e.g. knight.png or knight.gif")],
        kind: Literal["png", "sheet", "gif"] = "png", frame: int = 0, scale: int = 1, overwrite: bool = False,
        animation: Annotated[str | None, Field(description="For gif or sheet: only this animation")] = None,
        seen: Annotated[str | None, Field(description="The code printed in the review of what is being exported; several, separated by spaces, for several animations")] = None,
    ):
        """Write game files. Needs the code from a view with mode review of exactly these pixels. png: one frame. sheet: all frames in a row plus Aseprite-style JSON, with animation names as frameTags. gif: animation. Use scale 1 for game assets."""
        return _reply(api.export(locate(file), locate(output), kind, frame, scale, overwrite, animation, seen=seen))

    @tool()
    def reference(
        file: File, action: Literal["add", "view", "crop", "colors", "remove", "list"],
        name: Annotated[str | None, Field(description="Reference name; may be omitted if there is only one")] = None,
        picture: Annotated[str | None, Field(description="For add: picture file inside the server's folder")] = None,
        region: Annotated[list[int] | None, Field(description="[x, y, width, height] in pixels of the picture as shown")] = None,
        new_name: Annotated[str | None, Field(description="For crop: save as a separate reference")] = None,
    ):
        """Work from concept art or other pictures. add: link a picture to the sprite and see it. view: look again, or zoom into region. crop: keep only region, e.g. one character on a cast sheet (no region restores the whole picture). colors: main colors, or those of a small region. The picture file is never changed."""
        source = locate(picture) if picture else None
        return _reply(api.reference(locate(file), action, name, source, region, new_name, root))

    @tool()
    def notes(
        file: File, action: Literal["list", "show", "reply", "resolve", "wait"],
        id: Annotated[int | None, Field(description="Note number")] = None,
        text: Annotated[str | None, Field(description="Your message to the user, for reply or resolve")] = None,
        seconds: Annotated[int, Field(description="For wait", ge=0, le=1500)] = 45,
        seen: Annotated[str | None, Field(description="For resolve: the code printed in the latest picture, to show that you checked the result")] = None,
    ):
        """Notes the user has pinned to parts of the sprite on the live page. show: see the marked pixels. resolve: after fixing one, with a short text saying what you did. reply: ask or explain without closing it. wait: after finishing a pass, wait for the user's next notes."""
        return _reply(api.notes(locate(file), action, id, text, seconds, root, seen))

    return server

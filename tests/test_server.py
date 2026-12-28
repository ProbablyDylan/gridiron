import asyncio
import sys

from conftest import latest_code
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_real_client_draws_sees_and_is_confined(tmp_path):
    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "gridiron.cli", "mcp", "--root", str(tmp_path)])
        async with Client(stdio_client(params)) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert names == {"create", "draw", "view", "frames", "undo", "resize", "export", "reference", "notes", "pose", "parts"}
            await c.call_tool("create", {"file": "a.json", "width": 8, "height": 8, "palette": ["#111", "#eee"]})
            r = await c.call_tool("draw", {"file": "a.json", "ops": [{"op": "rows", "x": 0, "y": 0, "rows": ["ab"]}]})
            assert [b.type for b in r.content] == ["text", "image"] and "ab" in r.content[0].text
            sprite = tmp_path / "a.json"
            same = {"file": "a.json", "ops": [{"op": "pixels", "color": "a", "at": [[5, 5]]}]}
            r = await c.call_tool("draw", same)
            assert r.is_error and "needs seen" in r.content[0].text
            code = latest_code(sprite)
            both = await asyncio.gather(*(c.call_tool("draw", {**same, "seen": code}) for _ in range(3)))
            assert sorted(bool(r.is_error) for r in both) == [False, True, True]
            out = {"file": "a.json", "output": "a.png"}
            assert (await c.call_tool("export", {**out, "seen": latest_code(sprite)})).is_error
            assert (await c.call_tool("view", {"file": "a.json", "mode": "review"})).content[1].type == "image"
            code = latest_code(sprite)
            assert not (await c.call_tool("export", {**out, "seen": code})).is_error
            r = await c.call_tool("draw", {"file": "a.json", "ops": [{"op": "rows", "x": 0, "y": 0, "rows": ["az"]}], "seen": code})
            assert r.is_error and "'z'" in r.content[0].text
            r = await c.call_tool("reference", {"file": "a.json", "action": "add", "picture": "../x.png"})
            assert r.is_error and "outside" in r.content[0].text
            r = await c.call_tool("create", {"file": "../b.json", "width": 8, "height": 8})
            assert r.is_error and "outside" in r.content[0].text
    asyncio.run(go())

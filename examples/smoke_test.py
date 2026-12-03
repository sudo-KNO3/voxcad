"""Drive the voxcad MCP server over stdio the way an AI agent would.

    python examples/smoke_test.py [output_dir]

Builds an L-bracket, widens it with set_params, renders it and measures it.
Saves the rendered views to output_dir (default: current folder).
"""

import asyncio
import base64
import os
import sys
import tempfile
import json
import urllib.request
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

BRACKET = """\
width = 60          # mm, along Y
leg = 40            # mm, length of each leg
thickness = 5       # mm
hole_d = 6.5        # mm, M6 clearance
fillet_r = 4        # mm, outside corner

with BuildPart() as bracket:
    with BuildSketch(Plane.XZ) as profile:
        with BuildLine():
            Polyline((0, 0), (leg, 0), (leg, thickness), (thickness, thickness),
                     (thickness, leg), (0, leg), close=True)
        make_face()
    extrude(amount=-width)
    fillet(bracket.edges().filter_by(Axis.Y).sort_by_distance((0, 0, 0))[0], fillet_r)
    # two holes in each leg
    with Locations(Plane.XY.offset(thickness)):
        with GridLocations(0, width / 2, 1, 2):
            with Locations((leg * 0.6, width / 2)):
                Hole(hole_d / 2)
    with Locations(Plane.YZ.offset(thickness)):
        with GridLocations(width / 2, 0, 2, 1):
            with Locations((width / 2, leg * 0.6)):
                Hole(hole_d / 2)

result = bracket.part
"""


def text_of(result) -> str:
    return "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")


async def main(out_dir: Path) -> None:
    home = tempfile.mkdtemp(prefix="voxcad-smoke-")
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "voxcad.server"],
        env={**os.environ, "VOXCAD_HOME": home, "VOXCAD_PORT": "8799"},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        tools = await s.list_tools()
        print("tools:", ", ".join(t.name for t in tools.tools))

        for name, args in [
            ("build_model", {"name": "bracket", "script": BRACKET}),
            ("set_params", {"name": "bracket", "params": {"width": 80}}),
            ("measure", {"name": "bracket", "material": "steel"}),
            ("open_viewer", {}),
        ]:
            r = await s.call_tool(name, args)
            print(f"\n== {name} (error={r.is_error})\n{text_of(r)}")
            if r.is_error:
                raise SystemExit(1)

        state = json.load(urllib.request.urlopen("http://127.0.0.1:8799/api/state"))
        glb = urllib.request.urlopen("http://127.0.0.1:8799" + state["models"][0]["glb"]).read()
        assert state["latest"] == "bracket" and glb[:4] == b"glTF", "viewer did not serve the model"
        print(f"\n== viewer: serving {state['models'][0]['name']} v{state['models'][0]['version']}, GLB {len(glb)} bytes")

        r = await s.call_tool("render_views", {"name": "bracket"})
        images = [c for c in r.content if getattr(c, "type", "") == "image"]
        assert images, "render_views returned no image"
        out = out_dir / "bracket_views.png"
        out.write_bytes(base64.b64decode(images[0].data))
        print(f"\n== render_views: saved {out}")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))

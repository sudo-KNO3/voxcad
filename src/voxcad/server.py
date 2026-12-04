"""voxcad MCP server: the tools an AI agent uses to build and check 3D models."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import Image, MCPServer

from . import __version__, models, render, viewer
from .runner import feature_summary
from .params import get_params

INSTRUCTIONS = """\
voxcad turns a conversation into real, manufacturable 3D solids.

Every model is a short Python script using build123d (already imported; do not
import it). Units are millimetres. The script must assign the final shape to
`result`. Declare every dimension the user might want to change as a top-level
numeric variable, with a lowercase descriptive name and a comment; these become
the model's parameters, editable with set_params:

    width = 80        # mm, overall width
    thickness = 5     # mm
    hole_d = 6.5      # mm, M6 clearance
    with BuildPart() as part:
        Box(width, 40, thickness)
        with GridLocations(width - 20, 0, 2, 1):
            Hole(hole_d / 2)
    result = part.part

Working rules:
1. Build in small steps and check each one. After every build, read the size and
   solid count in the reply, and call render_views whenever shape or placement
   matters. Compare what you see with what the user asked for before reporting.
2. If a dimension that matters for fit or function was not given, ask for it,
   or state the value you assumed so the user can correct it.
3. For "make it wider / thicker / bigger" requests, prefer set_params over
   rewriting the script.
4. One model = one part. Use separate model names for separate parts.
5. Tell the user what changed and the key resulting dimensions. Mention the
   live viewer URL (from open_viewer) the first time.
"""

mcp = MCPServer(name="voxcad", version=__version__, instructions=INSTRUCTIONS)


def _built(result: models.BuildResult) -> str:
    viewer.mark_latest(result.name)
    return result.summary()


@mcp.tool(structured_output=False)
def build_model(name: str, script: str) -> str:
    """Create a model, or replace its script, and build it.

    `name`: lowercase, digits, '-' or '_'. `script`: a full build123d script that
    assigns the final shape to `result` (see the server instructions). If the build
    fails, the previous version is kept and the error is returned.
    """
    return _built(models.write_model(name, script))


@mcp.tool(structured_output=False)
def set_params(name: str, params: dict[str, float]) -> str:
    """Change named dimensions of a model (e.g. {"width": 90}) and rebuild it."""
    clean = {k: int(v) if float(v).is_integer() else v for k, v in params.items()}
    return _built(models.set_params(name, clean))


@mcp.tool(structured_output=False)
def get_model(name: str) -> str:
    """Show a model's current script, parameters and measured properties."""
    script = models.read_script(name)
    p = get_params(script)
    lines = [f"# Model '{name}'", "", "Parameters: " + (", ".join(f"{k}={v}" for k, v in p.items()) or "none")]
    try:
        lines.append(f"Size: {' × '.join(f'{v:g}' for v in models.props(name)['size'])} mm")
    except FileNotFoundError:
        lines.append("Not built yet.")
    lines += ["", "```python", script.rstrip(), "```"]
    return "\n".join(lines)


@mcp.tool(structured_output=False)
def list_models() -> str:
    """List all models in the workspace with their version and size."""
    items = models.list_models()
    if not items:
        return f"No models yet. Workspace: {models.home()}"
    return "\n".join(
        f"- {m['name']} (v{m['version']})"
        + (f": {' × '.join(f'{v:g}' for v in m['size'])} mm" if m["size"] else "")
        for m in items
    )


@mcp.tool(structured_output=False)
def render_views(name: str) -> list:
    """Render isometric, front, top and right views of a model as one image.

    Use it to check shape, proportions and feature placement after a build.
    Axes are in millimetres.
    """
    d = models.model_dir(name)
    if not (d / "model.stl").exists():
        raise FileNotFoundError(f"{name!r} has not been built yet")
    feats = models.props(name).get("features") or []
    notes = feature_summary(feats)
    png = render.render(d / "model.stl", d / "views.png", title=name, notes=notes)
    text = f"Views of '{name}' (Z is up)."
    if feats:
        text += "\nFeatures (model mm): " + "; ".join(_feature_line(f) for f in feats[:40])
    return [text, Image(path=png)]


def _feature_line(f: dict) -> str:
    if f["kind"] in ("hole", "boss"):
        c = ", ".join(f"{v:g}" for v in f["center"])
        return f"Ø{f['diameter']:g} {f['kind']} at ({c}), length {f['length']:g}"
    if f["kind"] == "sphere":
        return f"SØ{f['diameter']:g} sphere at ({', '.join(f'{v:g}' for v in f['center'])})"
    return f"R{f['radius']:g} {f['kind']}"


@mcp.tool(structured_output=False)
def measure(name: str, material: str = "aluminium") -> str:
    """Measure a model: bounding box, volume, surface area, centre of mass and
    estimated mass in the given material (aluminium, steel, stainless_steel,
    brass, copper, titanium, pla, petg, abs, nylon, pine, oak)."""
    p = models.props(name)
    key, grams = models.mass_grams(p["volume_mm3"], material)
    lines = [
        f"'{name}' measurements:",
        f"- Size (X × Y × Z): {' × '.join(f'{v:g}' for v in p['size'])} mm",
        f"- Bounding box: min {p['bbox_min']} max {p['bbox_max']} mm",
        f"- Volume: {p['volume_mm3']:g} mm³ ({p['volume_mm3'] / 1000:g} cm³)",
        f"- Surface area: {p['surface_area_mm2']:g} mm²",
        f"- Mass in {key}: {grams:.1f} g",
        f"- Solids: {p['solids']}, faces: {p['faces']}, valid: {p['valid']}",
    ]
    if "center_of_mass" in p:
        lines.append(f"- Centre of mass: {p['center_of_mass']} mm")
    return "\n".join(lines)


@mcp.tool(structured_output=False)
def undo(name: str) -> str:
    """Go back to the model's previous version."""
    return _built(models.undo(name))


@mcp.tool(structured_output=False)
def export_model(name: str, format: Literal["step", "stl", "glb"], destination: str) -> str:
    """Copy a model's STEP (for CAD/CNC), STL (for 3D printing) or GLB (for web/AR)
    file to `destination` (a file path or an existing folder)."""
    src = models.model_dir(name) / f"model.{format}"
    if not src.exists():
        raise FileNotFoundError(f"{name!r} has not been built yet")
    dest = Path(destination).expanduser()
    if dest.is_dir():
        dest = dest / f"{name}.{format}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    return f"Exported {format.upper()} to {dest.resolve()}"


@mcp.tool(structured_output=False)
def open_viewer() -> str:
    """Start the live 3D viewer and return its URL. It updates on every build."""
    return f"Live viewer: {viewer.start()} (open it in a browser; it follows the latest build)"


def main() -> None:
    models.home()
    viewer.start()
    mcp.run("stdio")


if __name__ == "__main__":
    main()

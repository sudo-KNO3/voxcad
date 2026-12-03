"""Build one model script in an isolated process.

Usage: python -m voxcad.runner <script.py> <out_dir>

Runs the script with build123d preloaded, takes the shape it assigns to
`result`, exports STEP / STL / GLB into out_dir and writes props.json. Running
in a child process means a crashing or hanging script cannot take down the
MCP server, and the server can enforce a timeout.

This is isolation, not a security sandbox: scripts run with the user's
permissions, like any code an agent writes on their machine.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path


def _shape_of(obj):
    """Accept a Part/Shape, or a builder (BuildPart etc.) holding one."""
    for attr in ("part", "sketch", "line"):
        inner = getattr(obj, attr, None)
        if inner is not None and not callable(inner):
            return inner
    return obj


def _vec(v) -> list[float]:
    return [round(float(v.X), 6), round(float(v.Y), 6), round(float(v.Z), 6)]


def build(script: Path, out_dir: Path) -> dict:
    import build123d

    namespace = {"__name__": "__voxcad__"}
    namespace.update({k: getattr(build123d, k) for k in dir(build123d) if not k.startswith("_")})
    code = compile(script.read_text(encoding="utf-8"), str(script), "exec")
    exec(code, namespace)  # noqa: S102 - running the model script is the point

    if "result" not in namespace:
        raise ValueError(
            "The script must assign the final shape to a variable named `result`, "
            "e.g. `result = part.part` or `result = Box(10, 10, 10)`."
        )
    shape = _shape_of(namespace["result"])
    if not isinstance(shape, build123d.Shape):
        raise TypeError(f"`result` is a {type(shape).__name__}, not a build123d shape")

    out_dir.mkdir(parents=True, exist_ok=True)
    build123d.export_step(shape, str(out_dir / "model.step"))
    build123d.export_stl(shape, str(out_dir / "model.stl"))
    build123d.export_gltf(shape, str(out_dir / "model.glb"), binary=True)

    bbox = shape.bounding_box()
    valid = shape.is_valid
    valid = valid() if callable(valid) else valid
    props = {
        "bbox_min": _vec(bbox.min),
        "bbox_max": _vec(bbox.max),
        "size": _vec(bbox.size),
        "volume_mm3": round(float(shape.volume), 4),
        "surface_area_mm2": round(float(shape.area), 4),
        "solids": len(shape.solids()),
        "faces": len(shape.faces()),
        "valid": bool(valid),
    }
    try:
        props["center_of_mass"] = _vec(shape.center(build123d.CenterOf.MASS))
    except Exception:  # not defined for every shape type
        pass
    return props


def main(argv: list[str]) -> int:
    script, out_dir = Path(argv[1]), Path(argv[2])
    try:
        props = build(script, out_dir)
    except Exception:
        # The server trims this down to the frames from the model script.
        print(traceback.format_exc(), file=sys.stderr)
        return 1
    (out_dir / "props.json").write_text(json.dumps(props, indent=2))
    print(json.dumps(props))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

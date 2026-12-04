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


def _r(x: float, nd: int = 4) -> float:
    return round(float(x), nd) + 0.0  # + 0.0 turns -0.0 into 0.0


def features(shape, limit: int = 200) -> list[dict]:
    """Round features a person would dimension: holes and bosses (Ø), fillets
    and rounds (R), and spheres (SØ). Faces split by a seam are merged.

    Coordinates are model millimetres (Z up), like everything else in props.
    """
    import math

    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Sphere

    cylinders: dict[tuple, dict] = {}
    spheres: dict[tuple, dict] = {}
    for face in shape.faces():
        surf = BRepAdaptor_Surface(face.wrapped)
        kind = surf.GetType()
        if kind == GeomAbs_Sphere:
            sph = surf.Sphere()
            c = sph.Location()
            key = (round(sph.Radius(), 3), round(c.X(), 2), round(c.Y(), 2), round(c.Z(), 2))
            spheres.setdefault(key, {
                "kind": "sphere", "diameter": _r(2 * sph.Radius()),
                "center": [_r(c.X()), _r(c.Y()), _r(c.Z())],
            })
            continue
        if kind != GeomAbs_Cylinder:
            continue
        cyl = surf.Cylinder()
        radius = cyl.Radius()
        d, o = cyl.Axis().Direction(), cyl.Axis().Location()
        umin, umax, vmin, vmax = BRepTools.UVBounds_s(face.wrapped)
        axis = (d.X(), d.Y(), d.Z())
        if max(axis, key=abs) < 0:  # one direction per axis line, so halves merge
            axis = tuple(-a for a in axis)
            vmin, vmax = -vmax, -vmin
        origin = (o.X(), o.Y(), o.Z())
        k = sum(a * b for a, b in zip(origin, axis))
        base = tuple(a - k * b for a, b in zip(origin, axis))  # axis point nearest 0,0,0
        vmin, vmax = vmin + k, vmax + k  # v measured from `base` instead of the axis origin
        # Inward-facing surface (normal points at the axis) means material is outside: a hole.
        p = face.position_at(0.5, 0.5)
        n = face.normal_at(p)
        pt = (p.X, p.Y, p.Z)
        t = sum((a - b) * c for a, b, c in zip(pt, base, axis))
        radial = [a - b - t * c for a, b, c in zip(pt, base, axis)]
        inward = radial[0] * n.X + radial[1] * n.Y + radial[2] * n.Z < 0
        key = (round(radius, 3), *(round(a, 3) for a in axis), *(round(b, 2) for b in base))
        g = cylinders.setdefault(key, {
            "r": radius, "axis": axis, "base": base, "span": 0.0,
            "vmin": vmin, "vmax": vmax, "inward": inward, "pt": pt,
        })
        g["span"] += umax - umin
        g["vmin"], g["vmax"] = min(g["vmin"], vmin), max(g["vmax"], vmax)

    out: list[dict] = []
    for g in cylinders.values():
        if g["span"] >= 2 * math.pi - 1e-3:
            mid = (g["vmin"] + g["vmax"]) / 2
            out.append({
                "kind": "hole" if g["inward"] else "boss",
                "diameter": _r(2 * g["r"]),
                "center": [_r(b + mid * a) for a, b in zip(g["axis"], g["base"])],
                "axis": [_r(a, 6) for a in g["axis"]],
                "length": _r(g["vmax"] - g["vmin"]),
            })
        else:
            out.append({
                "kind": "fillet" if g["inward"] else "round",
                "radius": _r(g["r"]),
                "at": [_r(v) for v in g["pt"]],
            })
    out.extend(spheres.values())
    return out[:limit]


def feature_summary(feats: list[dict]) -> str:
    """'4 × Ø6.5 hole, 1 × Ø10 boss, 4 × R4 round' style text."""
    from collections import Counter

    def label(f: dict) -> str:
        if "diameter" in f:
            sign = "SØ" if f["kind"] == "sphere" else "Ø"
            return f"{sign}{f['diameter']:g} {f['kind']}"
        return f"R{f['radius']:g} {f['kind']}"

    counts = Counter(label(f) for f in feats)
    return ", ".join(f"{n} × {lab}" for lab, n in counts.items())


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
        props["features"] = features(shape)
    except Exception:  # never fail a build over annotations
        props["features"] = []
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

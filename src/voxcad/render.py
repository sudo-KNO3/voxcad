"""Headless renders of a model, so an AI agent can see what it built.

Produces one 2x2 PNG (isometric, front, top, right) from the model's STL,
with millimetre axes so dimensions can be read off the image. Uses
matplotlib only: no GPU, display or extra system libraries needed.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from mpl_toolkits.mplot3d.art3d import Poly3DCollection  # noqa: E402

# (title, elevation, azimuth) in matplotlib's convention, Z up.
VIEWS = [
    ("Isometric", 30, -60),
    ("Front (−Y looking +Y)", 0, -90),
    ("Top (looking down −Z)", 90, -90),
    ("Right (+X looking −X)", 0, 0),
]
MAX_TRIANGLES = 60_000
BASE_RGB = np.array([0.38, 0.55, 0.78])
LIGHT = np.array([0.4, -0.5, 0.75])


def read_stl(path: Path) -> np.ndarray:
    """Triangles as an (n, 3, 3) array. Handles binary and ASCII STL."""
    data = path.read_bytes()
    if data[:5].lower() == b"solid" and b"facet" in data[:400]:
        nums = [
            [float(x) for x in line.split()[1:4]]
            for line in data.decode("ascii", "replace").splitlines()
            if line.strip().startswith("vertex")
        ]
        return np.asarray(nums, dtype=np.float32).reshape(-1, 3, 3)
    count = int.from_bytes(data[80:84], "little")
    record = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("attr", "<u2")])
    return np.frombuffer(data, dtype=record, count=count, offset=84)["v"].copy()


def render(stl: Path, png: Path, title: str = "", notes: str = "") -> Path:
    tris = read_stl(stl)
    if len(tris) == 0:
        raise ValueError("The model has no surface to render")
    if len(tris) > MAX_TRIANGLES:  # keep renders fast on big meshes
        tris = tris[:: int(np.ceil(len(tris) / MAX_TRIANGLES))]

    normals = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, lengths, out=np.zeros_like(normals), where=lengths > 0)
    light = LIGHT / np.linalg.norm(LIGHT)
    shade = 0.35 + 0.65 * np.abs(normals @ light)
    colors = np.clip(BASE_RGB[None, :] * shade[:, None], 0, 1)

    lo, hi = tris.reshape(-1, 3).min(0), tris.reshape(-1, 3).max(0)
    center, span = (lo + hi) / 2, max(float((hi - lo).max()), 1e-6)

    fig = plt.figure(figsize=(10, 10), dpi=90)
    for i, (name, elev, azim) in enumerate(VIEWS):
        ax = fig.add_subplot(2, 2, i + 1, projection="3d")
        ax.add_collection3d(
            Poly3DCollection(tris, facecolors=colors, edgecolors="none", linewidths=0)
        )
        for axis, c in zip("xyz", center):
            getattr(ax, f"set_{axis}lim")(c - span / 2, c + span / 2)
        ax.set_box_aspect((1, 1, 1))
        ax.view_init(elev=elev, azim=azim)
        ax.set_xlabel("X (mm)")
        ax.set_ylabel("Y (mm)")
        ax.set_zlabel("Z (mm)")
        ax.tick_params(labelsize=7)
        ax.set_title(name, fontsize=10)
    size = hi - lo
    fig.suptitle(
        f"{title}   bounding box {size[0]:g} × {size[1]:g} × {size[2]:g} mm".strip(), fontsize=12
    )
    if notes:
        fig.text(0.5, 0.005, notes, ha="center", va="bottom", fontsize=10, wrap=True)
    fig.tight_layout(rect=(0, 0.03 if notes else 0, 1, 1))
    fig.savefig(png)
    plt.close(fig)
    return png

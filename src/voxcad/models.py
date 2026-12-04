"""The model workspace: one folder per model, holding its script and outputs.

    $VOXCAD_HOME/models/<name>/
        model.py          the script (source of truth)
        history/0001.py   previous versions, for undo
        model.step|stl|glb, props.json   outputs of the last good build
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import params as P

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
BUILD_TIMEOUT_S = 120

# Densities in g/cm^3, for mass estimates.
MATERIALS = {
    "aluminium": 2.70,
    "steel": 7.85,
    "stainless_steel": 8.00,
    "brass": 8.50,
    "copper": 8.96,
    "titanium": 4.43,
    "pla": 1.24,
    "petg": 1.27,
    "abs": 1.04,
    "nylon": 1.14,
    "pine": 0.50,
    "oak": 0.75,
}
MATERIAL_ALIASES = {"aluminum": "aluminium", "stainless": "stainless_steel"}


class BuildError(Exception):
    """The script failed; the message is the useful part of the traceback."""


@dataclass
class BuildResult:
    name: str
    version: int
    props: dict
    params: dict

    def summary(self) -> str:
        p = self.props
        sx, sy, sz = p["size"]
        lines = [
            f"Built '{self.name}' (version {self.version}).",
            f"Size (X × Y × Z): {sx:g} × {sy:g} × {sz:g} mm",
            f"Volume: {p['volume_mm3']:g} mm³ · Surface area: {p['surface_area_mm2']:g} mm²",
            f"Solids: {p['solids']} · Faces: {p['faces']} · Valid: {p['valid']}",
        ]
        if p.get("features"):
            from .runner import feature_summary

            lines.append("Features: " + feature_summary(p["features"]))
        if p["solids"] != 1:
            lines.append(
                "Note: the result is not a single solid. If it should be one part, "
                "check that the pieces actually touch or overlap."
            )
        if not p["valid"]:
            lines.append("Warning: the geometry is not valid; exports may fail elsewhere.")
        if self.params:
            lines.append("Parameters: " + ", ".join(f"{k}={v:g}" for k, v in self.params.items()))
        return "\n".join(lines)


def home() -> Path:
    root = Path(os.environ.get("VOXCAD_HOME", Path.home() / "voxcad")).expanduser()
    (root / "models").mkdir(parents=True, exist_ok=True)
    return root


def model_dir(name: str) -> Path:
    if not NAME_RE.match(name):
        raise ValueError(
            f"Invalid model name {name!r}: use lowercase letters, digits, '-' or '_' (max 64)."
        )
    return home() / "models" / name


def list_models() -> list[dict]:
    out = []
    for d in sorted((home() / "models").iterdir()):
        if (d / "model.py").exists():
            props_file = d / "props.json"
            props = json.loads(props_file.read_text()) if props_file.exists() else None
            out.append({"name": d.name, "version": _version(d), "size": props and props["size"]})
    return out


def _version(d: Path) -> int:
    hist = d / "history"
    return (len(list(hist.glob("*.py"))) if hist.exists() else 0) + 1


def read_script(name: str) -> str:
    path = model_dir(name) / "model.py"
    if not path.exists():
        raise FileNotFoundError(f"No model named {name!r}. Existing: {[m['name'] for m in list_models()]}")
    return path.read_text(encoding="utf-8")


def _clean_traceback(stderr: str) -> str:
    """Keep the error line and the frames from the model script itself."""
    lines = stderr.strip().splitlines()
    keep = [ln for i, ln in enumerate(lines) if "model.py" in ln or (i > 0 and "model.py" in lines[i - 1])]
    tail = lines[-1] if lines else "unknown error"
    body = "\n".join(keep[-8:])
    return f"{body}\n{tail}".strip()


def _run(script: Path, out_dir: Path) -> dict:
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "voxcad.runner", str(script), str(out_dir)],
            capture_output=True,
            text=True,
            timeout=BUILD_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired as e:
        raise BuildError(f"Build timed out after {BUILD_TIMEOUT_S}s") from e
    if proc.returncode != 0:
        raise BuildError(_clean_traceback(proc.stderr))
    return json.loads(proc.stdout.strip().splitlines()[-1])


def write_model(name: str, script: str) -> BuildResult:
    """Create or replace a model's script and build it.

    The new script is built in a staging folder first; the model is only
    updated (and the old script pushed to history) if the build succeeds, so a
    failed edit never leaves a broken model behind.
    """
    d = model_dir(name)
    d.mkdir(parents=True, exist_ok=True)
    P.get_params(script)  # syntax check with a clear error before running
    staging = d / ".staging"
    staging.mkdir(exist_ok=True)
    (staging / "model.py").write_text(script, encoding="utf-8")
    props = _run(staging / "model.py", staging)

    current = d / "model.py"
    if current.exists():
        hist = d / "history"
        hist.mkdir(exist_ok=True)
        n = len(list(hist.glob("*.py"))) + 1
        current.replace(hist / f"{n:04d}.py")
    for f in staging.iterdir():
        f.replace(d / f.name)
    staging.rmdir()
    return BuildResult(name, _version(d), props, P.get_params(script))


def set_params(name: str, updates: dict) -> BuildResult:
    return write_model(name, P.set_params(read_script(name), updates))


def undo(name: str) -> BuildResult:
    """Restore the previous version (the current one is discarded)."""
    d = model_dir(name)
    hist = sorted((d / "history").glob("*.py")) if (d / "history").exists() else []
    if not hist:
        raise ValueError(f"{name!r} has no earlier version to go back to")
    previous = hist[-1]
    script = previous.read_text(encoding="utf-8")
    staging = d / ".staging"
    staging.mkdir(exist_ok=True)
    (staging / "model.py").write_text(script, encoding="utf-8")
    props = _run(staging / "model.py", staging)
    for f in staging.iterdir():
        f.replace(d / f.name)
    staging.rmdir()
    previous.unlink()
    return BuildResult(name, _version(d), props, P.get_params(script))


def props(name: str) -> dict:
    f = model_dir(name) / "props.json"
    if not f.exists():
        raise FileNotFoundError(f"{name!r} has not been built yet")
    return json.loads(f.read_text())


def mass_grams(volume_mm3: float, material: str) -> tuple[str, float]:
    key = material.strip().lower().replace(" ", "_")
    key = MATERIAL_ALIASES.get(key, key)
    if key not in MATERIALS:
        raise KeyError(f"Unknown material {material!r}. Known: {sorted(MATERIALS)}")
    return key, volume_mm3 / 1000.0 * MATERIALS[key]

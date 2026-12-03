"""End-to-end: build, edit, undo, render and measure real solids."""

import pytest

from voxcad import models, render

BLOCK = """\
width = 40   # mm
depth = 20
height = 10
result = Box(width, depth, height)
"""


@pytest.fixture(autouse=True)
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("VOXCAD_HOME", str(tmp_path))
    return tmp_path


def test_build_measures_the_solid():
    r = models.write_model("block", BLOCK)
    assert r.props["size"] == [40, 20, 10]
    assert r.props["volume_mm3"] == pytest.approx(8000)
    assert r.props["solids"] == 1 and r.props["valid"]
    d = models.model_dir("block")
    for ext in ("step", "stl", "glb"):
        assert (d / f"model.{ext}").stat().st_size > 0


def test_set_params_then_undo():
    models.write_model("block", BLOCK)
    r = models.set_params("block", {"width": 50})
    assert r.version == 2 and r.props["size"][0] == pytest.approx(50)
    r = models.undo("block")
    assert r.version == 1 and r.props["size"][0] == pytest.approx(40)


def test_failed_build_keeps_previous_version():
    models.write_model("block", BLOCK)
    with pytest.raises(models.BuildError, match="NameError"):
        models.write_model("block", "result = Bxo(1, 2, 3)\n")
    assert models.props("block")["size"] == [40, 20, 10]
    assert "Box(width" in models.read_script("block")


def test_missing_result_is_explained():
    with pytest.raises(models.BuildError, match="result"):
        models.write_model("empty", "x = 1\n")


def test_builder_context_is_accepted():
    script = """\
size = 30
with BuildPart() as p:
    Box(size, size, size)
    Hole(5)
result = p
"""
    r = models.write_model("cube", script)
    assert r.props["volume_mm3"] < 30**3  # the hole removed material


def test_render_and_mass(workspace):
    models.write_model("block", BLOCK)
    d = models.model_dir("block")
    png = render.render(d / "model.stl", d / "views.png")
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    key, grams = models.mass_grams(8000, "Aluminum")
    assert key == "aluminium" and grams == pytest.approx(21.6)


def test_bad_name_rejected():
    with pytest.raises(ValueError):
        models.model_dir("../escape")

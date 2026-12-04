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


PLATE = """\
length = 60
holes_d = 6.5
with BuildPart() as p:
    Box(length, 40, 10)
    with Locations((-20, 0), (20, 0)):
        Hole(holes_d / 2)
    fillet(p.edges().filter_by(Axis.Z), 4)
    with Locations((0, 0, 5)):
        Cylinder(5, 10, align=(Align.CENTER, Align.CENTER, Align.MIN))
result = p.part
"""


def test_features_find_holes_bosses_and_rounds():
    r = models.write_model("plate", PLATE)
    feats = r.props["features"]
    holes = sorted((f for f in feats if f["kind"] == "hole"), key=lambda f: f["center"][0])
    assert [h["diameter"] for h in holes] == [6.5, 6.5]
    assert [h["center"] for h in holes] == [[-20, 0, 0], [20, 0, 0]]
    assert holes[0]["length"] == pytest.approx(10)
    bosses = [f for f in feats if f["kind"] == "boss"]
    assert len(bosses) == 1 and bosses[0]["diameter"] == 10
    assert sorted(f["radius"] for f in feats if f["kind"] == "round") == [4, 4, 4, 4]
    assert "2 × Ø6.5 hole" in r.summary() and "4 × R4 round" in r.summary()

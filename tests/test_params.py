import pytest

from voxcad.params import get_params, set_params

SRC = """\
width = 80        # mm, overall width
thickness = 5
offset = -2.5     # negative literal
name = "bracket"  # not a number: ignored
flag = True       # bool: ignored
derived = width * 2  # expression: ignored

def f():
    inner = 3  # not top level: ignored
"""


def test_get_params_finds_only_top_level_numbers():
    assert get_params(SRC) == {"width": 80, "thickness": 5, "offset": -2.5}


def test_set_params_rewrites_values_and_keeps_comments():
    out = set_params(SRC, {"width": 90, "offset": 1.25})
    assert "width = 90        # mm, overall width" in out
    assert "offset = 1.25     # negative literal" in out
    assert get_params(out) == {"width": 90, "thickness": 5, "offset": 1.25}


def test_set_params_two_on_one_line():
    out = set_params("a = 1; b = 2\n", {"a": 10, "b": 20})
    assert out == "a = 10; b = 20\n"


def test_set_params_unknown_name():
    with pytest.raises(KeyError, match="nope"):
        set_params(SRC, {"nope": 1})

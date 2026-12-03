"""Named parameters: top-level numeric assignments in a model script.

A model script declares its dimensions as plain module-level assignments:

    width = 80      # mm
    hole_d = 6.5

These become the model's parameters. Editing one rewrites only that number in
the source, so comments, formatting and everything else are preserved.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

Number = int | float


@dataclass
class _Param:
    name: str
    value: Number
    node: ast.expr  # the value expression; its span is what gets replaced


def _literal_number(expr: ast.expr) -> Number | None:
    """The number a literal like `5`, `2.5` or `-3` denotes, else None."""
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, (ast.USub, ast.UAdd)):
        inner = _literal_number(expr.operand)
        if inner is None:
            return None
        return -inner if isinstance(expr.op, ast.USub) else inner
    if (
        isinstance(expr, ast.Constant)
        and isinstance(expr.value, (int, float))
        and not isinstance(expr.value, bool)
    ):
        return expr.value
    return None


def _find(source: str) -> dict[str, _Param]:
    found: dict[str, _Param] = {}
    for node in ast.parse(source).body:  # top level only
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            value = _literal_number(node.value)
            if value is not None:
                name = node.targets[0].id
                found[name] = _Param(name, value, node.value)
    return found


def get_params(source: str) -> dict[str, Number]:
    """Return {name: value} for every top-level numeric assignment."""
    return {p.name: p.value for p in _find(source).values()}


def set_params(source: str, updates: dict[str, Number]) -> str:
    """Return `source` with the given parameters' values replaced.

    Raises KeyError naming any parameter that does not exist.
    """
    params = _find(source)
    unknown = sorted(set(updates) - set(params))
    if unknown:
        raise KeyError(f"Unknown parameter(s) {unknown}. Available: {sorted(params)}")

    lines = source.splitlines(keepends=True)
    # Edit from the end backwards so earlier offsets on a line stay valid.
    targets = sorted(
        (params[name] for name in updates),
        key=lambda p: (p.node.lineno, p.node.col_offset),
        reverse=True,
    )
    for p in targets:
        node = p.node
        if node.lineno != node.end_lineno:
            raise ValueError(f"Parameter {p.name!r} must be on a single line")
        i = node.lineno - 1
        raw = lines[i].encode("utf-8")  # ast offsets are UTF-8 byte offsets
        new = repr(updates[p.name]).encode("utf-8")
        lines[i] = (raw[: node.col_offset] + new + raw[node.end_col_offset :]).decode("utf-8")
    return "".join(lines)

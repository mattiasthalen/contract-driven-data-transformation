"""Naming helpers for bootstrap (CamelCase → snake_case, pluralization)."""

from __future__ import annotations

import re

_ACRONYM_BOUNDARY = re.compile(r"([A-Z]+)([A-Z][a-z])")
_LOWER_UPPER_BOUNDARY = re.compile(r"([a-z\d])([A-Z])")


def snake_case(name: str) -> str:
    """Convert CamelCase / PascalCase to snake_case.

    Treats acronym boundaries (HTTPSConn → https_conn) and digits sensibly.
    """
    if not name:
        return ""
    s = _ACRONYM_BOUNDARY.sub(r"\1_\2", name)
    s = _LOWER_UPPER_BOUNDARY.sub(r"\1_\2", s)
    return s.lower()


def pluralize(name: str) -> str:
    """Simple pluralizer for resource names (Product → products, Category → categories)."""
    snake = snake_case(name)
    if snake.endswith("s"):
        return snake
    if snake.endswith("y") and not snake.endswith(("ay", "ey", "iy", "oy", "uy")):
        return snake[:-1] + "ies"
    return snake + "s"

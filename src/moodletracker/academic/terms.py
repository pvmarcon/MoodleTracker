"""Semestre letivo a partir do nome da disciplina (ex.: "BANCO DE DADOS 02C-2026/2" → "2026/2")."""

from __future__ import annotations

import re

_TERM = re.compile(r"(20\d{2})\s*[/.-]\s*([12])\b")


def term_of(course_name: str) -> str | None:
    m = _TERM.search(course_name)
    return f"{m.group(1)}/{m.group(2)}" if m else None


def current_term(names: list[str]) -> str | None:
    terms = [t for t in (term_of(n) for n in names) if t]
    return max(terms) if terms else None

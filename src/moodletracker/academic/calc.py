"""Projeção da média: quanto já está garantido e quanto falta tirar no restante para passar.

Modelo (gradebook "plano", o mais comum): cada item tem peso ``w`` (fração do curso) e desempenho ``f``
(fração da nota máxima). Pontos garantidos = Σ w·f (itens avaliados). Peso restante = Σ w (não avaliados).
Média necessária no restante = (média_mínima − garantido) / peso_restante.
Sem pesos visíveis, usa apenas o total calculado pelo próprio Moodle.
"""

from __future__ import annotations

import math

from moodletracker.academic.models import CourseStanding, GradeRow, StandingStatus

EPS = 1e-6


def _ceil2(x: float) -> float:
    """Arredonda para cima em 2 casas: "precisa tirar 4,13" nunca pode subestimar."""
    return math.ceil(x * 100 - 1e-9) / 100


def standing(rows: list[GradeRow], *, passing: float, scale: float) -> CourseStanding:
    items = [r for r in rows if not r.is_total]
    total = next((r for r in rows if r.is_total), None)
    moodle_total = total.grade_text if total and total.grade_text else None
    weighted = [r for r in items if r.weight is not None and r.weight > 0]
    pass_frac = passing / scale

    if weighted:
        total_w = sum(r.weight or 0 for r in weighted)
        graded = [r for r in weighted if r.fraction is not None]
        graded_w = sum(r.weight or 0 for r in graded)
        earned = sum((r.weight or 0) * (r.fraction or 0) for r in graded) / total_w
        graded_frac = graded_w / total_w
        remaining = 1 - graded_frac
        partial = (earned / graded_frac) if graded_frac > EPS else None
        result = CourseStanding(
            current=round(earned * scale, 2),
            partial_average=round(partial * scale, 2) if partial is not None else None,
            graded_weight=round(graded_frac, 4),
            moodle_total=moodle_total,
            weighted=True,
        )
        if not graded:
            result.status = StandingStatus.NO_GRADES
            result.current = None  # "0,0" sem nenhuma avaliação corrigida só assusta
            result.needed_average = round(pass_frac * scale, 2)
        elif earned >= pass_frac - EPS:
            result.status, result.needed_average = StandingStatus.APPROVED, 0.0
        elif remaining <= EPS:
            result.status = StandingStatus.FAILED
        else:
            needed = (pass_frac - earned) / remaining
            result.needed_average = _ceil2(needed * scale)
            if needed > 1 + EPS:
                result.status = StandingStatus.FAILED
            elif partial is not None and partial + EPS < needed:
                result.status = StandingStatus.AT_RISK
            else:
                result.status = StandingStatus.ON_TRACK
        return result

    # Sem pesos: o total do Moodle (já agregado) é a melhor informação disponível.
    if total and total.fraction is not None:
        value = total.fraction * scale
        all_graded = items and all(r.graded for r in items)
        status = (
            (StandingStatus.APPROVED if value + EPS >= passing else StandingStatus.FAILED)
            if all_graded
            else (StandingStatus.ON_TRACK if value + EPS >= passing else StandingStatus.AT_RISK)
        )
        return CourseStanding(
            current=round(value, 2), partial_average=round(value, 2), moodle_total=moodle_total, status=status
        )
    return CourseStanding(moodle_total=moodle_total)

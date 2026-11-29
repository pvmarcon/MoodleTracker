from __future__ import annotations

import pytest

from moodletracker.academic.calc import official_standing, standing
from moodletracker.academic.models import GradeRow, StandingStatus, SubmissionState
from moodletracker.academic.parsing import parse_assignment_status, parse_number, parse_range, parse_user_grade_report
from moodletracker.academic.terms import current_term, term_of

from .academic_fixtures import BD_REPORT, assign_page, grade_report, grade_row


def test_numbers_in_ptbr() -> None:
    assert parse_number("8,50") == 8.5
    assert parse_number("1.234,5") == 1234.5
    assert parse_number("-") is None
    assert parse_range("0–10") == (0.0, 10.0)
    assert parse_range("0,00–100,00") == (0.0, 100.0)


def test_parse_user_grade_report() -> None:
    rows = parse_user_grade_report(BD_REPORT)
    assert [r.name for r in rows] == ["Prova 1", "Trabalho prático", "Prova 2", "Total do curso"]
    p1, trab, p2, total = rows
    assert (p1.module_type, p1.module_id, p1.weight, p1.grade, p1.grade_max, p1.percentage) == (
        "quiz",
        701,
        0.3,
        8.0,
        10.0,
        0.8,
    )
    assert trab.feedback == "Faltou normalizar a tabela de pedidos." and trab.contribution == pytest.approx(0.195)
    assert not p2.graded and p2.weight == 0.4 and p2.grade_text == ""
    assert total.is_total and total.grade == 4.35
    assert "Tarefa" not in p1.name  # rótulo de acessibilidade removido


def test_standing_needs_average_on_remaining() -> None:
    s = standing(parse_user_grade_report(BD_REPORT), passing=6, scale=10)
    # garantido = 0.3*0.8 + 0.3*0.65 = 0.435 → 4.35 ; restante 40% → precisa (0.6-0.435)/0.4 = 0.4125 → 4.13
    assert s.weighted and s.current == 4.35 and s.graded_weight == 0.6
    assert s.partial_average == 7.25 and s.needed_average == 4.13
    assert s.status is StandingStatus.ON_TRACK


@pytest.mark.parametrize(
    ("grades", "passing", "status", "needed"),
    [
        ((10.0, 10.0, None), 6, StandingStatus.APPROVED, 0.0),  # 6.0 garantidos
        ((2.0, 3.0, None), 6, StandingStatus.FAILED, 11.25),  # precisaria de 11.25/10 no restante
        ((4.0, 5.0, None), 6, StandingStatus.AT_RISK, 8.25),  # parcial 4.5 < 8.25 necessários
        ((7.0, 7.0, 7.0), 7, StandingStatus.APPROVED, 0.0),
        ((6.0, 6.0, 6.0), 7, StandingStatus.FAILED, None),  # tudo avaliado, abaixo da média
        ((None, None, None), 6, StandingStatus.NO_GRADES, 6.0),
    ],
)
def test_standing_scenarios(
    grades: tuple[float | None, ...], passing: float, status: StandingStatus, needed: float | None
) -> None:
    weights = (0.3, 0.3, 0.4)
    rows = [
        GradeRow(position=i, name=f"A{i}", weight=w, grade=g, grade_min=0, grade_max=10)
        for i, (w, g) in enumerate(zip(weights, grades, strict=True))
    ]
    s = standing(rows, passing=passing, scale=10)
    assert s.status is status
    assert s.needed_average == needed


def test_standing_without_weights_uses_moodle_total() -> None:
    html = grade_report(
        grade_row("Lista 1", mod=("assign", 1), grade="9,00"), grade_row("Total do curso", grade="72,00", rng="0–100")
    )
    s = standing(parse_user_grade_report(html), passing=6, scale=10)
    assert not s.weighted and s.current == 7.2 and s.status is StandingStatus.APPROVED and s.moodle_total == "72,00"


@pytest.mark.parametrize(
    ("kwargs", "state", "overdue"),
    [
        (
            {
                "submission": "Nenhuma tentativa",
                "sub_cls": "submissionstatusnew",
                "grading": "Não há notas",
                "grading_cls": "submissionnotgraded",
                "remaining": "A tarefa está atrasada por: 2 dias",
                "remaining_cls": "overdue",
            },
            SubmissionState.NOT_SUBMITTED,
            True,
        ),
        (
            {
                "submission": "Enviado para avaliação",
                "sub_cls": "submissionstatussubmitted",
                "grading": "Não há notas",
                "grading_cls": "submissionnotgraded",
                "remaining": "A tarefa foi enviada 1 dia adiantado",
                "remaining_cls": "earlysubmission",
            },
            SubmissionState.SUBMITTED,
            False,
        ),
        (
            {
                "submission": "Enviado para avaliação",
                "sub_cls": "submissionstatussubmitted",
                "grading": "Avaliado",
                "grading_cls": "submissiongraded",
                "grade": "9,00 / 10,00",
            },
            SubmissionState.GRADED,
            False,
        ),
        (
            {
                "submission": "Rascunho (não enviado)",
                "sub_cls": "submissionstatusdraft",
                "grading": "Não há notas",
                "grading_cls": "submissionnotgraded",
            },
            SubmissionState.DRAFT,
            False,
        ),
    ],
)
def test_parse_assignment_status(kwargs: dict[str, str], state: SubmissionState, overdue: bool) -> None:
    st = parse_assignment_status(assign_page(**kwargs))
    assert st.state is state and st.overdue is overdue
    assert st.due_text == "sexta-feira, 5 dez. 2026, 23:59"
    if state is SubmissionState.GRADED:
        assert st.grade_text == "9,00 / 10,00"


def test_assignment_without_status_table() -> None:
    assert parse_assignment_status("<html><body><p>Descrição</p></body></html>").state is SubmissionState.UNKNOWN


# ----------------------------------------------------------------------------- média oficial (P1, P2)


def test_official_both_grades() -> None:
    o = official_standing([9.0, 7.0], passing=7, scale=10, activities=6.8)
    assert o.final == 8.0 and o.status is StandingStatus.APPROVED and o.needed is None
    below = official_standing([6.0, 7.0], passing=7, scale=10)
    assert below.final == 6.5 and below.status is StandingStatus.BELOW


def test_official_needs_p2_and_exam_estimate() -> None:
    o = official_standing([6.0, None], passing=7, scale=10, activities=8.0, activities_weight=0.3)
    # precisa 14 - 6 = 8 na P2 ; prova ≈ (8 - 0.3*8) / 0.7 = 8.0
    assert o.needed == 8.0 and o.exam_needed_estimate == 8.0 and o.partial == 6.0
    assert o.status is StandingStatus.AT_RISK  # média parcial 6 abaixo dos 8 necessários
    easy = official_standing([9.0, None], passing=7, scale=10, activities=9.0)
    assert easy.needed == 5.0 and easy.status is StandingStatus.ON_TRACK
    impossible = official_standing([2.0, None], passing=7, scale=10)
    assert impossible.needed == 12.0 and impossible.status is StandingStatus.FAILED
    none = official_standing([None, None], passing=7, scale=10, activities=5.0)
    assert none.needed == 7.0 and none.status is StandingStatus.NO_GRADES and none.exam_needed_estimate == 7.86


def test_hidden_range_and_percentage_columns_fall_back_to_total() -> None:
    """Professor ocultou Intervalo/Porcentagem: itens com nota mas sem fração → usa o total do curso."""
    hidden = grade_report(
        grade_row("Atividade 1", mod=("assign", 1), weight="50,00 %", grade="9,00", rng="", pct=""),
        grade_row("Atividade 2", mod=("assign", 2), weight="50,00 %", grade="10,00", rng="", pct=""),
        grade_row("Total do curso", grade="9,80", rng=""),
    )
    s = standing(parse_user_grade_report(hidden), passing=7, scale=10)
    assert s.status is not StandingStatus.NO_GRADES and s.current == 9.8
    on_100 = grade_report(
        grade_row("A", mod=("assign", 1), grade="92,00", rng=""), grade_row("Total do curso", grade="92,00", rng="")
    )
    assert standing(parse_user_grade_report(on_100), passing=7, scale=10).current == 9.2


def test_terms() -> None:
    assert term_of("BANCO DE DADOS 02C-2026/2") == "2026/2"
    assert term_of("Coordenação de Curso - ADS") is None
    assert current_term(["X 01C-2026/1", "Y 02C-2026/2", "Estágio"]) == "2026/2"

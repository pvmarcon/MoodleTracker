"""HTML de referência do Moodle 4.x (pt-BR): relatório de notas do aluno e página de tarefa."""

from __future__ import annotations

BASE = "https://moodle.exemplo.edu.br"


def grade_row(
    name: str,
    *,
    mod: tuple[str, int] | None = None,
    weight: str = "-",
    grade: str = "-",
    rng: str = "0–10",
    pct: str = "-",
    feedback: str = "",
    contrib: str = "-",
) -> str:
    label = f'<a href="{BASE}/mod/{mod[0]}/view.php?id={mod[1]}">{name}</a>' if mod else name
    return (
        f'<tr><th class="level2 leveleven item b1b column-itemname" scope="row">'
        f'<span class="accesshide">Tarefa</span>{label}</th>'
        f'<td class="level2 column-weight">{weight}</td><td class="level2 column-grade">{grade}</td>'
        f'<td class="level2 column-range">{rng}</td><td class="level2 column-percentage">{pct}</td>'
        f'<td class="level2 column-feedback">{feedback or "&nbsp;"}</td>'
        f'<td class="level2 column-contributiontocoursetotal">{contrib}</td></tr>'
    )


def grade_report(*rows: str) -> str:
    head = (
        '<thead><tr><th class="header column-itemname">Item de nota</th><th class="header column-weight">Peso calculado</th>'
        '<th class="header column-grade">Nota</th><th class="header column-range">Intervalo</th>'
        '<th class="header column-percentage">Porcentagem</th><th class="header column-feedback">Feedback</th>'
        '<th class="header column-contributiontocoursetotal">Contribuição para o total do curso</th></tr></thead>'
    )
    category = (
        '<tr><th class="level1 levelodd b1t b2b b1l category column-itemname" colspan="7">'
        "Banco de Dados 02C-2026/2</th></tr>"
    )
    return (
        f'<html><body><div id="region-main"><table class="generaltable user-grade">{head}<tbody>'
        f"{category}{''.join(rows)}</tbody></table></div></body></html>"
    )


BD_REPORT = grade_report(
    grade_row("Prova 1", mod=("quiz", 701), weight="30,00 %", grade="8,00", pct="80,00 %", contrib="24,00 %"),
    grade_row(
        "Trabalho prático",
        mod=("assign", 702),
        weight="30,00 %",
        grade="6,50",
        pct="65,00 %",
        feedback="Faltou normalizar a tabela de pedidos.",
        contrib="19,50 %",
    ),
    grade_row("Prova 2", mod=("quiz", 703), weight="40,00 %"),
    grade_row("Total do curso", grade="4,35", pct="43,50 %"),
)


def assign_page(
    *,
    submission: str,
    sub_cls: str,
    grading: str,
    grading_cls: str,
    remaining: str = "",
    remaining_cls: str = "",
    grade: str | None = None,
) -> str:
    feedback = (
        f'<div class="feedback"><table class="generaltable"><tr><th class="cell c0">Nota</th>'
        f'<td class="cell c1 lastcol">{grade}</td></tr></table></div>'
        if grade
        else ""
    )
    return (
        '<html><body><div id="region-main"><div class="submissionstatustable"><h3>Status de envio</h3>'
        '<table class="generaltable table-bordered"><tbody>'
        f'<tr><th class="cell c0">Status de envio</th><td class="{sub_cls} cell c1 lastcol">{submission}</td></tr>'
        f'<tr><th class="cell c0">Status da avaliação</th><td class="{grading_cls} cell c1 lastcol">{grading}</td></tr>'
        '<tr><th class="cell c0">Data de entrega</th><td class="cell c1 lastcol">sexta-feira, 5 dez. 2026, 23:59</td></tr>'
        f'<tr><th class="cell c0">Tempo restante</th><td class="{remaining_cls} cell c1 lastcol">{remaining}</td></tr>'
        f"</tbody></table></div>{feedback}</div></body></html>"
    )

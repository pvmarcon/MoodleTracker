from __future__ import annotations

from datetime import datetime, timedelta

from moodletracker.agent.timeline import (
    build_timeline,
    detect_courses,
    parse_intent,
    select_items,
    topic_terms,
)
from moodletracker.collectors.moodle.dates import LOCAL_TZ, parse_activity_dates, parse_moodle_date

T0 = datetime(2026, 10, 1, 10, tzinfo=LOCAL_TZ)  # primeira sincronização


def test_parse_moodle_dates_pt_and_en() -> None:
    assert parse_moodle_date("segunda-feira, 3 nov. 2026, 00:00") == datetime(2026, 11, 3, 0, 0, tzinfo=LOCAL_TZ)
    assert parse_moodle_date("Friday, 5 December 2026, 11:59 PM") == datetime(2026, 12, 5, 23, 59, tzinfo=LOCAL_TZ)
    assert parse_moodle_date("10 de março de 2026") == datetime(2026, 3, 10, tzinfo=LOCAL_TZ)
    assert parse_moodle_date("12/09/2026 14:30") == datetime(2026, 9, 12, 14, 30, tzinfo=LOCAL_TZ)
    assert parse_moodle_date("sem data") is None
    opened, due = parse_activity_dates(
        ["Aberto: segunda-feira, 3 nov. 2026, 00:00", "Vencimento: segunda-feira, 10 nov. 2026, 23:59"]
    )
    assert opened and due and opened.day == 3 and due.day == 10
    assert parse_activity_dates(["Opened: Monday, 3 November 2026", "Due: Monday, 10 November 2026"])[1].day == 10


def _row(i: int, cmid: int, *, seen: datetime = T0, course: int = 1, **extra: str) -> dict[str, object]:
    return {
        "id": i,
        "course_id": course,
        "course": "BANCO DE DADOS 02C-2026/2" if course == 1 else "REDES 02C-2026/2",
        "title": f"Aula {i}",
        "module": "Semana",
        "extra": {"moodle_module_id": str(cmid), **extra},
        "modified_at": None,
        "created_at": seen,
    }


def test_timeline_uses_anchors_interpolates_and_ranks_by_publication_order() -> None:
    rows = [
        _row(1, 100),  # carga inicial, sem data
        _row(2, 110, opened_at="2026-08-10T00:00:00-03:00"),  # âncora: abertura da atividade
        _row(3, 120),  # entre as âncoras → interpolada
        _row(7, 125, opened_at="2026-11-20T00:00:00-03:00"),  # abre no futuro (já existia em T0): não é âncora
        _row(4, 130, due_at="2026-09-21T23:59:00-03:00"),  # âncora: prazo - 7 dias
        _row(5, 140, seen=T0 + timedelta(days=60)),  # vista depois da carga inicial → data real de detecção
        _row(6, 90, course=2),  # outra disciplina, sem nenhuma âncora
    ]
    tl = {e.item_id: e for e in build_timeline(rows)}
    assert [tl[i].rank for i in (5, 4, 7, 3, 2, 1)] == [1, 2, 3, 4, 5, 6]
    assert tl[2].source == "atividade" and tl[4].source == "prazo" and tl[5].source == "detectado"
    assert tl[3].source == "estimada" and tl[7].source == "estimada" and tl[2].date < tl[3].date < tl[4].date
    assert tl[7].date <= T0
    assert tl[3].label().startswith("~") and not tl[2].label().startswith("~")
    assert tl[1].date == tl[2].date and tl[1].label() == "até 10/08/2026"  # antes da primeira âncora
    assert tl[6].date is None and tl[6].rank == 1 and tl[6].label() == "data desconhecida"


def test_out_of_order_anchor_is_ignored() -> None:
    # Atividade criada cedo (cmid baixo) com prazo no fim do semestre não deve "puxar" a ordem.
    rows = [
        _row(1, 100, opened_at="2026-09-25T00:00:00-03:00"),
        _row(2, 110, opened_at="2026-08-20T00:00:00-03:00"),
        _row(3, 115),
        _row(4, 120, opened_at="2026-09-20T00:00:00-03:00"),
    ]
    tl = {e.item_id: e for e in build_timeline(rows)}
    assert tl[1].rank == 1  # a data explícita continua valendo para o próprio item
    assert tl[4].rank == 2 and tl[3].rank == 3 and tl[2].rank == 4
    assert tl[2].date < tl[3].date < tl[4].date  # a âncora fora de ordem (item 1) não entra na interpolação


def test_parse_intent() -> None:
    now = datetime(2026, 11, 29, 15, tzinfo=LOCAL_TZ)  # domingo
    assert parse_intent("resuma o conteúdo mais recente de banco de dados", now).recent
    assert not parse_intent("o que é normalização?", now).active
    week = parse_intent("o que vimos esta semana?", now)
    assert week.start == datetime(2026, 11, 23, tzinfo=LOCAL_TZ) and week.label == "esta semana"
    last = parse_intent("materiais dos últimos 10 dias", now)
    assert last.start == datetime(2026, 11, 19, tzinfo=LOCAL_TZ)
    oct_ = parse_intent("o que foi dado em outubro?", now)
    assert oct_.start == datetime(2026, 10, 1, tzinfo=LOCAL_TZ) and oct_.end == datetime(2026, 11, 1, tzinfo=LOCAL_TZ)
    assert parse_intent("tudo desde setembro", now).end is None
    assert parse_intent("resuma as últimas 2 aulas", now).limit == 2


def test_detect_courses_by_name_or_acronym_and_topic_terms() -> None:
    courses = [
        (1, "BANCO DE DADOS 02C-2026/2"),
        (2, "PROGRAMACAO ORIENTADA A OBJETOS 02C-2026/2"),
        (3, "REDES DE COMPUTADORES 02C-2026/2"),
    ]
    assert detect_courses("resuma o conteúdo mais recente de Banco de Dados", courses) == [1]
    assert detect_courses("o que caiu na prova de POO?", courses) == [2]
    assert detect_courses("explique herança", courses) == []
    assert topic_terms("resuma o conteúdo mais recente de Banco de Dados", ["BANCO DE DADOS"]) == ""
    assert topic_terms("explique a normalização vista na última aula", []) == "normalizacao vista"


def test_select_items_by_range_or_recency() -> None:
    rows = [_row(i, 100 + i, seen=T0 + timedelta(days=10 * i)) for i in range(1, 6)]
    tl = build_timeline(rows)
    now = T0 + timedelta(days=50)
    recent = select_items(tl, parse_intent("conteúdo mais recente", now))
    assert [e.item_id for e in recent] == [5, 4, 3]
    two = select_items(tl, parse_intent("as últimas 2 aulas", now))
    assert [e.item_id for e in two] == [5, 4]
    window = select_items(tl, parse_intent("o que saiu nos últimos 25 dias", now))
    assert [e.item_id for e in window] == [5, 4, 3]


def test_late_collected_old_modules_and_inline_links() -> None:
    later = T0 + timedelta(days=30)
    rows = [
        _row(1, 100, moodle_position="1", opened_at="2026-08-10T00:00:00-03:00"),
        _row(2, 200, moodle_position="2", opened_at="2026-09-10T00:00:00-03:00"),
        # PDF antigo que só passou a ser coletado depois (cmid menor que os já conhecidos): não é "novo".
        _row(3, 150, seen=later, moodle_position="3"),
        # Link solto no texto (id sintético enorme) logo após o módulo 100: herda a ordem dele.
        _row(4, 987654321, moodle_position="1", moodle_module_type="inline"),
        _row(5, 300, seen=later, moodle_position="4"),  # módulo realmente novo
    ]
    tl = {e.item_id: e for e in build_timeline(rows)}
    assert tl[5].rank == 1 and tl[5].source == "detectado"
    assert tl[3].source == "estimada" and tl[3].date <= T0
    assert tl[4].order[0] == 100 and tl[4].rank > tl[2].rank

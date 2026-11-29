from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from moodletracker.api.app import create_app
from moodletracker.collectors.moodle.collector import MoodleCollector
from moodletracker.collectors.moodle.web_client import MoodleWebClient
from moodletracker.container import build_container
from moodletracker.domain.models import RunTrigger

from .fake_moodle_web import BASE, PASSWORD, USER, FakeMoodleWeb

pytestmark = pytest.mark.db
EXT = (".pdf", ".pptx", ".html", ".htm")


def test_academic_sync_end_to_end(tmp_path: Path, clean_db: str, make_settings) -> None:  # type: ignore[no-untyped-def]
    site = FakeMoodleWeb.build(tmp_path)
    settings = make_settings(database_url=clean_db, passing_grade=6.0, grade_scale=10.0)
    container = build_container(settings)
    client = MoodleWebClient(
        base_url=BASE, username=USER, password=PASSWORD, cache_dir=tmp_path / "cache", transport=site.transport()
    )
    collector = MoodleCollector(
        client, cache_dir=tmp_path / "cache", extensions=EXT, max_bytes=10**8, unknown_refresh_s=0
    )
    try:
        report = container.pipeline(collector).run(RunTrigger.SCHEDULER)
        assert report.academic and report.academic["courses"] == 2 and report.academic["deadlines"] == 3
        assert report.academic["errors"] == 0 and report.academic["assignments"] >= 1

        bd = container.repo.ensure_course("Banco de Dados")
        grades = container.academic.grades(bd)[bd]
        assert [g.name for g in grades] == ["Prova 1", "Lista 1 - Modelagem", "Prova 2", "Total do curso"]
        statuses = {a.name: a for a in container.academic.activity_statuses(bd)}
        lista = statuses["Lista 1 - Modelagem"]
        assert lista.state == "not_submitted" and lista.overdue
        # 1ª sincronização é silenciosa: um único evento-resumo, sem "nota lançada" para cada item.
        kinds = [e.kind for e in container.repo.list_events(limit=200)]
        assert "academic_synced" in kinds and "grade_posted" not in kinds

        app = create_app(settings, container=container, start_scheduler=False)
        with TestClient(app) as http:
            overview = http.get("/api/academic").json()
            assert overview["passing_grade"] == 6.0
            assert (
                overview["summary"]["pending"] == 3
                and overview["summary"]["overdue"] == 1
                and overview["summary"]["due_7d"] == 1
            )
            course = next(co for co in overview["courses"] if co["name"] == "Banco de Dados")
            assert course["standing"]["status"] == "em_andamento" and course["standing"]["needed_average"] == 4.13
            assert course["graded_items"] == 2 and course["total_items"] == 3 and course["overdue"] == 1
            redes = next(co for co in overview["courses"] if co["name"] == "Redes")
            assert redes["standing"]["status"] == "sem_notas"
            detail = http.get(f"/api/academic/courses/{bd}").json()
            assert detail["grades"][1]["feedback"] == "Revise a cardinalidade."
            assert detail["activities"][0]["state"] == "not_submitted"
            assert http.get("/api/academic/courses/99999").status_code == 404

        # Professor lança a Prova 2 e o aluno entrega a Lista 1 (some da linha do tempo).
        site.prova2_grade = "7,00"
        site.lista1_submitted = True
        site.hidden_events.add(9001)
        container.pipeline(collector).run(RunTrigger.SCHEDULER)
        events = container.repo.list_events(limit=200)
        msgs = [e.message for e in events]
        assert "Nota lançada: Prova 2 = 7,00" in msgs
        assert "Pendência concluída: Lista 1 - Modelagem" in msgs
        assert container.academic.activity_statuses(bd)[0].state == "submitted"
        assert len(container.academic.deadlines()) == 2

        with TestClient(create_app(settings, container=container, start_scheduler=False)) as http:
            course = next(co for co in http.get("/api/academic").json()["courses"] if co["name"] == "Banco de Dados")
            # 0.3*0.8 + 0.3*0.65 + 0.4*0.7 = 0.715 → 7.15 ≥ 6: aprovado
            assert course["standing"]["status"] == "aprovado" and course["standing"]["current"] == 7.15
    finally:
        container.close()


def test_academic_disabled_for_local_folder(clean_db: str, inbox: Path, make_settings) -> None:  # type: ignore[no-untyped-def]
    container = build_container(make_settings(database_url=clean_db))
    try:
        report = container.pipeline().run(RunTrigger.CLI)
        assert report.academic is None and "academic" not in report.as_stats()
    finally:
        container.close()

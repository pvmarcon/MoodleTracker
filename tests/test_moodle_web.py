from __future__ import annotations

import stat
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from moodletracker.collectors.moodle.client import MoodleAuthError, MoodleWSClient
from moodletracker.collectors.moodle.collector import MoodleCollector
from moodletracker.collectors.moodle.factory import AutoMoodleClient
from moodletracker.collectors.moodle.protocol import MoodleCourse
from moodletracker.collectors.moodle.web_client import MoodleWebClient
from moodletracker.container import build_container
from moodletracker.db.records import ItemFilters
from moodletracker.domain.models import ItemStatus, ItemType, RunTrigger
from moodletracker.errors import CollectorError

from .fake_moodle_web import BASE, PASSWORD, USER, FakeMoodleWeb

EXT = (".pdf", ".pptx", ".html", ".htm")


@pytest.fixture
def site(tmp_path: Path) -> FakeMoodleWeb:
    return FakeMoodleWeb.build(tmp_path)


def _web(site: FakeMoodleWeb, tmp: Path, password: str = PASSWORD) -> MoodleWebClient:
    return MoodleWebClient(
        base_url=BASE, username=USER, password=password, cache_dir=tmp / "cache", transport=site.transport()
    )


def test_web_login_and_session_persistence(site: FakeMoodleWeb, tmp_path: Path) -> None:
    c = _web(site, tmp_path)
    info = c.site_info()
    assert (info.fullname, info.sitename) == ("Aluno Teste", "Moodle Exemplo")
    session = tmp_path / "cache" / "session.json"
    assert stat.S_IMODE(session.stat().st_mode) == 0o600 and PASSWORD not in session.read_text()
    # Sessão reaproveitada por outro cliente: sem novo login.
    _web(site, tmp_path).site_info()
    assert site.issued == 1


def test_wrong_password_shows_moodle_message(site: FakeMoodleWeb, tmp_path: Path) -> None:
    with pytest.raises(MoodleAuthError, match="Nome de usuário ou senha errados"):
        _web(site, tmp_path, password="errada").site_info()


def test_sso_login_page_is_reported(site: FakeMoodleWeb, tmp_path: Path) -> None:
    site.sso = True
    with pytest.raises(CollectorError, match="SSO"):
        _web(site, tmp_path).site_info()


def test_courses_via_ajax_and_fallback(site: FakeMoodleWeb, tmp_path: Path) -> None:
    assert [c.fullname for c in _web(site, tmp_path).list_courses()] == ["Banco de Dados", "Redes"]
    site.ajax_fails = True
    assert [c.id for c in _web(site, tmp_path).list_courses()] == [201, 202]


def test_course_page_parsing(site: FakeMoodleWeb, tmp_path: Path) -> None:
    res = list(_web(site, tmp_path).iter_resources(MoodleCourse(id=201, shortname="BD", fullname="Banco de Dados")))
    by_id = {(r.module_id, r.filename): r for r in res}
    types = sorted({r.module_type for r in res})
    assert types == ["assign", "folder", "inline", "label", "page", "resource", "url"]  # fórum sem descrição ignorado
    pdf = next(r for r in res if r.module_id == 501)
    assert pdf.section_name == "Aula 01 - Introdução" and pdf.module_name == "Slides da aula 1"
    assert pdf.filename == "Slides da aula 1.pdf" and not pdf.filename_known
    label = next(r for r in res if r.module_type == "label")
    assert label.html and "capítulo 2" in label.html
    assert (502, "notas de aula.html") in by_id and (502, "codigo.zip") in by_id
    # Ordem na página e datas da atividade (âncoras para estimar quando cada material foi publicado).
    assert pdf.section_index is not None and pdf.position is not None
    assign = next(r for r in res if r.module_type == "assign")
    assert assign.due_at is not None and (assign.due_at.day, assign.due_at.month, assign.due_at.hour) == (5, 12, 23)
    assert assign.opened_at is not None and (assign.opened_at.day, assign.opened_at.month) == (24, 11)
    positions = [r.position for r in res if r.position is not None]
    assert positions == sorted(positions)


def test_one_section_per_page_format(site: FakeMoodleWeb, tmp_path: Path) -> None:
    res = list(_web(site, tmp_path).iter_resources(MoodleCourse(id=202, shortname="RED", fullname="Redes")))
    assert [(r.section_name, r.module_name) for r in res] == [("Semana 1 - Camadas", "Trabalho de redes")]


def test_collector_web_mode_end_to_end(site: FakeMoodleWeb, tmp_path: Path) -> None:
    collector = MoodleCollector(
        _web(site, tmp_path), cache_dir=tmp_path / "cache", extensions=EXT, max_bytes=10**8, unknown_refresh_s=0
    )
    items = {i.source_id: i for i in collector.discover()}
    assert set(items) == {
        "moodle/201/501/aula01.pdf",
        "moodle/201/507/slides.pptx",
        "moodle/201/502/notas de aula.html",
        "moodle/201/503/Lista 1 - Modelagem.html",
        "moodle/201/504/Leiam o capítulo 2 antes da aula..html",
        "moodle/201/506/Plano de ensino.html",
        "moodle/201/505/Vídeo.html",
        "moodle/201/508/Slides aula 2 (Google).pptx",
        "moodle/201/509/Slides restritos.html",
        "moodle/201/510/POO - Aula 9.pdf",
        next(k for k in items if k.endswith("/POO - Aula 8.pdf")),
        "moodle/202/601/Trabalho de redes.html",
    }
    slides = items["moodle/201/508/Slides aula 2 (Google).pptx"]
    assert slides.item_type is ItemType.PPTX and slides.module == "Aula 01 - Introdução"
    restricted = items["moodle/201/509/Slides restritos.html"].local_path.read_text()
    assert "qualquer pessoa com o link" in restricted and "Material da semana 3" in restricted
    assert "youtube.com/watch?v=abc" in items["moodle/201/505/Vídeo.html"].local_path.read_text()
    # Link de arquivo no resumo da seção e URL apontando para pluginfile interno: baixados como PDF.
    aula8 = next(v for k, v in items.items() if k.endswith("/POO - Aula 8.pdf"))
    assert aula8.item_type is ItemType.PDF and aula8.title == "POO - Aula 8" and aula8.module == "Aula 01 - Introdução"
    assert aula8.local_path.read_bytes()[:4] == b"%PDF"
    assert items["moodle/201/510/POO - Aula 9.pdf"].item_type is ItemType.PDF
    pdf = items["moodle/201/501/aula01.pdf"]
    assert (
        pdf.item_type is ItemType.PDF
        and pdf.local_path.name == "aula01.pdf"
        and pdf.local_path.read_bytes()[:4] == b"%PDF"
    )
    assert items["moodle/201/507/slides.pptx"].item_type is ItemType.PPTX
    assign = items["moodle/201/503/Lista 1 - Modelagem.html"].local_path.read_text()
    assert "Vencimento:" in assign and "diagrama ER" in assign and "<form" not in assign and "usertext" not in assign
    assert not any("codigo" in k for k in items)  # .zip ignorado

    # 2ª coleta: GET condicional (304) — o PDF não é baixado de novo e os hashes se mantêm.
    pdf_downloads = site.downloads.count("/pluginfile.php/9/mod_resource/content/1/aula01.pdf")
    again = {i.source_id: i.content_hash for i in collector.discover()}
    assert site.downloads.count("/pluginfile.php/9/mod_resource/content/1/aula01.pdf") == pdf_downloads
    assert site.not_modified >= 1
    assert again == {k: v.content_hash for k, v in items.items()}
    assert site.google_exports == 1  # exportação do Google respeita o intervalo de atualização


def test_expired_session_relogs_automatically(site: FakeMoodleWeb, tmp_path: Path) -> None:
    c = _web(site, tmp_path)
    c.site_info()
    site.expire_sessions()
    assert [x.id for x in c.list_courses()] == [201, 202]
    assert site.issued == 2


def test_auto_mode_falls_back_to_web_when_ws_blocked(site: FakeMoodleWeb, tmp_path: Path) -> None:
    auto = AutoMoodleClient(
        lambda: MoodleWSClient(
            base_url=BASE, username=USER, password=PASSWORD, cache_dir=tmp_path / "c", transport=site.transport()
        ),
        lambda: _web(site, tmp_path),
    )
    assert auto.site_info().fullname == "Aluno Teste"
    assert auto.mode == "web"
    assert [c.id for c in auto.list_courses()] == [201, 202]


def test_auto_mode_does_not_hide_wrong_password(site: FakeMoodleWeb, tmp_path: Path) -> None:
    site.ws_blocked = True
    auto = AutoMoodleClient(
        lambda: MoodleWSClient(
            base_url=BASE, username=USER, password="x", cache_dir=tmp_path / "c", transport=site.transport()
        ),
        lambda: _web(site, tmp_path, password="x"),
    )
    with pytest.raises(MoodleAuthError, match="senha errados"):
        auto.site_info()


@pytest.mark.db
def test_pipeline_web_mode(site: FakeMoodleWeb, tmp_path: Path, clean_db: str, make_settings) -> None:  # type: ignore[no-untyped-def]
    container = build_container(make_settings(database_url=clean_db))
    try:
        collector = MoodleCollector(_web(site, tmp_path), cache_dir=tmp_path / "cache", extensions=EXT, max_bytes=10**8)
        report = container.pipeline(collector).run(RunTrigger.SCHEDULER)
        # O pptx exportado do Google Slides é idêntico ao recurso "slides.pptx": deduplicado por hash.
        assert report.failed == 0 and report.discovered == {"new": 11, "duplicate": 1} and report.processed == 11
        items = container.repo.list_items(ItemFilters()).items
        assert {i.status for i in items} == {ItemStatus.COMPLETED, ItemStatus.DUPLICATE}
        assert {i.course_name for i in items} == {"Banco de Dados", "Redes"}
    finally:
        container.close()


def test_subsection_is_not_an_item_and_structure_report(site: FakeMoodleWeb, tmp_path: Path) -> None:
    c = _web(site, tmp_path)
    assert c.site_info().sitename == "Moodle Exemplo"
    html = c.course_html(201)
    report = c.structure_report(html)
    assert report["seletores"]["li.activity"] == 11  # type: ignore[index]
    assert report["links /mod/ por tipo"]["resource"] == 2  # type: ignore[index]
    # Subseção (Moodle 4.5): o agrupador some, as atividades internas continuam.
    nested = (
        '<ul class="topics"><li id="section-1" class="section course-section main" data-sectionname="Aula 1">'
        '<ul class="section"><li class="activity subsection modtype_subsection" id="module-900" data-id="900">'
        '<div class="activity-item"><div class="description">x</div>'
        '<li id="section-9" class="section course-section" data-sectionname="Parte A"><ul class="section">'
        '<li class="activity modtype_assign" id="module-901" data-id="901"><a class="aalink" href="'
        + "https://moodle.exemplo.edu.br/mod/assign/view.php?id=901"
        + '"><span class="instancename">Tarefa A</span></a></li></ul></li></div></li></ul></li></ul>'
    )
    sections = c._sections(BeautifulSoup(nested, "html.parser"))
    course = MoodleCourse(id=1, shortname="x", fullname="x")
    found = [
        (name, r.module_type, r.module_name)
        for name, acts, _ in sections
        for a in acts
        for r in c._activity_resources(course, name, a)
    ]
    assert found == [("Parte A", "assign", "Tarefa A")]


def test_unknown_modification_time_is_revalidated_after_interval(site: FakeMoodleWeb, tmp_path: Path) -> None:
    collector = MoodleCollector(_web(site, tmp_path), cache_dir=tmp_path / "cache", extensions=EXT, max_bytes=10**8)
    list(collector.discover())
    pdf = "/pluginfile.php/9/mod_resource/content/1/aula01.pdf"
    before, before_304 = site.downloads.count(pdf), site.not_modified
    list(collector.discover())  # dentro do intervalo (15 min): nem consulta o servidor
    assert site.downloads.count(pdf) == before and site.not_modified == before_304
    collector.unknown_refresh_s = 0
    list(collector.discover())  # fora do intervalo: GET condicional → 304
    assert site.downloads.count(pdf) == before and site.not_modified > before_304

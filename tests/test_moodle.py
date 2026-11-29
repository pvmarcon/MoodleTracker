from __future__ import annotations

import stat
from pathlib import Path

import pytest

from moodletracker.collectors.moodle.client import MoodleAuthError, MoodleWSClient, redact
from moodletracker.collectors.moodle.collector import MoodleCollector
from moodletracker.container import build_container
from moodletracker.db.records import ItemFilters
from moodletracker.domain.models import ItemStatus, ItemType, RunTrigger

from .fake_moodle import BASE, PASSWORD, USER, FakeMoodle

EXT = (".pdf", ".pptx", ".html", ".htm")


@pytest.fixture
def moodle(tmp_path: Path) -> FakeMoodle:
    return FakeMoodle.build(tmp_path)


def _client(moodle: FakeMoodle, tmp: Path, password: str = PASSWORD, token: str | None = None) -> MoodleWSClient:
    return MoodleWSClient(
        base_url=BASE,
        username=USER,
        password=password,
        token=token,
        cache_dir=tmp / "cache",
        transport=moodle.transport(),
    )


def test_login_caches_token_securely(moodle: FakeMoodle, tmp_path: Path) -> None:
    c = _client(moodle, tmp_path)
    site = c.site_info()
    assert (site.userid, site.fullname) == (77, "Aluno Teste")
    token_file = tmp_path / "cache" / "token.json"
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert PASSWORD not in token_file.read_text()
    assert "password=" in moodle.login_bodies[0]  # credenciais vão no corpo do POST, não na URL

    # Novo cliente reaproveita o token em cache: nenhum login adicional.
    _client(moodle, tmp_path).site_info()
    assert moodle.issued == 1


def test_invalid_login_has_friendly_error(moodle: FakeMoodle, tmp_path: Path) -> None:
    with pytest.raises(MoodleAuthError, match="Usuário ou senha inválidos") as exc:
        _client(moodle, tmp_path, password="errada").site_info()
    assert exc.value.errorcode == "invalidlogin"


def test_expired_token_is_refreshed_once(moodle: FakeMoodle, tmp_path: Path) -> None:
    c = _client(moodle, tmp_path, token=None)
    c._token = "expirado"  # simula token em cache revogado no servidor
    assert c.site_info().userid == 77
    assert moodle.issued == 1


def test_static_token_without_password_fails_clearly(moodle: FakeMoodle, tmp_path: Path) -> None:
    c = MoodleWSClient(base_url=BASE, token="revogado", transport=moodle.transport())
    with pytest.raises(MoodleAuthError, match="Token inválido"):
        c.site_info()


def test_pluginfile_url_gets_webservice_path_and_token(moodle: FakeMoodle, tmp_path: Path) -> None:
    c = _client(moodle, tmp_path)
    url = c._authed_file_url(f"{BASE}/pluginfile.php/10/a.pdf?forcedownload=1&token=velho")
    assert "/webservice/pluginfile.php/10/a.pdf" in url and "forcedownload=1" in url
    assert url.count("token=") == 1 and "token=tok1" in url
    assert redact(url).endswith("token=***")


def test_collector_maps_sections_modules_and_activities(moodle: FakeMoodle, tmp_path: Path) -> None:
    collector = MoodleCollector(
        _client(moodle, tmp_path), cache_dir=tmp_path / "cache", extensions=EXT, max_bytes=10**8
    )
    items = {i.source_id: i for i in collector.discover()}
    assert set(items) == {
        "moodle/101/10/normalizacao.pdf",
        "moodle/101/11/indices.pptx",
        "moodle/101/14/Lista 1 - Formas normais.html",
        "moodle/101/13/Vídeo externo.html",
        "moodle/102/12/Plano de ensino.html",
    }
    video = items["moodle/101/13/Vídeo externo.html"].local_path.read_text()
    assert "https://youtu.be/x" in video and "Assista antes da aula" in video
    pdf = items["moodle/101/10/normalizacao.pdf"]
    assert (pdf.course, pdf.module, pdf.title, pdf.item_type) == (
        "Banco de Dados",
        "Aula 03 - Normalização",
        "Slides de normalização",
        ItemType.PDF,
    )
    assert pdf.local_path.read_bytes()[:4] == b"%PDF"
    assert "token" not in pdf.source_uri
    assert items["moodle/101/11/indices.pptx"].title == "Material complementar — indices"
    assign = items["moodle/101/14/Lista 1 - Formas normais.html"]
    assert assign.metadata["moodle_module_type"] == "assign" and assign.metadata["due_at"].startswith("2026-01-05")
    html = assign.local_path.read_text()
    assert "Vencimento:" in html and "<strong>3FN</strong>" in html
    assert items["moodle/102/12/Plano de ensino.html"].module == "Geral"  # seção sem nome

    # Segunda coleta: nada é baixado de novo (cache por timemodified/tamanho).
    before = len(moodle.downloads)
    again = {i.source_id: i.content_hash for i in collector.discover()}
    assert len(moodle.downloads) == before
    assert again == {k: v.content_hash for k, v in items.items()}


def test_course_filter(moodle: FakeMoodle, tmp_path: Path) -> None:
    collector = MoodleCollector(
        _client(moodle, tmp_path), cache_dir=tmp_path / "cache", extensions=EXT, max_bytes=10**8, course_ids=(102,)
    )
    assert [i.course for i in collector.discover()] == ["Engenharia de Software"]


def test_settings_require_credentials(make_settings) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError, match="MOODLE_USERNAME"):
        make_settings(collector_adapter="moodle", moodle_base_url=BASE)
    s = make_settings(
        collector_adapter="moodle",
        moodle_base_url=BASE + "/",
        moodle_username=USER,
        moodle_password=PASSWORD,
        moodle_course_ids="101, 102",
    )
    assert s.moodle_base_url == BASE and s.moodle_course_ids == (101, 102)
    assert PASSWORD not in repr(s)


@pytest.mark.db
def test_pipeline_with_moodle_collector(moodle: FakeMoodle, tmp_path: Path, clean_db: str, make_settings) -> None:  # type: ignore[no-untyped-def]
    settings = make_settings(database_url=clean_db)
    container = build_container(settings)
    try:
        collector = MoodleCollector(
            _client(moodle, tmp_path), cache_dir=tmp_path / "cache", extensions=EXT, max_bytes=10**8
        )
        report = container.pipeline(collector).run(RunTrigger.SCHEDULER)
        assert report.discovered == {"new": 5} and report.processed == 5 and report.failed == 0
        items = container.repo.list_items(ItemFilters()).items
        assert {i.status for i in items} == {ItemStatus.COMPLETED}
        assign = next(i for i in items if i.extra.get("moodle_module_type") == "assign")
        assert assign.extra["due_at"].startswith("2026-01-05")
        docs = container.repo.get_documents(assign.id)
        body = container.writer.resolve(docs[0].path).read_text()
        assert "course: Banco de Dados" in body and "Vencimento:" in body

        again = container.pipeline(collector).run(RunTrigger.SCHEDULER)
        assert again.discovered == {"unchanged": 5}
    finally:
        container.close()

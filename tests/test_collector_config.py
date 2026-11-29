from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from moodletracker.collectors import build_collector, sha256_file
from moodletracker.collectors.local_folder import LocalFolderCollector
from moodletracker.collectors.moodle.collector import MoodleCollector
from moodletracker.config import CollectorAdapter, Settings
from moodletracker.errors import CollectorError


def test_local_folder_maps_course_and_module(inbox: Path) -> None:
    (inbox / "Banco de Dados" / "solto.html").write_text("<p>oi</p>")
    (inbox / "Banco de Dados" / ".oculto.pdf").write_bytes(b"x")
    (inbox / "_rascunhos").mkdir()
    (inbox / "_rascunhos" / "a.pdf").write_bytes(b"x")
    (inbox / "Banco de Dados" / "notas.txt").write_text("ignorado")
    (inbox / "raiz.pdf").write_bytes(b"sem disciplina")
    (inbox / "Banco de Dados" / "vazio.html").write_bytes(b"")

    items = {i.source_id: i for i in LocalFolderCollector(inbox, (".pdf", ".pptx", ".html"), 10**8).discover()}
    assert set(items) == {
        "Banco de Dados/Aula 03 - Normalização/normalizacao.pdf",
        "Banco de Dados/Aula 04 - Índices/indices.pptx",
        "Banco de Dados/solto.html",
        "Engenharia de Software/Semana 2 - Requisitos/atividade-requisitos.html",
    }
    pdf = items["Banco de Dados/Aula 03 - Normalização/normalizacao.pdf"]
    assert (pdf.course, pdf.module, pdf.title) == ("Banco de Dados", "Aula 03 - Normalização", "normalizacao")
    assert pdf.content_hash == sha256_file(pdf.local_path)
    assert items["Banco de Dados/solto.html"].module == "Geral"


def test_local_folder_size_limit_and_missing_root(inbox: Path, tmp_path: Path) -> None:
    assert list(LocalFolderCollector(inbox, (".pdf",), max_bytes=10).discover()) == []
    with pytest.raises(CollectorError):
        list(LocalFolderCollector(tmp_path / "nope", (".pdf",), 10).discover())


def test_settings_validation(make_settings) -> None:  # type: ignore[no-untyped-def]
    s = make_settings(supported_extensions="PDF, .pptx")
    assert s.supported_extensions == (".pdf", ".pptx")
    with pytest.raises(ValidationError, match="chunk_overlap"):
        make_settings(chunk_size=300, chunk_overlap=300)
    with pytest.raises(ValidationError, match="MOODLE"):
        make_settings(collector_adapter="moodle")
    with pytest.raises(ValidationError):
        make_settings(log_level="verbose")


def test_build_collector_moodle(make_settings, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    s: Settings = make_settings(
        collector_adapter=CollectorAdapter.MOODLE,
        moodle_base_url="https://m",
        moodle_username="u",
        moodle_password="p",
        moodle_cache_dir=tmp_path / "c",
    )
    collector = build_collector(s)
    assert isinstance(collector, MoodleCollector) and collector.name == "moodle"


def test_settings_from_real_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regressão: listas separadas por vírgula no .env não podem exigir JSON."""
    for key in ("MT_SUPPORTED_EXTENSIONS", "MT_MOODLE_COURSE_IDS"):
        monkeypatch.delenv(key, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "MT_SUPPORTED_EXTENSIONS=pdf,pptx,html,htm\n"
        "MT_MOODLE_COURSE_IDS=101, 202\n"
        "MT_COLLECTOR_ADAPTER=moodle\n"
        "MT_MOODLE_BASE_URL=https://moodle.exemplo.edu.br/\n"
        "MT_MOODLE_USERNAME=aluno\n"
        "MT_MOODLE_PASSWORD=segredo\n",
        encoding="utf-8",
    )
    s = Settings(_env_file=env)  # type: ignore[call-arg]
    assert s.supported_extensions == (".pdf", ".pptx", ".html", ".htm")
    assert s.moodle_course_ids == (101, 202)
    assert s.moodle_base_url == "https://moodle.exemplo.edu.br"

    env.write_text("MT_MOODLE_COURSE_IDS=\n", encoding="utf-8")
    assert Settings(_env_file=env).moodle_course_ids == ()  # type: ignore[call-arg]


def test_env_example_is_loadable(monkeypatch: pytest.MonkeyPatch) -> None:
    """O .env.example publicado precisa carregar sem erro (é o ponto de partida de quem instala)."""
    example = Path(__file__).resolve().parents[1] / ".env.example"
    s = Settings(_env_file=example)  # type: ignore[call-arg]
    assert s.supported_extensions == (".pdf", ".pptx", ".html", ".htm")

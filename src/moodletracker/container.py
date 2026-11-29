"""Composition root: monta as dependências a partir das Settings (usado por CLI, worker e API)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from moodletracker.academic.service import AcademicSync
from moodletracker.brain.writer import SecondBrainWriter
from moodletracker.collectors.base import Collector, build_collector
from moodletracker.collectors.moodle.collector import MoodleCollector
from moodletracker.config import Settings
from moodletracker.db.academic_repo import AcademicRepository
from moodletracker.db.engine import make_engine, make_session_factory
from moodletracker.db.repository import PipelineRepository
from moodletracker.db.schema import init_db
from moodletracker.integrations.notifier import NotifierHub, build_notifiers
from moodletracker.parsers.base import default_registry
from moodletracker.pipeline.service import PipelineService
from moodletracker.rag.embeddings import Embedder, build_embedder


@dataclass
class Container:
    settings: Settings
    engine: Engine
    sessions: sessionmaker[Session]
    repo: PipelineRepository
    academic: AcademicRepository
    writer: SecondBrainWriter
    embedder: Embedder | None

    def pipeline(self, collector: Collector | None = None) -> PipelineService:
        """Novo serviço por execução: o collector reflete a configuração atual (ou o injetado)."""
        collector = collector or build_collector(self.settings)
        notifier = NotifierHub(build_notifiers())
        return PipelineService(
            settings=self.settings,
            repo=self.repo,
            collector=collector,
            parsers=default_registry(),
            writer=self.writer,
            embedder=self.embedder,
            notifier=notifier,
            academic=self.academic_sync(collector, notifier),
        )

    def academic_sync(self, collector: Collector, notifier: NotifierHub | None = None) -> AcademicSync | None:
        """Painel acadêmico só existe quando a origem é o Moodle e o cliente sabe ler notas/prazos."""
        if not self.settings.academic_enabled or not isinstance(collector, MoodleCollector):
            return None
        client = collector.client
        if not (hasattr(client, "grade_report_html") and hasattr(client, "action_events")):
            return None
        return AcademicSync(
            settings=self.settings,
            collector=collector,
            source=client,  # type: ignore[arg-type]
            repo=self.repo,
            academic=self.academic,
            notifier=notifier or NotifierHub(build_notifiers()),
        )

    def ensure_schema(self) -> None:
        """Aplica o schema (idempotente) — tabelas novas de versões futuras entram sem `db init` manual."""
        init_db(self.engine, self.settings.embedding_dim)

    def close(self) -> None:
        self.engine.dispose()


def build_container(settings: Settings) -> Container:
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    return Container(
        settings=settings,
        engine=engine,
        sessions=sessions,
        repo=PipelineRepository(sessions),
        academic=AcademicRepository(sessions),
        writer=SecondBrainWriter(settings.brain_dir),
        embedder=build_embedder(settings),
    )

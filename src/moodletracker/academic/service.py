"""Sincronização do painel acadêmico (roda ao fim de cada execução do pipeline, modo Moodle)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from moodletracker.academic.parsing import parse_action_event, parse_assignment_status, parse_user_grade_report
from moodletracker.collectors.moodle.collector import MoodleCollector
from moodletracker.collectors.moodle.protocol import AcademicSource
from moodletracker.config import Settings
from moodletracker.db.academic_repo import AcademicRepository
from moodletracker.db.repository import PipelineRepository
from moodletracker.db.tables import EventLevel
from moodletracker.errors import CollectorError
from moodletracker.integrations.notifier import EventKind, NotifierHub, PipelineEvent
from moodletracker.logs import get_logger

log = get_logger(__name__)


def _fmt(dt: datetime) -> str:
    return dt.astimezone().strftime("%d/%m %H:%M")


class AcademicSync:
    def __init__(
        self,
        *,
        settings: Settings,
        collector: MoodleCollector,
        source: AcademicSource,
        repo: PipelineRepository,
        academic: AcademicRepository,
        notifier: NotifierHub,
    ) -> None:
        self.settings = settings
        self.collector = collector
        self.source = source
        self.repo = repo
        self.academic = academic
        self.notifier = notifier

    def sync(self, run_id: int | None = None) -> dict[str, Any]:
        quiet = not self.academic.has_data()  # 1ª sincronização: registra sem gerar dezenas de avisos
        courses = self.collector.courses()
        ids = {c.id: self.repo.ensure_course(c.fullname) for c in courses}
        names = {c.id: c.fullname for c in courses}
        stats: dict[str, Any] = {"courses": len(courses), "grades": 0, "grade_changes": 0, "deadlines": 0, "errors": 0}

        for course in courses:
            try:
                rows = parse_user_grade_report(self.source.grade_report_html(course.id))
            except CollectorError as exc:
                stats["errors"] += 1
                log.warning("academic.grades_failed", course=course.fullname, error=str(exc))
                continue
            changes = self.academic.replace_grades(ids[course.id], rows)
            stats["grades"] += len(rows)
            stats["grade_changes"] += len(changes)
            if quiet:
                continue
            for ch in changes:
                msg = (
                    f"Nota alterada: {ch.name} {ch.old} → {ch.new}" if ch.old else f"Nota lançada: {ch.name} = {ch.new}"
                )
                self._publish(
                    EventKind.GRADE_POSTED,
                    msg,
                    run_id,
                    course=names[course.id],
                    data={"item": ch.name, "grade": ch.new, "previous": ch.old},
                )

        try:
            self._sync_deadlines(ids, run_id, quiet, stats)
        except CollectorError as exc:
            stats["errors"] += 1
            log.warning("academic.deadlines_failed", error=str(exc))

        stats["assignments"] = self._sync_assignment_status(run_id, quiet)
        if quiet:
            self.repo.log_event(
                "academic_synced",
                f"Painel acadêmico sincronizado: {len(courses)} disciplinas, "
                f"{stats['grades']} itens de nota, {stats['deadlines']} prazos",
                run_id=run_id,
                data=stats,
            )
        log.info("academic.synced", **stats)
        return stats

    def _sync_deadlines(self, ids: dict[int, int], run_id: int | None, quiet: bool, stats: dict[str, Any]) -> None:
        s = self.settings
        now = datetime.now(UTC)
        raw = self.source.action_events(s.deadlines_days_back, s.deadlines_days_ahead)
        events = [e for e in (parse_action_event(r) for r in raw) if e is not None]
        window = (now - timedelta(days=s.deadlines_days_back), now + timedelta(days=s.deadlines_days_ahead))
        new, done = self.academic.sync_deadlines(events, ids, *window)
        stats["deadlines"] = len(events)
        if quiet:
            return
        for e in new:
            self._publish(
                EventKind.DEADLINE_NEW,
                f"Nova entrega: {e.name} — vence {_fmt(e.due_at)}",
                run_id,
                course=e.course_name,
                data={"due_at": e.due_at.isoformat(), "url": e.url},
            )
        for d in done:
            self._publish(
                EventKind.DEADLINE_DONE,
                f"Pendência concluída: {d.name}",
                run_id,
                course=d.course_name,
                data={"due_at": d.due_at.isoformat()},
            )

    def _sync_assignment_status(self, run_id: int | None, quiet: bool) -> int:
        """Status de envio vem das páginas de tarefa já baixadas pela coleta (sem requisições extras)."""
        count = 0
        for item in self.repo.items_by_module_type("assign"):
            path = Path(item.local_path)
            module_id = item.extra.get("moodle_module_id")
            if not path.exists() or not module_id:
                continue
            try:
                status = parse_assignment_status(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            prev, cur = self.academic.upsert_activity_status(
                item.course_id, int(module_id), "assign", item.title, item.extra.get("view_url"), status
            )
            count += 1
            if not quiet and prev and prev != cur and cur == "graded":
                self.repo.log_event(
                    "assignment_graded",
                    f"Tarefa avaliada: {item.title}",
                    run_id=run_id,
                    data={"course": item.course_name, "grade": status.grade_text},
                )
        return count

    def _publish(
        self, kind: EventKind, message: str, run_id: int | None, *, course: str | None, data: dict[str, Any]
    ) -> None:
        self.repo.log_event(kind.value, message, level=EventLevel.INFO, run_id=run_id, data={"course": course, **data})
        self.notifier.publish(PipelineEvent(kind=kind, message=message, course=course, data=data))

"""Persistência do painel acadêmico: notas, prazos e status de envio."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from moodletracker.academic.models import AssignmentStatus, DeadlineEvent, GradeRow
from moodletracker.db.tables import ActivityStatusRow, Course, DeadlineRow, GradeItemRow, OfficialGradeRow


class GradeChange(BaseModel):
    name: str
    old: str
    new: str
    module_id: int | None


class DeadlineRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_id: int
    course_id: int | None
    course_name: str | None = None
    module_type: str | None
    module_id: int | None
    name: str
    due_at: datetime
    action: str | None
    actionable: bool
    url: str | None
    completed_at: datetime | None


class ActivityStatusRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    course_id: int
    module_id: int
    module_type: str
    name: str
    state: str
    submission: str | None
    grading: str | None
    due_text: str | None
    time_remaining: str | None
    grade_text: str | None
    overdue: bool
    url: str | None
    updated_at: datetime


def _now() -> datetime:
    return datetime.now(UTC)


class AcademicRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    # ------------------------------------------------------------------ escrita

    def has_data(self) -> bool:
        with self._sessions() as s:
            return bool(
                s.scalar(select(func.count()).select_from(GradeItemRow))
                or s.scalar(select(func.count()).select_from(DeadlineRow))
            )

    def replace_grades(self, course_id: int, rows: Sequence[GradeRow]) -> list[GradeChange]:
        """Substitui as notas da disciplina e devolve itens cuja nota apareceu ou mudou."""
        with self._sessions.begin() as s:
            old = {
                (r.module_id or r.name, r.is_total): r.grade_text
                for r in s.scalars(select(GradeItemRow).where(GradeItemRow.course_id == course_id))
            }
            s.execute(delete(GradeItemRow).where(GradeItemRow.course_id == course_id))
            s.add_all(
                GradeItemRow(course_id=course_id, **r.model_dump(include=set(GradeRow.model_fields)), updated_at=_now())
                for r in rows
            )
        changes = []
        for r in rows:
            before = old.get((r.module_id or r.name, r.is_total), "")
            if not r.is_total and r.grade_text and r.grade_text != before:
                changes.append(GradeChange(name=r.name, old=before, new=r.grade_text, module_id=r.module_id))
        return changes

    def sync_deadlines(
        self, events: Sequence[DeadlineEvent], course_ids: dict[int, int], window_from: datetime, window_to: datetime
    ) -> tuple[list[DeadlineEvent], list[DeadlineRecord]]:
        """Upsert dos eventos; os que sumiram da linha do tempo (dentro da janela) contam como concluídos."""
        now = _now()
        with self._sessions.begin() as s:
            existing = set(s.scalars(select(DeadlineRow.external_id)))
            new = [e for e in events if e.external_id not in existing]
            for e in events:
                values = {
                    "external_id": e.external_id,
                    "course_id": course_ids.get(e.course_external_id) if e.course_external_id else None,
                    "module_type": e.module_type,
                    "module_id": e.module_id,
                    "name": e.name,
                    "due_at": e.due_at,
                    "action": e.action,
                    "actionable": e.actionable,
                    "url": e.url,
                    "last_seen_at": now,
                    "completed_at": None,
                }
                stmt = pg_insert(DeadlineRow).values(**values)
                s.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["external_id"], set_={k: v for k, v in values.items() if k != "external_id"}
                    )
                )
            seen = [e.external_id for e in events]
            gone = s.scalars(
                select(DeadlineRow).where(
                    DeadlineRow.completed_at.is_(None),
                    DeadlineRow.external_id.not_in(seen) if seen else DeadlineRow.external_id.is_not(None),
                    DeadlineRow.due_at.between(window_from, window_to),
                )
            ).all()
            done = [DeadlineRecord.model_validate(g) for g in gone]
            if gone:
                s.execute(update(DeadlineRow).where(DeadlineRow.id.in_([g.id for g in gone])).values(completed_at=now))
        return new, done

    def upsert_activity_status(
        self, course_id: int, module_id: int, module_type: str, name: str, url: str | None, status: AssignmentStatus
    ) -> tuple[str | None, str]:
        """Grava o status e devolve (estado anterior, estado atual)."""
        with self._sessions.begin() as s:
            prev = s.scalar(
                select(ActivityStatusRow.state).where(
                    ActivityStatusRow.course_id == course_id, ActivityStatusRow.module_id == module_id
                )
            )
            values = {
                "course_id": course_id,
                "module_id": module_id,
                "module_type": module_type,
                "name": name,
                "state": status.state.value,
                "submission": status.submission,
                "grading": status.grading,
                "due_text": status.due_text,
                "time_remaining": status.time_remaining,
                "grade_text": status.grade_text,
                "overdue": status.overdue,
                "url": url,
                "updated_at": _now(),
            }
            stmt = pg_insert(ActivityStatusRow).values(**values)
            s.execute(stmt.on_conflict_do_update(constraint="uq_activity_status_course_module", set_=values))
        return prev, status.state.value

    # ------------------------------------------------------------------ leitura

    def grades(self, course_id: int | None = None) -> dict[int, list[GradeRow]]:
        stmt = select(GradeItemRow).order_by(GradeItemRow.course_id, GradeItemRow.position)
        if course_id is not None:
            stmt = stmt.where(GradeItemRow.course_id == course_id)
        out: dict[int, list[GradeRow]] = {}
        with self._sessions() as s:
            for r in s.scalars(stmt):
                out.setdefault(r.course_id, []).append(
                    GradeRow.model_validate({k: getattr(r, k) for k in GradeRow.model_fields})
                )
        return out

    def deadlines(self, *, include_completed: bool = False, course_id: int | None = None) -> list[DeadlineRecord]:
        stmt = (
            select(DeadlineRow, Course.name)
            .outerjoin(Course, Course.id == DeadlineRow.course_id)
            .order_by(DeadlineRow.due_at)
        )
        if not include_completed:
            stmt = stmt.where(DeadlineRow.completed_at.is_(None))
        if course_id is not None:
            stmt = stmt.where(DeadlineRow.course_id == course_id)
        with self._sessions() as s:
            return [
                DeadlineRecord.model_validate(d).model_copy(update={"course_name": name})
                for d, name in s.execute(stmt).all()
            ]

    def activity_statuses(self, course_id: int | None = None) -> list[ActivityStatusRecord]:
        stmt = select(ActivityStatusRow).order_by(ActivityStatusRow.course_id, ActivityStatusRow.name)
        if course_id is not None:
            stmt = stmt.where(ActivityStatusRow.course_id == course_id)
        with self._sessions() as s:
            return [ActivityStatusRecord.model_validate(r) for r in s.scalars(stmt)]

    # ------------------------------------------------------------------ notas oficiais

    def official_grades(self) -> dict[int, dict[int, float]]:
        with self._sessions() as s:
            out: dict[int, dict[int, float]] = {}
            for r in s.scalars(select(OfficialGradeRow)):
                out.setdefault(r.course_id, {})[r.period] = r.value
            return out

    def set_official_grade(self, course_id: int, period: int, value: float | None, source: str = "manual") -> None:
        """``None`` remove a nota do período."""
        with self._sessions.begin() as s:
            if value is None:
                s.execute(
                    delete(OfficialGradeRow).where(
                        OfficialGradeRow.course_id == course_id, OfficialGradeRow.period == period
                    )
                )
                return
            values = {"course_id": course_id, "period": period, "value": value, "source": source, "updated_at": _now()}
            stmt = pg_insert(OfficialGradeRow).values(**values)
            s.execute(stmt.on_conflict_do_update(constraint="uq_official_grades_course_period", set_=values))

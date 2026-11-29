"""Montagem do painel acadêmico (usado pela API e pelo contexto do assistente)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from moodletracker.academic.calc import official_standing
from moodletracker.academic.calc import standing as compute_standing
from moodletracker.academic.models import StandingStatus
from moodletracker.academic.terms import term_of
from moodletracker.api.schemas import AcademicCourseOut, AcademicOverview, AcademicSummary
from moodletracker.container import Container
from moodletracker.db.academic_repo import DeadlineRecord


def academic_courses(c: Container) -> tuple[list[AcademicCourseOut], list[DeadlineRecord]]:
    settings = c.settings
    grades = c.academic.grades()
    official = c.academic.official_grades()
    pending = c.academic.deadlines()
    now = datetime.now(UTC)
    names = {co.id: co.name for co, _ in c.repo.list_courses()}
    course_ids = sorted(
        set(grades) | set(official) | {d.course_id for d in pending if d.course_id}, key=lambda i: names.get(i, "")
    )
    out = []
    for cid in course_ids:
        rows = grades.get(cid, [])
        mine = [d for d in pending if d.course_id == cid]
        items = [r for r in rows if not r.is_total]
        moodle = compute_standing(rows, passing=settings.passing_grade, scale=settings.grade_scale)
        periods = [official.get(cid, {}).get(p) for p in range(1, settings.official_periods + 1)]
        out.append(
            AcademicCourseOut(
                course_id=cid,
                name=names.get(cid, f"Curso {cid}"),
                term=term_of(names.get(cid, "")),
                official=official_standing(
                    periods,
                    passing=settings.passing_grade,
                    scale=settings.grade_scale,
                    activities=moodle.partial_average,
                    activities_weight=settings.activities_weight,
                ),
                standing=moodle,
                pending=len(mine),
                overdue=sum(1 for d in mine if d.due_at < now),
                next_due=min((d.due_at for d in mine if d.due_at >= now), default=None),
                graded_items=sum(1 for r in items if r.graded),
                total_items=len(items),
            )
        )
    return out, pending


def build_overview(c: Container, term: str | None = None) -> AcademicOverview:
    """Visão do semestre: ``term`` None = semestre atual (mais recente) · ``"all"`` = todos."""
    settings = c.settings
    all_courses, pending = academic_courses(c)
    terms = sorted({co.term for co in all_courses if co.term}, reverse=True)
    current = terms[0] if terms else None
    selected = None if term == "all" else (term or current)
    courses = [co for co in all_courses if selected is None or co.term == selected]
    visible = {co.course_id for co in courses}
    pending = [d for d in pending if selected is None or d.course_id in visible]
    now = datetime.now(UTC)
    partials = [co.official.partial for co in courses if co.official.partial is not None]
    risky = {StandingStatus.AT_RISK, StandingStatus.FAILED, StandingStatus.BELOW}
    done = [
        d
        for d in c.academic.deadlines(include_completed=True)
        if d.completed_at and d.completed_at > now - timedelta(days=14) and (selected is None or d.course_id in visible)
    ]
    return AcademicOverview(
        passing_grade=settings.passing_grade,
        grade_scale=settings.grade_scale,
        official_periods=settings.official_periods,
        activities_weight=settings.activities_weight,
        terms=terms,
        current_term=current,
        term=selected,
        summary=AcademicSummary(
            pending=len(pending),
            overdue=sum(1 for d in pending if d.due_at < now),
            due_7d=sum(1 for d in pending if now <= d.due_at <= now + timedelta(days=7)),
            at_risk=sum(1 for co in courses if co.official.status in risky),
            average=round(sum(partials) / len(partials), 2) if partials else None,
        ),
        courses=courses,
        deadlines=pending,
        recently_done=sorted(done, key=lambda d: d.completed_at or now, reverse=True)[:20],
    )

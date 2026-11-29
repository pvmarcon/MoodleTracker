from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class GradeRow(BaseModel):
    """Linha do relatório de notas do aluno."""

    position: int
    name: str
    module_type: str | None = None
    module_id: int | None = None
    is_total: bool = False
    weight: float | None = Field(default=None, description="Fração (0–1) do item na categoria/curso")
    grade: float | None = None
    grade_min: float | None = None
    grade_max: float | None = None
    percentage: float | None = Field(default=None, description="Fração (0–1) obtida no item")
    contribution: float | None = Field(default=None, description="Fração (0–1) que o item já soma ao total")
    grade_text: str = ""
    feedback: str | None = None

    @property
    def graded(self) -> bool:
        return self.grade is not None or self.percentage is not None

    @property
    def fraction(self) -> float | None:
        if self.percentage is not None:
            return self.percentage
        if self.grade is not None and self.grade_max:
            low = self.grade_min or 0.0
            return (self.grade - low) / (self.grade_max - low) if self.grade_max > low else None
        return None


class SubmissionState(StrEnum):
    GRADED = "graded"
    SUBMITTED = "submitted"
    DRAFT = "draft"
    NOT_SUBMITTED = "not_submitted"
    UNKNOWN = "unknown"


class AssignmentStatus(BaseModel):
    submission: str | None = None
    grading: str | None = None
    due_text: str | None = None
    time_remaining: str | None = None
    grade_text: str | None = None
    state: SubmissionState = SubmissionState.UNKNOWN
    overdue: bool = False


class DeadlineEvent(BaseModel):
    external_id: int
    course_external_id: int | None
    course_name: str | None
    module_type: str | None
    module_id: int | None
    name: str
    due_at: datetime
    action: str | None = None
    actionable: bool = True
    url: str | None = None


class StandingStatus(StrEnum):
    APPROVED = "aprovado"  # já garantido (ou final ≥ média)
    ON_TRACK = "em_andamento"
    AT_RISK = "em_risco"  # média parcial abaixo da necessária
    FAILED = "reprovado"  # impossível atingir a média
    BELOW = "abaixo_da_media"  # todas as notas lançadas e média final abaixo do mínimo
    NO_GRADES = "sem_notas"


class CourseStanding(BaseModel):
    current: float | None = Field(default=None, description="Pontos garantidos até agora (escala da média)")
    partial_average: float | None = Field(default=None, description="Média nas avaliações já corrigidas")
    graded_weight: float | None = Field(default=None, description="Fração do peso total já avaliada")
    needed_average: float | None = Field(default=None, description="Média necessária no que falta para passar")
    moodle_total: str | None = None
    status: StandingStatus = StandingStatus.NO_GRADES
    weighted: bool = Field(default=False, description="Projeção baseada em pesos (senão, só o total do Moodle)")


class OfficialStanding(BaseModel):
    """Média oficial: média das notas de período (ex.: (P1 + P2) / 2), lançadas a partir do portal do aluno."""

    periods: list[float | None] = Field(description="Notas oficiais por período (P1, P2…); None = ainda não lançada")
    final: float | None = Field(default=None, description="Média final (todas as notas lançadas)")
    partial: float | None = Field(default=None, description="Média das notas já lançadas")
    needed: float | None = Field(default=None, description="Média necessária nas notas que faltam")
    activities: float | None = Field(default=None, description="Desempenho nas atividades do Moodle (0–escala)")
    exam_needed_estimate: float | None = Field(
        default=None, description="Estimativa da nota de PROVA necessária, assumindo nota = prova·(1-w) + atividades·w"
    )
    status: StandingStatus = StandingStatus.NO_GRADES

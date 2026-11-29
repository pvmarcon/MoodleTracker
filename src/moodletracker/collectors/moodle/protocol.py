"""Contratos do conector Moodle.

Estratégia implementada: **Web Services REST com o token do app móvel** (``service=moodle_mobile_app``),
o mesmo mecanismo do app oficial. Funções usadas:

* ``core_webservice_get_site_info``  — usuário/site (valida o token)
* ``core_enrol_get_users_courses``   — disciplinas matriculadas
* ``core_course_get_contents``       — seções (aulas/semanas) → módulos → arquivos, descrições e datas
* download via ``/webservice/pluginfile.php?token=…``

Um ``MoodleClient`` alternativo baseado em Playwright (login no navegador) pode implementar o mesmo
protocolo se a instituição desabilitar o app móvel — o ``MoodleCollector`` não muda.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field


class MoodleSite(BaseModel):
    sitename: str
    username: str
    fullname: str
    userid: int
    release: str | None = None


class MoodleCourse(BaseModel):
    id: int
    shortname: str
    fullname: str


class MoodleResource(BaseModel):
    """Uma unidade coletável: um arquivo de um módulo, ou o HTML sintetizado de uma atividade/página."""

    course_id: int
    course_name: str
    section_name: str
    module_id: int
    module_type: str  # resource | folder | page | assign | label | quiz | forum …
    module_name: str
    filename: str
    file_url: str | None = Field(default=None, description="URL do arquivo (sem token); None = conteúdo sintetizado")
    html: str | None = Field(default=None, description="Conteúdo HTML sintetizado (descrição + datas)")
    mimetype: str | None = None
    filesize: int | None = None
    time_modified: datetime | None = None
    due_at: datetime | None = None
    opened_at: datetime | None = Field(default=None, description='Abertura da atividade ("Aberto: …")')
    section_index: int | None = Field(default=None, description="Posição da seção na página do curso")
    position: int | None = Field(default=None, description="Ordem do módulo dentro da página do curso")
    view_url: str | None = None
    description_html: str | None = Field(default=None, description="Descrição do módulo (usada em links externos)")
    filename_known: bool = Field(
        default=True, description="False quando o nome/extensão real só é conhecido após o download (modo web)"
    )


class MoodleClient(Protocol):
    """Coleta de materiais. Clientes que também implementam ``AcademicSource`` alimentam o painel acadêmico."""

    def site_info(self) -> MoodleSite: ...

    def list_courses(self) -> list[MoodleCourse]: ...

    def iter_resources(self, course: MoodleCourse) -> Iterator[MoodleResource]: ...

    def download(self, resource: MoodleResource, dest: Path) -> Path:
        """Grava o recurso e devolve o caminho final (pode diferir de ``dest`` se o nome real vier do servidor)."""
        ...


class AcademicSource(Protocol):
    def grade_report_html(self, course_id: int) -> str:
        """HTML do relatório de notas do aluno (tabela ``user-grade``)."""
        ...

    def action_events(self, days_back: int, days_ahead: int) -> list[dict[str, object]]:
        """Eventos de ação da linha do tempo (pendências com prazo) — formato bruto do Moodle."""
        ...

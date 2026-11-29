"""Preferências editáveis pela UI, persistidas em ``app_settings`` e sobrepostas às Settings do .env."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from moodletracker.agent.llm import Effort
from moodletracker.agent.providers import PROVIDERS, get_provider
from moodletracker.config import Settings
from moodletracker.db.agent_repo import SettingsRepository
from moodletracker.errors import ConfigurationError
from moodletracker.logs import get_logger

log = get_logger(__name__)

AGENT_KEY = "agent"
OVERRIDES_KEY = "overrides"


class AgentConfig(BaseModel):
    provider: str | None = None
    model: str | None = None
    base_url: str | None = Field(default=None, max_length=300)
    max_tokens: int = Field(default=4096, ge=256, le=64_000)
    temperature: float | None = Field(default=None, ge=0, le=2)
    effort: Effort | None = "medium"
    use_academic: bool = True
    use_materials: bool = True
    materials_k: int = Field(default=6, ge=1, le=20)
    style: Literal["conciso", "equilibrado", "detalhado"] = "equilibrado"
    instructions: str = Field(default="", max_length=4_000)


# Campos das Settings que a UI pode alterar (com os limites já validados pela própria Settings).
EDITABLE: dict[str, str] = {
    "schedule_interval_seconds": "Intervalo de coleta automática (segundos)",
    "moodle_page_refresh_minutes": "Revalidar páginas sem data (minutos)",
    "moodle_external_refresh_hours": "Reexportar Google Slides/Docs (horas)",
    "academic_enabled": "Painel acadêmico",
    "passing_grade": "Média mínima para aprovação",
    "official_periods": "Notas oficiais por disciplina",
    "activities_weight": "Peso das atividades do Moodle na nota do período",
    "deadlines_days_back": "Prazos: dias para trás",
    "deadlines_days_ahead": "Prazos: dias para frente",
}


class PreferencesService:
    """Guarda a configuração do assistente e aplica overrides nas Settings em memória (mesmo objeto)."""

    def __init__(self, settings: Settings, repo: SettingsRepository) -> None:
        self.settings = settings
        self.repo = repo
        self.base = settings.model_copy()  # valores do .env/ambiente, para "restaurar padrão"

    # ------------------------------------------------------------------ assistente

    def agent(self) -> AgentConfig:
        raw = self.repo.get(AGENT_KEY)
        try:
            cfg = AgentConfig.model_validate(raw or {})
        except ValidationError:
            log.warning("prefs.agent_invalid_reset")
            cfg = AgentConfig()
        s = self.settings
        if not cfg.provider and s.llm_provider:
            cfg.provider = s.llm_provider
            cfg.model = cfg.model or s.llm_model or None
            cfg.base_url = cfg.base_url or s.llm_base_url or None
        return cfg

    def save_agent(self, cfg: AgentConfig) -> AgentConfig:
        if cfg.provider:
            try:
                get_provider(cfg.provider)
            except KeyError as exc:
                raise ConfigurationError(str(exc)) from exc
        self.repo.put(AGENT_KEY, cfg.model_dump(mode="json"))
        return cfg

    # ------------------------------------------------------------------ overrides gerais

    def overrides(self) -> dict[str, Any]:
        raw = self.repo.get(OVERRIDES_KEY)
        return {k: v for k, v in (raw or {}).items() if k in EDITABLE} if isinstance(raw, dict) else {}

    def _validated(self, overrides: dict[str, Any]) -> Settings:
        merged = {**self.base.model_dump(), **overrides}
        try:
            return Settings.model_validate(merged)
        except ValidationError as exc:
            first = exc.errors()[0]
            field = ".".join(str(p) for p in first["loc"])
            raise ConfigurationError(f"{EDITABLE.get(field, field)}: {first['msg']}") from exc

    def apply(self) -> None:
        """Aplica os overrides salvos (na inicialização). Overrides inválidos são ignorados com aviso."""
        try:
            self._assign(self._validated(self.overrides()))
        except ConfigurationError as exc:
            log.warning("prefs.overrides_ignored", error=str(exc))

    def save_overrides(self, values: dict[str, Any]) -> dict[str, Any]:
        unknown = set(values) - set(EDITABLE)
        if unknown:
            raise ConfigurationError(f"Campos não editáveis: {', '.join(sorted(unknown))}")
        current = {**self.overrides(), **values}
        # Valor igual ao do .env deixa de ser override (assim "restaurar padrão" volta a seguir o .env).
        current = {k: v for k, v in current.items() if v is not None and v != getattr(self.base, k)}
        validated = self._validated(current)
        self.repo.put(OVERRIDES_KEY, current)
        self._assign(validated)
        return current

    def _assign(self, validated: Settings) -> None:
        for key in EDITABLE:
            setattr(self.settings, key, getattr(validated, key))

    def snapshot(self) -> dict[str, Any]:
        overrides = self.overrides()
        return {
            "fields": [
                {
                    "key": key,
                    "label": label,
                    "value": getattr(self.settings, key),
                    "default": getattr(self.base, key),
                    "overridden": key in overrides,
                }
                for key, label in EDITABLE.items()
            ]
        }


def default_provider() -> str:
    return PROVIDERS[0].id

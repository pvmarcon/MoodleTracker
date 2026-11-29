"""Configuração centralizada (Pydantic Settings).

Todas as variáveis usam o prefixo ``MT_`` e podem vir do ambiente ou de um ``.env``.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class CollectorAdapter(StrEnum):
    LOCAL_FOLDER = "local_folder"
    MOODLE = "moodle"


class MoodleMode(StrEnum):
    AUTO = "auto"  # tenta Web Services (token do app) e cai para o modo web se a instituição bloquear
    WEBSERVICE = "webservice"
    WEB = "web"  # login pelo formulário + leitura das páginas


class EmbeddingProvider(StrEnum):
    NONE = "none"
    OPENAI = "openai"  # qualquer API compatível com /v1/embeddings (OpenAI, Ollama, LM Studio, vLLM…)


class LogFormat(StrEnum):
    CONSOLE = "console"
    JSON = "json"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MT_", env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Banco -----------------------------------------------------------------
    database_url: str = "postgresql+psycopg://moodletracker:moodletracker@127.0.0.1:5433/moodletracker"
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_connect_timeout_s: int = Field(default=10, ge=1, le=300)

    # --- Coleta ----------------------------------------------------------------
    collector_adapter: CollectorAdapter = CollectorAdapter.LOCAL_FOLDER
    inbox_dir: Path = Path("data/inbox")
    # NoDecode: aceita "pdf,pptx,html" no .env (sem exigir JSON); o validador abaixo normaliza.
    supported_extensions: Annotated[tuple[str, ...], NoDecode] = (".pdf", ".pptx", ".html", ".htm")
    max_file_mb: float = Field(default=100, gt=0)

    # --- Second Brain ----------------------------------------------------------
    brain_dir: Path = Path("data/brain")
    partition_max_chars: int = Field(default=12_000, ge=1_000, description="Tamanho máximo de uma partição .md")

    # --- Chunking / embeddings -------------------------------------------------
    chunk_size: int = Field(default=1_200, ge=200)
    chunk_overlap: int = Field(default=150, ge=0)
    embedding_provider: EmbeddingProvider = EmbeddingProvider.NONE
    embedding_base_url: str = "http://localhost:11434/v1"
    embedding_api_key: SecretStr = SecretStr("")
    embedding_model: str = "nomic-embed-text"
    embedding_dim: int = Field(default=768, ge=8, le=16_000)
    embedding_batch_size: int = Field(default=32, ge=1, le=2_048)
    embedding_timeout_s: float = Field(default=60, gt=0)

    # --- Assistente (LLM) ---------------------------------------------------------
    # Provedor/modelo também podem ser escolhidos na UI (Configurações → Assistente), que tem prioridade.
    llm_provider: str = Field(default="", description="anthropic, openai, gemini, deepseek, ollama… (vazio = UI)")
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""
    llm_timeout_s: float = Field(default=180, gt=0)
    secrets_file: Path = Field(
        default=Path("data/secrets.json"), description="Chaves de API salvas pela UI (arquivo local, permissão 600)"
    )
    allow_remote_admin: bool = Field(
        default=False, description="Permite alterar configurações/chaves a partir de outro computador da rede"
    )

    # --- Moodle (Web Services / token do app móvel) ----------------------------
    moodle_base_url: str | None = None
    moodle_username: str | None = None
    moodle_password: SecretStr | None = None
    moodle_token: SecretStr | None = Field(
        default=None, description="Opcional: token já emitido (dispensa usuário/senha)"
    )
    moodle_mode: MoodleMode = MoodleMode.AUTO
    moodle_service: str = "moodle_mobile_app"
    moodle_cache_dir: Path = Path("data/cache/moodle")
    moodle_course_ids: Annotated[tuple[int, ...], NoDecode] = Field(
        default=(), description="Vazio = todas as disciplinas matriculadas"
    )
    moodle_timeout_s: float = Field(default=60, gt=0)
    moodle_request_delay_ms: int = Field(
        default=150, ge=0, description="Pausa entre requisições (gentileza com o servidor)"
    )
    moodle_page_refresh_minutes: float = Field(
        default=15, ge=0, description="Revalidação de páginas/arquivos sem data de modificação (modo web)"
    )
    moodle_external_refresh_hours: float = Field(
        default=6, ge=0, description="Intervalo mínimo para reexportar links externos (Google Slides/Docs/Drive)"
    )

    # --- Painel acadêmico (notas, média, prazos) ---------------------------------
    academic_enabled: bool = True
    passing_grade: float = Field(default=7.0, gt=0, description="Média final mínima para aprovação (na escala abaixo)")
    official_periods: int = Field(default=2, ge=1, le=6, description="Notas oficiais por disciplina (P1, P2…)")
    activities_weight: float = Field(
        default=0.3,
        ge=0,
        lt=1,
        description="Peso presumido das atividades do Moodle em cada nota de período (estimativa)",
    )
    grade_scale: float = Field(default=10.0, gt=0, description="Escala da média (ex.: 10 ou 100)")
    deadlines_days_back: int = Field(default=14, ge=0, le=365)
    deadlines_days_ahead: int = Field(default=180, ge=1, le=730)

    # --- Agendamento -----------------------------------------------------------
    scheduler_enabled: bool = True
    schedule_interval_seconds: int = Field(default=300, ge=10)

    # --- API / Web -------------------------------------------------------------
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65_535)

    # --- Logs ------------------------------------------------------------------
    log_level: str = "INFO"
    log_format: LogFormat = LogFormat.CONSOLE

    @field_validator("supported_extensions", mode="before")
    @classmethod
    def _split_extensions(cls, v: object) -> object:
        items = v.split(",") if isinstance(v, str) else v
        if isinstance(items, list | tuple):
            return tuple(f".{str(e).strip().lstrip('.').lower()}" for e in items if str(e).strip())
        return v

    @field_validator("moodle_course_ids", mode="before")
    @classmethod
    def _split_ids(cls, v: object) -> object:
        if isinstance(v, str):
            return tuple(int(x) for x in v.replace(";", ",").split(",") if x.strip())
        if isinstance(v, int):
            return (v,)
        return v

    @field_validator("moodle_base_url")
    @classmethod
    def _strip_url(cls, v: str | None) -> str | None:
        return v.rstrip("/") if v else v

    @field_validator("log_level")
    @classmethod
    def _upper_level(cls, v: str) -> str:
        level = v.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"log_level inválido: {v}")
        return level

    @model_validator(mode="after")
    def _check_consistency(self) -> Settings:
        if self.chunk_overlap >= self.chunk_size:
            raise ValueError("chunk_overlap deve ser menor que chunk_size")
        if self.collector_adapter is CollectorAdapter.MOODLE:
            if not self.moodle_base_url:
                raise ValueError("collector_adapter=moodle exige MT_MOODLE_BASE_URL")
            if self.moodle_mode is MoodleMode.WEB and not (self.moodle_username and self.moodle_password):
                raise ValueError("MT_MOODLE_MODE=web exige MT_MOODLE_USERNAME + MT_MOODLE_PASSWORD")
            if not self.moodle_token and not (self.moodle_username and self.moodle_password):
                raise ValueError(
                    "collector_adapter=moodle exige MT_MOODLE_TOKEN ou MT_MOODLE_USERNAME + MT_MOODLE_PASSWORD"
                )
        return self

    @property
    def max_file_bytes(self) -> int:
        return int(self.max_file_mb * 1024 * 1024)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

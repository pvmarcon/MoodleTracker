"""Chaves de API dos provedores, guardadas num arquivo local (fora do banco e do git).

Ordem de resolução: chave salva pela UI → variáveis de ambiente do provedor (ex.: ANTHROPIC_API_KEY)
→ ``MT_LLM_API_KEY`` quando ``MT_LLM_PROVIDER`` aponta para o mesmo provedor.
A API nunca devolve a chave: só a origem e os 4 últimos caracteres.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
from pathlib import Path

from pydantic import BaseModel

from moodletracker.agent.providers import ProviderSpec
from moodletracker.config import Settings


class KeyStatus(BaseModel):
    configured: bool
    source: str | None = None  # "local" | nome da variável de ambiente
    hint: str | None = None  # "…abcd"


class SecretStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _read(self) -> dict[str, dict[str, str]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}
        providers = data.get("providers", {}) if isinstance(data, dict) else {}
        return {k: v for k, v in providers.items() if isinstance(v, dict)}

    def _write(self, providers: dict[str, dict[str, str]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"providers": providers}, fh, indent=2)
        os.replace(tmp, self.path)
        with contextlib.suppress(OSError):  # Windows: permissões POSIX não se aplicam
            os.chmod(self.path, 0o600)

    def get(self, provider_id: str) -> str | None:
        return self._read().get(provider_id, {}).get("api_key") or None

    def set(self, provider_id: str, api_key: str) -> None:
        with self._lock:
            data = self._read()
            data.setdefault(provider_id, {})["api_key"] = api_key.strip()
            self._write(data)

    def delete(self, provider_id: str) -> None:
        with self._lock:
            data = self._read()
            if data.pop(provider_id, None) is not None:
                self._write(data)


def resolve_key(spec: ProviderSpec, store: SecretStore, settings: Settings) -> tuple[str | None, str | None]:
    """(chave, origem)."""
    if key := store.get(spec.id):
        return key, "local"
    for var in spec.env_keys:
        if key := os.environ.get(var, "").strip():
            return key, var
    legacy = settings.llm_api_key.get_secret_value().strip()
    if legacy and settings.llm_provider == spec.id:
        return legacy, "MT_LLM_API_KEY"
    return None, None


def key_status(spec: ProviderSpec, store: SecretStore, settings: Settings) -> KeyStatus:
    key, source = resolve_key(spec, store, settings)
    if not key:
        return KeyStatus(configured=not spec.key_required)
    return KeyStatus(configured=True, source=source, hint=f"…{key[-4:]}" if len(key) >= 8 else "…")

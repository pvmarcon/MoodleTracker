"""Clientes de chat com streaming: Claude (SDK oficial da Anthropic) e APIs compatíveis com OpenAI (httpx).

Ambos expõem a mesma interface: ``stream(system, messages)`` produz fragmentos de texto e, ao final,
``ChatClient.result`` traz modelo efetivo, uso de tokens e motivo de parada.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import anthropic
import httpx

from moodletracker.agent.providers import Protocol as Wire
from moodletracker.agent.providers import ProviderSpec

Role = Literal["user", "assistant"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str


@dataclass
class ChatResult:
    model: str
    stop_reason: str | None = None
    usage: dict[str, int] = field(default_factory=dict)
    note: str | None = None  # ex.: resposta atendida por modelo de fallback


@dataclass(frozen=True)
class ChatOptions:
    max_tokens: int = 4096
    temperature: float | None = None
    effort: Effort | None = None
    timeout_s: float = 120


class LLMError(Exception):
    """Falha do provedor com mensagem pronta para a UI."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _friendly(status: int | None, detail: str, provider: str) -> str:
    detail = detail.strip()[:300]
    match status:
        case 401:
            return f"{provider}: chave de API inválida ou expirada."
        case 403:
            return f"{provider}: a chave não tem permissão para este modelo ou recurso. {detail}".strip()
        case 402:
            return f"{provider}: saldo/créditos insuficientes na conta. {detail}".strip()
        case 404:
            return f"{provider}: modelo ou endpoint não encontrado. {detail}".strip()
        case 429:
            return f"{provider}: limite de uso atingido (rate limit). Tente novamente em instantes."
        case int() if status >= 500:
            return f"{provider}: o serviço está instável no momento ({status}). Tente novamente."
        case _:
            return f"{provider}: {detail or 'erro desconhecido'}"


class ChatClient(Protocol):
    model: str
    result: ChatResult

    def stream(self, system: str, messages: list[ChatMessage]) -> Iterator[str]: ...

    def list_models(self) -> list[str]: ...


# ---------------------------------------------------------------------------------------------- Claude

# Modelos que aceitam o fallback de recusa no servidor (server-side fallbacks).
_FALLBACK_MODELS = re.compile(r"^claude-(fable-5-[12]|opus-5(-5)?|sonnet-5-5)$")
# Modelos que aceitam output_config.effort.
_EFFORT_MODELS = re.compile(r"^claude-(fable|mythos|opus-[45]|sonnet-(4-6|5)|haiku-5)")
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicChat:
    def __init__(self, spec: ProviderSpec, api_key: str, model: str, options: ChatOptions, base_url: str | None = None):
        self.spec = spec
        self.model = model
        self.options = options
        self.result = ChatResult(model=model)
        self._client = anthropic.Anthropic(
            api_key=api_key, base_url=base_url or None, timeout=options.timeout_s, max_retries=2
        )

    def _params(self, system: str, messages: list[ChatMessage]) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.options.max_tokens,
            "system": system,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "cache_control": {"type": "ephemeral"},  # reaproveita o prefixo (sistema + histórico) entre turnos
        }
        if self.options.effort and _EFFORT_MODELS.match(self.model):
            params["output_config"] = {"effort": self.options.effort}
        if _FALLBACK_MODELS.match(self.model):
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        # Modelos Claude atuais rejeitam temperature/top_p: a profundidade é controlada pelo effort.
        return params

    def stream(self, system: str, messages: list[ChatMessage]) -> Iterator[str]:
        label = self.spec.label
        try:
            with self._client.beta.messages.stream(**self._params(system, messages)) as stream:
                yield from stream.text_stream
                final = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise LLMError(_friendly(401, exc.message, label), 401) from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(_friendly(exc.status_code, exc.message, label), exc.status_code) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"{label}: sem conexão com a API ({exc.__class__.__name__}).") from exc
        usage = final.usage
        self.result = ChatResult(
            model=final.model,
            stop_reason=final.stop_reason,
            usage={
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "cache_read_input_tokens": usage.cache_read_input_tokens or 0,
            },
        )
        if final.model != self.model:
            self.result.note = f"Respondido por {final.model} (fallback automático)"
        if final.stop_reason == "refusal":
            raise LLMError(f"{label}: o modelo recusou responder a esta mensagem.")
        if final.stop_reason == "max_tokens":
            self.result.note = "Resposta cortada no limite de tokens (aumente em Configurações)."

    def list_models(self) -> list[str]:
        try:
            return [m.id for m in self._client.models.list(limit=100)]
        except anthropic.APIStatusError as exc:
            raise LLMError(_friendly(exc.status_code, exc.message, self.spec.label), exc.status_code) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"{self.spec.label}: sem conexão com a API.") from exc


# ---------------------------------------------------------------------------------- compatível com OpenAI


def _error_detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:300]
    if isinstance(body, list) and body:
        body = body[0]
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict):
            return str(err.get("message") or err.get("msg") or err)
        return str(err)
    return str(body)


class OpenAICompatChat:
    def __init__(
        self,
        spec: ProviderSpec,
        api_key: str | None,
        model: str,
        options: ChatOptions,
        base_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.spec = spec
        self.model = model
        self.options = options
        self.result = ChatResult(model=model)
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if spec.id == "openrouter":
            headers["X-Title"] = "MoodleTracker"
        self._client = httpx.Client(
            base_url=(base_url or spec.base_url).rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(options.timeout_s, connect=10),
            transport=transport,
        )

    def _body(self, system: str, messages: list[ChatMessage]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}]
            + [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            self.spec.max_tokens_field: self.options.max_tokens,
        }
        if self.options.temperature is not None:
            body["temperature"] = self.options.temperature
        if self.spec.stream_usage:
            body["stream_options"] = {"include_usage": True}
        return body

    def _raise(self, status: int | None, detail: str) -> None:
        raise LLMError(_friendly(status, detail, self.spec.label), status)

    def stream(self, system: str, messages: list[ChatMessage]) -> Iterator[str]:
        try:
            with self._client.stream("POST", "/chat/completions", json=self._body(system, messages)) as resp:
                if resp.status_code >= 400:
                    resp.read()
                    self._raise(resp.status_code, _error_detail(resp))
                yield from self._events(resp)
        except httpx.TimeoutException as exc:
            raise LLMError(f"{self.spec.label}: a API demorou demais para responder.") from exc
        except httpx.HTTPError as exc:
            hint = " O Ollama está rodando?" if self.spec.id == "ollama" else ""
            raise LLMError(f"{self.spec.label}: sem conexão com {self._client.base_url}.{hint}") from exc

    def _events(self, resp: httpx.Response) -> Iterator[str]:
        for line in resp.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if "error" in chunk:
                self._raise(None, _error_detail(httpx.Response(500, json=chunk)))
            if chunk.get("model"):
                self.result.model = chunk["model"]
            if chunk.get("usage"):
                u = chunk["usage"]
                self.result.usage = {
                    "input_tokens": int(u.get("prompt_tokens") or 0),
                    "output_tokens": int(u.get("completion_tokens") or 0),
                }
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    yield delta["content"]
                if choice.get("finish_reason"):
                    self.result.stop_reason = choice["finish_reason"]
        if self.result.stop_reason == "length":
            self.result.note = "Resposta cortada no limite de tokens (aumente em Configurações)."

    def list_models(self) -> list[str]:
        try:
            resp = self._client.get("/models")
        except httpx.HTTPError as exc:
            raise LLMError(f"{self.spec.label}: sem conexão com {self._client.base_url}.") from exc
        if resp.status_code >= 400:
            self._raise(resp.status_code, _error_detail(resp))
        data: Any = resp.json()
        items: list[Any] = (data.get("data") or data.get("models") or []) if isinstance(data, dict) else data
        ids = [str(m.get("id") or m.get("name")) for m in items if isinstance(m, dict)]
        return sorted({i.removeprefix("models/") for i in ids if i and i != "None"})


def build_client(
    spec: ProviderSpec, api_key: str | None, model: str, options: ChatOptions, base_url: str | None = None
) -> ChatClient:
    if spec.key_required and not api_key:
        raise LLMError(f"Configure a chave de API do {spec.label} em Configurações → Assistente.")
    if spec.protocol is Wire.ANTHROPIC:
        return AnthropicChat(spec, api_key or "", model, options, base_url)
    return OpenAICompatChat(spec, api_key, model, options, base_url)

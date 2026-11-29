"""Catálogo de provedores de LLM suportados pelo assistente.

Dois protocolos cobrem todos:
* ``anthropic`` — API Messages da Anthropic (Claude), via SDK oficial.
* ``openai`` — ``/chat/completions`` compatível com OpenAI (OpenAI, Gemini, DeepSeek, Kimi, Qwen, Grok,
  OpenRouter, Mistral, Groq, GLM, Ollama e qualquer endpoint compatível).

Os modelos listados são sugestões iniciais; a UI consulta a lista ao vivo do provedor (``/models``).
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel


class Protocol(StrEnum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"


class ProviderSpec(BaseModel):
    id: str
    label: str
    vendor: str
    protocol: Protocol
    base_url: str
    env_keys: tuple[str, ...] = ()
    key_required: bool = True
    default_model: str
    models: tuple[str, ...]
    icon: str  # arquivo em /static/providers
    mono: bool = False  # ícone monocromático (pinta com a cor do texto)
    key_url: str | None = None
    stream_usage: bool = False  # aceita stream_options.include_usage
    max_tokens_field: str = "max_tokens"
    note: str | None = None


PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id="anthropic",
        label="Claude",
        vendor="Anthropic",
        protocol=Protocol.ANTHROPIC,
        base_url="https://api.anthropic.com",
        env_keys=("ANTHROPIC_API_KEY",),
        default_model="claude-opus-5-5",
        models=("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"),
        icon="claude-color.svg",
        key_url="https://console.anthropic.com/settings/keys",
    ),
    ProviderSpec(
        id="openai",
        label="ChatGPT",
        vendor="OpenAI",
        protocol=Protocol.OPENAI,
        base_url="https://api.openai.com/v1",
        env_keys=("OPENAI_API_KEY",),
        default_model="gpt-5",
        models=("gpt-5", "gpt-5-mini", "gpt-4.1"),
        icon="openai.svg",
        mono=True,
        key_url="https://platform.openai.com/api-keys",
        stream_usage=True,
        max_tokens_field="max_completion_tokens",
    ),
    ProviderSpec(
        id="gemini",
        label="Gemini",
        vendor="Google",
        protocol=Protocol.OPENAI,
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        env_keys=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        default_model="gemini-2.5-flash",
        models=("gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.5-flash-lite"),
        icon="gemini-color.svg",
        key_url="https://aistudio.google.com/apikey",
        stream_usage=True,
    ),
    ProviderSpec(
        id="deepseek",
        label="DeepSeek",
        vendor="DeepSeek",
        protocol=Protocol.OPENAI,
        base_url="https://api.deepseek.com/v1",
        env_keys=("DEEPSEEK_API_KEY",),
        default_model="deepseek-chat",
        models=("deepseek-chat", "deepseek-reasoner"),
        icon="deepseek-color.svg",
        key_url="https://platform.deepseek.com/api_keys",
        stream_usage=True,
    ),
    ProviderSpec(
        id="moonshot",
        label="Kimi",
        vendor="Moonshot AI",
        protocol=Protocol.OPENAI,
        base_url="https://api.moonshot.ai/v1",
        env_keys=("MOONSHOT_API_KEY", "KIMI_API_KEY"),
        default_model="kimi-k2-turbo-preview",
        models=("kimi-k2-turbo-preview", "kimi-k2-0905-preview", "kimi-latest"),
        icon="kimi-color.svg",
        key_url="https://platform.moonshot.ai/console/api-keys",
    ),
    ProviderSpec(
        id="qwen",
        label="Qwen",
        vendor="Alibaba Cloud",
        protocol=Protocol.OPENAI,
        base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        env_keys=("DASHSCOPE_API_KEY",),
        default_model="qwen-plus",
        models=("qwen-max", "qwen-plus", "qwen-turbo", "qwen3-coder-plus"),
        icon="qwen-color.svg",
        key_url="https://modelstudio.console.alibabacloud.com/",
        stream_usage=True,
    ),
    ProviderSpec(
        id="xai",
        label="Grok",
        vendor="xAI",
        protocol=Protocol.OPENAI,
        base_url="https://api.x.ai/v1",
        env_keys=("XAI_API_KEY",),
        default_model="grok-4",
        models=("grok-4", "grok-3-mini"),
        icon="grok.svg",
        mono=True,
        key_url="https://console.x.ai/",
        stream_usage=True,
    ),
    ProviderSpec(
        id="openrouter",
        label="OpenRouter",
        vendor="OpenRouter",
        protocol=Protocol.OPENAI,
        base_url="https://openrouter.ai/api/v1",
        env_keys=("OPENROUTER_API_KEY",),
        default_model="openrouter/auto",
        models=("openrouter/auto",),
        icon="openrouter-color.svg",
        key_url="https://openrouter.ai/keys",
        stream_usage=True,
        note="Uma chave dá acesso a centenas de modelos de vários fornecedores.",
    ),
    ProviderSpec(
        id="mistral",
        label="Mistral",
        vendor="Mistral AI",
        protocol=Protocol.OPENAI,
        base_url="https://api.mistral.ai/v1",
        env_keys=("MISTRAL_API_KEY",),
        default_model="mistral-large-latest",
        models=("mistral-large-latest", "mistral-medium-latest", "mistral-small-latest"),
        icon="mistral-color.svg",
        key_url="https://console.mistral.ai/api-keys",
    ),
    ProviderSpec(
        id="groq",
        label="Groq",
        vendor="Groq",
        protocol=Protocol.OPENAI,
        base_url="https://api.groq.com/openai/v1",
        env_keys=("GROQ_API_KEY",),
        default_model="llama-3.3-70b-versatile",
        models=("llama-3.3-70b-versatile", "openai/gpt-oss-120b"),
        icon="groq.svg",
        mono=True,
        key_url="https://console.groq.com/keys",
        stream_usage=True,
    ),
    ProviderSpec(
        id="zhipu",
        label="GLM",
        vendor="Z.ai",
        protocol=Protocol.OPENAI,
        base_url="https://api.z.ai/api/paas/v4",
        env_keys=("ZAI_API_KEY", "ZHIPUAI_API_KEY"),
        default_model="glm-4.6",
        models=("glm-4.6", "glm-4.5-air"),
        icon="zhipu-color.svg",
        key_url="https://z.ai/manage-apikey/apikey-list",
    ),
    ProviderSpec(
        id="ollama",
        label="Ollama",
        vendor="Local",
        protocol=Protocol.OPENAI,
        base_url="http://localhost:11434/v1",
        key_required=False,
        default_model="llama3.1",
        models=("llama3.1", "qwen2.5", "gemma3"),
        icon="ollama.svg",
        mono=True,
        note="Modelos rodando no seu computador: sem chave e sem custo.",
    ),
    ProviderSpec(
        id="custom",
        label="Compatível OpenAI",
        vendor="Personalizado",
        protocol=Protocol.OPENAI,
        base_url="http://localhost:8080/v1",
        key_required=False,
        default_model="",
        models=(),
        icon="",
        note="Qualquer servidor com /v1/chat/completions (LM Studio, vLLM, Together, Fireworks…).",
    ),
)

_BY_ID = {p.id: p for p in PROVIDERS}


def get_provider(provider_id: str) -> ProviderSpec:
    try:
        return _BY_ID[provider_id]
    except KeyError:
        raise KeyError(f"Provedor desconhecido: {provider_id}") from None


def model_label(model: str) -> str:
    """Nome amigável: ``claude-opus-5-5`` → ``Opus 5.5``; demais modelos ficam como estão."""
    parts = model.split("-")
    if len(parts) >= 3 and parts[0] == "claude" and all(p.isdigit() for p in parts[2:]):
        return f"{parts[1].capitalize()} {'.'.join(parts[2:])}"
    return model

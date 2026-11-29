from __future__ import annotations

import json
import os
import stat
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from moodletracker.agent.llm import (
    FALLBACK_BETA,
    AnthropicChat,
    ChatMessage,
    ChatOptions,
    ChatResult,
    LLMError,
    OpenAICompatChat,
    build_client,
)
from moodletracker.agent.providers import PROVIDERS, get_provider, model_label
from moodletracker.agent.secrets import SecretStore, key_status, resolve_key
from moodletracker.api.app import create_app
from moodletracker.container import build_container
from moodletracker.domain.models import RunTrigger

# ---------------------------------------------------------------------------------------------- unidade


def _sse(*chunks: dict[str, object]) -> bytes:
    return b"".join(f"data: {json.dumps(c)}\n\n".encode() for c in chunks) + b"data: [DONE]\n\n"


def _openai(handler, provider: str = "deepseek", **opts: object) -> OpenAICompatChat:  # type: ignore[no-untyped-def]
    spec = get_provider(provider)
    mock = httpx.MockTransport(handler)
    return OpenAICompatChat(spec, "sk-test-123456", "modelo-x", ChatOptions(**opts), transport=mock)


def test_openai_compatible_stream_collects_text_usage_and_model() -> None:
    seen: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["auth"] = req.headers["authorization"]
        seen["body"] = json.loads(req.content)
        body = _sse(
            {"model": "deepseek-chat-v9", "choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": "Olá"}}]},
            {"choices": [{"delta": {"content": ", mundo"}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 3}},
        )
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    chat = _openai(handler, max_tokens=900)
    text = "".join(chat.stream("sistema", [ChatMessage("user", "oi")]))
    assert text == "Olá, mundo"
    assert chat.result.model == "deepseek-chat-v9" and chat.result.stop_reason == "stop"
    assert chat.result.usage == {"input_tokens": 12, "output_tokens": 3}
    body = seen["body"]
    assert isinstance(body, dict)
    assert seen["auth"] == "Bearer sk-test-123456"
    assert body["messages"][0] == {"role": "system", "content": "sistema"}
    assert body["max_tokens"] == 900 and body["stream"] is True and "temperature" not in body
    assert body["stream_options"] == {"include_usage": True}


def test_openai_uses_max_completion_tokens_and_temperature_only_when_set() -> None:
    bodies: list[dict[str, object]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return httpx.Response(200, content=_sse({"choices": [{"delta": {"content": "ok"}}]}))

    "".join(_openai(handler, provider="openai", temperature=0.3).stream("s", [ChatMessage("user", "x")]))
    assert bodies[0]["max_completion_tokens"] == 4096 and bodies[0]["temperature"] == 0.3
    assert "max_tokens" not in bodies[0]


@pytest.mark.parametrize(
    ("status", "fragment"),
    [(401, "chave de API inválida"), (402, "saldo"), (404, "modelo ou endpoint"), (429, "rate limit")],
)
def test_openai_errors_become_friendly_messages(status: int, fragment: str) -> None:
    chat = _openai(lambda _req: httpx.Response(status, json={"error": {"message": "detalhe"}}))
    with pytest.raises(LLMError) as exc:
        "".join(chat.stream("s", [ChatMessage("user", "x")]))
    assert fragment in str(exc.value) and exc.value.status == status


def test_openai_list_models_strips_prefixes() -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "models/gemini-x"}, {"id": "b"}, {"id": "b"}]})

    assert _openai(handler, provider="gemini").list_models() == ["b", "gemini-x"]


def test_anthropic_params_use_effort_fallbacks_and_no_temperature() -> None:
    spec = get_provider("anthropic")
    chat = AnthropicChat(spec, "sk-ant-test", "claude-opus-5-5", ChatOptions(temperature=0.5, effort="high"))
    p = chat._params("sys", [ChatMessage("user", "oi")])
    assert p["model"] == "claude-opus-5-5" and p["system"] == "sys"
    assert p["output_config"] == {"effort": "high"}
    assert p["betas"] == [FALLBACK_BETA] and p["fallbacks"] == "default"
    assert "temperature" not in p and "thinking" not in p
    old = AnthropicChat(spec, "k", "claude-haiku-4-5", ChatOptions(effort="high"))._params("s", [])
    assert "output_config" not in old and "fallbacks" not in old


def test_build_client_requires_key_except_local_providers() -> None:
    with pytest.raises(LLMError, match="chave de API do Claude"):
        build_client(get_provider("anthropic"), None, "claude-opus-5-5", ChatOptions())
    assert isinstance(build_client(get_provider("ollama"), None, "llama3.1", ChatOptions()), OpenAICompatChat)


def test_catalog_and_labels() -> None:
    ids = {p.id for p in PROVIDERS}
    assert {"anthropic", "openai", "gemini", "deepseek", "moonshot", "qwen", "xai", "ollama"} <= ids
    static = Path(__file__).resolve().parents[1] / "src/moodletracker/web/static/providers"
    assert all((static / p.icon).is_file() for p in PROVIDERS if p.icon)
    assert model_label("claude-opus-5-5") == "Opus 5.5" and model_label("gpt-5") == "gpt-5"


def test_secret_store_roundtrip_and_resolution_order(tmp_path: Path, make_settings, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    store = SecretStore(tmp_path / "s" / "secrets.json")
    spec = get_provider("anthropic")
    settings = make_settings(llm_provider="anthropic", llm_api_key="sk-legacy-0000")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert resolve_key(spec, store, settings) == ("sk-legacy-0000", "MT_LLM_API_KEY")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-env-1111")
    assert resolve_key(spec, store, settings) == ("sk-env-1111", "ANTHROPIC_API_KEY")
    store.set("anthropic", "  sk-local-abcd  ")
    assert resolve_key(spec, store, settings) == ("sk-local-abcd", "local")
    status = key_status(spec, store, settings)
    assert status.configured and status.source == "local" and status.hint == "…abcd"
    if os.name == "posix":
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert "sk-local-abcd" not in status.model_dump_json()
    store.delete("anthropic")
    assert store.get("anthropic") is None


# ---------------------------------------------------------------------------------------------- banco + API


class FakeChat:
    def __init__(self, reply: list[str], fail: str | None = None) -> None:
        self.model = "fake-1"
        self.result = ChatResult(model="fake-1")
        self.reply = reply
        self.fail = fail
        self.calls: list[tuple[str, list[ChatMessage]]] = []

    def stream(self, system: str, messages: list[ChatMessage]) -> Iterator[str]:
        self.calls.append((system, messages))
        yield from self.reply
        if self.fail:
            raise LLMError(self.fail)
        self.result.usage = {"input_tokens": 10, "output_tokens": 2}

    def list_models(self) -> list[str]:
        return ["fake-1", "fake-2"]


@pytest.fixture
def app_client(clean_db: str, inbox: Path, make_settings, tmp_path: Path, monkeypatch):  # type: ignore[no-untyped-def]
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    settings = make_settings(database_url=clean_db, secrets_file=tmp_path / "secrets.json")
    container = build_container(settings)
    container.pipeline().run(RunTrigger.CLI)
    app = create_app(settings, container=container, start_scheduler=False)
    with TestClient(app) as c:
        yield c, app
    container.close()


def _events(resp: httpx.Response) -> list[dict[str, object]]:
    return [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]


@pytest.mark.db
def test_agent_config_keys_and_chat_flow(app_client) -> None:  # type: ignore[no-untyped-def]
    client, app = app_client
    assert client.get("/api/agent/status").json()["ready"] is False

    status = client.put("/api/agent/config", json={"provider": "deepseek", "style": "conciso"}).json()
    assert status["ready"] is False and "chave" in status["reason"] and status["model"] == "deepseek-chat"
    assert client.put("/api/agent/keys/deepseek", json={"api_key": "sk-deep-98765"}).json()["ready"] is True
    providers = {p["id"]: p for p in client.get("/api/agent/providers").json()}
    assert providers["deepseek"]["key"] == {"configured": True, "source": "local", "hint": "…8765"}
    assert "sk-deep-98765" not in client.get("/api/agent/providers").text
    assert client.put("/api/agent/keys/nope", json={"api_key": "x" * 10}).status_code == 404

    fake = FakeChat(["A normalização ", "evita redundância [1]."])
    app.state.agent.client = lambda cfg, max_tokens=None: fake
    resp = client.post("/api/agent/chat", json={"message": "O que é normalização?"})
    events = _events(resp)
    assert [e["type"] for e in events] == ["meta", "delta", "delta", "done"]
    meta = events[0]
    assert meta["provider"] == "deepseek" and meta["sources"], "a busca por texto deve achar trechos"
    system, turns = fake.calls[0]
    assert "curta e direta" in system and "<materiais>" in turns[-1].content
    assert turns[-1].content.rstrip().endswith("O que é normalização?")

    conv_id = meta["conversation_id"]
    conv = client.get(f"/api/agent/conversations/{conv_id}").json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    assert conv["messages"][1]["content"] == "A normalização evita redundância [1]."
    assert conv["messages"][1]["sources"] and conv["messages"][1]["usage"]["output_tokens"] == 2
    # Continuação: o histórico vai junto, sem os materiais da pergunta anterior.
    client.post("/api/agent/chat", json={"message": "E índices?", "conversation_id": conv_id})
    _, turns2 = fake.calls[1]
    assert [t.role for t in turns2] == ["user", "assistant", "user"] and turns2[0].content == "O que é normalização?"

    broken = FakeChat(["parcial"], fail="DeepSeek: limite de uso atingido")
    app.state.agent.client = lambda cfg, max_tokens=None: broken
    err = _events(client.post("/api/agent/chat", json={"message": "oi", "conversation_id": conv_id}))
    assert err[-1]["type"] == "error" and "limite" in err[-1]["message"]
    last = client.get(f"/api/agent/conversations/{conv_id}").json()["messages"][-1]
    assert last["error"] and last["content"] == "parcial"

    assert client.get("/api/agent/conversations").json()[0]["id"] == conv_id
    assert client.delete(f"/api/agent/conversations/{conv_id}").status_code == 204
    assert client.get(f"/api/agent/conversations/{conv_id}").status_code == 404


@pytest.mark.db
def test_settings_overrides_are_validated_and_applied(app_client) -> None:  # type: ignore[no-untyped-def]
    client, app = app_client
    settings = app.state.container.settings
    snap = client.get("/api/settings").json()
    fields = {f["key"]: f for f in snap["fields"]}
    assert fields["passing_grade"]["value"] == 7.0 and not fields["passing_grade"]["overridden"]

    r = client.put("/api/settings", json={"values": {"passing_grade": 6, "official_periods": 3}})
    assert r.status_code == 200
    assert settings.passing_grade == 6 and settings.official_periods == 3
    assert client.get("/api/academic").json()["official_periods"] == 3

    bad = client.put("/api/settings", json={"values": {"activities_weight": 2}})
    assert bad.status_code == 422 and "Peso das atividades" in bad.json()["detail"]
    assert client.put("/api/settings", json={"values": {"database_url": "x"}}).status_code == 422
    # Voltar ao valor do .env remove o override.
    client.put("/api/settings", json={"values": {"passing_grade": 7.0}})
    fields = {f["key"]: f for f in client.get("/api/settings").json()["fields"]}
    assert settings.passing_grade == 7.0 and not fields["passing_grade"]["overridden"]
    assert fields["official_periods"]["overridden"]


@pytest.mark.db
def test_text_search_finds_chunks_without_embeddings(app_client) -> None:  # type: ignore[no-untyped-def]
    _, app = app_client
    repo = app.state.container.repo
    hits = repo.text_search_chunks("Como funcionam os requisitos funcionais?", k=3)
    assert hits and hits[0].course == "Engenharia de Software" and 0 < hits[0].distance <= 1
    assert repo.text_search_chunks("??", k=3) == []


@pytest.mark.db
def test_recent_content_question_uses_timeline(app_client) -> None:  # type: ignore[no-untyped-def]
    client, app = app_client
    client.put("/api/agent/config", json={"provider": "ollama"})
    fake = FakeChat(["ok"])
    app.state.agent.client = lambda cfg, max_tokens=None: fake
    bd = [i for i in client.get("/api/items").json()["items"] if i["course"] == "Banco de Dados"]
    newest = max(bd, key=lambda i: i["id"])
    oldest = min(bd, key=lambda i: i["id"])
    assert newest and newest["id"] != oldest["id"]
    # Modo web do Moodle: sem data de modificação. O item de menor id foi "visto" bem depois da carga
    # inicial → é o mais recente de verdade.
    with app.state.container.engine.begin() as conn:
        conn.execute(text("UPDATE items SET modified_at = NULL"))
        conn.execute(
            text("UPDATE items SET created_at = now() + interval '20 days' WHERE id = :i"), {"i": oldest["id"]}
        )

    events = _events(
        client.post("/api/agent/chat", json={"message": "Resuma o conteúdo mais recente de Banco de Dados"})
    )
    meta = events[0]
    assert meta["focus"] == "mais recente · Banco de Dados"
    assert meta["sources"][0]["item_id"] == oldest["id"] and meta["sources"][0]["date"]
    assert {s["course"] for s in meta["sources"]} == {"Banco de Dados"}
    question = fake.calls[0][1][-1].content
    assert "<linha_do_tempo" in question and question.index(oldest["title"]) < question.index(newest["title"])

    plain = _events(client.post("/api/agent/chat", json={"message": "O que são requisitos funcionais?"}))[0]
    assert plain["focus"] is None and plain["sources"][0]["course"] == "Engenharia de Software"

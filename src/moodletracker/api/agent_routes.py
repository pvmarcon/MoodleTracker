"""Rotas do assistente e da aba Configurações.

Alterar configurações e chaves só é permitido a partir do próprio computador (loopback), salvo
``MT_ALLOW_REMOTE_ADMIN=true``. As chaves nunca são devolvidas pela API.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from moodletracker.agent.llm import LLMError
from moodletracker.agent.prefs import AgentConfig, PreferencesService
from moodletracker.agent.providers import get_provider
from moodletracker.agent.secrets import SecretStore
from moodletracker.agent.service import AgentService
from moodletracker.db.agent_repo import ConversationRecord, MessageRecord
from moodletracker.errors import ConfigurationError

LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}


class KeyIn(BaseModel):
    api_key: str = Field(min_length=8, max_length=500)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=20_000)
    conversation_id: int | None = None
    course_id: int | None = None


class SettingsIn(BaseModel):
    values: dict[str, Any]


class ConversationOut(BaseModel):
    conversation: ConversationRecord
    messages: list[MessageRecord]


def build_agent_router(agent: AgentService, prefs: PreferencesService, secrets: SecretStore) -> APIRouter:
    router = APIRouter(prefix="/api")
    settings = prefs.settings

    def local_only(request: Request) -> None:
        host = request.client.host if request.client else ""
        if host not in LOOPBACK and not settings.allow_remote_admin:
            raise HTTPException(
                status_code=403,
                detail="Configurações só podem ser alteradas no próprio computador (ou defina MT_ALLOW_REMOTE_ADMIN).",
            )

    admin = [Depends(local_only)]

    def llm_call(fn: Any, *args: Any) -> Any:
        try:
            return fn(*args)
        except LLMError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'")) from exc

    # ------------------------------------------------------------------ assistente

    @router.get("/agent/status")
    def agent_status() -> dict[str, Any]:
        return agent.status()

    @router.get("/agent/providers")
    def providers() -> list[dict[str, Any]]:
        return agent.providers()

    @router.put("/agent/config", dependencies=admin)
    def save_config(cfg: AgentConfig) -> dict[str, Any]:
        prefs.save_agent(cfg)
        return agent.status()

    @router.put("/agent/keys/{provider_id}", dependencies=admin)
    def save_key(provider_id: str, body: KeyIn) -> dict[str, Any]:
        llm_call(get_provider, provider_id)
        secrets.set(provider_id, body.api_key)
        return agent.status()

    @router.delete("/agent/keys/{provider_id}", dependencies=admin)
    def delete_key(provider_id: str) -> dict[str, Any]:
        llm_call(get_provider, provider_id)
        secrets.delete(provider_id)
        return agent.status()

    @router.get("/agent/models", dependencies=admin)
    def models(provider: str, base_url: str | None = None) -> dict[str, list[str]]:
        return {"models": llm_call(agent.list_models, provider, base_url or None)}

    @router.post("/agent/test", dependencies=admin)
    def test(cfg: AgentConfig) -> dict[str, Any]:
        return llm_call(agent.test, cfg)  # type: ignore[no-any-return]

    @router.get("/agent/conversations")
    def conversations(limit: int = 30) -> list[ConversationRecord]:
        return agent.repo.list_conversations(limit=min(max(limit, 1), 100))

    @router.get("/agent/conversations/{conversation_id}")
    def conversation(conversation_id: int) -> ConversationOut:
        conv, messages = agent.conversation(conversation_id)
        return ConversationOut(conversation=conv, messages=messages)

    @router.delete("/agent/conversations/{conversation_id}", status_code=204)
    def delete_conversation(conversation_id: int) -> None:
        agent.repo.delete_conversation(conversation_id)

    @router.post("/agent/chat")
    def chat(body: ChatIn) -> StreamingResponse:
        def events() -> Iterator[str]:
            for ev in agent.chat(body.message, body.conversation_id, body.course_id):
                yield f"data: {json.dumps(ev, ensure_ascii=False, default=str)}\n\n"

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ------------------------------------------------------------------ configurações gerais

    @router.get("/settings")
    def get_settings() -> dict[str, Any]:
        return prefs.snapshot()

    @router.put("/settings", dependencies=admin)
    def put_settings(body: SettingsIn, request: Request) -> dict[str, Any]:
        try:
            prefs.save_overrides(body.values)
        except ConfigurationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        trigger = getattr(request.app.state, "trigger", None)
        if trigger is not None and hasattr(trigger, "reschedule"):
            trigger.reschedule(settings.schedule_interval_seconds)
        return prefs.snapshot()

    return router

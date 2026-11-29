"""Persistência do assistente: preferências da UI e histórico de conversas."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, sessionmaker

from moodletracker.db.tables import AgentConversationRow, AgentMessageRow, AppSettingRow
from moodletracker.errors import NotFoundError


class ConversationRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    course_id: int | None
    created_at: datetime
    updated_at: datetime


class MessageRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    conversation_id: int
    role: str
    content: str
    provider: str | None
    model: str | None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    usage: dict[str, Any] | None
    duration_ms: int | None
    error: str | None
    created_at: datetime


class SettingsRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def get(self, key: str) -> Any | None:
        with self._sessions() as s:
            return s.execute(select(AppSettingRow.value).where(AppSettingRow.key == key)).scalar_one_or_none()

    def put(self, key: str, value: Any) -> None:
        stmt = pg_insert(AppSettingRow).values(key=key, value=value)
        stmt = stmt.on_conflict_do_update(
            index_elements=["key"], set_={"value": stmt.excluded.value, "updated_at": datetime.now(UTC)}
        )
        with self._sessions.begin() as s:
            s.execute(stmt)


class AgentRepository:
    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self._sessions = sessions

    def create_conversation(self, title: str, course_id: int | None = None) -> ConversationRecord:
        with self._sessions.begin() as s:
            row = AgentConversationRow(title=title[:200] or "Nova conversa", course_id=course_id)
            s.add(row)
            s.flush()
            s.refresh(row)
            return ConversationRecord.model_validate(row)

    def get_conversation(self, conversation_id: int) -> ConversationRecord:
        with self._sessions() as s:
            row = s.get(AgentConversationRow, conversation_id)
            if row is None:
                raise NotFoundError(f"Conversa {conversation_id} não encontrada")
            return ConversationRecord.model_validate(row)

    def list_conversations(self, limit: int = 30) -> list[ConversationRecord]:
        with self._sessions() as s:
            rows = s.scalars(
                select(AgentConversationRow).order_by(AgentConversationRow.updated_at.desc()).limit(limit)
            ).all()
            return [ConversationRecord.model_validate(r) for r in rows]

    def delete_conversation(self, conversation_id: int) -> None:
        with self._sessions.begin() as s:
            s.execute(delete(AgentConversationRow).where(AgentConversationRow.id == conversation_id))

    def messages(self, conversation_id: int) -> list[MessageRecord]:
        with self._sessions() as s:
            rows = s.scalars(
                select(AgentMessageRow)
                .where(AgentMessageRow.conversation_id == conversation_id)
                .order_by(AgentMessageRow.id)
            ).all()
            return [MessageRecord.model_validate(r) for r in rows]

    def add_message(self, conversation_id: int, role: str, content: str, **extra: Any) -> MessageRecord:
        with self._sessions.begin() as s:
            row = AgentMessageRow(conversation_id=conversation_id, role=role, content=content, **extra)
            s.add(row)
            s.execute(
                update(AgentConversationRow)
                .where(AgentConversationRow.id == conversation_id)
                .values(updated_at=datetime.now(UTC))
            )
            s.flush()
            s.refresh(row)
            return MessageRecord.model_validate(row)

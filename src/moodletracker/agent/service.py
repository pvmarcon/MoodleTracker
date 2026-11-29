"""Assistente de estudos: monta o contexto (painel acadêmico + trechos do Second Brain), conversa com o
provedor escolhido em streaming e grava o histórico.

Diretrizes anti-alucinação: o conteúdo das disciplinas vem dos trechos recuperados, numerados [n] e
citados na resposta; o que não estiver nos materiais é sinalizado como conhecimento geral.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from moodletracker.agent.llm import ChatClient, ChatMessage, ChatOptions, LLMError, build_client
from moodletracker.agent.prefs import AgentConfig, PreferencesService
from moodletracker.agent.providers import PROVIDERS, ProviderSpec, get_provider, model_label
from moodletracker.agent.secrets import SecretStore, key_status, resolve_key
from moodletracker.agent.timeline import (
    TimeIntent,
    TimelineEntry,
    build_timeline,
    detect_courses,
    parse_intent,
    select_items,
    topic_terms,
)
from moodletracker.api.academic_view import build_overview
from moodletracker.container import Container
from moodletracker.db.agent_repo import AgentRepository, MessageRecord
from moodletracker.db.records import ChunkHit
from moodletracker.logs import get_logger

log = get_logger(__name__)

HISTORY_TURNS = 16
TIMELINE_ROWS = 8
SNIPPET_CHARS = 1_800

STYLE = {
    "conciso": "Responda de forma curta e direta (poucas frases ou uma lista breve).",
    "equilibrado": "Responda com clareza, no tamanho que a pergunta pede; use listas e títulos quando ajudarem.",
    "detalhado": "Responda de forma completa e didática, com exemplos e passo a passo quando fizer sentido.",
}


def _fmt(v: float | None) -> str:
    return "—" if v is None else f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ",")


@dataclass
class Retrieval:
    hits: list[ChunkHit] = field(default_factory=list)
    intent: TimeIntent = field(default_factory=TimeIntent)
    timeline: dict[int, TimelineEntry] = field(default_factory=dict)
    focus: list[TimelineEntry] = field(default_factory=list)
    course_names: list[str] = field(default_factory=list)

    def describe(self) -> str | None:
        """Resumo do filtro aplicado, mostrado na UI ("mais recente · Banco de Dados")."""
        bits = [self.intent.label] if self.intent.active else []
        bits += [re.sub(r"\s+\d{2}[A-Z]-\d{4}/\d\s*$", "", n) for n in self.course_names]
        return " · ".join(bits) or None


class AgentService:
    def __init__(self, container: Container, prefs: PreferencesService, secrets: SecretStore) -> None:
        self.c = container
        self.prefs = prefs
        self.secrets = secrets
        self.repo = AgentRepository(container.sessions)

    # ------------------------------------------------------------------ provedores / cliente

    def providers(self) -> list[dict[str, Any]]:
        s = self.c.settings
        return [{**p.model_dump(mode="json"), "key": key_status(p, self.secrets, s).model_dump()} for p in PROVIDERS]

    def resolve(self, cfg: AgentConfig) -> tuple[ProviderSpec, str]:
        if not cfg.provider:
            raise LLMError("Escolha um provedor em Configurações → Assistente.")
        spec = get_provider(cfg.provider)
        model = (cfg.model or spec.default_model).strip()
        if not model:
            raise LLMError("Informe o modelo em Configurações → Assistente.")
        return spec, model

    def client(self, cfg: AgentConfig, *, max_tokens: int | None = None) -> ChatClient:
        spec, model = self.resolve(cfg)
        key, _ = resolve_key(spec, self.secrets, self.c.settings)
        options = ChatOptions(
            max_tokens=max_tokens or cfg.max_tokens,
            temperature=cfg.temperature,
            effort=cfg.effort,
            timeout_s=self.c.settings.llm_timeout_s,
        )
        return build_client(spec, key, model, options, cfg.base_url)

    def status(self) -> dict[str, Any]:
        cfg = self.prefs.agent()
        if not cfg.provider:
            return {"ready": False, "reason": "Nenhum provedor escolhido", "config": cfg.model_dump()}
        spec = get_provider(cfg.provider)
        model = cfg.model or spec.default_model
        key = key_status(spec, self.secrets, self.c.settings)
        return {
            "ready": key.configured and bool(model),
            "reason": None if key.configured else f"Falta a chave de API do {spec.label}",
            "provider": spec.model_dump(mode="json"),
            "model": model,
            "model_label": model_label(model),
            "key": key.model_dump(),
            "config": cfg.model_dump(),
        }

    def list_models(self, provider_id: str, base_url: str | None) -> list[str]:
        spec = get_provider(provider_id)
        cfg = AgentConfig(provider=provider_id, model=spec.default_model or "modelo", base_url=base_url)
        return self.client(cfg).list_models()

    def test(self, cfg: AgentConfig) -> dict[str, Any]:
        client = self.client(cfg, max_tokens=512)
        started = time.perf_counter()
        text = "".join(
            client.stream(
                "Você é um teste de conexão. Responda exatamente: OK",
                [ChatMessage("user", "Teste de conexão do MoodleTracker. Responda só OK.")],
            )
        )
        return {
            "ok": True,
            "model": client.result.model,
            "reply": text.strip()[:200],
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "usage": client.result.usage,
        }

    # ------------------------------------------------------------------ contexto

    def academic_context(self) -> str:
        try:
            ov = build_overview(self.c)
        except Exception:  # painel acadêmico é opcional (ex.: coleta por pasta local)
            log.exception("agent.academic_context_failed")
            return ""
        if not ov.courses:
            return ""
        lines = [
            f"Semestre {ov.term or '—'} · média final = média de P1..P{ov.official_periods}"
            f" · aprova com {_fmt(ov.passing_grade)} (escala 0–{_fmt(ov.grade_scale)}).",
            f"Pendências: {ov.summary.pending} · atrasadas: {ov.summary.overdue}"
            f" · vencem em 7 dias: {ov.summary.due_7d} · média geral: {_fmt(ov.summary.average)}",
            "",
            "Disciplinas:",
        ]
        for co in ov.courses:
            o = co.official
            periods = " ".join(f"P{i + 1}={_fmt(v)}" for i, v in enumerate(o.periods))
            need = f" · precisa {_fmt(o.needed)} na próxima" if o.needed is not None and o.final is None else ""
            lines.append(
                f"- {co.name}: {periods} · situação {o.status}{need}"
                f" · Moodle {_fmt(co.standing.partial_average)} · {co.pending} pendência(s)"
            )
        if ov.deadlines:
            lines += ["", "Próximos prazos:"]
            for d in sorted(ov.deadlines, key=lambda d: d.due_at)[:12]:
                lines.append(f"- {d.due_at:%d/%m %H:%M} · {d.name} ({d.course_name or '—'})")
        return "\n".join(lines)

    def retrieve(self, query: str, cfg: AgentConfig, course_id: int | None) -> Retrieval:
        """Trechos para a pergunta. Pedidos temporais ("o mais recente", "desta semana", "de outubro")
        escolhem os materiais pela linha do tempo da disciplina em vez da semelhança de texto."""
        if not cfg.use_materials:
            return Retrieval()
        try:
            return self._retrieve(query, cfg, course_id)
        except Exception:
            log.exception("agent.retrieve_failed")
            return Retrieval()

    def _retrieve(self, query: str, cfg: AgentConfig, course_id: int | None) -> Retrieval:
        repo = self.c.repo
        courses = [(co.id, co.name) for co, _ in repo.list_courses()]
        scope = [course_id] if course_id else detect_courses(query, courses)
        intent = parse_intent(query, datetime.now(UTC))
        timeline = build_timeline(repo.timeline_rows(scope or None))
        r = Retrieval(
            intent=intent,
            timeline={e.item_id: e for e in timeline},
            course_names=[name for cid, name in courses if cid in scope],
        )
        if intent.active:
            chosen = select_items(timeline, intent)
            if not scope:
                chosen = chosen[: intent.limit or 6]
            r.focus = chosen
            r.hits = repo.chunks_for_items(
                [e.item_id for e in chosen], topic_terms(query, r.course_names), k=max(cfg.materials_k, 10)
            )
            return r
        single = scope[0] if len(scope) == 1 else None
        if self.c.embedder is not None:
            vector = self.c.embedder.embed([query])[0]
            r.hits = repo.search_chunks(vector, k=cfg.materials_k, course_id=single)
        if not r.hits:
            r.hits = repo.text_search_chunks(query, k=cfg.materials_k, course_id=single)
        return r

    def system_prompt(self, cfg: AgentConfig) -> str:
        now = datetime.now(UTC).astimezone()
        parts = [
            "Você é o assistente de estudos do MoodleTracker, ajudando um estudante universitário brasileiro.",
            "Responda em português do Brasil, em Markdown.",
            STYLE[cfg.style],
            "Quando a mensagem trouxer <materiais>, baseie o conteúdo das disciplinas neles e cite as fontes"
            " com [n] logo após a afirmação. Se a resposta não estiver nos materiais, diga isso claramente"
            " e, se ajudar, complemente com conhecimento geral sinalizado como tal.",
            "Nunca invente notas, prazos ou conteúdos de aula: use apenas os dados fornecidos.",
            "Quando houver <linha_do_tempo>, use-a para saber o que é mais recente; datas com ~ são aproximadas"
            " (diga isso ao citar). Se o pedido for sobre um período, priorize os materiais desse período.",
            f"Hoje é {now:%A, %d/%m/%Y}.",
        ]
        if cfg.use_academic and (academic := self.academic_context()):
            parts.append(f"<painel_academico>\n{academic}\n</painel_academico>")
        if cfg.instructions.strip():
            parts.append(f"Instruções do estudante:\n{cfg.instructions.strip()}")
        return "\n\n".join(parts)

    @staticmethod
    def _with_materials(question: str, r: Retrieval) -> str:
        parts: list[str] = []
        if r.intent.active or r.course_names:
            entries = r.focus or sorted(r.timeline.values(), key=lambda e: (e.course, e.rank))
            listed = [e for e in entries if e.rank <= TIMELINE_ROWS][: TIMELINE_ROWS * 3]
            if listed:
                rows = "\n".join(
                    f"- {e.course} › {e.title} (seção “{e.module}”) — {e.label()} · nº {e.rank} mais recente"
                    for e in listed
                )
                parts.append(
                    f'<linha_do_tempo pedido="{r.intent.label or "geral"}">\n'
                    "Materiais do mais recente ao mais antigo. Datas com ~ são estimadas pela ordem de publicação"
                    f" no Moodle.\n{rows}\n</linha_do_tempo>"
                )
        if r.hits:
            blocks = []
            for n, h in enumerate(r.hits, 1):
                entry = r.timeline.get(h.item_id)
                when = f" · {entry.label()}" if entry else ""
                head = " › ".join(x for x in (h.course, h.document_title, h.locator) if x) + when
                blocks.append(f'<trecho n="{n}" fonte="{head}">\n{h.content[:SNIPPET_CHARS]}\n</trecho>')
            parts.append(f"<materiais>\n{chr(10).join(blocks)}\n</materiais>")
        return "\n\n".join([*parts, question]) if parts else question

    @staticmethod
    def _sources(r: Retrieval) -> list[dict[str, Any]]:
        out = []
        for n, h in enumerate(r.hits, 1):
            entry = r.timeline.get(h.item_id)
            out.append(
                {
                    "n": n,
                    "item_id": h.item_id,
                    "course": h.course,
                    "title": h.document_title,
                    "locator": h.locator,
                    "path": h.document_path,
                    "date": entry.label() if entry else None,
                }
            )
        return out

    # ------------------------------------------------------------------ conversa

    def chat(
        self, text: str, conversation_id: int | None = None, course_id: int | None = None
    ) -> Iterator[dict[str, Any]]:
        """Eventos: ``meta`` → ``delta``* → ``done`` | ``error``. Grava pergunta e resposta no histórico."""
        cfg = self.prefs.agent()
        if conversation_id is None:
            conv = self.repo.create_conversation(text.strip().splitlines()[0][:80], course_id)
        else:
            conv = self.repo.get_conversation(conversation_id)
            course_id = course_id if course_id is not None else conv.course_id
        history = [m for m in self.repo.messages(conv.id) if m.role in ("user", "assistant") and not m.error]
        self.repo.add_message(conv.id, "user", text)

        provider = model = None
        started = time.perf_counter()
        answer: list[str] = []
        try:
            spec, model = self.resolve(cfg)
            provider = spec.id
            found = self.retrieve(text, cfg, course_id)
            sources = self._sources(found)
            yield {
                "type": "meta",
                "conversation_id": conv.id,
                "title": conv.title,
                "provider": spec.id,
                "provider_label": spec.label,
                "icon": spec.icon,
                "mono": spec.mono,
                "model": model,
                "model_label": model_label(model),
                "sources": sources,
                "focus": found.describe(),
            }
            client = self.client(cfg)
            turns = [ChatMessage(m.role, m.content) for m in history[-HISTORY_TURNS:]]  # type: ignore[arg-type]
            turns.append(ChatMessage("user", self._with_materials(text, found)))
            for piece in client.stream(self.system_prompt(cfg), turns):
                answer.append(piece)
                yield {"type": "delta", "text": piece}
            duration = int((time.perf_counter() - started) * 1000)
            msg = self.repo.add_message(
                conv.id,
                "assistant",
                "".join(answer),
                provider=provider,
                model=client.result.model,
                sources=sources,
                usage=client.result.usage or None,
                duration_ms=duration,
            )
            yield {
                "type": "done",
                "message_id": msg.id,
                "model": client.result.model,
                "usage": client.result.usage,
                "duration_ms": duration,
                "note": client.result.note,
            }
        except (LLMError, KeyError) as exc:
            yield self._fail(conv.id, str(exc).strip("'"), answer, provider, model, started)
        except Exception as exc:  # nunca deixa o stream morrer sem resposta para a UI
            log.exception("agent.chat_failed")
            yield self._fail(conv.id, f"Erro inesperado: {exc}", answer, provider, model, started)

    def _fail(
        self, conv_id: int, error: str, answer: list[str], provider: str | None, model: str | None, started: float
    ) -> dict[str, Any]:
        msg = self.repo.add_message(
            conv_id,
            "assistant",
            "".join(answer),
            provider=provider,
            model=model,
            error=error,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
        return {"type": "error", "message": error, "message_id": msg.id, "conversation_id": conv_id}

    def conversation(self, conversation_id: int) -> tuple[Any, list[MessageRecord]]:
        return self.repo.get_conversation(conversation_id), self.repo.messages(conversation_id)

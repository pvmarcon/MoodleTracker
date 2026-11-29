"""Linha do tempo dos materiais: estima quando cada conteúdo foi publicado e interpreta pedidos temporais.

O Moodle não informa a data de publicação de um arquivo. Estimativa, por disciplina:
1. **Âncoras com data**: modificação informada pelo Moodle (Web Services), abertura/prazo da atividade
   ("Aberto: …", "Vencimento: …") e a primeira vez que o MoodleTracker viu o item, quando isso aconteceu
   depois da primeira sincronização da disciplina (aí é um material novo de verdade).
2. **Ordem de publicação**: o id do módulo (``cmid``) é sequencial no Moodle — módulos criados depois têm id
   maior. Itens sem data recebem uma data interpolada entre as âncoras vizinhas nessa ordem.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from moodletracker.collectors.moodle.dates import LOCAL_TZ

# Itens vistos até este tempo após o primeiro item da disciplina contam como "carga inicial".
INITIAL_SYNC_WINDOW = timedelta(hours=6)
DUE_LEAD = timedelta(days=7)  # sem data de abertura, presume que a atividade foi publicada ~1 semana antes do prazo


@dataclass
class TimelineEntry:
    item_id: int
    course_id: int
    course: str
    title: str
    module: str
    order: tuple[int, int, int]  # (cmid, posição, id) — ordem de publicação
    date: datetime | None = None
    source: str = "estimada"  # origem | atividade | prazo | detectado | estimada
    rank: int = 0  # 1 = mais recente da disciplina
    bound: str | None = None  # "after"/"before": fora do intervalo das âncoras, a data é só um limite

    @property
    def exact(self) -> bool:
        return self.source != "estimada"

    def label(self) -> str:
        if self.date is None:
            return "data desconhecida"
        d = self.date.astimezone(LOCAL_TZ).strftime("%d/%m/%Y")
        if self.exact:
            return d
        return {"after": f"após {d}", "before": f"até {d}"}.get(self.bound or "", f"~{d}")


def _int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _iso(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=LOCAL_TZ)


def build_timeline(rows: list[dict[str, Any]]) -> list[TimelineEntry]:
    """``rows``: id, course_id, course, title, module, extra, modified_at, created_at (primeira vez visto)."""
    by_course: dict[int, list[tuple[TimelineEntry, dict[str, Any]]]] = {}
    for r in rows:
        extra = r.get("extra") or {}
        entry = TimelineEntry(
            item_id=r["id"],
            course_id=r["course_id"],
            course=r["course"],
            title=r["title"],
            module=r.get("module") or "",
            order=(_int(extra.get("moodle_module_id")), _int(extra.get("moodle_position")), r["id"]),
        )
        by_course.setdefault(entry.course_id, []).append((entry, r))

    out: list[TimelineEntry] = []
    for entries in by_course.values():
        _effective_cmids(entries)
        first_seen = min(r["created_at"] for _, r in entries)
        cap = first_seen + INITIAL_SYNC_WINDOW
        known = max((e.order[0] for e, r in entries if r["created_at"] <= cap), default=0)
        for e, r in entries:
            extra = r.get("extra") or {}
            # "Visto depois" só conta como publicação nova se o módulo também é mais novo que os já conhecidos;
            # senão é material antigo que passou a ser coletado (ex.: melhoria do coletor).
            initial = r["created_at"] <= cap or 0 < e.order[0] <= known
            opened, due = _iso(extra.get("opened_at")), _iso(extra.get("due_at"))
            if r.get("modified_at"):
                e.date, e.source = r["modified_at"], "origem"
            elif not initial:  # apareceu depois da primeira sincronização: publicado por volta dessa data
                e.date, e.source = min(r["created_at"], opened or r["created_at"]), "detectado"
            # Na carga inicial tudo já existia: datas de abertura/prazo só valem como âncora se forem anteriores.
            elif opened and opened <= cap:
                e.date, e.source = opened, "atividade"
            elif due and due - DUE_LEAD <= cap:
                e.date, e.source = due - DUE_LEAD, "prazo"
        _interpolate([e for e, _ in entries])
        # Material da carga inicial foi publicado até a primeira sincronização: a estimativa não passa disso.
        for e, r in entries:
            if e.source == "estimada" and e.date is not None and r["created_at"] <= cap and e.date > first_seen:
                e.date, e.bound = first_seen, "before"
        ordered = sorted((e for e, _ in entries), key=_recency_key, reverse=True)
        for i, e in enumerate(ordered, 1):
            e.rank = i
        out += ordered
    return out


def _effective_cmids(entries: list[tuple[TimelineEntry, dict[str, Any]]]) -> None:
    """Links soltos no texto da seção (tipo ``inline``) têm id sintético: herdam o cmid da atividade
    imediatamente anterior na página, que indica quando foram publicados."""
    real = sorted(
        (e.order[1], e.order[0])
        for e, r in entries
        if (r.get("extra") or {}).get("moodle_module_type") != "inline" and e.order[1]
    )
    for e, r in entries:
        if (r.get("extra") or {}).get("moodle_module_type") != "inline":
            continue
        pos = e.order[1]
        prev = [cmid for p, cmid in real if p <= pos] if pos else []
        e.order = (prev[-1] if prev else 0, pos, e.order[2])


def _recency_key(e: TimelineEntry) -> tuple[float, tuple[int, int, int]]:
    return (e.date.timestamp() if e.date else float("-inf"), e.order)


def _interpolate(entries: list[TimelineEntry]) -> None:
    """Datas faltantes = interpolação linear (na ordem de publicação) entre as âncoras vizinhas.

    Âncoras fora de ordem (ex.: atividade com prazo longo criada cedo) são descartadas, mantendo a
    sequência de datas não-decrescente."""
    entries.sort(key=lambda e: e.order)
    anchors: list[tuple[int, float]] = []
    for i, e in enumerate(entries):
        if e.date is None:
            continue
        ts = e.date.timestamp()
        while anchors and anchors[-1][1] > ts:  # mantém só a sequência crescente mais recente
            anchors.pop()
        anchors.append((i, ts))
    if not anchors:
        return
    idx = [a[0] for a in anchors]
    for i, e in enumerate(entries):
        if e.date is not None:
            continue
        j = bisect_left(idx, i)
        if j == 0:
            ts, e.bound = anchors[0][1], "before"
        elif j == len(anchors):
            ts, e.bound = anchors[-1][1], "after"
        else:
            (i0, t0), (i1, t1) = anchors[j - 1], anchors[j]
            ts = t0 + (t1 - t0) * (i - i0) / (i1 - i0)
        e.date = datetime.fromtimestamp(ts, tz=LOCAL_TZ)


# ------------------------------------------------------------------ intenção temporal da pergunta


def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


_MONTHS = ["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
           "novembro", "dezembro"]  # fmt: skip
_RECENT = re.compile(r"\b(mais\s+recentes?|recentes?|recentemente|ultim[oa]s?|nov[oa]s?|atual|atuais|hoje|ontem)\b")
_LAST_N = re.compile(r"\bultim[oa]s?\s+(\d{1,3})\s+(dias?|semanas?|mes(?:es)?)\b")
_NUMBER_ONLY = re.compile(r"\bultim[oa]s?\s+(\d{1,2})\s+(?!dias?|semanas?|mes)")


@dataclass
class TimeIntent:
    recent: bool = False
    start: datetime | None = None
    end: datetime | None = None
    limit: int | None = None  # "últimas 3 aulas"
    label: str = ""

    @property
    def active(self) -> bool:
        return self.recent or self.start is not None


def parse_intent(question: str, now: datetime) -> TimeIntent:
    q = fold(question)
    now = now.astimezone(LOCAL_TZ)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    intent = TimeIntent()
    if m := _LAST_N.search(q):
        n, unit = int(m.group(1)), m.group(2)
        days = n * (7 if unit.startswith("semana") else 30 if unit.startswith("mes") else 1)
        intent.start, intent.label = today - timedelta(days=days), f"últimos {n} {unit}"
    elif re.search(r"\b(esta|essa|nesta|nessa)\s+semana\b", q):
        intent.start, intent.label = today - timedelta(days=today.weekday()), "esta semana"
    elif re.search(r"\bsemana\s+passada\b", q):
        monday = today - timedelta(days=today.weekday())
        intent.start, intent.end, intent.label = monday - timedelta(days=7), monday, "semana passada"
    elif re.search(r"\b(este|esse|neste|nesse)\s+mes\b", q):
        intent.start, intent.label = today.replace(day=1), "este mês"
    elif re.search(r"\bhoje\b", q):
        intent.start, intent.label = today, "hoje"
    elif re.search(r"\bontem\b", q):
        intent.start, intent.end, intent.label = today - timedelta(days=1), today, "ontem"
    else:
        for i, name in enumerate(_MONTHS, 1):
            if re.search(rf"\b(de|em|no mes de|desde)\s+{name}\b", q):
                year = now.year if i <= now.month else now.year - 1
                start = datetime(year, i, 1, tzinfo=LOCAL_TZ)
                end = datetime(year + (i == 12), i % 12 + 1, 1, tzinfo=LOCAL_TZ)
                since = re.search(rf"\bdesde\s+{name}\b", q) is not None
                intent.start, intent.end = start, None if since else end
                intent.label = f"{'desde ' if since else ''}{name}"
                break
    if _RECENT.search(q) or intent.start is not None:
        intent.recent = True
        intent.label = intent.label or "mais recente"
    if m := _NUMBER_ONLY.search(q):
        intent.limit = min(int(m.group(1)), 10)
    return intent


# ------------------------------------------------------------------ disciplina citada na pergunta

_STOP = {"de", "da", "do", "das", "dos", "e", "a", "o", "em", "para", "na", "no", "i", "ii", "iii"}


def _acronym(name: str) -> str:
    letters = [w[0] for w in re.findall(r"[a-z]+", fold(name)) if w not in _STOP]
    return "".join(letters) if len(letters) >= 2 else ""


def detect_courses(question: str, courses: list[tuple[int, str]]) -> list[int]:
    """Disciplinas citadas pelo nome (sem acento/sufixo de turma) ou pela sigla (BD, POO, ES…)."""
    q = fold(question)
    found: list[int] = []
    for cid, name in courses:
        base = re.sub(r"\s+\d{2}[a-z]-\d{4}/\d\s*$", "", fold(name)).strip()
        acro = _acronym(base)
        if (base and base in q) or (acro and re.search(rf"\b{acro}\b", q)):
            found.append(cid)
    return found


def select_items(timeline: list[TimelineEntry], intent: TimeIntent, *, per_course: int = 3) -> list[TimelineEntry]:
    """Itens que atendem à intenção: dentro do intervalo pedido ou os N mais recentes de cada disciplina."""
    if intent.start is not None:
        chosen = [
            e for e in timeline if e.date and e.date >= intent.start and (intent.end is None or e.date < intent.end)
        ]
        if chosen:
            return sorted(chosen, key=_recency_key, reverse=True)[:12]
    limit = intent.limit or per_course
    return sorted((e for e in timeline if e.rank <= limit), key=_recency_key, reverse=True)


_GENERIC = {
    "resuma", "resumir", "resumo", "conteudo", "conteudos", "materia", "materias", "material", "materiais", "aula",
    "aulas", "sobre", "explique", "explica", "quais", "qual", "foi", "visto", "vimos", "passado", "passou",
    "professor", "professora", "disciplina", "mais", "recente", "recentes", "ultimo", "ultima", "ultimos", "ultimas",
    "novo", "nova", "novos", "novas", "semana", "semanas", "dias", "mes", "meses", "hoje", "ontem", "esta", "essa",
    "nesta", "nessa", "atual", "desde", "para", "pra", "que", "uma", "um", "me", "faca", "fale",
}  # fmt: skip


def topic_terms(question: str, course_names: list[str]) -> str:
    """O assunto da pergunta sem palavras de tempo, de pedido genérico e do nome da disciplina."""
    drop = set(_GENERIC) | set(_MONTHS)
    for name in course_names:
        drop |= set(re.findall(r"[a-z]{3,}", fold(name)))
    return " ".join(w for w in re.findall(r"[a-z0-9]{3,}", fold(question)) if w not in drop)

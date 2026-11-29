"""Datas exibidas pelo Moodle nas atividades ("Aberto: segunda-feira, 3 nov. 2026, 00:00", "Due: 10 November 2026").

O Moodle não expõe a data de publicação de um material nas páginas, mas as atividades mostram quando
abrem/vencem: essas datas servem de âncora para estimar quando cada conteúdo foi publicado.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("America/Sao_Paulo")

_MONTHS = {
    "jan": 1, "fev": 2, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "mai": 5, "may": 5, "jun": 6, "jul": 7,
    "ago": 8, "aug": 8, "set": 9, "sep": 9, "out": 10, "oct": 10, "nov": 11, "dez": 12, "dec": 12,
}  # fmt: skip
_DATE = re.compile(
    r"(\d{1,2})\s*(?:de\s+)?([a-z]{3})[a-z]*\.?\s*(?:de\s+)?(\d{4})"
    r"(?:\D{0,4}(\d{1,2}):(\d{2})\s*(am|pm)?)?",
)
_NUMERIC = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})(?:\D{1,4}(\d{1,2}):(\d{2}))?")
OPEN_LABELS = ("abert", "abre", "abertura", "disponivel", "inicio", "open", "allow submissions", "available")
DUE_LABELS = ("vencimento", "entrega", "prazo", "fecha", "fechamento", "due", "close", "cut-off", "until")


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def parse_moodle_date(text: str) -> datetime | None:
    """Primeira data reconhecida no texto, no fuso de Brasília."""
    t = _fold(text)
    if m := _DATE.search(t):
        day, mon, year, hh, mm, ampm = m.groups()
        month = _MONTHS.get(mon)
        if month is None:
            return None
        hour, minute = int(hh or 0), int(mm or 0)
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    elif m := _NUMERIC.search(t):
        d, mo, year, hh, mm = m.groups()
        day, month, hour, minute = d, int(mo), int(hh or 0), int(mm or 0)
    else:
        return None
    try:
        return datetime(int(year), month, int(day), hour, minute, tzinfo=LOCAL_TZ)
    except ValueError:
        return None


def parse_activity_dates(lines: list[str]) -> tuple[datetime | None, datetime | None]:
    """(abertura, prazo) a partir das linhas de "datas da atividade"."""
    opened = due = None
    for line in lines:
        label = _fold(line.split(":", 1)[0]) if ":" in line else _fold(line)[:40]
        when = parse_moodle_date(line.split(":", 1)[1] if ":" in line else line)
        if when is None:
            continue
        if opened is None and any(k in label for k in OPEN_LABELS):
            opened = when
        elif due is None and any(k in label for k in DUE_LABELS):
            due = when
    return opened, due

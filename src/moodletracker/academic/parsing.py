"""Leitura das páginas do Moodle (temas Boost/Classic, pt-BR e en): relatório de notas e status de envio."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from bs4 import BeautifulSoup
from bs4.element import Tag

from moodletracker.academic.models import AssignmentStatus, DeadlineEvent, GradeRow, SubmissionState

_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")
_MOD = re.compile(r"/mod/([a-z_]+)/view\.php\?id=(\d+)")
_TOTAL = re.compile(r"^(total do curso|course total|total da disciplina)", re.I)
_CATEGORY_TOTAL = re.compile(r"^(total da categoria|category total|total de )", re.I)


def _text(el: Tag | None) -> str:
    if el is None:
        return ""
    clone = BeautifulSoup(str(el), "html.parser")
    for hidden in clone.select(".accesshide, .sr-only, .visually-hidden, .action-menu, .dropdown-menu"):
        hidden.decompose()
    return re.sub(r"\s+", " ", clone.get_text(" ")).strip()


def parse_number(text: str | None) -> float | None:
    """'8,50' → 8.5 · '1.234,5' → 1234.5 · '-' → None."""
    if not text:
        return None
    t = text.replace("−", "-").strip()
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".")
    m = _NUM.search(t.replace(",", "."))
    return float(m.group(0)) if m else None


def parse_percent(text: str | None) -> float | None:
    n = parse_number(text)
    return None if n is None else n / 100


def parse_range(text: str | None) -> tuple[float | None, float | None]:
    nums = [parse_number(x) for x in re.split(r"[–—-]{1}|\bto\b|\ba\b", text or "") if x.strip()]
    nums = [n for n in nums if n is not None]
    if len(nums) >= 2:
        return nums[0], nums[1]
    return (None, nums[0]) if nums else (None, None)


def _cell(row: Tag, column: str) -> Tag | None:
    return row.select_one(f"th.column-{column}, td.column-{column}")


def parse_user_grade_report(html: str) -> list[GradeRow]:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table.user-grade") or soup.select_one("table.generaltable")
    if table is None:
        return []
    rows: list[GradeRow] = []
    for tr in table.select("tr"):
        if tr.find_parent("thead") is not None:
            continue
        name_cell = _cell(tr, "itemname")
        grade_cell = _cell(tr, "grade")
        if name_cell is None or grade_cell is None or "header" in (name_cell.get("class") or []):
            continue  # cabeçalho/categoria sem nota
        name = _text(name_cell)
        if not name or _CATEGORY_TOTAL.match(name):
            continue
        link = name_cell.select_one("a[href]")
        mod = _MOD.search(str(link.get("href"))) if link else None
        grade_text = _text(grade_cell)
        gmin, gmax = parse_range(_text(_cell(tr, "range")))
        feedback = _text(_cell(tr, "feedback")) or None
        rows.append(
            GradeRow(
                position=len(rows),
                name=name,
                module_type=mod.group(1) if mod else None,
                module_id=int(mod.group(2)) if mod else None,
                is_total=bool(_TOTAL.match(name)),
                weight=parse_percent(_text(_cell(tr, "weight"))),
                grade=parse_number(grade_text),
                grade_min=gmin,
                grade_max=gmax,
                percentage=parse_percent(_text(_cell(tr, "percentage"))),
                contribution=parse_percent(_text(_cell(tr, "contributiontocoursetotal"))),
                grade_text=grade_text if grade_text not in {"-", "–"} else "",
                feedback=feedback if feedback not in {"-", "–"} else None,
            )
        )
    return rows


_LABELS = {
    "submission": ("status de envio", "status do envio", "submission status"),
    "grading": ("status da avaliação", "status de avaliação", "grading status"),
    "due": ("data de entrega", "due date", "data limite"),
    "remaining": ("tempo restante", "time remaining"),
}


def parse_assignment_status(html: str) -> AssignmentStatus:
    soup = BeautifulSoup(html, "html.parser")
    out = AssignmentStatus()
    table = soup.select_one(".submissionstatustable table, table.submissionstatustable, .submissionsummarytable table")
    if table is None:
        return out
    classes: list[str] = []
    for tr in table.select("tr"):
        th, td = tr.select_one("th, td.cell.c0"), tr.select_one("td.lastcol, td:last-child")
        if th is None or td is None or th is td:
            continue
        label, value = _text(th).lower(), _text(td)
        cls = " ".join(str(c) for c in td.get("class") or [])
        if any(k in label for k in _LABELS["submission"]):
            out.submission, classes = value, [*classes, cls]
        elif any(k in label for k in _LABELS["grading"]):
            out.grading, classes = value, [*classes, cls]
        elif any(k in label for k in _LABELS["due"]):
            out.due_text = value
        elif any(k in label for k in _LABELS["remaining"]):
            out.time_remaining = value
            out.overdue = "overdue" in cls or "atras" in value.lower() or "overdue" in value.lower()
    feedback_grade = soup.select_one(".feedback table td.lastcol, .feedback .grade")
    if feedback_grade is not None:
        out.grade_text = _text(feedback_grade) or None

    joined = " ".join(classes)
    sub, grad = (out.submission or "").lower(), (out.grading or "").lower()
    if "submissiongraded" in joined or (grad.startswith(("avaliado", "graded")) and "não" not in grad):
        out.state = SubmissionState.GRADED
    elif "submissionstatussubmitted" in joined or "enviado para avalia" in sub or "submitted for grading" in sub:
        out.state = SubmissionState.SUBMITTED
    elif "submissionstatusdraft" in joined or "rascunho" in sub or "draft" in sub:
        out.state = SubmissionState.DRAFT
    elif "submissionstatusnew" in joined or "nenhuma tentativa" in sub or "no attempt" in sub or "sem envio" in sub:
        out.state = SubmissionState.NOT_SUBMITTED
    return out


_CMID = re.compile(r"[?&]id=(\d+)")


def parse_action_event(e: dict[str, Any]) -> DeadlineEvent | None:
    """Evento de ``core_calendar_get_action_events_by_timesort`` (mesmo formato no AJAX e no Web Service)."""
    try:
        due = datetime.fromtimestamp(int(e["timesort"]), tz=UTC)
        external_id = int(e["id"])
    except (KeyError, TypeError, ValueError):
        return None
    course = e.get("course") or {}
    action = e.get("action") or {}
    url = e.get("url") or action.get("url")
    cmid = _CMID.search(str(url or ""))
    return DeadlineEvent(
        external_id=external_id,
        course_external_id=int(course["id"]) if course.get("id") else None,
        course_name=course.get("fullname"),
        module_type=e.get("modulename"),
        module_id=int(cmid.group(1)) if cmid and e.get("modulename") else None,
        name=str(e.get("activityname") or e.get("name") or "Atividade"),
        due_at=due,
        action=action.get("name"),
        actionable=bool(action.get("actionable", True)),
        url=str(url) if url else None,
    )


def grades_table_to_html(tabledata: list[dict[str, Any]]) -> str:
    """Converte ``gradereport_user_get_grades_table`` (Web Service) para o HTML do relatório, reutilizando o parser."""
    cols = ["weight", "grade", "range", "percentage", "feedback", "contributiontocoursetotal"]
    rows = []
    for row in tabledata:
        name = row.get("itemname")
        if not isinstance(name, dict):
            continue
        cells = "".join(
            f'<td class="column-{c}">{(row.get(c) or {}).get("content", "")}</td>'
            for c in cols
            if isinstance(row.get(c), dict)
        )
        rows.append(
            f'<tr><th class="{name.get("class", "")} column-itemname">{name.get("content", "")}</th>{cells}</tr>'
        )
    return f'<table class="user-grade"><tbody>{"".join(rows)}</tbody></table>'

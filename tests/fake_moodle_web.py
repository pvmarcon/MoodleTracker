"""Site Moodle simulado (HTML do tema Boost, Moodle 4.x) para testar o modo web sem rede."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import httpx

from moodletracker.devtools.samples import make_pdf, make_pptx

from .academic_fixtures import assign_page, grade_report, grade_row

BASE = "https://moodle.exemplo.edu.br"
USER, PASSWORD = "2200000", "senha-certa"
SESSKEY = "SK123abc"
SLIDES_PUBLIC = "1PublicDeckAbCdEfGhIjKlMnOpQrStUv"
SLIDES_PRIVATE = "1PrivateDeckAbCdEfGhIjKlMnOpQrStU"


def _page(body: str, title: str = "Moodle Exemplo") -> str:
    return (
        f"<!doctype html><html><head><title>{title}</title>"
        f'<script>M.cfg = {{"wwwroot":"{BASE}","sesskey":"{SESSKEY}","themerev":"1"}};</script></head>'
        f'<body><nav class="navbar"><a class="navbar-brand">Moodle Exemplo</a>'
        f'<div class="usermenu"><span class="usertext">Aluno Teste</span></div></nav>'
        f'<div id="page"><div id="region-main" role="main">{body}</div></div></body></html>'
    )


def _activity(mid: int, modtype: str, name: str, *, href: str | None = None, extra: str = "", icon: str = "") -> str:
    link = (
        f'<a class="aalink" href="{href}">{icon}<span class="instancename">{name}'
        f'<span class="accesshide "> {modtype}</span></span></a>'
        if href
        else ""
    )
    return (
        f'<li class="activity activity-wrapper {modtype} modtype_{modtype}" id="module-{mid}" data-id="{mid}">'
        f'<div class="activity-item"><div class="activityname">{link}</div>{extra}</div></li>'
    )


def _section(num: int, name: str, activities: str, extra: str = "") -> str:
    return (
        f'<li id="section-{num}" class="section course-section main clearfix" data-sectionname="{name}">'
        f'<h3 class="sectionname" data-for="section_title">{name}</h3>{extra}'
        f'<ul class="section m-0 p-0 img-text">{activities}</ul></li>'
    )


@dataclass
class FakeMoodleWeb:
    pdf: bytes
    pptx: bytes
    pdf8: bytes = b""
    pdf9: bytes = b""
    sessions: set[str] = field(default_factory=set)
    issued: int = 0
    downloads: list[str] = field(default_factory=list)
    not_modified: int = 0
    ajax_fails: bool = False
    sso: bool = False
    ws_blocked: bool = True
    google_exports: int = 0
    prova2_grade: str = "-"
    lista1_submitted: bool = False
    hidden_events: set[int] = field(default_factory=set)

    @classmethod
    def build(cls, tmp: Path) -> FakeMoodleWeb:
        pdf = make_pdf(tmp / "w" / "aula01.pdf", "Aula 01", [("Introdução", ["Conceitos de banco de dados. " * 15])])
        pptx = make_pptx(tmp / "w" / "slides.pptx", "Slides", [("Parte 1", [("Tópico", ["Item"])])])
        aula8 = make_pdf(tmp / "w" / "aula8.pdf", "POO - Aula 8", [("Herança", ["Subclasses herdam atributos. " * 15])])
        aula9 = make_pdf(tmp / "w" / "aula9.pdf", "POO - Aula 9", [("Polimorfismo", ["Sobrescrita de métodos. " * 15])])
        return cls(pdf=pdf.read_bytes(), pptx=pptx.read_bytes(), pdf8=aula8.read_bytes(), pdf9=aula9.read_bytes())

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    @staticmethod
    def _pct(grade: str) -> str:
        """'7,00' (de 10) → '70,00 %'."""
        if grade == "-":
            return "-"
        return f"{float(grade.replace(',', '.')) * 10:.2f} %".replace(".", ",")

    def expire_sessions(self) -> None:
        self.sessions.clear()

    # ------------------------------------------------------------------ server
    def _authed(self, req: httpx.Request) -> bool:
        cookie = req.headers.get("cookie", "")
        return any(f"MoodleSession={s}" in cookie for s in self.sessions)

    def _redirect(self, location: str, **headers: str) -> httpx.Response:
        return httpx.Response(303, headers={"location": f"{BASE}{location}", **headers})

    def handle(self, req: httpx.Request) -> httpx.Response:
        url = urlsplit(str(req.url))
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        path = unquote(url.path)

        if url.netloc == "docs.google.com":
            if path == f"/presentation/d/{SLIDES_PUBLIC}/export/pptx":
                self.google_exports += 1
                ctype = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                return httpx.Response(200, content=self.pptx, headers={"content-type": ctype})
            # restrito: o Google responde com a página de login
            return httpx.Response(
                200, text="<html>Fazer login - Contas do Google</html>", headers={"content-type": "text/html"}
            )

        if path in {"/webservice/rest/server.php", "/login/token.php"}:
            if self.ws_blocked:
                return httpx.Response(200, json={"error": "Serviço indisponível", "errorcode": "servicenotavailable"})
            return httpx.Response(404)

        if path == "/login/index.php":
            if req.method == "GET":
                if self.sso:
                    return httpx.Response(
                        200, text='<html><body><a href="/auth/saml2/login.php">Entrar com Google</a></body></html>'
                    )
                form = (
                    '<form class="login-form" action="' + BASE + '/login/index.php" method="post" id="login">'
                    '<input type="hidden" name="logintoken" value="LT1"><input name="username"><input type="password" name="password">'
                    "</form>"
                )
                return httpx.Response(
                    200, text=_page(form, "Acessar"), headers={"set-cookie": "MoodleSession=anon; path=/"}
                )
            form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            if form.get("username") == USER and form.get("password") == PASSWORD and form.get("logintoken") == "LT1":
                self.issued += 1
                sid = f"s{self.issued}"
                self.sessions.add(sid)
                return self._redirect("/my/", **{"set-cookie": f"MoodleSession={sid}; path=/"})
            err = '<div class="alert alert-danger" id="loginerrormessage">Nome de usuário ou senha errados. Por favor tente outra vez.</div>'
            return httpx.Response(200, text=_page(err, "Acessar"))

        if not self._authed(req):
            return self._redirect("/login/index.php")

        if path in ("/my/", "/my/courses.php"):
            links = f'<a href="{BASE}/course/view.php?id=201">Banco de Dados</a><a href="{BASE}/course/view.php?id=202">Redes</a>'
            return httpx.Response(200, text=_page(f"<h2>Painel</h2>{links}"))

        if path == "/lib/ajax/service.php" and "core_calendar_get_action_events_by_timesort" in q.get("info", ""):
            assert q.get("sesskey") == SESSKEY
            now = int(time.time())
            events = [
                {
                    "id": 9001,
                    "name": "Lista 1 - Modelagem está marcado(a) para esta data",
                    "activityname": "Lista 1 - Modelagem",
                    "modulename": "assign",
                    "course": {"id": 201, "fullname": "Banco de Dados"},
                    "timesort": now - 2 * 86400,
                    "url": f"{BASE}/mod/assign/view.php?id=503",
                    "action": {"name": "Adicionar envio", "actionable": True},
                },
                {
                    "id": 9002,
                    "name": "Prova 2 fecha",
                    "activityname": "Prova 2",
                    "modulename": "quiz",
                    "course": {"id": 201, "fullname": "Banco de Dados"},
                    "timesort": now + 3 * 86400,
                    "url": f"{BASE}/mod/quiz/view.php?id=703",
                    "action": {"name": "Tentar questionário agora", "actionable": True},
                },
                {
                    "id": 9003,
                    "name": "Trabalho de redes",
                    "activityname": "Trabalho de redes",
                    "modulename": "assign",
                    "course": {"id": 202, "fullname": "Redes"},
                    "timesort": now + 20 * 86400,
                    "url": f"{BASE}/mod/assign/view.php?id=601",
                    "action": {"name": "Adicionar envio", "actionable": True},
                },
            ]
            events = [e for e in events if e["id"] not in self.hidden_events]
            return httpx.Response(
                200, json=[{"error": False, "data": {"events": events, "firstid": 9001, "lastid": 9003}}]
            )
        if path == "/grade/report/user/index.php":
            if q["id"] == "201":
                html = grade_report(
                    grade_row("Prova 1", mod=("quiz", 701), weight="30,00 %", grade="8,00", pct="80,00 %"),
                    grade_row(
                        "Lista 1 - Modelagem",
                        mod=("assign", 503),
                        weight="30,00 %",
                        grade="6,50",
                        pct="65,00 %",
                        feedback="Revise a cardinalidade.",
                    ),
                    grade_row(
                        "Prova 2",
                        mod=("quiz", 703),
                        weight="40,00 %",
                        grade=self.prova2_grade,
                        pct=self._pct(self.prova2_grade),
                    ),
                    grade_row("Total do curso", grade="4,35"),
                )
            else:
                html = grade_report(grade_row("Trabalho de redes", mod=("assign", 601), weight="100,00 %"))
            return httpx.Response(200, text=_page(html))
        if path == "/lib/ajax/service.php":
            assert q.get("sesskey") == SESSKEY
            if self.ajax_fails:
                return httpx.Response(
                    200, json=[{"error": True, "exception": {"errorcode": "servicerequireslogin", "message": "x"}}]
                )
            courses = [
                {"id": 201, "shortname": "BD", "fullname": "Banco de Dados"},
                {"id": 202, "shortname": "RED", "fullname": "Redes"},
            ]
            return httpx.Response(200, json=[{"error": False, "data": {"courses": courses, "nextoffset": 2}}])

        if path == "/course/view.php":
            return httpx.Response(200, text=_page(self.course_page(int(q["id"]), q.get("section"))))

        if path == "/mod/resource/view.php":
            if q["id"] == "501":
                return self._redirect("/pluginfile.php/9/mod_resource/content/1/aula01.pdf")
            if q["id"] == "507":  # exibição embutida
                body = f'<div class="resourceworkaround">Clique <a href="{BASE}/pluginfile.php/9/mod_resource/content/2/slides.pptx">slides.pptx</a></div>'
                return httpx.Response(200, text=_page(body), headers={"content-type": "text/html; charset=utf-8"})
        if path == "/pluginfile.php/9/mod_resource/content/1/aula01.pdf":
            if req.headers.get("if-none-match") == '"e1"':
                self.not_modified += 1
                return httpx.Response(304)
            self.downloads.append(path)
            return httpx.Response(
                200,
                content=self.pdf,
                headers={
                    "content-type": "application/pdf",
                    "etag": '"e1"',
                    "content-disposition": 'inline; filename="aula01.pdf"',
                },
            )
        if path == "/pluginfile.php/9/mod_resource/content/2/slides.pptx":
            self.downloads.append(path)
            return httpx.Response(200, content=self.pptx, headers={"content-type": "application/vnd.ms-powerpoint"})
        if path == "/pluginfile.php/551310/mod_resource/content/1/POO - Aula 8.pdf":
            self.downloads.append(path)
            return httpx.Response(200, content=self.pdf8, headers={"content-type": "application/pdf"})
        if path == "/pluginfile.php/551311/mod_resource/content/1/POO - Aula 9.pdf":
            self.downloads.append(path)
            return httpx.Response(200, content=self.pdf9, headers={"content-type": "application/pdf"})
        if path == "/mod/url/view.php" and q["id"] == "510":
            target = f"{BASE}/pluginfile.php/551311/mod_resource/content/1/POO%20-%20Aula%209.pdf"
            return httpx.Response(303, headers={"location": target})
        if path == "/mod/url/view.php":
            links = {
                "505": "https://www.youtube.com/watch?v=abc",
                "508": f"https://docs.google.com/presentation/d/{SLIDES_PUBLIC}/edit?usp=sharing",
                "509": f"https://docs.google.com/presentation/d/{SLIDES_PRIVATE}/edit",
            }
            if q.get("redirect") == "1" and q["id"] != "509":
                return httpx.Response(303, headers={"location": links[q["id"]]})
            # 509: exibição "embutida" — o link aparece dentro da página
            return httpx.Response(
                200, text=_page(f'<div class="urlworkaround"><a href="{links[q["id"]]}">abrir</a></div>')
            )
        if path == "/mod/folder/view.php":
            files = (
                f'<a href="{BASE}/pluginfile.php/10/mod_folder/content/0/notas%20de%20aula.html?forcedownload=1">notas</a>'
                f'<a href="{BASE}/pluginfile.php/10/mod_folder/content/0/codigo.zip?forcedownload=1">zip</a>'
            )
            return httpx.Response(200, text=_page(f'<div class="foldertree">{files}</div>'))
        if path == "/pluginfile.php/10/mod_folder/content/0/notas de aula.html":
            self.downloads.append(path)
            return httpx.Response(
                200,
                text="<html><body><h1>Notas</h1><p>Chave primária identifica a tupla.</p></body></html>",
                headers={"content-type": "text/html"},
            )
        if path == "/pluginfile.php/10/mod_folder/content/0/codigo.zip":
            return httpx.Response(200, content=b"PK\x03\x04zip", headers={"content-type": "application/zip"})
        if path == "/mod/assign/view.php" and q.get("id") == "503":
            body = (
                assign_page(
                    submission="Enviado para avaliação",
                    sub_cls="submissionstatussubmitted",
                    grading="Não há notas",
                    grading_cls="submissionnotgraded",
                    remaining="Enviada 1 dia adiantado",
                    remaining_cls="earlysubmission",
                )
                if self.lista1_submitted
                else assign_page(
                    submission="Nenhuma tentativa",
                    sub_cls="submissionstatusnew",
                    grading="Não há notas",
                    grading_cls="submissionnotgraded",
                    remaining="A tarefa está atrasada por: 2 dias",
                    remaining_cls="overdue",
                )
            )
            body += (
                '<div data-region="activity-dates"><strong>Vencimento:</strong> sexta-feira, 5 dez. 2026, 23:59</div>'
                '<div class="activity-description"><p>Modele o diagrama ER da biblioteca.</p></div>'
            )
            return httpx.Response(200, text=_page(body))
        if path == "/mod/assign/view.php":
            body = (
                '<h2>Lista 1</h2><div data-region="activity-dates"><div><strong>Vencimento:</strong> sexta-feira, 5 dez. 2026, 23:59</div></div>'
                '<div class="activity-description"><p>Modele o diagrama ER da biblioteca.</p></div>'
                '<form><input name="x"></form>'
            )
            return httpx.Response(200, text=_page(body))
        if path == "/mod/page/view.php":
            return httpx.Response(
                200, text=_page("<h2>Plano de ensino</h2><p>Avaliações: duas provas e um projeto.</p>")
            )
        return httpx.Response(404)

    def course_page(self, course_id: int, section: str | None) -> str:
        if course_id == 201:
            pdf_icon = f'<img class="activityicon" src="{BASE}/theme/image.php/boost/core/1/f/pdf">'
            general = _section(0, "Geral", _activity(500, "forum", "Avisos", href=f"{BASE}/mod/forum/view.php?id=500"))
            aula = _section(
                1,
                "Aula 01 - Introdução",
                _activity(
                    501, "resource", "Slides da aula 1", href=f"{BASE}/mod/resource/view.php?id=501", icon=pdf_icon
                )
                + _activity(507, "resource", "Apresentação", href=f"{BASE}/mod/resource/view.php?id=507")
                + _activity(502, "folder", "Materiais extras", href=f"{BASE}/mod/folder/view.php?id=502")
                + _activity(
                    503,
                    "assign",
                    "Lista 1 - Modelagem",
                    href=f"{BASE}/mod/assign/view.php?id=503",
                    extra='<div data-region="activity-dates"><div><strong>Aberto:</strong> segunda-feira, 24 nov. 2026, 00:00</div>'
                    "<div><strong>Vencimento:</strong> sexta-feira, 5 dez. 2026, 23:59</div></div>",
                )
                + _activity(
                    504,
                    "label",
                    "",
                    extra='<div class="contentwithoutlink"><p>Leiam o capítulo 2 antes da aula.</p></div>',
                )
                + _activity(505, "url", "Vídeo", href=f"{BASE}/mod/url/view.php?id=505")
                + _activity(506, "page", "Plano de ensino", href=f"{BASE}/mod/page/view.php?id=506")
                + _activity(508, "url", "Slides aula 2 (Google)", href=f"{BASE}/mod/url/view.php?id=508")
                + _activity(510, "url", "Aula 9 (PDF)", href=f"{BASE}/mod/url/view.php?id=510")
                + _activity(
                    509,
                    "url",
                    "Slides restritos",
                    href=f"{BASE}/mod/url/view.php?id=509",
                    extra='<div class="activity-description"><p>Material da semana 3.</p></div>',
                ),
                '<div class="summarytext"><p>Slides: <a href="'
                + BASE
                + '/pluginfile.php/551310/mod_resource/content/1/POO%20-%20Aula%208.pdf">POO - Aula 8</a></p></div>',
            )
            return f'<ul class="topics">{general}{aula}</ul>'
        # 202: formato "uma seção por página"
        if section == "1":
            acts = _activity(601, "assign", "Trabalho de redes", href=f"{BASE}/mod/assign/view.php?id=601")
            return f'<ul class="topics">{_section(1, "Semana 1 - Camadas", acts)}</ul>'
        summary = f'<a href="{BASE}/course/view.php?id=202&amp;section=1">Semana 1 - Camadas</a>'
        return f'<ul class="topics">{_section(0, "Geral", "")}{_section(1, "Semana 1 - Camadas", "", summary)}</ul>'


def dump(o: object) -> str:
    return json.dumps(o)

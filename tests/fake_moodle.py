"""Moodle simulado (httpx.MockTransport) para testar o conector sem rede."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx

from moodletracker.devtools.samples import make_moodle_html, make_pdf, make_pptx

BASE = "https://moodle.exemplo.edu.br"
USER, PASSWORD = "2200000", "senha-certa"


@dataclass
class FakeMoodle:
    files: dict[str, bytes]
    valid_tokens: set[str] = field(default_factory=set)
    issued: int = 0
    downloads: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    login_bodies: list[str] = field(default_factory=list)

    @classmethod
    def build(cls, tmp: Path) -> FakeMoodle:
        pdf = make_pdf(tmp / "f" / "normalizacao.pdf", "Normalização", [("Dependências", ["X determina Y. " * 20])])
        pptx = make_pptx(tmp / "f" / "indices.pptx", "Índices", [("Fundamentos", [("B-tree", ["Balanceada"])])])
        page = make_moodle_html(tmp / "f" / "index.html", "Plano de ensino", [("Ementa", ["Modelagem relacional."])])
        return cls(
            files={
                "/webservice/pluginfile.php/10/mod_resource/content/1/normalizacao.pdf": pdf.read_bytes(),
                "/webservice/pluginfile.php/11/mod_folder/content/0/indices.pptx": pptx.read_bytes(),
                "/webservice/pluginfile.php/11/mod_folder/content/0/leiame.txt": b"texto",
                "/webservice/pluginfile.php/12/mod_page/content/3/index.html": page.read_bytes(),
            }
        )

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    # ------------------------------------------------------------------ server
    def handle(self, req: httpx.Request) -> httpx.Response:
        url = urlsplit(str(req.url))
        if url.path == "/login/token.php":
            self.login_bodies.append(req.content.decode())
            form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            if form.get("username") == USER and form.get("password") == PASSWORD:
                self.issued += 1
                token = f"tok{self.issued}"
                self.valid_tokens.add(token)
                return httpx.Response(200, json={"token": token, "privatetoken": None})
            return httpx.Response(200, json={"error": "Login inválido, tente novamente", "errorcode": "invalidlogin"})
        if url.path == "/webservice/rest/server.php":
            form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            if form.get("wstoken") not in self.valid_tokens:
                return httpx.Response(
                    200,
                    json={"exception": "moodle_exception", "errorcode": "invalidtoken", "message": "Token inválido"},
                )
            fn = form["wsfunction"]
            self.calls.append(fn)
            return httpx.Response(200, json=self.function(fn, form))
        if url.path.startswith("/webservice/pluginfile.php"):
            token = parse_qs(url.query).get("token", [""])[0]
            if token not in self.valid_tokens:
                return httpx.Response(
                    200,
                    json={"error": "Token inválido", "errorcode": "invalidtoken"},
                    headers={"content-type": "application/json"},
                )
            self.downloads.append(url.path)
            data = self.files.get(url.path)
            return httpx.Response(200, content=data) if data is not None else httpx.Response(404)
        return httpx.Response(404)

    def function(self, fn: str, form: dict[str, str]) -> object:
        if fn == "core_webservice_get_site_info":
            return {
                "sitename": "Moodle Exemplo",
                "username": USER,
                "fullname": "Aluno Teste",
                "userid": 77,
                "release": "4.1",
            }
        if fn == "core_enrol_get_users_courses":
            assert form["userid"] == "77"
            return [
                {"id": 101, "shortname": "BD", "fullname": "Banco de Dados", "visible": 1},
                {"id": 102, "shortname": "ES", "fullname": "Engenharia de Software", "visible": 1},
                {"id": 103, "shortname": "OCULTA", "fullname": "Oculta", "visible": 0},
            ]
        if fn == "core_course_get_contents":
            return COURSES[int(form["courseid"])]
        raise AssertionError(f"função inesperada {fn}")


def _file(path: str, name: str, mtime: int = 1_700_000_000, size: int = 100) -> dict[str, object]:
    return {
        "type": "file",
        "filename": name,
        "filepath": "/",
        "fileurl": f"{BASE}{path}",
        "timemodified": mtime,
        "filesize": size,
        "mimetype": "application/octet-stream",
    }


COURSES: dict[int, list[dict[str, object]]] = {
    101: [
        {
            "id": 1,
            "name": "Geral",
            "modules": [
                {"id": 900, "modname": "forum", "name": "Avisos", "uservisible": True},  # sem descrição: ignorado
            ],
        },
        {
            "id": 2,
            "name": "Aula 03 - Normalização",
            "modules": [
                {
                    "id": 10,
                    "modname": "resource",
                    "name": "Slides de normalização",
                    "uservisible": True,
                    "url": f"{BASE}/mod/resource/view.php?id=10",
                    "contents": [
                        _file("/pluginfile.php/10/mod_resource/content/1/normalizacao.pdf", "normalizacao.pdf")
                    ],
                },
                {
                    "id": 11,
                    "modname": "folder",
                    "name": "Material complementar",
                    "uservisible": True,
                    "contents": [
                        _file("/webservice/pluginfile.php/11/mod_folder/content/0/indices.pptx", "indices.pptx"),
                        _file("/webservice/pluginfile.php/11/mod_folder/content/0/leiame.txt", "leiame.txt"),
                    ],
                },
                {
                    "id": 13,
                    "modname": "url",
                    "name": "Vídeo externo",
                    "uservisible": True,
                    "description": "<p>Assista antes da aula.</p>",
                    "contents": [{"type": "url", "fileurl": "https://youtu.be/x"}],
                },
                {
                    "id": 14,
                    "modname": "assign",
                    "name": "Lista 1 - Formas normais",
                    "uservisible": True,
                    "description": "<p>Resolva os exercícios 1 a 5 sobre <strong>3FN</strong>.</p>",
                    "url": f"{BASE}/mod/assign/view.php?id=14",
                    "dates": [
                        {"label": "Aberto:", "timestamp": 1_767_000_000, "dataid": "allowsubmissionsfromdate"},
                        {"label": "Vencimento:", "timestamp": 1_767_600_000, "dataid": "duedate"},
                    ],
                },
                {
                    "id": 15,
                    "modname": "resource",
                    "name": "Oculto",
                    "uservisible": False,
                    "contents": [_file("/webservice/pluginfile.php/15/x.pdf", "x.pdf")],
                },
            ],
        },
    ],
    102: [
        {
            "id": 3,
            "name": "",
            "modules": [
                {
                    "id": 12,
                    "modname": "page",
                    "name": "Plano de ensino",
                    "uservisible": True,
                    "contents": [_file("/webservice/pluginfile.php/12/mod_page/content/3/index.html", "index.html")],
                },
            ],
        },
    ],
}


def dump(o: object) -> str:
    return json.dumps(o)

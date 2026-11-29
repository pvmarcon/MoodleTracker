"""Cliente Moodle Web Services (REST + token do app móvel)."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

import httpx

from moodletracker.academic.parsing import grades_table_to_html
from moodletracker.collectors.moodle.external import fetch_external
from moodletracker.collectors.moodle.protocol import MoodleCourse, MoodleResource, MoodleSite
from moodletracker.errors import CollectorError
from moodletracker.logs import get_logger

log = get_logger(__name__)

TOKEN_FILE = "token.json"
_SECRET_QS = re.compile(r"(token|wstoken|password|sesskey|logintoken)=[^&\s]+", re.IGNORECASE)
_RETRY_STATUS = {429, 500, 502, 503, 504}

# Mensagens amigáveis para os errorcodes mais comuns do Moodle.
_AUTH_ERRORS = {
    "invalidlogin": "Usuário ou senha inválidos.",
    "enablewsdescription": "Os Web Services estão desabilitados neste Moodle (peça ao suporte ou use o modo navegador).",  # noqa: E501
    "servicenotavailable": "O serviço do app móvel não está disponível para este usuário/site.",
    "sitemaintenance": "O Moodle está em manutenção.",
    "usernotfullysetup": "O cadastro do usuário está incompleto no Moodle (aceite de termos/perfil pendente).",
    "forcepasswordchangenotice": "O Moodle exige troca de senha antes de liberar o acesso.",
    "restoredaccountresetpassword": "A conta exige redefinição de senha.",
    "invalidtoken": "Token inválido ou expirado.",
    "accessexception": "Acesso negado pelo Moodle.",
}


def redact(text: str) -> str:
    """Remove token/senha de URLs e mensagens antes de logar."""
    return _SECRET_QS.sub(r"\1=***", text)


def _ts(value: Any) -> datetime | None:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(n, tz=UTC) if n > 0 else None


def _flatten(params: dict[str, Any], prefix: str = "") -> list[tuple[str, str]]:
    """Moodle REST espera arrays como ``key[0][name]=…``."""
    out: list[tuple[str, str]] = []
    for k, v in params.items():
        key = f"{prefix}[{k}]" if prefix else str(k)
        if isinstance(v, dict):
            out += _flatten(v, key)
        elif isinstance(v, list | tuple):
            out += _flatten({str(i): item for i, item in enumerate(v)}, key)
        elif isinstance(v, bool):
            out.append((key, "1" if v else "0"))
        elif v is not None:
            out.append((key, str(v)))
    return out


class MoodleAuthError(CollectorError):
    def __init__(self, errorcode: str, message: str) -> None:
        self.errorcode = errorcode
        friendly = _AUTH_ERRORS.get(errorcode, "")
        detail = message.strip() if message and message.strip() not in friendly else ""
        text = " — Moodle: ".join(p for p in (friendly, detail) if p) or errorcode
        super().__init__(f"{text} [{errorcode}]")


class MoodleWSClient:
    def __init__(
        self,
        *,
        base_url: str,
        username: str | None = None,
        password: str | None = None,
        token: str | None = None,
        service: str = "moodle_mobile_app",
        cache_dir: Path | None = None,
        timeout_s: float = 60,
        request_delay_ms: int = 0,
        external_refresh_s: float = 6 * 3600,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._external_refresh_s = external_refresh_s
        self._username, self._password, self._static_token = username, password, token
        self.service = service
        self.cache_dir = cache_dir
        self._delay = request_delay_ms / 1000
        self._token: str | None = token or self._load_cached_token()
        self._site: MoodleSite | None = None
        self._http = httpx.Client(
            timeout=timeout_s,
            transport=transport,
            follow_redirects=True,
            headers={"User-Agent": "MoodleTracker/0.1 (+moodle_mobile_app)"},
        )

    # ------------------------------------------------------------------ token

    def _token_path(self) -> Path | None:
        return self.cache_dir / TOKEN_FILE if self.cache_dir else None

    def _load_cached_token(self) -> str | None:
        path = self._token_path()
        if not path or not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if data.get("base_url") == self.base_url and data.get("username") == self._username:
            token = data.get("token")
            return token if isinstance(token, str) else None
        return None

    def _save_token(self, token: str) -> None:
        path = self._token_path()
        if not path:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "base_url": self.base_url,
                "username": self._username,
                "token": token,
                "issued_at": datetime.now(UTC).isoformat(),
            }
        )
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)

    def _forget_token(self) -> None:
        self._token = None
        path = self._token_path()
        if path and path.exists():
            path.unlink()

    def login(self) -> str:
        """Obtém um token via ``/login/token.php`` (credenciais enviadas por POST, nunca na URL)."""
        if not (self._username and self._password):
            raise CollectorError("Sem token válido e sem MT_MOODLE_USERNAME/MT_MOODLE_PASSWORD para obter um novo.")
        data = self._request(
            "POST",
            f"{self.base_url}/login/token.php",
            data={"username": self._username, "password": self._password, "service": self.service},
        ).json()
        if "token" not in data:
            raise MoodleAuthError(str(data.get("errorcode", "")), str(data.get("error", "")))
        self._token = str(data["token"])
        self._save_token(self._token)
        log.info("moodle.login_ok", base_url=self.base_url, username=self._username, service=self.service)
        return self._token

    @property
    def token(self) -> str:
        return self._token or self.login()

    # ------------------------------------------------------------------ http

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        if self._delay:
            time.sleep(self._delay)
        for attempt in range(1, 4):
            try:
                resp = self._http.request(method, url, **kwargs)
            except httpx.HTTPError as exc:
                if attempt == 3:
                    raise CollectorError(f"Falha de rede ao acessar o Moodle: {redact(str(exc))}") from exc
                time.sleep(0.5 * 2**attempt)
                continue
            if resp.status_code in _RETRY_STATUS and attempt < 3:
                log.warning("moodle.retry", status=resp.status_code, url=redact(url), attempt=attempt)
                time.sleep(0.5 * 2**attempt)
                continue
            if resp.status_code >= 400:
                raise CollectorError(f"Moodle respondeu HTTP {resp.status_code} em {redact(url)}")
            return resp
        raise CollectorError("Moodle indisponível após novas tentativas")

    def call(self, function: str, **params: Any) -> Any:
        """Chama uma função REST; renova o token uma vez se ele expirou."""
        for attempt in (1, 2):
            body = [
                ("wstoken", self.token),
                ("wsfunction", function),
                ("moodlewsrestformat", "json"),
                *_flatten(params),
            ]
            data = self._request("POST", f"{self.base_url}/webservice/rest/server.php", data=dict(body)).json()
            if isinstance(data, dict) and "exception" in data:
                code = str(data.get("errorcode", ""))
                if code in {"invalidtoken", "accessexception"} and attempt == 1 and self._password:
                    log.info("moodle.token_refresh", reason=code)
                    self._forget_token()
                    continue
                if code in _AUTH_ERRORS:
                    raise MoodleAuthError(code, str(data.get("message", "")))
                raise CollectorError(f"Moodle: {function} falhou — {data.get('message', code)} [{code}]")
            return data
        raise CollectorError(f"Moodle: {function} falhou após renovar o token")

    # ------------------------------------------------------------------ API de alto nível

    def site_info(self) -> MoodleSite:
        if self._site is None:
            d = self.call("core_webservice_get_site_info")
            self._site = MoodleSite(
                sitename=d.get("sitename", ""),
                username=d.get("username", ""),
                fullname=d.get("fullname", ""),
                userid=int(d["userid"]),
                release=d.get("release"),
            )
        return self._site

    def list_courses(self) -> list[MoodleCourse]:
        rows = self.call("core_enrol_get_users_courses", userid=self.site_info().userid)
        return [
            MoodleCourse(
                id=int(c["id"]), shortname=c.get("shortname", ""), fullname=c.get("fullname") or c.get("shortname", "")
            )
            for c in rows
            if c.get("visible", 1)
        ]

    def iter_resources(self, course: MoodleCourse) -> Iterator[MoodleResource]:
        sections = self.call("core_course_get_contents", courseid=course.id)
        position = 0
        for idx, section in enumerate(sections):
            section_name = (section.get("name") or "").strip() or ("Geral" if idx == 0 else f"Seção {idx}")
            for mod in section.get("modules", []):
                position += 1
                if not mod.get("uservisible", True) or mod.get("visible", 1) == 0:
                    continue
                for res in self._module_resources(course, section_name, mod):
                    yield res.model_copy(update={"section_index": idx, "position": position})

    def _module_resources(self, course: MoodleCourse, section: str, mod: dict[str, Any]) -> Iterator[MoodleResource]:
        modname = str(mod.get("modname", ""))
        base = {
            "course_id": course.id,
            "course_name": course.fullname,
            "section_name": section,
            "module_id": int(mod["id"]),
            "module_type": modname,
            "module_name": (mod.get("name") or modname).strip(),
            "view_url": mod.get("url"),
        }
        dates = {d.get("dataid") or d.get("label", ""): _ts(d.get("timestamp")) for d in mod.get("dates", []) or []}
        due = (
            dates.get("duedate")
            or dates.get("timeclose")
            or next((v for k, v in dates.items() if v and re.search(r"venc|prazo|due|fecha|close", str(k), re.I)), None)
        )
        opened = (
            dates.get("allowsubmissionsfromdate")
            or dates.get("timeopen")
            or next((v for k, v in dates.items() if v and re.search(r"abert|abre|open|dispon", str(k), re.I)), None)
        )
        base["opened_at"] = opened
        files = [c for c in mod.get("contents", []) or [] if c.get("type") == "file" and c.get("fileurl")]

        if modname in {"resource", "folder"} and files:
            for f in files:
                path = (f.get("filepath") or "/").strip("/")
                filename = f"{path}/{f['filename']}" if path and modname == "folder" else f["filename"]
                yield MoodleResource(
                    **base,
                    filename=filename,
                    file_url=f["fileurl"],
                    mimetype=f.get("mimetype"),
                    filesize=f.get("filesize"),
                    time_modified=_ts(f.get("timemodified")),
                    due_at=due,
                )
            return
        if modname == "url":
            link = next((c.get("fileurl") for c in mod.get("contents", []) or [] if c.get("type") == "url"), None)
            if link:
                yield MoodleResource(
                    **base,
                    filename=f"{base['module_name']}.html",
                    file_url=str(link),
                    filename_known=False,
                    description_html=(mod.get("description") or None),
                    due_at=due,
                )
                return
        if modname == "page" and files:
            main = next((f for f in files if f["filename"].lower().endswith((".html", ".htm"))), None)
            if main:
                yield MoodleResource(
                    **base,
                    filename=f"{base['module_name']}.html",
                    file_url=main["fileurl"],
                    mimetype="text/html",
                    filesize=main.get("filesize"),
                    time_modified=_ts(main.get("timemodified")),
                    due_at=due,
                )
                return
        # Atividades/rótulos sem arquivo: sintetiza um HTML com descrição + datas (rastreio de atividades).
        description = (mod.get("description") or "").strip()
        if description or due or dates:
            yield MoodleResource(
                **base,
                filename=f"{base['module_name']}.html",
                html=self._activity_html(base, description, mod),
                mimetype="text/html",
                time_modified=_ts(mod.get("timemodified") or mod.get("added")),
                due_at=due,
            )

    @staticmethod
    def _activity_html(base: dict[str, Any], description: str, mod: dict[str, Any]) -> str:
        def fmt(value: Any) -> str:
            dt = _ts(value)
            return dt.strftime("%d/%m/%Y %H:%M UTC") if dt else ""

        rows = "".join(
            f"<li>{escape(str(d.get('label', '')))} <strong>{escape(fmt(d.get('timestamp')))}</strong></li>"
            for d in mod.get("dates", []) or []
        )
        link = f'<p><a href="{escape(base["view_url"])}">Abrir no Moodle</a></p>' if base.get("view_url") else ""
        return (
            f"<!doctype html><html><head><meta charset='utf-8'><title>{escape(base['module_name'])}</title></head>"
            f"<body><main><h1>{escape(base['module_name'])}</h1>"
            f"<p><em>Tipo: {escape(base['module_type'])} · Seção: {escape(base['section_name'])}</em></p>"
            f"{'<h2>Datas</h2><ul>' + rows + '</ul>' if rows else ''}"
            f"{'<h2>Descrição</h2>' + description if description else ''}{link}</main></body></html>"
        )

    # ------------------------------------------------------------------ painel acadêmico

    def grade_report_html(self, course_id: int) -> str:
        data = self.call("gradereport_user_get_grades_table", courseid=course_id, userid=self.site_info().userid)
        tables = (data or {}).get("tables") or []
        return grades_table_to_html(tables[0].get("tabledata", []) if tables else [])

    def action_events(self, days_back: int, days_ahead: int) -> list[dict[str, object]]:
        now = int(time.time())
        params: dict[str, Any] = {
            "timesortfrom": now - days_back * 86400,
            "timesortto": now + days_ahead * 86400,
            "limitnum": 50,
        }
        events: list[dict[str, object]] = []
        for _ in range(20):
            data = self.call("core_calendar_get_action_events_by_timesort", **params) or {}
            page = list(data.get("events") or [])
            events += page
            if len(page) < params["limitnum"] or not data.get("lastid"):
                break
            params["aftereventid"] = data["lastid"]
        return events

    def download(self, resource: MoodleResource, dest: Path) -> Path:
        """Grava o recurso em ``dest`` (atômico). Conteúdo sintetizado é escrito direto."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        if resource.module_type == "url" and resource.file_url and "/pluginfile.php/" in resource.file_url:
            internal = resource.model_copy(update={"module_type": "resource"})
            return self.download(internal, dest.parent / unquote(Path(resource.file_url.split("?")[0]).name))
        if resource.module_type == "url" and resource.file_url:
            return fetch_external(
                self._http,
                resource.file_url,
                dest.parent,
                resource.module_name,
                description=resource.description_html or "",
                refresh_s=self._external_refresh_s,
            )
        fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".dl-")
        try:
            with os.fdopen(fd, "wb") as fh:
                if resource.html is not None:
                    fh.write(resource.html.encode("utf-8"))
                elif resource.file_url:
                    url = self._authed_file_url(resource.file_url)
                    with self._http.stream("GET", url) as resp:
                        if resp.status_code >= 400:
                            raise CollectorError(f"Download falhou (HTTP {resp.status_code}): {resource.filename}")
                        ctype = resp.headers.get("content-type", "")
                        if "application/json" in ctype:  # Moodle devolve erro em JSON com status 200
                            body = json.loads(resp.read() or b"{}")
                            raise CollectorError(
                                f"Download negado: {body.get('message') or body.get('error') or 'erro'}"
                            )
                        for chunk in resp.iter_bytes():
                            fh.write(chunk)
                else:
                    raise CollectorError(f"Recurso sem conteúdo: {resource.filename}")
            os.replace(tmp, dest)
            return dest
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def _authed_file_url(self, url: str) -> str:
        parts = urlsplit(url)
        path = parts.path
        if "/webservice/pluginfile.php" not in path and "/pluginfile.php" in path:
            path = path.replace("/pluginfile.php", "/webservice/pluginfile.php", 1)
        query = [(k, v) for k, v in parse_qsl(parts.query) if k != "token"] + [("token", self.token)]
        return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query), parts.fragment))

    def close(self) -> None:
        self._http.close()

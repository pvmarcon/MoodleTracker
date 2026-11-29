"""Cliente Moodle "modo web": login pelo formulário normal + leitura das páginas (sem token de app).

Usado quando a instituição bloqueia o serviço do app móvel (``servicenotavailable``/``enablewsdescription``).

Fluxo:
1. ``GET /login/index.php`` → extrai ``logintoken`` (CSRF) → ``POST`` usuário/senha → cookie ``MoodleSession``.
   A sessão é guardada em ``cache_dir/session.json`` (0600) e reaproveitada até expirar.
2. Disciplinas: serviço AJAX interno ``core_course_get_enrolled_courses_by_timeline_classification`` (o mesmo
   que o painel "Meus cursos" usa) com fallback para links ``course/view.php?id=`` do painel.
3. Conteúdo: ``course/view.php`` → seções (``li.section``) → atividades (``li.activity``), compatível com
   temas Boost/Classic do Moodle 3.x e 4.x; formatos "uma seção por página" são seguidos.
4. Downloads com cookies de sessão; recursos usam ``?redirect=1`` e GET condicional (ETag/Last-Modified).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import zlib
from collections.abc import Iterator
from email.message import Message
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from bs4.element import Tag

from moodletracker.brain.writer import safe_name
from moodletracker.collectors.moodle.client import MoodleAuthError, redact
from moodletracker.collectors.moodle.dates import parse_activity_dates
from moodletracker.collectors.moodle.external import fetch_external
from moodletracker.collectors.moodle.protocol import MoodleCourse, MoodleResource, MoodleSite
from moodletracker.errors import CollectorError
from moodletracker.logs import get_logger

log = get_logger(__name__)

SESSION_FILE = "session.json"
_SESSKEY = re.compile(r'"sesskey"\s*:\s*"([A-Za-z0-9]+)"')
_MODULE_ID = re.compile(r"module-(\d+)")
_COURSE_LINK = re.compile(r"/course/view\.php\?id=(\d+)")
_RETRY_STATUS = {429, 500, 502, 503, 504}
# Atividades cuja página de visualização tem descrição/prazos úteis (o resto usa a descrição da página do curso).
_VIEW_PAGE_TYPES = {"assign", "quiz", "page", "lesson", "workshop", "choice", "feedback"}
RESOLVED_FILE = ".resolved.json"  # nome real do arquivo de um recurso, descoberto no 1º download
# Agrupadores sem conteúdo próprio: subseção (Moodle 4.5+) tem suas atividades coletadas na seção aninhada.
_CONTAINER_TYPES = {"subsection"}


def _date_lines(node: Tag) -> list[str]:
    """Linhas "Rótulo: data" do bloco de datas da atividade (um <div> por data no Moodle 4)."""
    rows = node.find_all("div", recursive=False) or [node]
    return [" ".join(r.get_text(" ", strip=True).split()) for r in rows if r.get_text(strip=True)]


def _text(el: Tag | None) -> str:
    """Texto visível, sem os rótulos de acessibilidade (``.accesshide``, ``.sr-only``)."""
    if el is None:
        return ""
    clone = BeautifulSoup(str(el), "html.parser")
    for hidden in clone.select(".accesshide, .sr-only, .visually-hidden"):
        hidden.decompose()
    return re.sub(r"\s+", " ", clone.get_text(" ")).strip()


def _filename_from_response(resp: httpx.Response, fallback: str) -> str:
    cd = resp.headers.get("content-disposition")
    if cd:
        msg = Message()
        msg["content-disposition"] = cd
        name = msg.get_filename()
        if name:
            return Path(name).name
    last = unquote(urlsplit(str(resp.url)).path.rsplit("/", 1)[-1])
    return last or fallback


class MoodleWebClient:
    mode = "web"

    def __init__(
        self,
        *,
        base_url: str,
        username: str | None,
        password: str | None,
        cache_dir: Path | None = None,
        timeout_s: float = 60,
        request_delay_ms: int = 0,
        external_refresh_s: float = 6 * 3600,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not (username and password):
            raise CollectorError("Modo web exige MT_MOODLE_USERNAME e MT_MOODLE_PASSWORD")
        self.base_url = base_url.rstrip("/")
        self._username, self._password = username, password
        self.cache_dir = cache_dir
        self._delay = request_delay_ms / 1000
        self._external_refresh_s = external_refresh_s
        self._http = httpx.Client(
            timeout=timeout_s,
            transport=transport,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (MoodleTracker/0.1)", "Accept-Language": "pt-BR,pt;q=0.9"},
        )
        self._sesskey: str | None = None
        self._site: MoodleSite | None = None
        self._resolved: dict[int, tuple[str, str]] = {}  # module_id → (url do arquivo, nome)
        self._load_session()

    # ------------------------------------------------------------------ sessão

    def _session_path(self) -> Path | None:
        return self.cache_dir / SESSION_FILE if self.cache_dir else None

    def _load_session(self) -> None:
        path = self._session_path()
        if not path or not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if data.get("base_url") != self.base_url or data.get("username") != self._username:
            return
        host = urlsplit(self.base_url).hostname or ""
        for name, value in (data.get("cookies") or {}).items():
            self._http.cookies.set(name, value, domain=host)

    def _save_session(self) -> None:
        path = self._session_path()
        if not path:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        cookies = {c.name: c.value for c in self._http.cookies.jar if c.value is not None}
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"base_url": self.base_url, "username": self._username, "cookies": cookies}, fh)

    def _forget_session(self) -> None:
        self._http.cookies.clear()
        self._sesskey = None
        path = self._session_path()
        if path and path.exists():
            path.unlink()

    # ------------------------------------------------------------------ http

    def _get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self._request("GET", url, **kwargs)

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
                time.sleep(0.5 * 2**attempt)
                continue
            if resp.status_code >= 400 and resp.status_code != 304:
                raise CollectorError(f"Moodle respondeu HTTP {resp.status_code} em {redact(url)}")
            return resp
        raise CollectorError("Moodle indisponível após novas tentativas")

    @staticmethod
    def _is_login_page(resp: httpx.Response) -> bool:
        return "/login/index.php" in urlsplit(str(resp.url)).path

    def _page(self, path_or_url: str) -> BeautifulSoup:
        """GET autenticado: refaz o login uma vez se a sessão expirou."""
        url = (
            urljoin(self.base_url + "/", path_or_url.lstrip("/")) if not path_or_url.startswith("http") else path_or_url
        )
        resp = self._get(url)
        if self._is_login_page(resp):
            self.login()
            resp = self._get(url)
            if self._is_login_page(resp):
                raise MoodleAuthError("invalidlogin", "Sessão recusada após novo login")
        self._capture_sesskey(resp.text)
        return BeautifulSoup(resp.text, "html.parser")

    def _capture_sesskey(self, html: str) -> None:
        m = _SESSKEY.search(html)
        if m:
            self._sesskey = m.group(1)

    # ------------------------------------------------------------------ login

    def login(self) -> None:
        self._http.cookies.clear()
        resp = self._get(f"{self.base_url}/login/index.php")
        soup = BeautifulSoup(resp.text, "html.parser")
        form = soup.select_one("form#login") or soup.select_one('form[action*="login/index.php"]')
        token_input = soup.select_one('input[name="logintoken"]')
        if form is None or soup.select_one('input[name="password"]') is None:
            raise CollectorError(
                "A página de login não tem formulário de usuário/senha (provável login institucional/SSO). "
                "Será necessário o modo navegador (Playwright)."
            )
        action = urljoin(str(resp.url), str(form.get("action") or "/login/index.php"))
        data = {"username": self._username, "password": self._password, "anchor": ""}
        if token_input is not None:
            data["logintoken"] = str(token_input.get("value") or "")
        resp = self._request("POST", action, data=data)
        if self._is_login_page(resp):
            err = BeautifulSoup(resp.text, "html.parser").select_one(
                "#loginerrormessage, .loginerrors, .alert-danger, .error"
            )
            raise MoodleAuthError("invalidlogin", _text(err) or "Login recusado")
        self._capture_sesskey(resp.text)
        self._save_session()
        log.info("moodle.web_login_ok", base_url=self.base_url, username=self._username)

    def site_info(self) -> MoodleSite:
        if self._site is None:
            soup = self._page("/my/")
            if not self._sesskey:
                raise CollectorError("Login aparentemente ok, mas a página não expõe sesskey (tema não suportado)")
            name = _text(
                soup.select_one(".usertext, .userbutton .usertext, #usernavigation .usermenu .login, .logininfo a")
            )
            sitename = _text(soup.select_one(".navbar-brand, .site-name, header .sitename")) or (
                soup.title.get_text(strip=True) if soup.title else self.base_url
            )
            sitename = sitename.split(" | ")[-1].strip() or sitename  # "Dashboard | Moodle X" → "Moodle X"
            self._site = MoodleSite(
                sitename=sitename, username=self._username, fullname=name or self._username, userid=0
            )
        return self._site

    # ------------------------------------------------------------------ disciplinas

    def list_courses(self) -> list[MoodleCourse]:
        self.site_info()
        try:
            return self._courses_via_ajax()
        except CollectorError as exc:
            log.info("moodle.web_courses_ajax_failed", error=str(exc), fallback="dashboard links")
        return self._courses_via_links()

    def _ajax(self, method: str, args: dict[str, Any]) -> Any:
        if not self._sesskey:
            self.site_info()
        url = f"{self.base_url}/lib/ajax/service.php?sesskey={self._sesskey}&info={method}"
        resp = self._request("POST", url, json=[{"index": 0, "methodname": method, "args": args}])
        try:
            payload = resp.json()[0]
        except (ValueError, IndexError, KeyError, TypeError) as exc:
            raise CollectorError(f"Resposta AJAX inesperada em {method}") from exc
        if payload.get("error"):
            exc_info = payload.get("exception") or {}
            raise CollectorError(f"AJAX {method}: {exc_info.get('message') or exc_info.get('errorcode') or 'erro'}")
        return payload.get("data")

    def _courses_via_ajax(self) -> list[MoodleCourse]:
        courses: dict[int, MoodleCourse] = {}
        for classification in ("all", "inprogress"):
            data = self._ajax(
                "core_course_get_enrolled_courses_by_timeline_classification",
                {"offset": 0, "limit": 0, "classification": classification, "sort": "fullname"},
            )
            for c in (data or {}).get("courses", []):
                courses[int(c["id"])] = MoodleCourse(
                    id=int(c["id"]),
                    shortname=c.get("shortname", ""),
                    fullname=c.get("fullname") or c.get("shortname", ""),
                )
            if courses:
                break
        if not courses:
            raise CollectorError("Nenhuma disciplina retornada pelo serviço AJAX")
        return sorted(courses.values(), key=lambda c: c.fullname)

    def _courses_via_links(self) -> list[MoodleCourse]:
        courses: dict[int, MoodleCourse] = {}
        for path in ("/my/courses.php", "/my/"):
            soup = self._page(path)
            for a in soup.select('a[href*="/course/view.php?id="]'):
                m = _COURSE_LINK.search(str(a.get("href")))
                name = _text(a)
                if m and name and int(m.group(1)) > 1:
                    courses.setdefault(int(m.group(1)), MoodleCourse(id=int(m.group(1)), shortname=name, fullname=name))
        return sorted(courses.values(), key=lambda c: c.fullname)

    # ------------------------------------------------------------------ conteúdo

    # ------------------------------------------------------------------ painel acadêmico

    def grade_report_html(self, course_id: int) -> str:
        return str(self._page(f"/grade/report/user/index.php?id={course_id}"))

    def action_events(self, days_back: int, days_ahead: int) -> list[dict[str, object]]:
        now = int(time.time())
        args: dict[str, Any] = {
            "limitnum": 50,
            "timesortfrom": now - days_back * 86400,
            "timesortto": now + days_ahead * 86400,
            "limittononsuspendedevents": True,
        }
        events: list[dict[str, object]] = []
        for _ in range(20):  # paginação defensiva (até 1000 eventos)
            data = self._ajax("core_calendar_get_action_events_by_timesort", args) or {}
            page = list(data.get("events") or [])
            events += page
            if len(page) < args["limitnum"] or not data.get("lastid"):
                break
            args["aftereventid"] = data["lastid"]
        return events

    def course_html(self, course_id: int) -> str:
        """HTML bruto da página do curso (diagnóstico)."""
        return str(self._page(f"/course/view.php?id={course_id}"))

    @staticmethod
    def structure_report(html: str) -> dict[str, object]:
        """Resumo estrutural da página (sem conteúdo pessoal) para diagnosticar formatos de curso."""
        soup = BeautifulSoup(html, "html.parser")
        body_classes = [str(c) for c in (soup.body.get("class") or [])] if soup.body else []
        probes = {
            "li.section": "li.section",
            "li.section.course-section": "li.section.course-section",
            "li[id^=section-]": "li[id^='section-']",
            "li.activity": "li.activity",
            "[data-for=cmitem]": "[data-for='cmitem']",
            "[data-region=activity-card]": "[data-region='activity-card']",
            "a[href*=/mod/]": "a[href*='/mod/']",
            "links de seção": "a[href*='section='], a[href*='course/section.php']",
            "tiles/grid": ".tile, .format-tiles, .grid-section, .gridicons, [data-tileid]",
        }
        mods: dict[str, int] = {}
        for a in soup.select("a[href*='/mod/']"):
            m = re.search(r"/mod/([a-z_]+)/", str(a.get("href")))
            if m:
                mods[m.group(1)] = mods.get(m.group(1), 0) + 1
        return {
            "formato": [c for c in body_classes if c.startswith(("format-", "theme-", "pagelayout-"))],
            "seletores": {label: len(soup.select(sel)) for label, sel in probes.items()},
            "links /mod/ por tipo": mods,
        }

    def iter_resources(self, course: MoodleCourse) -> Iterator[MoodleResource]:
        soup = self._page(f"/course/view.php?id={course.id}")
        sections = self._sections(soup)
        if not any(acts for _, acts, _ in sections):
            # Formato "uma seção por página": segue os links de cada seção.
            seen: set[str] = set()
            for a in soup.select(
                f'a[href*="course/view.php?id={course.id}&section="], a[href*="course/section.php?id="]'
            ):
                href = urljoin(self.base_url + "/", str(a.get("href")))
                if href not in seen:
                    seen.add(href)
                    sections += self._sections(self._page(href))
        seen_files: set[str] = set()
        position = 0
        for section_index, (section_name, activities, node) in enumerate(sections):
            for act in activities:
                position += 1
                for res in self._activity_resources(course, section_name, act):
                    yield res.model_copy(update={"section_index": section_index, "position": position})
            for res in self._inline_files(course, section_name, node, seen_files):
                yield res.model_copy(update={"section_index": section_index, "position": position})

    def _inline_files(self, course: MoodleCourse, section: str, node: Tag, seen: set[str]) -> Iterator[MoodleResource]:
        """Arquivos linkados direto no texto (resumo da seção, rótulos, descrições): ``…/pluginfile.php/…``.
        Links dentro de Recurso/Pasta já são tratados pelas próprias atividades."""
        for a in node.select('a[href*="/pluginfile.php/"]'):
            owner = a.find_parent("li", class_="activity")
            owner_classes = [str(c) for c in (owner.get("class") or [])] if owner else []
            if any(c in {"modtype_resource", "modtype_folder"} for c in owner_classes):
                continue
            href = urljoin(self.base_url + "/", str(a.get("href")))
            clean = href.split("?")[0].split("#")[0]
            if not clean.startswith(self.base_url) or clean in seen:
                continue
            seen.add(clean)
            filename = unquote(clean.rsplit("/", 1)[-1]) or "arquivo"
            label = _text(a)
            yield MoodleResource(
                course_id=course.id,
                course_name=course.fullname,
                section_name=section,
                module_id=zlib.crc32(clean.encode()) & 0x7FFFFFFF,  # id estável derivado da URL
                module_type="inline",
                module_name=label if label and label.lower() != filename.lower() else Path(filename).stem,
                filename=filename,
                file_url=href,
            )

    def _sections(self, soup: BeautifulSoup) -> list[tuple[str, list[Tag], Tag]]:
        out: list[tuple[str, list[Tag], Tag]] = []
        nodes = soup.select("li.section.course-section, li.section.main, li[id^='section-'].section")
        for idx, sec in enumerate(nodes):
            name = (
                str(sec.get("data-sectionname") or "").strip()
                or _text(sec.select_one("[data-for='section_title'], .sectionname, h3.section-title, .section-title"))
                or str(sec.get("aria-label") or "").strip()
                or ("Geral" if idx == 0 else f"Seção {idx}")
            )
            activities = [a for a in sec.select("li.activity") if a.find_parent("li", class_="section") is sec]
            out.append((name, activities, sec))
        return out

    def _activity_resources(self, course: MoodleCourse, section: str, act: Tag) -> Iterator[MoodleResource]:
        classes = [str(c) for c in act.get("class") or []]
        modtype = next((c.removeprefix("modtype_") for c in classes if c.startswith("modtype_")), "")
        mid_attr = str(act.get("data-id") or "")
        m = _MODULE_ID.search(str(act.get("id") or ""))
        module_id = int(mid_attr) if mid_attr.isdigit() else int(m.group(1)) if m else 0
        if not modtype or not module_id or modtype in _CONTAINER_TYPES:
            return
        name = _text(act.select_one(".instancename, .activityname, [data-activityname]")) or str(
            act.get("data-activityname") or modtype
        )
        if modtype == "label" or not name.strip() or name == modtype:
            snippet = _text(act.select_one(".contentwithoutlink, .description, .activity-altcontent"))
            name = (
                (snippet[:60].rsplit(" ", 1)[0] + "…") if len(snippet) > 60 else (snippet or f"{modtype} {module_id}")
            )
        link = act.select_one("a.aalink, .activityname a, .activityinstance a")
        view_url = urljoin(self.base_url + "/", str(link.get("href"))) if link and link.get("href") else None
        description = act.select_one(
            ".activity-description, .contentafterlink, .description, .contentwithoutlink, .activity-altcontent"
        )
        dates = act.select_one("[data-region='activity-dates'], .activity-dates")
        opened_at, due_at = parse_activity_dates(_date_lines(dates)) if dates is not None else (None, None)
        base = {
            "course_id": course.id,
            "course_name": course.fullname,
            "section_name": section,
            "module_id": module_id,
            "module_type": modtype,
            "module_name": name,
            "view_url": view_url,
            "opened_at": opened_at,
            "due_at": due_at,
        }

        if modtype == "resource" and view_url:
            yield MoodleResource(
                **base,
                filename=self._resource_filename(act, name),
                file_url=self._with(view_url, redirect="1"),
                filename_known=False,
            )
        elif modtype == "url" and view_url:
            yield MoodleResource(
                **base,
                filename=f"{name}.html",
                file_url=self._with(view_url, redirect="1"),
                filename_known=False,
                description_html=str(description) if description else None,
            )
        elif modtype == "folder" and view_url:
            yield from self._folder_files(base, view_url)
        elif modtype in _VIEW_PAGE_TYPES and view_url:
            yield MoodleResource(**base, filename=f"{name}.html", file_url=view_url, mimetype="text/html")
        elif description is not None or dates is not None:
            html = (
                f"<!doctype html><html><head><meta charset='utf-8'><title>{escape(name)}</title></head><body><main>"
                f"<h1>{escape(name)}</h1><p><em>Tipo: {escape(modtype)} · Seção: {escape(section)}</em></p>"
                f"{'<h2>Datas</h2>' + str(dates) if dates else ''}{str(description) if description else ''}"
                f"{f'<p><a href={escape(view_url)!r}>Abrir no Moodle</a></p>' if view_url else ''}</main></body></html>"
            )
            yield MoodleResource(**base, filename=f"{name}.html", html=html, mimetype="text/html")

    @staticmethod
    def _with(url: str, **params: str) -> str:
        sep = "&" if "?" in url else "?"
        return url + sep + "&".join(f"{k}={v}" for k, v in params.items())

    @staticmethod
    def _resource_filename(act: Tag, name: str) -> str:
        """Extensão a partir do ícone/descrição do recurso (o nome real vem no download)."""
        icon = act.select_one("img.activityicon, img.icon")
        src = str(icon.get("src") or "") if icon else ""
        hint = (src + " " + _text(act.select_one(".resourcelinkdetails, .activity-badges"))).lower()
        for ext, keys in ((".pdf", ("pdf",)), (".pptx", ("powerpoint", "pptx", "ppt")), (".html", ("html",))):
            if any(k in hint for k in keys):
                return f"{name}{ext}"
        return f"{name}.bin"  # extensão real definida após o download

    def _folder_files(self, base: dict[str, Any], view_url: str) -> Iterator[MoodleResource]:
        soup = self._page(view_url)
        seen: set[str] = set()
        for a in soup.select('a[href*="/pluginfile.php/"]'):
            href = urljoin(self.base_url + "/", str(a.get("href")))
            clean = href.split("?")[0]
            if clean in seen:
                continue
            seen.add(clean)
            filename = unquote(clean.rsplit("/", 1)[-1])
            yield MoodleResource(**base, filename=filename, file_url=href)

    # ------------------------------------------------------------------ download

    def download(self, resource: MoodleResource, dest: Path) -> Path:
        """Baixa com cookies de sessão. Para recursos cujo nome real é desconhecido, usa o nome enviado pelo
        servidor e o memoriza (``.resolved.json``) para fazer GET condicional nas próximas coletas."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        if resource.html is not None:
            dest.write_text(resource.html, encoding="utf-8")
            return dest
        if not resource.file_url:
            raise CollectorError(f"Recurso sem URL: {resource.filename}")
        if resource.module_type == "url":
            external = self._resolve_external(resource.file_url)
            if external.startswith(self.base_url):  # link para um arquivo do próprio Moodle
                return self._save_file(self._fetch_file(external, {}), dest.parent, resource.module_name)
            return fetch_external(
                self._http,
                external,
                dest.parent,
                resource.module_name,
                description=resource.description_html or "",
                refresh_s=self._external_refresh_s,
            )

        resolved_path = dest.parent / RESOLVED_FILE
        target = dest
        if not resource.filename_known and resolved_path.exists():
            try:
                target = dest.parent / str(json.loads(resolved_path.read_text(encoding="utf-8"))["filename"])
            except (OSError, ValueError, KeyError):
                target = dest

        resp = self._fetch_file(resource.file_url, self._conditional_headers(target))
        if resp.status_code == 304 and target.exists():
            return target
        is_view_page = resource.module_type in _VIEW_PAGE_TYPES
        landed_on_view = "/mod/resource/view.php" in urlsplit(str(resp.url)).path
        if landed_on_view and "text/html" in resp.headers.get("content-type", "") and not is_view_page:
            # Recurso exibido "embutido": o servidor não redirecionou e a página traz o link real do arquivo.
            soup = BeautifulSoup(resp.text, "html.parser")
            inner = soup.select_one(
                '.resourceworkaround a[href*="pluginfile.php"], object[data*="pluginfile.php"], '
                'iframe[src*="pluginfile.php"], a[href*="pluginfile.php"]'
            )
            link = (inner.get("href") or inner.get("data") or inner.get("src")) if inner else None
            if not link:
                raise CollectorError(f"Não encontrei o arquivo na página do recurso '{resource.module_name}'")
            resp = self._fetch_file(urljoin(str(resp.url), str(link)), {})

        if is_view_page:
            body = self._main_region(resp.text, resource).encode("utf-8")
            final = dest
        else:
            body = resp.content
            real = (
                safe_name(_filename_from_response(resp, resource.filename), 120)
                if not resource.filename_known
                else dest.name
            )
            final = dest.parent / real

        fd, tmp = tempfile.mkstemp(dir=final.parent, prefix=".dl-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(body)
            os.replace(tmp, final)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        final.with_name(f".{final.name}.http.json").write_text(
            json.dumps({"etag": resp.headers.get("etag"), "last_modified": resp.headers.get("last-modified")}),
            encoding="utf-8",
        )
        if not resource.filename_known:
            resolved_path.write_text(json.dumps({"filename": final.name}), encoding="utf-8")
            if target != final and target.exists():
                target.unlink()
        return final

    def _resolve_external(self, view_url: str) -> str:
        """URL externa de um módulo URL: o ``redirect=1`` do Moodle aponta para ela (ou a página a exibe)."""
        for _ in range(2):
            resp = self._request("GET", view_url, follow_redirects=False)
            location = resp.headers.get("location")
            if resp.is_redirect and location:
                target: str = urljoin(view_url, str(location))
                if "/login/index.php" in target:
                    self.login()
                    continue
                if not target.startswith(self.base_url) or "/pluginfile.php/" in target:
                    return target
                resp = self._get(target)
            soup = BeautifulSoup(resp.text, "html.parser")
            internal_file: str | None = None
            for el in soup.select(".urlworkaround a[href], #region-main a[href], iframe[src], object[data]"):
                href = urljoin(view_url, str(el.get("href") or el.get("src") or el.get("data") or ""))
                if href.startswith("http") and not href.startswith(self.base_url):
                    return href
                if "/pluginfile.php/" in href and internal_file is None:
                    internal_file = href
            if internal_file:
                return internal_file
            break
        raise CollectorError("Não encontrei o endereço do link externo na página do Moodle")

    @staticmethod
    def _save_file(resp: httpx.Response, dest_dir: Path, fallback_name: str) -> Path:
        if "text/html" in resp.headers.get("content-type", "") and "/login/index.php" in str(resp.url):
            raise CollectorError("Sessão expirada ao baixar arquivo")
        name = safe_name(_filename_from_response(resp, fallback_name), 120)
        final = dest_dir / name
        dest_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=dest_dir, prefix=".dl-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(resp.content)
            os.replace(tmp, final)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return final

    @staticmethod
    def _conditional_headers(target: Path) -> dict[str, str]:
        meta_path = target.with_name(f".{target.name}.http.json")
        if not (target.exists() and meta_path.exists()):
            return {}
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        headers = {}
        if meta.get("etag"):
            headers["If-None-Match"] = str(meta["etag"])
        if meta.get("last_modified"):
            headers["If-Modified-Since"] = str(meta["last_modified"])
        return headers

    def _fetch_file(self, url: str, headers: dict[str, str]) -> httpx.Response:
        resp = self._request("GET", url, headers=headers)
        if self._is_login_page(resp):
            self.login()
            resp = self._request("GET", url, headers=headers)
        return resp

    def _main_region(self, html: str, resource: MoodleResource) -> str:
        soup = BeautifulSoup(html, "html.parser")
        main = soup.select_one("#region-main, [role=main]") or soup.body or soup
        for junk in main.select("form, script, style, .activity-navigation, .modified, nav"):
            junk.decompose()
        return (
            f"<!doctype html><html><head><meta charset='utf-8'><title>{escape(resource.module_name)}</title></head>"
            f"<body><main id='region-main'>{main.decode_contents()}</main></body></html>"
        )

    def close(self) -> None:
        self._http.close()

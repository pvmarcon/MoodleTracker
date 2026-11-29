"""Escolha do cliente Moodle conforme ``MT_MOODLE_MODE`` (auto | webservice | web)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

from moodletracker.collectors.moodle.client import MoodleAuthError, MoodleWSClient
from moodletracker.collectors.moodle.protocol import MoodleClient, MoodleCourse, MoodleResource, MoodleSite
from moodletracker.collectors.moodle.web_client import MoodleWebClient
from moodletracker.config import MoodleMode, Settings
from moodletracker.errors import ConfigurationError
from moodletracker.logs import get_logger

log = get_logger(__name__)

# Erros que indicam "Web Services bloqueados para este usuário/site" → vale tentar o modo web.
WS_BLOCKED = {"servicenotavailable", "enablewsdescription", "accessexception"}


class AutoMoodleClient:
    """Decide o modo no primeiro ``site_info()`` e delega todas as chamadas ao cliente escolhido."""

    def __init__(self, ws: Callable[[], MoodleWSClient], web: Callable[[], MoodleWebClient] | None) -> None:
        self._ws_factory, self._web_factory = ws, web
        self._client: MoodleWSClient | MoodleWebClient | None = None

    @property
    def mode(self) -> str:
        return "web" if isinstance(self._client, MoodleWebClient) else "webservice"

    def _active(self) -> MoodleWSClient | MoodleWebClient:
        if self._client is None:
            self.site_info()
        assert self._client is not None
        return self._client

    def site_info(self) -> MoodleSite:
        if self._client is not None:
            return self._client.site_info()
        ws = self._ws_factory()
        try:
            site = ws.site_info()
        except MoodleAuthError as exc:
            if exc.errorcode not in WS_BLOCKED or self._web_factory is None:
                raise
            ws.close()
            log.info("moodle.fallback_web", reason=exc.errorcode)
            self._client = self._web_factory()
            return self._client.site_info()
        self._client = ws
        return site

    def list_courses(self) -> list[MoodleCourse]:
        return self._active().list_courses()

    def iter_resources(self, course: MoodleCourse) -> Iterator[MoodleResource]:
        return self._active().iter_resources(course)

    def download(self, resource: MoodleResource, dest: Path) -> Path:
        return self._active().download(resource, dest)

    def grade_report_html(self, course_id: int) -> str:
        return self._active().grade_report_html(course_id)

    def action_events(self, days_back: int, days_ahead: int) -> list[dict[str, object]]:
        return self._active().action_events(days_back, days_ahead)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()


def build_moodle_client(settings: Settings) -> MoodleClient:
    if not settings.moodle_base_url:
        raise ConfigurationError("MT_MOODLE_BASE_URL não configurado")
    password = settings.moodle_password.get_secret_value() if settings.moodle_password else None

    def ws() -> MoodleWSClient:
        return MoodleWSClient(
            base_url=settings.moodle_base_url or "",
            username=settings.moodle_username,
            password=password,
            token=settings.moodle_token.get_secret_value() if settings.moodle_token else None,
            service=settings.moodle_service,
            cache_dir=settings.moodle_cache_dir,
            timeout_s=settings.moodle_timeout_s,
            request_delay_ms=settings.moodle_request_delay_ms,
            external_refresh_s=settings.moodle_external_refresh_hours * 3600,
        )

    def web() -> MoodleWebClient:
        return MoodleWebClient(
            base_url=settings.moodle_base_url or "",
            username=settings.moodle_username,
            password=password,
            cache_dir=settings.moodle_cache_dir,
            timeout_s=settings.moodle_timeout_s,
            request_delay_ms=settings.moodle_request_delay_ms,
            external_refresh_s=settings.moodle_external_refresh_hours * 3600,
        )

    match settings.moodle_mode:
        case MoodleMode.WEBSERVICE:
            return ws()
        case MoodleMode.WEB:
            return web()
        case MoodleMode.AUTO:
            can_web = bool(settings.moodle_username and password)
            return AutoMoodleClient(ws, web if can_web else None)

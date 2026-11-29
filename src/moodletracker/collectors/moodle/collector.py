"""Collector Moodle: disciplinas → seções (aulas) → módulos → arquivos/atividades → ``RawItem``.

Arquivos são baixados para um cache local (``MT_MOODLE_CACHE_DIR``) e só são rebaixados quando
``timemodified``/tamanho mudam. O restante do pipeline (hash, dedup, parsing) é o mesmo da pasta local.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from moodletracker.brain.writer import safe_name
from moodletracker.collectors.base import sha256_file
from moodletracker.collectors.moodle.client import MoodleAuthError, redact
from moodletracker.collectors.moodle.protocol import MoodleClient, MoodleCourse, MoodleResource
from moodletracker.domain.models import ItemType, RawItem
from moodletracker.errors import CollectorError
from moodletracker.logs import get_logger

log = get_logger(__name__)


class MoodleCollector:
    name = "moodle"

    def __init__(
        self,
        client: MoodleClient,
        *,
        cache_dir: Path,
        extensions: tuple[str, ...],
        max_bytes: int,
        course_ids: tuple[int, ...] = (),
        unknown_refresh_s: float = 15 * 60,
    ) -> None:
        self.client = client
        self.files_dir = cache_dir.expanduser().resolve() / "files"
        self.extensions = tuple(e.lower() for e in extensions)
        self.max_bytes = max_bytes
        self.course_ids = set(course_ids)
        # Sem data de modificação (modo web: páginas de tarefa, recursos via redirect) não há como saber se mudou:
        # revalida após este intervalo (o cliente usa GET condicional quando o servidor permite).
        self.unknown_refresh_s = unknown_refresh_s

    def healthcheck(self) -> None:
        self.client.site_info()

    def courses(self) -> list[MoodleCourse]:
        courses = self.client.list_courses()
        return [c for c in courses if not self.course_ids or c.id in self.course_ids]

    def discover(self) -> Iterator[RawItem]:
        site = self.client.site_info()  # falha de autenticação aborta a coleta inteira (CollectorError)
        log.info("moodle.collect_started", site=site.sitename, user=site.username)
        courses = self.courses()
        for idx, course in enumerate(courses, start=1):
            log.info("moodle.course", progress=f"{idx}/{len(courses)}", course=course.fullname)
            try:
                resources = list(self.client.iter_resources(course))
            except MoodleAuthError:
                raise
            except CollectorError as exc:
                log.warning("moodle.course_failed", course_id=course.id, course=course.fullname, error=str(exc))
                continue
            for res in resources:
                try:
                    item = self._to_raw_item(res)
                except MoodleAuthError:
                    raise
                except (CollectorError, OSError) as exc:
                    log.warning(
                        "moodle.resource_failed",
                        course=course.fullname,
                        module_id=res.module_id,
                        filename=res.filename,
                        error=redact(str(exc)),
                    )
                    continue
                if item is not None:
                    yield item

    # ------------------------------------------------------------------ internals

    def _local_path(self, res: MoodleResource) -> Path:
        parts = [safe_name(p, 100) for p in res.filename.split("/") if p]
        return self.files_dir.joinpath(str(res.course_id), str(res.module_id), *parts)

    @staticmethod
    def _cached_path(path: Path, res: MoodleResource) -> Path:
        """Para recursos cujo nome real só se conhece após o download, usa o arquivo já resolvido no cache."""
        if res.filename_known:
            return path
        for marker in (".resolved.json", ".external.json"):
            meta = path.parent / marker
            if meta.exists():
                try:
                    name = json.loads(meta.read_text(encoding="utf-8")).get("filename")
                except (OSError, ValueError):
                    continue
                if isinstance(name, str) and (path.parent / name).exists():
                    return path.parent / name
        return path

    def _is_fresh(self, path: Path, res: MoodleResource) -> bool:
        meta = path.with_name(f".{path.name}.meta.json")
        if res.html is not None or not path.exists() or not meta.exists():
            return False
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if res.time_modified is None:
            age = time.time() - path.stat().st_mtime
            return age < self.unknown_refresh_s
        same_time = data.get("time_modified") == res.time_modified.isoformat()
        same_size = res.filesize is None or data.get("filesize") == res.filesize
        return bool(same_time and same_size)

    def _write_meta(self, path: Path, res: MoodleResource) -> None:
        meta = path.with_name(f".{path.name}.meta.json")
        meta.write_text(
            json.dumps(
                {
                    "time_modified": res.time_modified.isoformat() if res.time_modified else None,
                    "filesize": res.filesize,
                    "module_id": res.module_id,
                }
            ),
            encoding="utf-8",
        )

    def _to_raw_item(self, res: MoodleResource) -> RawItem | None:
        if res.filename_known and Path(res.filename).suffix.lower() not in self.extensions:
            log.debug("moodle.skip_unsupported", filename=res.filename, module_type=res.module_type)
            return None
        if res.filesize and res.filesize > self.max_bytes:
            log.warning("moodle.skip_too_large", filename=res.filename, size_bytes=res.filesize)
            return None

        path = self._cached_path(self._local_path(res), res)
        if self._is_fresh(path, res):
            log.debug("moodle.cache_hit", filename=res.filename)
        else:
            path = self.client.download(res, path)
            self._write_meta(path, res)
            log.info("moodle.fetched", course=res.course_name, filename=path.name, module_type=res.module_type)

        suffix = path.suffix.lower()
        if suffix not in self.extensions:  # nome real (modo web) revelou um formato não suportado
            log.info("moodle.skip_unsupported", filename=path.name, module_type=res.module_type)
            return None
        filename = res.filename if res.filename_known else path.name

        stem = Path(filename).stem
        title = res.module_name if res.module_type != "folder" else f"{res.module_name} — {stem}"
        metadata = {"moodle_module_id": str(res.module_id), "moodle_module_type": res.module_type}
        if res.due_at:
            metadata["due_at"] = res.due_at.isoformat()
        if res.opened_at:
            metadata["opened_at"] = res.opened_at.isoformat()
        if res.section_index is not None:
            metadata["moodle_section"] = str(res.section_index)
        if res.position is not None:
            metadata["moodle_position"] = str(res.position)
        if res.view_url:
            metadata["view_url"] = res.view_url
        size = path.stat().st_size
        if size == 0:
            log.warning("moodle.empty_file", filename=res.filename)
            return None
        return RawItem(
            source_adapter=self.name,
            source_id=f"moodle/{res.course_id}/{res.module_id}/{filename}",
            source_uri=redact(res.view_url or res.file_url or ""),
            course=res.course_name,
            module=res.section_name,
            title=title,
            item_type=ItemType.from_suffix(suffix),  # extensão real do arquivo baixado
            local_path=path,
            content_hash=sha256_file(path),
            size_bytes=size,
            collected_at=datetime.now(UTC),
            modified_at=res.time_modified,
            metadata=metadata,
        )

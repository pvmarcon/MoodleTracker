"""Links externos postados no Moodle (módulo URL): Google Slides/Docs/Drive viram arquivos; o resto, página de link.

* Slides  → ``/export/pptx``  (slides, notas e tabelas pelo PptxParser)
* Docs    → ``/export?format=pdf``
* Drive   → ``/uc?export=download`` (nome real via Content-Disposition)
* Sheets, YouTube, sites → HTML com o link + descrição (o item aparece na disciplina e no feed)

Exportação exige compartilhamento "qualquer pessoa com o link". Quando o Google pede login, o item vira
página de link com aviso — a coleta não falha. Exportações são refeitas no máximo a cada ``refresh_s``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from email.message import Message
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from moodletracker.brain.writer import safe_name
from moodletracker.errors import CollectorError
from moodletracker.logs import get_logger

log = get_logger(__name__)

META_FILE = ".external.json"
_GOOGLE = re.compile(
    r"https?://(?:docs|drive)\.google\.com/(presentation|document|spreadsheets|file)/(?:u/\d+/)?d/([A-Za-z0-9_-]{20,})"
)
_DRIVE_OPEN = re.compile(r"https?://drive\.google\.com/(?:open|uc)\?(?:.*&)?id=([A-Za-z0-9_-]{20,})")
_PPTX_TYPES = ("presentationml", "powerpoint")


@dataclass(frozen=True)
class ExternalTarget:
    kind: str  # slides | doc | sheet | drive | link
    url: str
    export_url: str | None = None
    ext: str | None = None


def classify(url: str) -> ExternalTarget:
    m = _GOOGLE.match(url)
    if m:
        kind, fid = m.group(1), m.group(2)
        if kind == "presentation":
            return ExternalTarget("slides", url, f"https://docs.google.com/presentation/d/{fid}/export/pptx", ".pptx")
        if kind == "document":
            return ExternalTarget("doc", url, f"https://docs.google.com/document/d/{fid}/export?format=pdf", ".pdf")
        if kind == "file":
            return ExternalTarget("drive", url, f"https://drive.google.com/uc?export=download&id={fid}", None)
        return ExternalTarget("sheet", url)
    m = _DRIVE_OPEN.match(url)
    if m:
        return ExternalTarget("drive", url, f"https://drive.google.com/uc?export=download&id={m.group(1)}", None)
    return ExternalTarget("link", url)


def link_page_html(name: str, url: str, *, kind: str, description: str = "", note: str = "") -> str:
    host = urlsplit(url).netloc
    label = {
        "slides": "Apresentação Google",
        "doc": "Documento Google",
        "sheet": "Planilha Google",
        "drive": "Arquivo no Google Drive",
    }.get(kind, f"Link externo ({host})")
    return (
        f"<!doctype html><html><head><meta charset='utf-8'><title>{escape(name)}</title></head><body><main>"
        f"<h1>{escape(name)}</h1><p><em>{escape(label)}</em></p>"
        f"<p><a href={escape(url)!r}>{escape(url)}</a></p>"
        f"{f'<blockquote><p>{escape(note)}</p></blockquote>' if note else ''}"
        f"{'<h2>Descrição</h2>' + description if description else ''}</main></body></html>"
    )


def _filename(resp: httpx.Response) -> str | None:
    cd = resp.headers.get("content-disposition")
    if not cd:
        return None
    msg = Message()
    msg["content-disposition"] = cd
    name = msg.get_filename()
    return Path(name).name if name else None


def _write_atomic(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".dl-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def fetch_external(
    http: httpx.Client, url: str, dest_dir: Path, name: str, *, description: str = "", refresh_s: float = 6 * 3600
) -> Path:
    """Materializa o link em ``dest_dir`` e devolve o arquivo. Nunca envia cookies do Moodle ao Google
    (o cookie jar do httpx é por domínio)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    meta_path = dest_dir / META_FILE
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    except (OSError, ValueError):
        meta = {}
    cached = dest_dir / str(meta.get("filename", ""))
    if (
        meta.get("url") == url
        and meta.get("filename")
        and cached.exists()
        and time.time() - float(meta.get("fetched_at", 0)) < refresh_s
    ):
        return cached

    target = classify(url)
    base = safe_name(name, 100)
    final: Path
    if target.export_url is None:
        final = dest_dir / f"{base}.html"
        _write_atomic(final, link_page_html(name, url, kind=target.kind, description=description).encode("utf-8"))
    else:
        try:
            resp = http.get(target.export_url, follow_redirects=True)
        except httpx.HTTPError as exc:
            raise CollectorError(f"Falha ao exportar '{name}' do Google: {exc}") from exc
        ctype = resp.headers.get("content-type", "")
        public = resp.status_code < 400 and "text/html" not in ctype
        if target.kind == "slides" and public and not any(t in ctype for t in _PPTX_TYPES):
            public = resp.content[:2] == b"PK"  # pptx é um zip
        if not public:
            log.warning("moodle.external_not_public", name=name, kind=target.kind, status=resp.status_code)
            final = dest_dir / f"{base}.html"
            note = (
                "Não foi possível exportar automaticamente: o arquivo não está compartilhado como "
                "'qualquer pessoa com o link'. Abra pelo link acima."
            )
            _write_atomic(
                final, link_page_html(name, url, kind=target.kind, description=description, note=note).encode("utf-8")
            )
        else:
            ext = target.ext or Path(_filename(resp) or "").suffix.lower() or ".bin"
            final = dest_dir / f"{base}{ext}"
            _write_atomic(final, resp.content)
            log.info("moodle.external_exported", name=name, kind=target.kind, filename=final.name)

    if meta.get("filename") and meta.get("filename") != final.name and cached.exists():
        cached.unlink()
    meta_path.write_text(json.dumps({"url": url, "filename": final.name, "fetched_at": time.time()}), encoding="utf-8")
    return final

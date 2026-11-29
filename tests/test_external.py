from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from moodletracker.collectors.moodle.external import classify, fetch_external

DECK = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


@pytest.mark.parametrize(
    ("url", "kind", "export"),
    [
        (
            f"https://docs.google.com/presentation/d/{DECK}/edit?usp=sharing",
            "slides",
            f"/presentation/d/{DECK}/export/pptx",
        ),
        (f"https://docs.google.com/presentation/u/1/d/{DECK}/present", "slides", f"/presentation/d/{DECK}/export/pptx"),
        (f"https://docs.google.com/document/d/{DECK}/edit", "doc", "export?format=pdf"),
        (f"https://drive.google.com/file/d/{DECK}/view?usp=drive_link", "drive", f"uc?export=download&id={DECK}"),
        (f"https://drive.google.com/open?id={DECK}", "drive", f"id={DECK}"),
        (f"https://docs.google.com/spreadsheets/d/{DECK}/edit", "sheet", None),
        ("https://www.youtube.com/watch?v=x", "link", None),
    ],
)
def test_classify(url: str, kind: str, export: str | None) -> None:
    t = classify(url)
    assert t.kind == kind
    assert (export is None and t.export_url is None) or (export and t.export_url and export in t.export_url)


def test_drive_file_uses_server_filename_and_refresh_window(tmp_path: Path) -> None:
    calls = {"n": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            200,
            content=b"%PDF-1.4 x",
            headers={"content-type": "application/pdf", "content-disposition": 'attachment; filename="Lista 2.pdf"'},
        )

    http = httpx.Client(transport=httpx.MockTransport(handler))
    url = f"https://drive.google.com/file/d/{DECK}/view"
    p1 = fetch_external(http, url, tmp_path, "Lista de exercícios", refresh_s=3600)
    p2 = fetch_external(http, url, tmp_path, "Lista de exercícios", refresh_s=3600)
    assert p1 == p2 and p1.name == "Lista de exercícios.pdf" and calls["n"] == 1
    fetch_external(http, url, tmp_path, "Lista de exercícios", refresh_s=0)
    assert calls["n"] == 2

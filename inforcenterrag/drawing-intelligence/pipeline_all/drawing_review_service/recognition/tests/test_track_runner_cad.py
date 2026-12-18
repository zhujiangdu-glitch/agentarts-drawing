"""CAD 识图轨：跳过方向校正、共享 parse 工作目录。"""

from __future__ import annotations

from pathlib import Path

from drawing_review_service.recognition.track_runner import (
    _display_image_path,
    _orientation_for_parse,
    _parse_work_dir,
)
from drawing_review_service.parse.input_resolver import ResolvedPage


def test_orientation_skipped_for_dwg(tmp_path: Path) -> None:
    dwg = tmp_path / "a.dwg"
    dwg.write_bytes(b"fake")
    page = ResolvedPage(
        raster_path=str(dwg),
        source_path=str(dwg),
        page_index_0=0,
        total_pages=1,
        is_pdf=False,
        media_type="dwg",
    )
    track_dir = tmp_path / "parse" / "text"
    track_dir.mkdir(parents=True)
    img, art = _orientation_for_parse(
        None,  # type: ignore[arg-type]
        {"source_path": str(dwg), "recognition_id": "x"},
        page,
        track_dir,
        "dwg",
    )
    assert img == str(dwg)
    assert art == {}


def test_parse_work_dir_shared_for_cad(tmp_path: Path) -> None:
    work = tmp_path / "job"
    work.mkdir()
    text_dir = work / "parse" / "text"
    text_dir.mkdir(parents=True)
    assert _parse_work_dir(work, text_dir, "dwg") == work / "parse"
    assert _parse_work_dir(work, text_dir, "pdf") == text_dir


def test_display_image_path_prefers_pdf_over_dwg(tmp_path: Path) -> None:
    pdf = tmp_path / "drawing.pdf"
    pdf.write_bytes(b"%PDF")
    art = {"cad_pdf_path": str(pdf), "parse_image_path": str(pdf)}
    assert _display_image_path(art, "/x/a.dwg", "dwg") == str(pdf.resolve())

"""input_resolver DWG 支持单元测试。"""

from pathlib import Path

import pytest

from drawing_review_service.parse.input_resolver import (
    inspect_media,
    is_dwg_path,
    resolve_pages,
)


def test_is_dwg_path():
    assert is_dwg_path("a.DWG") is True
    assert is_dwg_path("a.pdf") is False


def test_inspect_media_dwg(tmp_path):
    p = tmp_path / "sample.dwg"
    p.write_bytes(b"AC10")
    info = inspect_media(p)
    assert info["media_type"] == "dwg"
    assert info["page_count"] == 1


def test_resolve_pages_dwg(tmp_path):
    p = tmp_path / "sample.dwg"
    p.write_bytes(b"AC10")
    work = tmp_path / "work"
    pages = resolve_pages(p, work)
    assert len(pages) == 1
    assert pages[0].media_type == "dwg"
    assert pages[0].source_path == str(p.resolve())


def test_inspect_media_rejects_unknown(tmp_path):
    p = tmp_path / "x.xyz"
    p.write_bytes(b"1")
    with pytest.raises(ValueError, match="不支持的文件类型"):
        inspect_media(p)

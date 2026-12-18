"""text_table_core 单元测试。"""

from __future__ import annotations

import os

from pipeline_shared.text_table_core.dual_panel import dwg_needs_dual_panel, pdf_needs_dual_panel
from pipeline_shared.text_table_core.postprocess import (
    apply_revision_header_cell_gate,
    reconcile_tags_with_reason,
)
from pipeline_shared.text_table_core.tags import (
    normalize_table_tags,
    tags_need_dual_panel,
)


def test_normalize_table_tags_mutex() -> None:
    tags = normalize_table_tags({"tags": ["revisions", "revisions_header_only", "title_block"]})
    assert "revisions" in tags
    assert "revisions_header_only" not in tags


def test_reconcile_tags_with_reason_bom() -> None:
    out = reconcile_tags_with_reason(["title_block"], "上方明细主列，符合 bom 定义")
    assert "bom" in out


def test_revision_cell_gate() -> None:
    cells = [{"text": "标记"}, {"text": "处数"}, {"text": "更改文件号"}]
    tags = apply_revision_header_cell_gate(["revisions"], cells)
    assert tags == ["revisions"]
    tags_legacy = normalize_table_tags(
        apply_revision_header_cell_gate(["revisions_header_only"], cells)
    )
    assert tags_legacy == ["revisions"]
    weak = apply_revision_header_cell_gate(["revisions"], [{"text": "签字"}])
    assert "revisions" not in weak
    weak_legacy = normalize_table_tags(
        apply_revision_header_cell_gate(["revisions_header_only"], [{"text": "签字"}])
    )
    assert "revisions" not in weak_legacy


def test_dual_panel_flags() -> None:
    os.environ.pop("PDF_USE_DUAL_PANEL", None)
    os.environ.pop("DWG_USE_DUAL_PANEL", None)
    assert pdf_needs_dual_panel(tags=["bom"]) is False
    assert dwg_needs_dual_panel(tags=["bom"]) is False
    os.environ["DWG_USE_DUAL_PANEL"] = "1"
    try:
        assert dwg_needs_dual_panel(tags=["bom"]) is True
        assert tags_need_dual_panel(["title_block"]) is False
    finally:
        os.environ.pop("DWG_USE_DUAL_PANEL", None)

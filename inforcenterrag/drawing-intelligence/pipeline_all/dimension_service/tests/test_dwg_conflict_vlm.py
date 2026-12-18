"""冲突 VLM 与合并策略单元测试。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from dimension_service.dwg_drawing.conflict_vlm import resolve_symbol_vlm_tasks
from dimension_service.dwg_drawing.ingest import CadAnnotation
from dimension_service.dwg_drawing.merge import SymbolVlmTask, merge_symbol_with_cad
from dimension_service.modules.vlm.client import VlmResult
from dimension_service.schemas import VlmJob


def test_merge_multi_cad_one_symbol_becomes_conflict():
    cad_a = CadAnnotation(bbox_px=[10, 10, 20, 20], page_index=0, raw_text="10")
    cad_b = CadAnnotation(bbox_px=[12, 12, 22, 22], page_index=0, raw_text="20")
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "尺寸公差", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad_a, cad_b],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=False,
    )
    assert stats["conflict_groups"] == 1
    assert len(tasks) == 1
    assert tasks[0].task_kind == "conflict"
    assert len(unified) == 0


def test_merge_trust_cad_single_match():
    cad = CadAnnotation(
        bbox_px=[10, 10, 30, 30],
        page_index=0,
        cad_type="linear_dimension",
        raw_text="41.4",
    )
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "尺寸公差", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=False,
        trust_cad_types=frozenset({"linear_dimension"}),
    )
    assert stats["cad_trusted"] == 1
    assert stats["merged"] == 0
    assert tasks == []
    assert len(unified) == 1
    assert unified[0].origin == "cad"
    assert unified[0].bbox == [10, 10, 30, 30]


def test_merge_trust_cad_multi_match():
    cad_a = CadAnnotation(
        bbox_px=[10, 10, 20, 20], page_index=0, cad_type="diameter", raw_text="Φ10"
    )
    cad_b = CadAnnotation(
        bbox_px=[12, 12, 22, 22], page_index=0, cad_type="radius", raw_text="R5"
    )
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "尺寸公差", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad_a, cad_b],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=False,
        trust_cad_types=frozenset({"diameter", "radius", "linear_dimension"}),
    )
    assert stats["cad_trusted"] == 2
    assert tasks == []
    assert len(unified) == 2
    assert all(row.origin == "cad" for row in unified)


def test_merge_force_vlm_yolo_class_single_match():
    cad = CadAnnotation(bbox_px=[10, 10, 30, 30], page_index=0, raw_text="100")
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "孔标注", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=False,
        force_vlm_yolo_classes=frozenset({"孔标注"}),
    )
    assert stats["force_vlm_tasks"] == 1
    assert stats["merged"] == 0
    assert len(unified) == 0
    assert tasks[0].task_kind == "force_yolo_class"


def test_merge_matched_text_source_vlm_creates_task():
    cad = CadAnnotation(bbox_px=[10, 10, 30, 30], page_index=0, raw_text="100")
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "尺寸", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad],
        symbols,
        source_in_symbol_ratio=0.9,
        matched_text_source="vlm",
        keep_symbol_only=False,
    )
    assert stats["matched_vlm_tasks"] == 1
    assert len(unified) == 0
    assert tasks[0].task_kind == "matched_vlm"


def test_trust_cad_overrides_force_vlm():
    cad = CadAnnotation(
        bbox_px=[10, 10, 30, 30],
        page_index=0,
        cad_type="linear_dimension",
        raw_text="41.4",
    )
    symbols = [{"xyxy": [0, 0, 50, 50], "label": "孔标注", "confidence": 0.9}]
    unified, stats, tasks = merge_symbol_with_cad(
        [cad],
        symbols,
        source_in_symbol_ratio=0.9,
        keep_symbol_only=False,
        trust_cad_types=frozenset({"linear_dimension"}),
        force_vlm_yolo_classes=frozenset({"孔标注"}),
    )
    assert stats["cad_trusted"] == 1
    assert tasks == []


def test_resolve_conflict_vlm_success():
    task = SymbolVlmTask(
        symbol_index=0,
        symbol_xyxy=[0, 0, 50, 50],
        symbol_label="孔标注",
        symbol_confidence=0.95,
        cad_matches=[
            (CadAnnotation(bbox_px=[10, 10, 20, 20], page_index=0, raw_text="6 x"), 1.0),
        ],
        task_kind="conflict",
    )
    job = VlmJob(
        index=0,
        crop_path="/tmp/x.png",
        crop_name="x.png",
        det={"class_name": "孔标注", "confidence": 0.95, "xyxy": [0, 0, 50, 50]},
        xyxy=[0, 0, 50, 50],
    )
    vlm_out = '{"type":"hole","raw_text":"6 x Φ 11"}'
    mock_client = MagicMock()
    mock_client.recognize_batch.return_value = [
        VlmResult(job=job, vlm_out=vlm_out, vlm_summary="desc", elapsed_sec=0.1)
    ]
    cfg = MagicMock()
    cfg.vlm_api_tokens = ["Bearer x"]
    cfg.vlm_max_workers = 1

    with patch(
        "dimension_service.dwg_drawing.conflict_vlm._save_symbol_crop",
        return_value=job,
    ), patch(
        "dimension_service.dwg_drawing.conflict_vlm._try_create_vlm_client",
        return_value=mock_client,
    ):
        rows, stats = resolve_symbol_vlm_tasks(
            [task],
            "/tmp/page.png",
            "/tmp/crops",
            cfg,
            conflict_vlm_enabled=True,
        )

    assert stats["vlm_resolved"] == 1
    assert rows[0].extras["vlm_json"] == vlm_out


def test_conflict_vlm_disabled_falls_back():
    task = SymbolVlmTask(
        symbol_index=0,
        symbol_xyxy=[0, 0, 50, 50],
        symbol_label="孔标注",
        symbol_confidence=0.95,
        cad_matches=[
            (CadAnnotation(bbox_px=[10, 10, 20, 20], page_index=0, raw_text="CAD"), 1.0),
        ],
        task_kind="conflict",
    )
    rows, stats = resolve_symbol_vlm_tasks(
        [task],
        "/tmp/page.png",
        "/tmp/crops",
        MagicMock(),
        conflict_vlm_enabled=False,
    )
    assert stats["cad_fallback"] == 1
    assert rows[0].origin == "cad"


def test_resolve_symbol_only_vlm_success():
    task = SymbolVlmTask(
        symbol_index=0,
        symbol_xyxy=[0, 0, 50, 50],
        symbol_label="孔标注",
        symbol_confidence=0.95,
        cad_matches=[],
        task_kind="symbol_only",
    )
    job = VlmJob(
        index=0,
        crop_path="/tmp/x.png",
        crop_name="x.png",
        det={"class_name": "孔标注", "confidence": 0.95, "xyxy": [0, 0, 50, 50]},
        xyxy=[0, 0, 50, 50],
    )
    vlm_out = '{"type":"hole","raw_text":"6 x Φ 11"}'
    mock_client = MagicMock()
    mock_client.recognize_batch.return_value = [
        VlmResult(job=job, vlm_out=vlm_out, vlm_summary="desc", elapsed_sec=0.1)
    ]
    cfg = MagicMock()
    cfg.vlm_api_tokens = ["Bearer x"]
    cfg.vlm_max_workers = 1

    with patch(
        "dimension_service.dwg_drawing.conflict_vlm._save_symbol_crop",
        return_value=job,
    ), patch(
        "dimension_service.dwg_drawing.conflict_vlm._try_create_vlm_client",
        return_value=mock_client,
    ):
        rows, stats = resolve_symbol_vlm_tasks(
            [task],
            "/tmp/page.png",
            "/tmp/crops",
            cfg,
            conflict_vlm_enabled=False,
        )

    assert stats["vlm_resolved"] == 1
    assert stats["symbol_only_tasks"] == 1
    assert rows[0].extras["vlm_json"] == vlm_out
    assert rows[0].extras["conflict_resolved"] == "symbol_only_vlm"


def test_resolve_symbol_only_vlm_failed_falls_back_to_yolo():
    task = SymbolVlmTask(
        symbol_index=0,
        symbol_xyxy=[0, 0, 50, 50],
        symbol_label="孔标注",
        symbol_confidence=0.95,
        cad_matches=[],
        task_kind="symbol_only",
    )
    job = VlmJob(
        index=0,
        crop_path="/tmp/x.png",
        crop_name="x.png",
        det={"class_name": "孔标注", "confidence": 0.95, "xyxy": [0, 0, 50, 50]},
        xyxy=[0, 0, 50, 50],
    )
    mock_client = MagicMock()
    mock_client.recognize_batch.return_value = [
        VlmResult(job=job, vlm_out="无", vlm_summary="", elapsed_sec=0.1)
    ]
    cfg = MagicMock()
    cfg.vlm_api_tokens = ["Bearer x"]
    cfg.vlm_max_workers = 1

    with patch(
        "dimension_service.dwg_drawing.conflict_vlm._save_symbol_crop",
        return_value=job,
    ), patch(
        "dimension_service.dwg_drawing.conflict_vlm._try_create_vlm_client",
        return_value=mock_client,
    ):
        rows, stats = resolve_symbol_vlm_tasks([task], "/tmp/page.png", "/tmp/crops", cfg)

    assert stats["symbol_fallback"] == 1
    assert rows[0].origin == "symbol"
    assert rows[0].content == "孔标注"


def test_resolve_symbol_only_vlm_failed_discarded_when_configured():
    task = SymbolVlmTask(
        symbol_index=0,
        symbol_xyxy=[0, 0, 50, 50],
        symbol_label="孔标注",
        symbol_confidence=0.95,
        cad_matches=[],
        task_kind="symbol_only",
    )
    job = VlmJob(
        index=0,
        crop_path="/tmp/x.png",
        crop_name="x.png",
        det={"class_name": "孔标注", "confidence": 0.95, "xyxy": [0, 0, 50, 50]},
        xyxy=[0, 0, 50, 50],
    )
    mock_client = MagicMock()
    mock_client.recognize_batch.return_value = [
        VlmResult(job=job, vlm_out="无", vlm_summary="", elapsed_sec=0.1)
    ]
    cfg = MagicMock()
    cfg.vlm_api_tokens = ["Bearer x"]
    cfg.vlm_max_workers = 1

    with patch(
        "dimension_service.dwg_drawing.conflict_vlm._save_symbol_crop",
        return_value=job,
    ), patch(
        "dimension_service.dwg_drawing.conflict_vlm._try_create_vlm_client",
        return_value=mock_client,
    ):
        rows, stats = resolve_symbol_vlm_tasks(
            [task],
            "/tmp/page.png",
            "/tmp/crops",
            cfg,
            discard_symbol_fallback=True,
        )

    assert stats["symbol_discarded"] == 1
    assert stats["symbol_fallback"] == 0
    assert rows == []

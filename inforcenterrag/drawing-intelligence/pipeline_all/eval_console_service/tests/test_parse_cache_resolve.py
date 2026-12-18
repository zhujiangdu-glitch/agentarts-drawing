"""解析缓存探测：不得选用真值送审 / gt_e_injected。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from eval_console_service.runs import RunStore


class _FakeDatasets:
    def __init__(self, drawings: List[str]):
        self._drawings = drawings

    def get_dataset(self, dataset_id: str) -> Dict[str, Any]:
        return {
            "dataset_id": dataset_id,
            "drawings": [{"drawing_id": d} for d in self._drawings],
        }


class _FakeGateway:
    def __init__(self, jobs: Dict[str, Dict[str, Any]]):
        self._jobs = jobs

    def get_job(self, job_id: str) -> Dict[str, Any]:
        if job_id not in self._jobs:
            raise KeyError(job_id)
        return self._jobs[job_id]


def _write_man(root: Path, man: Dict[str, Any]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "manifest.json").write_text(
        json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def test_resolve_parse_cache_skips_gt_e_run(tmp_path: Path):
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    did = "d1"
    # 真值送审（目录名更「新」）— 应被跳过
    _write_man(
        runs_dir / "ds_PDF_-__0819_9999",
        {
            "run_id": "ds_PDF_-__0819_9999",
            "name": "标准测试集-easy1__PDF-技术要求-审核规则组__真值送审",
            "dataset_id": "标准测试集-easy1",
            "status": "DONE",
            "audit_source": "gt_e",
            "created_at": "2026-09-19T15:22:00Z",
            "finished_at": "2026-09-19T15:30:00Z",
            "drawings": [
                {
                    "drawing_id": did,
                    "status": "DONE",
                    "gateway_job_ids": ["job-gt"],
                }
            ],
        },
    )
    # 全量解析 — 应被选中
    full_id = "ds_PDF_-__0807_1028"
    full_root = runs_dir / full_id
    _write_man(
        full_root,
        {
            "run_id": full_id,
            "name": "标准测试集-easy1__PDF-明细栏-审核规则组",
            "dataset_id": "标准测试集-easy1",
            "status": "DONE",
            "audit_source": "pred",
            "reuse_parse": False,
            "created_at": "2026-09-07T10:28:00Z",
            "finished_at": "2026-09-07T10:40:00Z",
            "drawings": [
                {
                    "drawing_id": did,
                    "status": "DONE",
                    "gateway_job_ids": ["job-full"],
                }
            ],
        },
    )
    layout = full_root / "drawings" / did / "stages" / "layout"
    layout.mkdir(parents=True)
    (layout / "layout_dets.json").write_text("{}", encoding="utf-8")

    store = RunStore(
        runs_dir=runs_dir,
        datasets=_FakeDatasets([did]),  # type: ignore[arg-type]
        gateway=_FakeGateway(  # type: ignore[arg-type]
            {
                "job-gt": {
                    "parse_status": {"text": "done"},
                    "drawing": {
                        "parse_artifacts": {
                            "unified_model": "/tmp/u.json",
                            "gt_e_injected": "true",
                        }
                    },
                },
                "job-full": {
                    "parse_status": {"text": "done"},
                    "drawing": {
                        "parse_artifacts": {
                            "layout_dets": "/tmp/l.json",
                        }
                    },
                },
            }
        ),
    )
    cache = store.resolve_dataset_parse_cache("标准测试集-easy1")
    assert cache["reusable"] is True
    ent = cache["drawings"][did]
    assert ent["source_run_id"] == full_id
    assert ent["text_ok"] is True
    assert "真值送审" not in ent["source_run_name"]
    assert cache["selected_source_run_id"] == full_id
    src_ids = {s["run_id"] for s in cache["parse_sources"]}
    assert full_id in src_ids
    assert "ds_PDF_-__0819_9999" not in src_ids


def test_resolve_parse_cache_pin_source_run(tmp_path: Path):
    """钉死 parse_source_run_id 时只用该 Run，即使另有更新的全量解析。"""
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    did = "d1"

    older_id = "ds_PDF_-__0807_1028"
    older_root = runs_dir / older_id
    _write_man(
        older_root,
        {
            "run_id": older_id,
            "name": "标准测试集-easy1__旧全量",
            "dataset_id": "标准测试集-easy1",
            "status": "DONE",
            "audit_source": "pred",
            "reuse_parse": False,
            "created_at": "2026-09-07T10:28:00Z",
            "finished_at": "2026-09-07T10:40:00Z",
            "model": {"provider_id": "autodl", "vlm": {"model_name": "qwen3.6-plus"}},
            "drawings": [
                {
                    "drawing_id": did,
                    "status": "DONE",
                    "gateway_job_ids": ["job-old"],
                }
            ],
        },
    )
    layout = older_root / "drawings" / did / "stages" / "layout"
    layout.mkdir(parents=True)
    (layout / "layout_dets.json").write_text("{}", encoding="utf-8")

    newer_id = "ds_PDF_-__0928_1500"
    newer_root = runs_dir / newer_id
    _write_man(
        newer_root,
        {
            "run_id": newer_id,
            "name": "标准测试集-easy1__新华天全量",
            "dataset_id": "标准测试集-easy1",
            "status": "DONE",
            "audit_source": "pred",
            "reuse_parse": False,
            "created_at": "2026-09-28T15:00:00Z",
            "finished_at": "2026-09-28T15:30:00Z",
            "model": {"provider_id": "hoteamsoft", "vlm": {"model_name": "Qwen3.6-35B-A3B"}},
            "drawings": [
                {
                    "drawing_id": did,
                    "status": "DONE",
                    "gateway_job_ids": ["job-new"],
                }
            ],
        },
    )
    layout2 = newer_root / "drawings" / did / "stages" / "layout"
    layout2.mkdir(parents=True)
    (layout2 / "layout_dets.json").write_text("{}", encoding="utf-8")

    store = RunStore(
        runs_dir=runs_dir,
        datasets=_FakeDatasets([did]),  # type: ignore[arg-type]
        gateway=_FakeGateway(  # type: ignore[arg-type]
            {
                "job-old": {
                    "parse_status": {"text": "done"},
                    "drawing": {"parse_artifacts": {"layout_dets": "/tmp/old.json"}},
                },
                "job-new": {
                    "parse_status": {"text": "done"},
                    "drawing": {"parse_artifacts": {"layout_dets": "/tmp/new.json"}},
                },
            }
        ),
    )

    auto = store.resolve_dataset_parse_cache("标准测试集-easy1")
    assert auto["selected_source_run_id"] == newer_id
    assert auto["drawings"][did]["source_run_id"] == newer_id

    pinned = store.resolve_dataset_parse_cache(
        "标准测试集-easy1", source_run_id=older_id
    )
    assert pinned["selected_source_run_id"] == older_id
    assert pinned["drawings"][did]["source_run_id"] == older_id
    assert {s["run_id"] for s in pinned["parse_sources"]} == {older_id, newer_id}

    with pytest.raises(ValueError, match="解析源"):
        store.resolve_dataset_parse_cache(
            "标准测试集-easy1", source_run_id="not-exist-run"
        )

"""node_checks：假 pred tags 打分落盘（不调真 VLM / gateway）。

手工验收清单（重启 8070/8080/8091 后）：
1. 8091 出现「D 单节点校验」页签；B 页 DONE/PARTIAL Run 有「打标校验」。
2. 选已有文本 Run → 开始打标校验 → 历史出现 RUNNING→DONE，详情有 exact/miss/wrong。
3. 原 Run 溯源页 stages/ 时间戳与内容不变；结果仅在 eval_root/node_checks/。
4. 无 GT-T 的图显示 skipped_no_gt，不计入分母。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict

from eval_console_service.datasets import DatasetStore
from eval_console_service.node_checks import NodeCheckStore, _pred_rows_from_retag


class _FakeGateway:
    def __init__(self, payload: Dict[str, Any], *, raise_job: bool = False) -> None:
        self.payload = payload
        self.calls = []
        self.dir_calls = []
        self.raise_job = raise_job

    def table_tag(self, job_id: str, *, timeout_sec=None) -> Dict[str, Any]:
        self.calls.append(job_id)
        if self.raise_job:
            raise FileNotFoundError(f"gateway 任务不存在: {job_id}")
        return dict(self.payload)

    def table_tag_dir(self, text_coord_dir: str, *, timeout_sec=None) -> Dict[str, Any]:
        self.dir_calls.append(text_coord_dir)
        raise FileNotFoundError(f"text_coord 不存在: {text_coord_dir}")


def _write(p: Path, obj: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def test_pred_rows_from_retag_uses_crops() -> None:
    rows = _pred_rows_from_retag(
        {
            "tags_by_crop": {"c1": ["title_block"]},
            "crops": [
                {
                    "crop_id": "c1",
                    "region_type": "table",
                    "page_xyxy": [0, 0, 50, 20],
                    "tags": ["title_block"],
                }
            ],
        },
        None,
    )
    assert len(rows) == 1
    assert rows[0]["tags"] == ["title_block"]
    assert rows[0]["bbox"] == [0.0, 0.0, 50.0, 20.0]


def test_pred_page_size_and_scale_align() -> None:
    """GT-A 与 pred 不同分辨率时，须传 target_size 才能 IoU 对齐。"""
    from eval_console_service.gt_text import build_table_tag_editor_rows
    from eval_console_service.node_checks import _pred_page_size

    retag = {
        "crops": [
            {
                "crop_id": "table_00",
                "region_type": "table",
                "page_xyxy": [0, 1000, 1000, 2000],
                "page_width": 2000,
                "page_height": 2000,
                "tags": ["title_block"],
            }
        ]
    }
    assert _pred_page_size(retag, None) == (2000.0, 2000.0)
    gt_a = {
        "imageWidth": 1000,
        "imageHeight": 1000,
        "shapes": [{"label": "table", "points": [[0, 500], [500, 500], [500, 1000], [0, 1000]]}],
    }
    pred_rows = [
        {
            "id": "table_00",
            "bbox": [0, 1000, 1000, 2000],
            "tags": ["title_block"],
            "region_type": "table",
            "kind": "table_tag",
        }
    ]
    bad = build_table_tag_editor_rows(gt_a, saved_doc={"crops": [{"gt_crop_id": "gta_0000", "tags": ["title_block"]}]}, pred_tag_rows=pred_rows, target_size=None)
    ok = build_table_tag_editor_rows(gt_a, saved_doc={"crops": [{"gt_crop_id": "gta_0000", "tags": ["title_block"]}]}, pred_tag_rows=pred_rows, target_size=(2000, 2000))
    assert bad[0]["prefill_tags"] == []
    assert ok[0]["prefill_tags"] == ["title_block"]



def test_node_check_scores_and_persists(tmp_path: Path) -> None:
    ds_root = tmp_path / "datasets"
    runs_root = tmp_path / "runs"
    nc_root = tmp_path / "node_checks"
    datasets = DatasetStore(ds_root)
    meta = datasets.create_dataset("nc_ds", version="v1", description="")
    dataset_id = meta["dataset_id"]
    drawing_id = "dwg1"

    # 最小图纸目录 + GT-A / GT-T
    dwg_gt = ds_root / dataset_id / "drawings" / drawing_id
    dwg_gt.mkdir(parents=True)
    (dwg_gt / "source.png").write_bytes(b"fake")
    layout = {
        "version": "5.0.1",
        "flags": {},
        "imageWidth": 200,
        "imageHeight": 100,
        "shapes": [
            {"label": "table", "points": [[0, 0], [50, 0], [50, 20], [0, 20]]},
            {"label": "note", "points": [[0, 80], [30, 80], [30, 100], [0, 100]]},
        ],
    }
    datasets.write_gt_json(dataset_id, drawing_id, filename="layout.json", payload=layout)
    datasets.write_gt_json(
        dataset_id,
        drawing_id,
        filename="table_tags.json",
        payload={
            "crops": [
                {"gt_crop_id": "gta_0000", "tags": ["title_block"]},
                {"gt_crop_id": "gta_0001", "tags": ["technical_requirements"]},
            ]
        },
    )
    man_ds = json.loads((ds_root / dataset_id / "dataset.json").read_text(encoding="utf-8"))
    man_ds["drawings"] = [{"drawing_id": drawing_id, "filename": "source.png"}]
    _write(ds_root / dataset_id / "dataset.json", man_ds)

    run_id = "run_nc_1"
    run_dir = runs_root / run_id
    _write(
        run_dir / "manifest.json",
        {
            "run_id": run_id,
            "name": "标测-文本区域-附加栏测试",
            "dataset_id": dataset_id,
            "status": "DONE",
            "drawings": [
                {
                    "drawing_id": drawing_id,
                    "status": "DONE",
                    "gateway_job_ids": ["job_fake_1"],
                }
            ],
        },
    )

    # pred 与 GT 框高度重合 → exact
    fake = _FakeGateway(
        {
            "tags_by_crop": {
                "crop_t": ["title_block"],
                "crop_n": ["technical_requirements"],
            },
            "crops": [
                {
                    "crop_id": "crop_t",
                    "region_type": "table",
                    "page_xyxy": [0, 0, 50, 20],
                    "tags": ["title_block"],
                },
                {
                    "crop_id": "crop_n",
                    "region_type": "note",
                    "page_xyxy": [0, 80, 30, 100],
                    "tags": ["technical_requirements"],
                },
            ],
            "fewshot_enabled": False,
            "fewshot_n": 0,
            "wall_sec": 0.01,
        }
    )
    store = NodeCheckStore(nc_root, runs_root, datasets, fake)  # type: ignore[arg-type]
    man = store.create_table_tags_check(source_run_id=run_id, crop_source="pred")
    check_id = man["check_id"]
    assert man["status"] == "PENDING"

    deadline = time.time() + 5
    detail = None
    while time.time() < deadline:
        detail = store.get_check(check_id)
        if detail.get("status") in ("DONE", "PARTIAL", "FAILED"):
            break
        time.sleep(0.05)
    assert detail is not None
    assert detail["status"] == "DONE"
    assert fake.calls == ["job_fake_1"]
    assert detail.get("source_run_name") == "标测-文本区域-附加栏测试"
    assert detail.get("started_at")
    assert detail.get("finished_at")
    assert detail.get("duration_sec") is not None
    assert float(detail["duration_sec"]) >= 0

    summary = detail["summary"]
    assert summary["micro"]["scored_n"] == 2
    assert summary["micro"]["exact_n"] == 2
    assert (nc_root / check_id / "drawings" / drawing_id / "score.json").is_file()
    assert (nc_root / check_id / "summary.json").is_file()

    # 原 Run 未被改写
    assert (run_dir / "manifest.json").is_file()
    assert not (run_dir / "drawings" / drawing_id / "stages").exists()


def test_node_check_skips_without_gt_t(tmp_path: Path) -> None:
    ds_root = tmp_path / "datasets"
    runs_root = tmp_path / "runs"
    nc_root = tmp_path / "node_checks"
    datasets = DatasetStore(ds_root)
    meta = datasets.create_dataset("nc_ds2", version="v1", description="")
    dataset_id = meta["dataset_id"]
    drawing_id = "dwg2"
    dwg_gt = ds_root / dataset_id / "drawings" / drawing_id
    dwg_gt.mkdir(parents=True)
    (dwg_gt / "source.png").write_bytes(b"x")
    datasets.write_gt_json(
        dataset_id,
        drawing_id,
        filename="layout.json",
        payload={
            "shapes": [{"label": "table", "points": [[0, 0], [10, 0], [10, 10], [0, 10]]}],
            "imageWidth": 100,
            "imageHeight": 100,
        },
    )
    man_ds = json.loads((ds_root / dataset_id / "dataset.json").read_text(encoding="utf-8"))
    man_ds["drawings"] = [{"drawing_id": drawing_id}]
    _write(ds_root / dataset_id / "dataset.json", man_ds)

    run_id = "run_nc_2"
    _write(
        runs_root / run_id / "manifest.json",
        {
            "run_id": run_id,
            "dataset_id": dataset_id,
            "status": "DONE",
            "drawings": [
                {"drawing_id": drawing_id, "status": "DONE", "gateway_job_ids": ["j2"]}
            ],
        },
    )
    fake = _FakeGateway(
        {
            "tags_by_crop": {"c": ["bom"]},
            "crops": [
                {"crop_id": "c", "region_type": "table", "page_xyxy": [0, 0, 10, 10], "tags": ["bom"]}
            ],
        }
    )
    store = NodeCheckStore(nc_root, runs_root, datasets, fake)  # type: ignore[arg-type]
    man = store.create_table_tags_check(source_run_id=run_id, crop_source="pred")
    check_id = man["check_id"]
    deadline = time.time() + 5
    detail = None
    while time.time() < deadline:
        try:
            detail = store.get_check(check_id)
        except KeyError:
            time.sleep(0.05)
            continue
        if detail.get("status") in ("DONE", "PARTIAL", "FAILED"):
            break
        time.sleep(0.05)
    assert detail is not None
    assert detail["status"] == "DONE"
    assert detail["summary"]["micro"]["scored_n"] == 0
    assert detail["summary"]["drawings"][0]["status"] == "skipped_no_gt"


def test_retag_from_coord_meta_fallback() -> None:
    from eval_console_service.node_checks import _retag_from_coord_meta

    fb = _retag_from_coord_meta(
        {
            "page_size": {"width": 100, "height": 200},
            "crops": [
                {
                    "crop_id": "t1",
                    "region_type": "table",
                    "page_xyxy": [1, 2, 3, 4],
                    "tags": ["additional"],
                }
            ],
        }
    )
    assert fb["retag_mode"] == "coord_meta_fallback"
    assert fb["tags_by_crop"]["t1"] == ["additional"]
    assert fb["page_size"]["width"] == 100


def test_build_drawing_viz_scales_bbox_to_display(tmp_path: Path) -> None:
    """rows.bbox 在 pred 页坐标时，须缩放到展示图尺寸，避免框漂到图外。"""
    from PIL import Image

    from eval_console_service.node_checks import NodeCheckStore

    runs = tmp_path / "runs"
    nc = tmp_path / "node_checks"
    ds = DatasetStore(tmp_path / "datasets")
    run_id = "run_viz"
    did = "d1"
    stage = runs / run_id / "drawings" / did / "stages" / "inputs"
    stage.mkdir(parents=True)
    Image.new("RGB", (100, 200), color=(240, 240, 240)).save(stage / "page.png")

    store = NodeCheckStore(nc, runs, ds, _FakeGateway({}))  # type: ignore[arg-type]
    viz = store._build_drawing_viz(
        source_run_id=run_id,
        drawing_id=did,
        rows=[
            {
                "gt_crop_id": "g1",
                "bbox": [0, 0, 1000, 500],  # pred 页 2000x2000
                "tags": ["title_block"],
                "prefill_tags": ["title_block"],
                "region_type": "table",
            }
        ],
        score={"per_instance": [{"gt_crop_id": "g1", "exact": True, "gt_tags": ["title_block"], "pred_tags": ["title_block"]}]},
        bbox_src=(2000.0, 2000.0),
    )
    assert viz["page_size"] == {"width": 100.0, "height": 200.0}
    bb = viz["overlay"]["items"][0]["bbox"]
    # 2000→100 / 2000→200：x 缩 0.05，y 缩 0.1
    assert abs(bb[0] - 0) < 1e-6
    assert abs(bb[2] - 50) < 1e-6
    assert abs(bb[3] - 50) < 1e-6

    # GT-A 同源 viz_page：bbox 与底图同坐标系时不缩放
    viz_page = tmp_path / "viz_page.png"
    Image.new("RGB", (2000, 2000), color=(255, 255, 255)).save(viz_page)
    viz2 = store._build_drawing_viz(
        source_run_id=run_id,
        drawing_id=did,
        rows=[
            {
                "gt_crop_id": "g1",
                "bbox": [100, 200, 400, 500],
                "tags": ["title_block"],
                "prefill_tags": ["title_block"],
            }
        ],
        score={"per_instance": [{"gt_crop_id": "g1", "exact": True}]},
        bbox_src=(2000.0, 2000.0),
        viz_page=viz_page,
        check_id="nc_x",
    )
    assert viz2["_image_url"].endswith("/page-image")
    assert viz2["overlay"]["items"][0]["bbox"] == [100.0, 200.0, 400.0, 500.0]

    # 旧结果 target_size 为空时：有 viz_page 不得回退 Run coord_meta 错分辨率
    layout = runs / run_id / "drawings" / did / "stages" / "layout"
    layout.mkdir(parents=True, exist_ok=True)
    (layout / "coord_meta.json").write_text(
        '{"page_size": {"width": 4000, "height": 4000}}', encoding="utf-8"
    )
    viz3 = store._build_drawing_viz(
        source_run_id=run_id,
        drawing_id=did,
        rows=[
            {
                "gt_crop_id": "g1",
                "bbox": [100, 200, 400, 500],
                "tags": ["title_block"],
                "prefill_tags": ["title_block"],
            }
        ],
        score={"per_instance": [{"gt_crop_id": "g1", "exact": True}]},
        bbox_src=None,
        viz_page=viz_page,
        check_id="nc_y",
    )
    assert viz3["bbox_src"] == {"width": 2000.0, "height": 2000.0}
    assert viz3["overlay"]["items"][0]["bbox"] == [100.0, 200.0, 400.0, 500.0]


def test_node_check_falls_back_to_coord_meta(tmp_path: Path) -> None:
    """gateway job 丢失时，用 Run 内 coord_meta.crops.tags 评分。"""
    ds_root = tmp_path / "datasets"
    runs_root = tmp_path / "runs"
    nc_root = tmp_path / "node_checks"
    datasets = DatasetStore(ds_root)
    meta = datasets.create_dataset("nc_fb", version="v1", description="")
    dataset_id = meta["dataset_id"]
    drawing_id = "dwg_fb"
    dwg_gt = ds_root / dataset_id / "drawings" / drawing_id
    dwg_gt.mkdir(parents=True)
    (dwg_gt / "source.png").write_bytes(b"x")
    datasets.write_gt_json(
        dataset_id,
        drawing_id,
        filename="layout.json",
        payload={
            "imageWidth": 100,
            "imageHeight": 100,
            "shapes": [{"label": "table", "points": [[0, 0], [40, 0], [40, 20], [0, 20]]}],
        },
    )
    datasets.write_gt_json(
        dataset_id,
        drawing_id,
        filename="table_tags.json",
        payload={"crops": [{"gt_crop_id": "gta_0000", "tags": ["title_block"]}]},
    )
    man_ds = json.loads((ds_root / dataset_id / "dataset.json").read_text(encoding="utf-8"))
    man_ds["drawings"] = [{"drawing_id": drawing_id}]
    _write(ds_root / dataset_id / "dataset.json", man_ds)

    run_id = "run_fb"
    layout_dir = runs_root / run_id / "drawings" / drawing_id / "stages" / "layout"
    _write(
        runs_root / run_id / "manifest.json",
        {
            "run_id": run_id,
            "dataset_id": dataset_id,
            "status": "DONE",
            "drawings": [
                {"drawing_id": drawing_id, "status": "DONE", "gateway_job_ids": ["gone_job"]}
            ],
        },
    )
    _write(
        layout_dir / "coord_meta.json",
        {
            "page_size": {"width": 100, "height": 100},
            "crops": [
                {
                    "crop_id": "c_fb",
                    "region_type": "table",
                    "page_xyxy": [0, 0, 40, 20],
                    "tags": ["title_block"],
                }
            ],
        },
    )
    fake = _FakeGateway({}, raise_job=True)
    store = NodeCheckStore(nc_root, runs_root, datasets, fake)  # type: ignore[arg-type]
    man = store.create_table_tags_check(source_run_id=run_id, crop_source="pred")
    check_id = man["check_id"]
    deadline = time.time() + 5
    detail = None
    while time.time() < deadline:
        detail = store.get_check(check_id)
        if detail.get("status") in ("DONE", "PARTIAL", "FAILED"):
            break
        time.sleep(0.05)
    assert detail is not None
    assert detail["status"] == "DONE"
    assert detail["summary"]["micro"]["exact_n"] == 1
    meta_doc = json.loads(
        (nc_root / check_id / "drawings" / drawing_id / "meta.json").read_text(encoding="utf-8")
    )
    assert meta_doc.get("retag_mode") == "coord_meta_fallback"


def test_rescore_check_uses_updated_gt_t(tmp_path: Path) -> None:
    """改 GT-T 后 rescore 应更新分数，且不调用 gateway。"""
    from PIL import Image

    ds_root = tmp_path / "datasets"
    runs_root = tmp_path / "runs"
    nc_root = tmp_path / "node_checks"
    datasets = DatasetStore(ds_root)
    meta = datasets.create_dataset("nc_rescore", version="v1", description="")
    dataset_id = meta["dataset_id"]
    drawing_id = "dwg_r"
    dwg_gt = ds_root / dataset_id / "drawings" / drawing_id
    dwg_gt.mkdir(parents=True)
    Image.new("RGB", (100, 100), color=(255, 255, 255)).save(dwg_gt / "source.png")
    datasets.write_gt_json(
        dataset_id,
        drawing_id,
        filename="layout.json",
        payload={
            "imageWidth": 100,
            "imageHeight": 100,
            "shapes": [{"label": "table", "points": [[0, 0], [40, 0], [40, 20], [0, 20]]}],
        },
    )
    datasets.write_gt_json(
        dataset_id,
        drawing_id,
        filename="table_tags.json",
        payload={"crops": [{"gt_crop_id": "gta_0000", "tags": ["title_block"]}]},
    )
    run_id = "run_rescore"
    _write(
        runs_root / run_id / "manifest.json",
        {
            "run_id": run_id,
            "name": "r",
            "dataset_id": dataset_id,
            "status": "DONE",
            "drawings": [{"drawing_id": drawing_id, "status": "DONE"}],
        },
    )
    # 手工落盘一份已完成的 node_check（pred 标 wrong 标签）
    check_id = "nc_rescore_manual"
    d_out = nc_root / check_id / "drawings" / drawing_id
    d_out.mkdir(parents=True)
    _write(
        nc_root / check_id / "manifest.json",
        {
            "check_id": check_id,
            "kind": "table_tags",
            "source_run_id": run_id,
            "dataset_id": dataset_id,
            "drawing_ids": [drawing_id],
            "status": "DONE",
            "crop_source": "gt_a",
        },
    )
    _write(
        d_out / "pred_tags.json",
        {
            "crops": [
                {
                    "crop_id": "table_00",
                    "region_type": "table",
                    "page_xyxy": [0, 0, 40, 20],
                    "page_width": 100,
                    "page_height": 100,
                    "tags": ["bom"],
                }
            ],
            "tags_by_crop": {"table_00": ["bom"]},
            "page_size": {"width": 100, "height": 100},
        },
    )
    _write(d_out / "meta.json", {"drawing_id": drawing_id, "status": "DONE", "crop_source": "gt_a"})

    class _NoCallGw:
        def table_tag(self, *a, **k):
            raise AssertionError("rescore must not call VLM")

        def table_tag_dir(self, *a, **k):
            raise AssertionError("rescore must not call VLM")

    store = NodeCheckStore(nc_root, runs_root, datasets, _NoCallGw())  # type: ignore[arg-type]
    detail1 = store.rescore_check(check_id)
    assert detail1["summary"]["micro"]["exact_n"] == 0
    assert detail1["summary"]["micro"]["wrong_n"] >= 1

    # 改正值为与 pred 一致
    datasets.write_gt_json(
        dataset_id,
        drawing_id,
        filename="table_tags.json",
        payload={"crops": [{"gt_crop_id": "gta_0000", "tags": ["bom"]}]},
    )
    detail2 = store.rescore_check(check_id)
    assert detail2["summary"]["micro"]["exact_n"] == 1
    assert detail2["summary"].get("rescored_at")


def test_materialize_gt_a_stage2(tmp_path: Path) -> None:
    from PIL import Image

    from eval_console_service.node_checks import _materialize_gt_a_stage2

    img = tmp_path / "src.png"
    Image.new("RGB", (100, 80), color=(200, 200, 200)).save(img)
    gt_a = {
        "imageWidth": 100,
        "imageHeight": 80,
        "shapes": [
            {"label": "table", "points": [[10, 10], [50, 10], [50, 40], [10, 40]]},
            {"label": "note", "points": [[60, 50], [90, 50], [90, 70], [60, 70]]},
        ],
    }
    page = _materialize_gt_a_stage2(image_path=img, gt_a=gt_a, out_root=tmp_path / "out")
    stage2 = page / "stage2_crops"
    assert (stage2 / "table_00.png").is_file()
    assert (stage2 / "note_00.png").is_file()
    assert (stage2 / "table_00_meta.json").is_file()


def test_node_check_delete(tmp_path: Path) -> None:
    ds_root = tmp_path / "datasets"
    runs_root = tmp_path / "runs"
    nc_root = tmp_path / "node_checks"
    datasets = DatasetStore(ds_root)
    meta = datasets.create_dataset("nc_del", version="v1", description="")
    dataset_id = meta["dataset_id"]
    run_id = "run_del"
    _write(
        runs_root / run_id / "manifest.json",
        {
            "run_id": run_id,
            "name": "to-delete",
            "dataset_id": dataset_id,
            "status": "DONE",
            "drawings": [],
        },
    )
    store = NodeCheckStore(nc_root, runs_root, datasets, _FakeGateway({}))  # type: ignore[arg-type]
    man = store.create_table_tags_check(source_run_id=run_id)
    check_id = man["check_id"]
    assert (nc_root / check_id / "manifest.json").is_file()
    # 等线程跑完（无图纸也会 DONE）
    deadline = time.time() + 3
    while time.time() < deadline:
        try:
            d = store.get_check(check_id)
            if d.get("status") in ("DONE", "PARTIAL", "FAILED"):
                break
        except KeyError:
            pass
        time.sleep(0.05)
    store.delete_check(check_id)
    assert not (nc_root / check_id).exists()
    try:
        store.get_check(check_id)
        assert False, "should raise"
    except KeyError:
        pass

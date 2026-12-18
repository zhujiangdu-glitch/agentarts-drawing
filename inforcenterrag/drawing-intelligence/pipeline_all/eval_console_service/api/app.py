"""[SERVICE-SHELL] eval-console FastAPI :8091。

六工作区：数据集 / Run / 溯源 / 单节点校验 / 量化结果 / 报告对比。
推理经 gateway(:8080)；pred→runs，GT→datasets；单节点校验旁路→node_checks。
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from eval_console_service.compare import compare_runs
from eval_console_service.config import load_config, service_settings
from eval_console_service.datasets import DatasetStore
from eval_console_service.gateway_client import GatewayClient
from eval_console_service.gt_naming import GT_SLOT_HELP
from eval_console_service.labelme_import import import_labelme
from eval_console_service.metrics_snapshot import MetricsSnapshotStore, diff_summaries
from eval_console_service.model_config import list_providers, snapshot_effective
from eval_console_service.node_check_snapshot import NodeCheckSnapshotStore, diff_node_check_summaries
from eval_console_service.node_checks import NodeCheckStore
from eval_console_service.runs import RunStore

_cfg = load_config()
_settings = service_settings(_cfg)
_gateway = GatewayClient(
    _settings["gateway_base_url"],
    timeout_sec=_settings["timeout_sec"],
    poll_interval_sec=_settings["poll_interval_sec"],
    poll_timeout_sec=_settings["poll_timeout_sec"],
)
_datasets = DatasetStore(_settings["datasets_dir"])
_runs = RunStore(_settings["runs_dir"], _datasets, _gateway)
_snapshots = MetricsSnapshotStore(_settings["metrics_snapshots_dir"])
_node_checks = NodeCheckStore(
    _settings["node_checks_dir"],
    _settings["runs_dir"],
    _datasets,
    _gateway,
    concurrency=_settings.get("node_check_concurrency"),
    drawing_timeout_sec=_settings.get("node_check_drawing_timeout_sec"),
)
_nc_snapshots = NodeCheckSnapshotStore(_settings["node_check_snapshots_dir"])

_WEB = Path(__file__).resolve().parents[1] / "web"

app = FastAPI(
    title="eval-console",
    version="0.2.0",
    description="量化实验控制台：数据集→Run→溯源→真值→报告",
)
if (_WEB / "static").is_dir():
    app.mount("/static", StaticFiles(directory=str(_WEB / "static")), name="static")


class CreateDatasetRequest(BaseModel):
    dataset_id: str
    description: str = ""
    version: str = "0.1.0"


class UpdateDatasetRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


class CreateRunRequest(BaseModel):
    dataset_id: str
    package_ids: List[str] = Field(default_factory=list)
    package_names: List[str] = Field(default_factory=list)
    name: str = ""
    pages_override: Optional[str] = None
    # 显式解析轨：["text"] / ["annotation"] / ["text","annotation"]；缺省按规则需要且不预跑另一轨
    parse_tracks: Optional[List[str]] = None
    # True：尽可能 clone 历史 gateway 解析缓存，仅重新审核（同数据集换细规则包）
    reuse_parse: bool = False
    # 可选：钉死复用哪一次全量/历史解析 Run（不传则自动选较新的全量解析源）
    parse_source_run_id: Optional[str] = None
    # pred=全链路推理；gt_e=文本真值送审；gt_ann=标注真值送审
    audit_source: str = "pred"


class CreateNodeCheckRequest(BaseModel):
    source_run_id: str
    kind: str = "table_tags"
    drawing_ids: Optional[List[str]] = None
    # gt_a=按版面真值框切片打标（隔离打标节点）；pred=复用源 Run 预测 crops
    crop_source: str = "gt_a"


class RenameNodeCheckRequest(BaseModel):
    display_name: str


class RenameRunRequest(BaseModel):
    name: str


class RerunNodeCheckRequest(BaseModel):
    """按判定类型筛选图纸，新建校验或合并回原校验。"""
    # exact | partial | none_correct（text_fields：f100|f90|f60|flt60）
    filters: List[str] = []
    # 可选：显式指定图纸（优先于 filters；用于续跑未完成图）
    drawing_ids: Optional[List[str]] = None
    # new=另开校验历史；merge=合并回本条校验（覆盖所选图纸）
    destination: str = "new"


class RerunRunRequest(BaseModel):
    """重跑：默认复用解析缓存（仅重新审核）。"""
    reuse_parse: bool = True
    name: str = ""


class GtCInstance(BaseModel):
    annotation_id: str = ""
    bbox: Optional[List[float]] = None
    expected: str = "PASS"
    reason: str = ""
    class_name: str = ""
    content: str = ""
    gt_id: str = ""
    pending_review: bool = False


class AcceptGtCRequest(BaseModel):
    rule_id: str
    expected_status: Optional[str] = None
    notes: str = ""
    reviewer: str = "eval-expert"
    use_pred: bool = True
    # 标注类实例级真值；不传且 use_pred=true 时由后端从 pred item_details 生成
    instances: Optional[List[GtCInstance]] = None
    # True=歧义待专家核验；确认写入时传 False（默认）清除待定
    pending_review: bool = False


class AcceptGtStructuredRequest(BaseModel):
    kind: str = Field(..., description="E 或 G")
    notes: str = ""
    reviewer: str = "eval-expert"


class SaveGtGItem(BaseModel):
    gt_ann_id: str
    tolerance_feature: str = ""


class SaveGtGRequest(BaseModel):
    items: List[SaveGtGItem]
    notes: str = ""
    reviewer: str = "eval-expert"
    recompute_align: bool = True


class SaveTableTagItem(BaseModel):
    gt_crop_id: str
    tags: List[str] = []


class SaveTableTagsRequest(BaseModel):
    items: List[SaveTableTagItem]
    notes: str = ""
    reviewer: str = "eval-expert"
    recompute_align: bool = True


class SaveGtERequest(BaseModel):
    payload: Dict[str, Any]
    notes: str = ""
    reviewer: str = "eval-expert"
    recompute_align: bool = True


class SaveNodeCheckGtERequest(BaseModel):
    """单节点校验页局部保存 GT-E（标题栏 / 附加栏 / 明细栏 / 技术要求）。"""
    areas: Dict[str, Any]
    notes: str = ""
    reviewer: str = "eval-expert"


class CompareRunsRequest(BaseModel):
    baseline_run_id: str
    candidate_run_id: str


class CreateMetricsSnapshotRequest(BaseModel):
    run_id: str
    label: str
    note: str = ""


class UpdateMetricsSnapshotRequest(BaseModel):
    label: Optional[str] = None
    note: Optional[str] = None


class CompareMetricsRequest(BaseModel):
    """量化镜像对比。baseline/candidate 各为 snap:<id> 或 run:<id>。"""
    baseline: str
    candidate: str


class CreateNodeCheckSnapshotRequest(BaseModel):
    check_id: str
    label: str
    note: str = ""


class UpdateNodeCheckSnapshotRequest(BaseModel):
    label: Optional[str] = None
    note: Optional[str] = None


class CompareNodeCheckRequest(BaseModel):
    """单节点镜像对比。baseline/candidate 各为 snap:<id> 或 check:<id>。"""
    baseline: str
    candidate: str


@app.get("/health")
def health() -> Dict[str, Any]:
    gw = {"ok": False, "error": ""}
    try:
        gw_body = _gateway.health()
        gw = {"ok": True, "body": gw_body}
    except Exception as exc:  # noqa: BLE001
        gw = {"ok": False, "error": str(exc)}
    return {
        "status": "ok",
        "service": "eval-console",
        "version": "0.2.0",
        "gateway": gw,
        "eval_root": str(_settings["eval_root"]),
        "principles": "pred→runs / GT→datasets / 五工作区",
    }


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    index_path = _WEB / "index.html"
    if not index_path.is_file():
        return HTMLResponse("<h1>eval-console</h1><p>缺少 web/index.html</p>", status_code=500)
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/api/meta")
def api_meta() -> Dict[str, Any]:
    return {
        "workspaces": ["datasets", "runs", "trace", "metrics", "reports"],
        "failure_classes": ["infra", "pipeline", "audit_content"],
        "gt_keys": ["A", "B", "C", "D", "E", "F", "G"],
        "gt_slots": GT_SLOT_HELP,
        "gt_naming": "图纸 stem + 后缀 _layout/_annotation/_audit/_text_ocr/_text_fields/_annotation_ocr/_annotation_vlm",
        "note": "内容 FAIL(audit_content) 不算 run 基础设施失败",
        "audit_reason_max_chars": int(_settings.get("audit_reason_max_chars") or 150),
    }


# ─── 规则包 ───────────────────────────────────────────────

@app.get("/api/rule-packages")
def api_rule_packages() -> List[Dict[str, Any]]:
    try:
        return _gateway.list_rule_packages()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"gateway 不可达: {e}") from e


@app.get("/api/rules")
def api_rules() -> List[Dict[str, Any]]:
    try:
        return _gateway.list_rules()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"gateway 不可达: {e}") from e


@app.post("/api/rule-packages/resolve")
def api_resolve_packages(body: Dict[str, Any]) -> Dict[str, Any]:
    pkgs = list(body.get("package_ids") or [])
    try:
        ids = _gateway.resolve_package_rule_ids(pkgs)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e
    return {"package_ids": pkgs, "rule_ids": ids, "count": len(ids)}


# ─── 数据集 ───────────────────────────────────────────────

@app.get("/api/datasets")
def api_list_datasets() -> List[Dict[str, Any]]:
    return _datasets.list_datasets()


@app.post("/api/datasets")
def api_create_dataset(req: CreateDatasetRequest) -> Dict[str, Any]:
    """兼容旧接口：仅建空壳（推荐用 /bundle）。"""
    try:
        return _datasets.create_dataset(req.dataset_id, description=req.description, version=req.version)
    except FileExistsError as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


async def _read_upload_list(files: Optional[List[UploadFile]]) -> List[tuple]:
    batch: List[tuple] = []
    for f in files or []:
        content = await f.read()
        name = f.filename or "upload.bin"
        # webkitdirectory 可能带相对路径，只取文件名用于后缀解析；保留路径末段
        name = Path(name).name
        batch.append((name, content))
    return batch


async def _collect_gt_slot_files(
    *,
    gt_a: Optional[List[UploadFile]] = None,
    gt_b: Optional[List[UploadFile]] = None,
    gt_ocr_det: Optional[List[UploadFile]] = None,
    gt_c: Optional[List[UploadFile]] = None,
    gt_d: Optional[List[UploadFile]] = None,
    gt_e: Optional[List[UploadFile]] = None,
    gt_f: Optional[List[UploadFile]] = None,
    gt_g: Optional[List[UploadFile]] = None,
    gt_ann_parse: Optional[List[UploadFile]] = None,
) -> List[tuple]:
    """槽位文件：若未带类型后缀则按槽位自动补。"""
    from eval_console_service.gt_naming import parse_gt_filename

    batch: List[tuple] = []
    slot_map = [
        ("_layout", gt_a),
        ("_annotation", gt_b),
        ("_ocr_det", gt_ocr_det),
        ("_audit", gt_c),
        ("_text_ocr", gt_d),
        ("_text_fields", gt_e),
        ("_annotation_parse", gt_ann_parse),
        ("_annotation_ocr", gt_f),
        ("_annotation_vlm", gt_g),
    ]
    for suffix, uploads in slot_map:
        for f in uploads or []:
            content = await f.read()
            name = Path(f.filename or "gt.bin").name
            if parse_gt_filename(name) is None:
                p = Path(name)
                name = f"{p.stem}{suffix}{p.suffix.lower() or '.json'}"
            batch.append((name, content))
    return batch


@app.post("/api/datasets/bundle")
async def api_create_dataset_bundle(
    dataset_id: str = Form(...),
    description: str = Form(""),
    version: str = Form("0.1.0"),
    drawings: Optional[List[UploadFile]] = File(None),
    gt_a: Optional[List[UploadFile]] = File(None),
    gt_b: Optional[List[UploadFile]] = File(None),
    gt_ocr_det: Optional[List[UploadFile]] = File(None),
    gt_c: Optional[List[UploadFile]] = File(None),
    gt_d: Optional[List[UploadFile]] = File(None),
    gt_e: Optional[List[UploadFile]] = File(None),
    gt_ann_parse: Optional[List[UploadFile]] = File(None),
    gt_f: Optional[List[UploadFile]] = File(None),
    gt_g: Optional[List[UploadFile]] = File(None),
    files: Optional[List[UploadFile]] = File(None),
) -> Dict[str, Any]:
    """一次创建：ID + 图纸 + 真值（文件名需带对应后缀以便关联）。

    也可把混杂文件放进 `files`（文件夹上传）；按扩展名与后缀自动分类。
    槽位：gt_a 版面 / gt_b 目标检测 / gt_ann_parse 标注全量包 / …
    """
    batch: List[tuple] = []
    batch.extend(await _read_upload_list(drawings))
    batch.extend(await _read_upload_list(files))
    batch.extend(
        await _collect_gt_slot_files(
            gt_a=gt_a,
            gt_b=gt_b,
            gt_ocr_det=gt_ocr_det,
            gt_c=gt_c,
            gt_d=gt_d,
            gt_e=gt_e,
            gt_ann_parse=gt_ann_parse,
            gt_f=gt_f,
            gt_g=gt_g,
        )
    )
    try:
        return _datasets.ingest_bundle(
            dataset_id=dataset_id,
            files=batch,
            description=description,
            version=version,
            create_if_missing=True,
            require_drawings=True,
            allow_existing=False,
        )
    except FileExistsError as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/datasets/{dataset_id}/bundle")
async def api_add_dataset_bundle(
    dataset_id: str,
    drawings: Optional[List[UploadFile]] = File(None),
    gt_a: Optional[List[UploadFile]] = File(None),
    gt_b: Optional[List[UploadFile]] = File(None),
    gt_ocr_det: Optional[List[UploadFile]] = File(None),
    gt_c: Optional[List[UploadFile]] = File(None),
    gt_d: Optional[List[UploadFile]] = File(None),
    gt_e: Optional[List[UploadFile]] = File(None),
    gt_ann_parse: Optional[List[UploadFile]] = File(None),
    gt_f: Optional[List[UploadFile]] = File(None),
    gt_g: Optional[List[UploadFile]] = File(None),
    files: Optional[List[UploadFile]] = File(None),
) -> Dict[str, Any]:
    """向已有数据集追加图纸与真值（同一套命名约定）。"""
    batch: List[tuple] = []
    batch.extend(await _read_upload_list(drawings))
    batch.extend(await _read_upload_list(files))
    batch.extend(
        await _collect_gt_slot_files(
            gt_a=gt_a,
            gt_b=gt_b,
            gt_ocr_det=gt_ocr_det,
            gt_c=gt_c,
            gt_d=gt_d,
            gt_e=gt_e,
            gt_ann_parse=gt_ann_parse,
            gt_f=gt_f,
            gt_g=gt_g,
        )
    )
    try:
        return _datasets.ingest_bundle(
            dataset_id=dataset_id,
            files=batch,
            create_if_missing=False,
            require_drawings=False,
            allow_existing=True,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/datasets/{dataset_id}/replace-gt")
async def api_replace_dataset_gt(
    dataset_id: str,
    gt_a: Optional[List[UploadFile]] = File(None),
    gt_b: Optional[List[UploadFile]] = File(None),
    gt_ocr_det: Optional[List[UploadFile]] = File(None),
    gt_c: Optional[List[UploadFile]] = File(None),
    gt_d: Optional[List[UploadFile]] = File(None),
    gt_e: Optional[List[UploadFile]] = File(None),
    gt_ann_parse: Optional[List[UploadFile]] = File(None),
    gt_f: Optional[List[UploadFile]] = File(None),
    gt_g: Optional[List[UploadFile]] = File(None),
    files: Optional[List[UploadFile]] = File(None),
) -> Dict[str, Any]:
    """用同名（同 stem）真值覆盖已有 GT；不新增图纸。替换 GT-A 时按框 IoU 迁移 table_tags。"""
    batch: List[tuple] = []
    batch.extend(await _read_upload_list(files))
    batch.extend(
        await _collect_gt_slot_files(
            gt_a=gt_a,
            gt_b=gt_b,
            gt_ocr_det=gt_ocr_det,
            gt_c=gt_c,
            gt_d=gt_d,
            gt_e=gt_e,
            gt_ann_parse=gt_ann_parse,
            gt_f=gt_f,
            gt_g=gt_g,
        )
    )
    try:
        return _datasets.ingest_bundle(
            dataset_id=dataset_id,
            files=batch,
            create_if_missing=False,
            require_drawings=False,
            allow_existing=True,
            ignore_drawings=True,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/datasets/{dataset_id}")
def api_get_dataset(dataset_id: str) -> Dict[str, Any]:
    try:
        return _datasets.get_dataset(dataset_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.patch("/api/datasets/{dataset_id}")
def api_update_dataset(dataset_id: str, req: UpdateDatasetRequest) -> Dict[str, Any]:
    """更新数据集展示名称与描述。"""
    if req.name is None and req.description is None:
        raise HTTPException(400, "请至少提供 name 或 description")
    try:
        return _datasets.update_dataset(
            dataset_id,
            name=req.name,
            description=req.description,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/datasets/{dataset_id}/coverage")
def api_dataset_coverage(dataset_id: str) -> Dict[str, Any]:
    try:
        return _datasets.get_coverage(dataset_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/datasets/{dataset_id}/parse-cache")
def api_dataset_parse_cache(
    dataset_id: str,
    source_run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """同数据集历史 Run 的文本/标注解析缓存探测（供创建 Run 复用提示）。

    ``source_run_id`` 可选：钉死解析来源；响应里 ``parse_sources`` 列出可选 Run。
    """
    try:
        pin = str(source_run_id).strip() if source_run_id else None
        return _runs.resolve_dataset_parse_cache(
            dataset_id,
            source_run_id=pin or None,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


@app.get("/api/datasets/{dataset_id}/gt-queue")
def api_gt_queue(dataset_id: str, run_id: str = "") -> List[Dict[str, Any]]:
    try:
        return _datasets.pending_gt_queue(dataset_id, run_id or None)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.delete("/api/datasets/{dataset_id}")
def api_delete_dataset(dataset_id: str) -> Dict[str, str]:
    try:
        _datasets.delete_dataset(dataset_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    return {"status": "ok"}


@app.delete("/api/datasets/{dataset_id}/drawings/{drawing_id}")
def api_delete_drawing(
    dataset_id: str,
    drawing_id: str,
    cascade: bool = True,
) -> Dict[str, Any]:
    """删除数据集中的一张图纸。

    cascade=True（默认）：同步抹除该数据集下各实验 Run 与单节点校验中的同名图纸产物；
    链路溯源依赖 Run 目录，抹除后该图不再出现在对应 Run/校验详情中。
    """
    try:
        _datasets.delete_drawing(dataset_id, drawing_id)
        purged: Dict[str, Any] = {"dataset": True, "runs": [], "node_checks": []}
        if cascade:
            purged["runs"] = _runs.purge_drawing(dataset_id, drawing_id)
            purged["node_checks"] = _node_checks.purge_drawing(dataset_id, drawing_id)
        return {"status": "ok", "drawing_id": drawing_id, "cascade": cascade, "purged": purged}
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.delete("/api/datasets/{dataset_id}/drawings/{drawing_id}/gt/{gt_key}")
def api_delete_gt(dataset_id: str, drawing_id: str, gt_key: str) -> Dict[str, str]:
    try:
        _datasets.delete_gt(dataset_id, drawing_id, gt_key)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"status": "ok"}


@app.post("/api/datasets/{dataset_id}/upload")
async def api_upload_dataset_files(
    dataset_id: str,
    files: List[UploadFile] = File(...),
) -> Dict[str, Any]:
    """兼容：仅追加图纸；推荐 /bundle。"""
    batch = await _read_upload_list(files)
    try:
        return _datasets.ingest_bundle(
            dataset_id=dataset_id,
            files=batch,
            create_if_missing=False,
            require_drawings=False,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/datasets/{dataset_id}/drawings/{drawing_id}/labelme")
async def api_import_labelme(
    dataset_id: str,
    drawing_id: str,
    kind: str = Form("A"),
    file: UploadFile = File(...),
) -> Dict[str, Any]:
    """导入 LabelMe JSON 为 GT-A（layout）或 GT-B（annotations）。"""
    k = (kind or "A").upper()
    if k not in {"A", "B"}:
        raise HTTPException(400, "kind 须为 A 或 B")
    content = await file.read()
    root = _settings["datasets_dir"] / dataset_id
    if not root.is_dir():
        raise HTTPException(404, dataset_id)
    try:
        return import_labelme(root, drawing_id, content, kind=k)  # type: ignore[arg-type]
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


# ─── Model / Provider（只读；切换请改 shared.local.yaml 后重启）────────

@app.get("/api/model/config")
def api_model_config() -> Dict[str, Any]:
    """当前生效平台/模型 + 可选预设列表（供创建 Run 页展示）。"""
    try:
        return {
            "effective": snapshot_effective(),
            "providers": list_providers(),
        }
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


# ─── Runs ─────────────────────────────────────────────────

@app.get("/api/node-checks")
def api_list_node_checks() -> List[Dict[str, Any]]:
    return _node_checks.list_checks()


@app.post("/api/node-checks")
def api_create_node_check(req: CreateNodeCheckRequest) -> Dict[str, Any]:
    kind = str(req.kind or "table_tags").strip().lower()
    if kind not in ("table_tags", "text_fields"):
        raise HTTPException(400, "仅支持 kind=table_tags | text_fields")
    try:
        if kind == "text_fields":
            man = _node_checks.create_text_fields_check(
                source_run_id=req.source_run_id,
                drawing_ids=req.drawing_ids,
                crop_source=str(req.crop_source or "gt_a"),
            )
        else:
            man = _node_checks.create_table_tags_check(
                source_run_id=req.source_run_id,
                drawing_ids=req.drawing_ids,
                crop_source=str(req.crop_source or "gt_a"),
            )
        # 允许多条同数据集校验并存；展示名冲突时已自动追加 -2/-3（不再自动删旧任务）
        return man
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


@app.post("/api/node-checks/prune-history")
def api_prune_node_check_history() -> Dict[str, Any]:
    """手动裁剪（慎用）：每个数据集只保留最新打标 + 最新结构化各一条。

    创建校验时不再自动执行；仅在明确需要清理历史时调用。
    """
    try:
        return _node_checks.prune_history_keep_latest(kinds=("table_tags", "text_fields"))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


def _resolve_node_check_ref(ref: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """解析 snap:<id> / check:<id> → (summary, meta)。"""
    raw = str(ref or "").strip()
    if raw.startswith("snap:"):
        snap_id = raw[5:].strip()
        doc = _nc_snapshots.get(snap_id, with_summary=True)
        summary = doc.get("summary") or {}
        meta = {
            "kind": "snap",
            "id": snap_id,
            "label": doc.get("label") or snap_id,
            "dataset_id": doc.get("dataset_id"),
            "source_run_id": doc.get("source_run_id"),
            "source_check_id": doc.get("source_check_id"),
        }
        return summary, meta
    if raw.startswith("check:"):
        check_id = raw[6:].strip()
    else:
        check_id = raw
    detail = _node_checks.get_check(check_id)
    summary = detail.get("summary") or {}
    if not summary:
        raise ValueError(f"校验尚无汇总：{check_id}")
    meta = {
        "kind": "check",
        "id": check_id,
        "label": detail.get("source_run_name") or check_id,
        "dataset_id": detail.get("dataset_id"),
        "source_run_id": detail.get("source_run_id"),
        "source_check_id": check_id,
    }
    return summary, meta


@app.get("/api/node-checks/snapshots")
def api_list_node_check_snapshots(dataset_id: str = "", limit: int = 80) -> Dict[str, Any]:
    items = _nc_snapshots.list_snapshots(dataset_id=dataset_id or "", limit=limit)
    return {"items": items, "total": len(items)}


@app.post("/api/node-checks/snapshots")
def api_create_node_check_snapshot(req: CreateNodeCheckSnapshotRequest) -> Dict[str, Any]:
    try:
        detail = _node_checks.get_check(req.check_id)
        st = str(detail.get("status") or "").upper()
        if st in ("RUNNING", "PENDING"):
            raise ValueError("校验进行中，完成后才能打镜像")
        summary = detail.get("summary") or {}
        meta = _nc_snapshots.create(
            summary=summary,
            label=req.label,
            note=req.note or "",
            source_check_id=req.check_id,
            source_run_id=str(detail.get("source_run_id") or ""),
            source_run_name=str(detail.get("source_run_name") or ""),
            dataset_id=str(detail.get("dataset_id") or ""),
            duration_sec=detail.get("duration_sec"),
        )
        return {"ok": True, "snapshot": meta}
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/node-checks/snapshots/{snap_id}")
def api_get_node_check_snapshot(snap_id: str, with_summary: bool = False) -> Dict[str, Any]:
    try:
        return _nc_snapshots.get(snap_id, with_summary=with_summary)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.patch("/api/node-checks/snapshots/{snap_id}")
def api_update_node_check_snapshot(
    snap_id: str, req: UpdateNodeCheckSnapshotRequest
) -> Dict[str, Any]:
    try:
        meta = _nc_snapshots.update_meta(snap_id, label=req.label, note=req.note)
        return {"ok": True, "snapshot": meta}
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/node-checks/snapshots/{snap_id}")
def api_delete_node_check_snapshot(snap_id: str) -> Dict[str, Any]:
    try:
        _nc_snapshots.delete(snap_id)
        return {"ok": True}
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.post("/api/node-checks/compare")
def api_compare_node_checks(req: CompareNodeCheckRequest) -> Dict[str, Any]:
    try:
        b_sum, b_meta = _resolve_node_check_ref(req.baseline)
        c_sum, c_meta = _resolve_node_check_ref(req.candidate)
        return diff_node_check_summaries(
            b_sum, c_sum, baseline_meta=b_meta, candidate_meta=c_meta
        )
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/node-checks/{check_id}")
def api_get_node_check(check_id: str) -> Dict[str, Any]:
    try:
        return _node_checks.get_check(check_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@app.patch("/api/node-checks/{check_id}")
def api_rename_node_check(check_id: str, req: RenameNodeCheckRequest) -> Dict[str, Any]:
    try:
        meta = _node_checks.rename_check(check_id, req.display_name)
        return {"ok": True, "check": meta}
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/node-checks/{check_id}/rescore")
def api_rescore_node_check(check_id: str) -> Dict[str, Any]:
    """用最新 GT-T 对已有 pred 重打分（不重跑 VLM）。"""
    try:
        detail = _node_checks.rescore_check(check_id)
        return {"ok": True, "check": detail}
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/node-checks/{check_id}/rerun")
def api_rerun_node_check(check_id: str, req: RerunNodeCheckRequest) -> Dict[str, Any]:
    """按判定类型筛选图纸重跑 VLM/抽取；可另开历史或合并回本条。

    - table_tags：filters=exact|partial|none_correct
    - text_fields：filters=f100|f90|f60|flt60
    - drawing_ids：若给出则只重跑这些图（优先于 filters）
    """
    try:
        man = _node_checks.rerun_from_check(
            check_id,
            filters=req.filters or [],
            destination=str(req.destination or "new"),
            drawing_ids=req.drawing_ids,
        )
        return {"ok": True, "check": man}
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


@app.post("/api/node-checks/{check_id}/force-finalize")
def api_force_finalize_node_check(check_id: str) -> Dict[str, Any]:
    """强制收尾卡住的 RUNNING（按盘上结果重建 summary，不重跑 VLM）。"""
    try:
        detail = _node_checks.force_finalize_check(check_id)
        return {"ok": True, "check": detail}
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/node-checks/{check_id}")
def api_delete_node_check(check_id: str) -> Dict[str, str]:
    try:
        _node_checks.delete_check(check_id)
        return {"status": "ok", "check_id": check_id}
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/node-checks/{check_id}/drawings/{drawing_id}/page-image")
def api_node_check_page_image(check_id: str, drawing_id: str) -> FileResponse:
    try:
        path = _node_checks.drawing_page_image(check_id, drawing_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    return FileResponse(path)


@app.get("/api/node-checks/{check_id}/drawings/{drawing_id}")
def api_get_node_check_drawing(check_id: str, drawing_id: str) -> Dict[str, Any]:
    try:
        return _node_checks.get_drawing(check_id, drawing_id)
    except KeyError as e:
        raise HTTPException(404, str(e)) from e


@app.put("/api/node-checks/{check_id}/drawings/{drawing_id}/gt-e")
def api_save_node_check_gt_e(
    check_id: str,
    drawing_id: str,
    req: SaveNodeCheckGtERequest,
) -> Dict[str, Any]:
    """结构化校验详情：在真值页签局部更新 GT-E（标题栏/附加栏/明细栏/技术要求）并重打本图分。"""
    try:
        return _node_checks.update_drawing_gt_e(
            check_id,
            drawing_id,
            areas=req.areas or {},
            reviewer=req.reviewer,
            notes=req.notes,
        )
    except KeyError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


@app.get("/api/runs")
def api_list_runs() -> List[Dict[str, Any]]:
    return _runs.list_runs()


@app.post("/api/runs")
def api_create_run(req: CreateRunRequest) -> Dict[str, Any]:
    if not req.package_ids:
        raise HTTPException(400, "请至少选择一个规则包")
    try:
        return _runs.create_run(
            dataset_id=req.dataset_id,
            package_ids=req.package_ids,
            package_names=req.package_names or None,
            name=req.name,
            pages_override=req.pages_override,
            parse_tracks=req.parse_tracks,
            reuse_parse=bool(req.reuse_parse),
            parse_source_run_id=(str(req.parse_source_run_id).strip() or None)
            if req.parse_source_run_id
            else None,
            audit_source=str(req.audit_source or "pred"),
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


@app.delete("/api/runs/{run_id}")
def api_delete_run(run_id: str) -> Dict[str, str]:
    try:
        _runs.delete_run(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    return {"status": "ok"}


@app.patch("/api/runs/{run_id}")
def api_rename_run(run_id: str, req: RenameRunRequest) -> Dict[str, Any]:
    """重命名实验 Run 展示名（不改 run_id）。"""
    try:
        meta = _runs.rename_run(run_id, req.name)
        return {"ok": True, "run": meta}
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/runs/{run_id}/rerun")
def api_rerun_run(run_id: str, req: RerunRunRequest = RerunRunRequest()) -> Dict[str, Any]:
    """按原 Run 配置重跑并覆盖原 run_id 产物。

    Body.reuse_parse 默认 true：尽量复用 gateway 解析缓存，仅重新审核。
    """
    try:
        return _runs.rerun_run(
            run_id,
            name=req.name or "",
            reuse_parse=bool(req.reuse_parse),
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


@app.get("/api/runs/{run_id}/gtc-accuracy")
def api_run_gtc_accuracy(run_id: str) -> Dict[str, Any]:
    """Run 全量审核正确率（文本规则级 + 标注实例级）。"""
    try:
        return _runs.run_gtc_accuracy(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/runs/{run_id}/metrics/summary")
def api_run_metrics_summary(run_id: str) -> Dict[str, Any]:
    """Run 级 T/E/C 量化汇总：无 GT 不计入分母，仍出现在按图列表。"""
    try:
        return _runs.run_metrics_summary(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


def _resolve_metrics_ref(ref: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """解析 snap:<id> / run:<id> → (summary, meta)。"""
    raw = str(ref or "").strip()
    if raw.startswith("snap:"):
        snap_id = raw[5:].strip()
        doc = _snapshots.get(snap_id, with_summary=True)
        summary = doc.get("summary") or {}
        meta = {
            "kind": "snap",
            "id": snap_id,
            "label": doc.get("label") or snap_id,
            "dataset_id": doc.get("dataset_id"),
            "audit_source": doc.get("audit_source"),
            "run_id": doc.get("run_id"),
        }
        return summary, meta
    if raw.startswith("run:"):
        run_id = raw[4:].strip()
    else:
        # 兼容裸 run_id
        run_id = raw
    summary = _runs.run_metrics_summary(run_id)
    man = _runs.get_run(run_id)
    meta = {
        "kind": "run",
        "id": run_id,
        "label": man.get("name") or run_id,
        "dataset_id": man.get("dataset_id") or summary.get("dataset_id"),
        "audit_source": man.get("audit_source") or summary.get("audit_source"),
        "run_id": run_id,
    }
    return summary, meta


@app.get("/api/metrics/snapshots")
def api_list_metrics_snapshots(dataset_id: str = "", limit: int = 80) -> Dict[str, Any]:
    items = _snapshots.list_snapshots(dataset_id=dataset_id or "", limit=limit)
    return {"items": items, "total": len(items)}


@app.post("/api/metrics/snapshots")
def api_create_metrics_snapshot(req: CreateMetricsSnapshotRequest) -> Dict[str, Any]:
    try:
        summary = _runs.run_metrics_summary(req.run_id)
        man = _runs.get_run(req.run_id)
        meta = _snapshots.create(
            summary=summary,
            label=req.label,
            note=req.note or "",
            run_id=req.run_id,
            run_name=str(man.get("name") or ""),
            dataset_id=str(man.get("dataset_id") or summary.get("dataset_id") or ""),
            package_ids=list(man.get("package_ids") or []),
            package_names=list(man.get("package_names") or []),
            audit_source=str(man.get("audit_source") or summary.get("audit_source") or "pred"),
        )
        return {"ok": True, "snapshot": meta}
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/metrics/snapshots/{snap_id}")
def api_get_metrics_snapshot(snap_id: str, with_summary: bool = False) -> Dict[str, Any]:
    try:
        return _snapshots.get(snap_id, with_summary=with_summary)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.patch("/api/metrics/snapshots/{snap_id}")
def api_update_metrics_snapshot(snap_id: str, req: UpdateMetricsSnapshotRequest) -> Dict[str, Any]:
    try:
        meta = _snapshots.update_meta(snap_id, label=req.label, note=req.note)
        return {"ok": True, "snapshot": meta}
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/metrics/snapshots/{snap_id}")
def api_delete_metrics_snapshot(snap_id: str) -> Dict[str, Any]:
    try:
        _snapshots.delete(snap_id)
        return {"ok": True}
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.post("/api/metrics/compare")
def api_compare_metrics(req: CompareMetricsRequest) -> Dict[str, Any]:
    try:
        b_sum, b_meta = _resolve_metrics_ref(req.baseline)
        c_sum, c_meta = _resolve_metrics_ref(req.candidate)
        return diff_summaries(
            b_sum,
            c_sum,
            baseline_meta=b_meta,
            candidate_meta=c_meta,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/runs/{run_id}/drawings/{drawing_id}/completeness")
def api_drawing_completeness(
    run_id: str,
    drawing_id: str,
    recompute: bool = False,
) -> Dict[str, Any]:
    """GT-B 宇宙 vs pred 检测对齐 + 规则应送审/应跳过完整性。"""
    try:
        return _runs.gt_completeness(run_id, drawing_id, recompute=recompute)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.post("/api/datasets/{dataset_id}/drawings/{drawing_id}/refresh-instances")
def api_refresh_instances(dataset_id: str, drawing_id: str) -> Dict[str, Any]:
    """根据 GT-B（+ocr_regions）重写 instances.json。"""
    try:
        doc = _datasets.refresh_instances_json(dataset_id, drawing_id)
        if not doc:
            raise HTTPException(400, "无 GT-B annotations.json，无法生成 instances")
        return {"ok": True, "instances": doc}
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/runs/{run_id}/gtc-board")
def api_gtc_board(run_id: str) -> Dict[str, Any]:
    """GT-C 端到端收集板：每张图 × 每条规则的 pred / expected。"""
    try:
        return _runs.gtc_review_board(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: str) -> Dict[str, Any]:
    try:
        return _runs.get_run(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/runs/{run_id}/latency")
def api_run_latency(run_id: str) -> Dict[str, Any]:
    try:
        man = _runs.get_run(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    return man.get("latency") or {}


@app.get("/api/runs/{run_id}/drawings/{drawing_id}/trace")
def api_drawing_trace(run_id: str, drawing_id: str) -> Dict[str, Any]:
    try:
        return _runs.drawing_trace(run_id, drawing_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/runs/{run_id}/drawings/{drawing_id}/assets/{file_path:path}")
def api_trace_asset(run_id: str, drawing_id: str, file_path: str) -> FileResponse:
    """溯源页阶段可视化图片/附件。"""
    try:
        p = _runs.resolve_trace_asset(run_id, drawing_id, file_path)
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    return FileResponse(str(p))


@app.post("/api/runs/{run_id}/drawings/{drawing_id}/gt-c")
def api_accept_gt_c(run_id: str, drawing_id: str, req: AcceptGtCRequest) -> Dict[str, Any]:
    try:
        instances = None
        if req.instances is not None:
            instances = [x.model_dump() if hasattr(x, "model_dump") else x.dict() for x in req.instances]
        return _runs.accept_gt_c(
            run_id,
            drawing_id,
            rule_id=req.rule_id,
            expected_status=req.expected_status,
            notes=req.notes,
            reviewer=req.reviewer,
            use_pred=req.use_pred,
            instances=instances,
            pending_review=bool(req.pending_review),
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except json.JSONDecodeError as e:
        raise HTTPException(500, f"数据集元数据 JSON 损坏（请检查 dataset.json）: {e}") from e


@app.post("/api/runs/{run_id}/drawings/{drawing_id}/gt-structured")
def api_accept_gt_structured(
    run_id: str,
    drawing_id: str,
    req: AcceptGtStructuredRequest,
) -> Dict[str, Any]:
    try:
        return _runs.accept_gt_structured(
            run_id,
            drawing_id,
            kind=req.kind,
            notes=req.notes,
            reviewer=req.reviewer,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.put("/api/datasets/{dataset_id}/drawings/{drawing_id}/gt-g")
def api_save_gt_g_dataset(
    dataset_id: str,
    drawing_id: str,
    req: SaveGtGRequest,
) -> Dict[str, Any]:
    """人工保存 GT-G 细类（instances.attributes + annotation_vlm.json）。"""
    try:
        items = [x.model_dump() if hasattr(x, "model_dump") else x.dict() for x in req.items]
        return _datasets.save_gt_g_subtypes(
            dataset_id,
            drawing_id,
            items,
            reviewer=req.reviewer,
            notes=req.notes,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.put("/api/runs/{run_id}/drawings/{drawing_id}/gt-g")
def api_save_gt_g_run(
    run_id: str,
    drawing_id: str,
    req: SaveGtGRequest,
) -> Dict[str, Any]:
    """溯源页保存 GT-G；默认重算完整性 ExpectedAudited。"""
    try:
        items = [x.model_dump() if hasattr(x, "model_dump") else x.dict() for x in req.items]
        return _runs.save_gt_g_subtypes(
            run_id,
            drawing_id,
            items,
            reviewer=req.reviewer,
            notes=req.notes,
            recompute_align=req.recompute_align,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.put("/api/runs/{run_id}/drawings/{drawing_id}/table-tags")
def api_save_table_tags_run(
    run_id: str,
    drawing_id: str,
    req: SaveTableTagsRequest,
) -> Dict[str, Any]:
    """溯源页保存 table 打标 GT（宇宙=GT-A）。"""
    try:
        items = [x.model_dump() if hasattr(x, "model_dump") else x.dict() for x in req.items]
        return _runs.save_table_tags(
            run_id,
            drawing_id,
            items,
            reviewer=req.reviewer,
            notes=req.notes,
            recompute_align=req.recompute_align,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.put("/api/runs/{run_id}/drawings/{drawing_id}/gt-e")
def api_save_gt_e_run(
    run_id: str,
    drawing_id: str,
    req: SaveGtERequest,
) -> Dict[str, Any]:
    """溯源页保存 GT-E 四块字段。"""
    try:
        return _runs.save_gt_e(
            run_id,
            drawing_id,
            req.payload,
            reviewer=req.reviewer,
            notes=req.notes,
            recompute_align=req.recompute_align,
        )
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/runs/compare")
def api_compare_runs(req: CompareRunsRequest) -> Dict[str, Any]:
    try:
        return compare_runs(_runs, req.baseline_run_id, req.candidate_run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/runs/{run_id}/report")
def api_report(run_id: str) -> PlainTextResponse:
    try:
        md = _runs.build_report_md(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    root = _settings["runs_dir"] / run_id
    try:
        (root / "report.md").write_text(md, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return PlainTextResponse(md, media_type="text/markdown; charset=utf-8")


@app.get("/api/runs/{run_id}/report/download")
def api_report_download(run_id: str) -> FileResponse:
    root = _settings["runs_dir"] / run_id
    path = root / "report.md"
    if not path.is_file():
        md = _runs.build_report_md(run_id)
        path.write_text(md, encoding="utf-8")
    return FileResponse(path, filename=f"{run_id}_report.md", media_type="text/markdown")


@app.get("/api/runs/{run_id}/export/text.zip")
def api_export_text_zip(run_id: str) -> Response:
    """导出整 Run 文本区推理包：每图子目录含 text_parse.json + text_rules_gt.json。"""
    try:
        data, filename, _summary = _runs.export_text_bundle_zip(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/runs/{run_id}/export/annotation.zip")
def api_export_annotation_zip(run_id: str) -> Dict[str, Any]:
    """标注信息推理导出（占位）：前端可先接线，后端尚未实现。"""
    _ = run_id
    raise HTTPException(
        501,
        "标注信息推理导出尚未实现；请先使用文本区导出 /api/runs/{run_id}/export/text.zip",
    )

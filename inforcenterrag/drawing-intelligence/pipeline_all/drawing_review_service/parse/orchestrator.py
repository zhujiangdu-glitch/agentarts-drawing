"""解析层：文本区域 + 标注信息 → UnifiedDrawingModel。

后续 text-extract / annotation-extract 独立服务后，本模块保留编排与合并逻辑。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import uuid4

from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.models.schemas import (
    AnnotationRecord,
    TextAreaData,
    UnifiedDrawingModel,
)
from drawing_review_service.parse.annotation_source import resolve_annotation_display_source
from drawing_review_service.parse.dimension_client import DimensionServiceClient, DimensionServiceError
from drawing_review_service.parse.image_utils import save_bbox_crop

logger = logging.getLogger(__name__)

_PIPELINE_ALL = Path(__file__).resolve().parents[2]


def _resolve_text_coord_dir() -> Path:
    """gateway fallback 用的文本四块资产目录（assets 优先，旧路径兼容）。"""
    for cand in (
        _PIPELINE_ALL / "text_extract_service" / "assets",
        _PIPELINE_ALL / "text_coord",
        _PIPELINE_ALL / "vlm提取文本区域坐标",
    ):
        if (cand / "003_layout_ocr_vlm_pipeline.py").is_file() or (cand / "fonts").is_dir():
            return cand.resolve()
    return (_PIPELINE_ALL / "text_extract_service" / "assets").resolve()


_TEXT_COORD_DIR = _resolve_text_coord_dir()
_TEXT_COORD_SCRIPT = _TEXT_COORD_DIR / "003_layout_ocr_vlm_pipeline.py"


def _default_layout_weights(review_cfg: Optional[Any] = None) -> Optional[Path]:
    """版面权重可选路径。应用仓已瘦身，通常为 None（走 AI 模型服务）。"""
    from pipeline_shared.model_registry import try_resolve_model_weights

    mid = "layout_rtdetr"
    ver: Optional[str] = None
    if review_cfg is not None:
        raw = getattr(review_cfg, "raw", None) or {}
        parse_cfg: Dict[str, Any] = {}
        if isinstance(raw, dict):
            parse_cfg = dict(raw.get("parse") or {})
        for key in ("layout_model_id", "layout_model_version"):
            if key not in parse_cfg and hasattr(review_cfg, key):
                val = getattr(review_cfg, key)
                if val:
                    parse_cfg[key] = val
        mid = str(parse_cfg.get("layout_model_id") or parse_cfg.get("model_id") or mid).strip() or mid
        ver_raw = str(parse_cfg.get("layout_model_version") or parse_cfg.get("model_version") or "").strip()
        ver = ver_raw or None
    return try_resolve_model_weights(mid, version=ver)


def _parse_text_regions(
    image_path: str,
    output_dir: Path,
    *,
    api_base: str,
    model: str,
    token: str,
    review_cfg: Optional[Any] = None,
    job_id: Optional[str] = None,
    job_label: Optional[str] = None,
    pipeline_script: Optional[Path] = None,
    layout_weights: Optional[Path] = None,
    raster_dpi: int = 150,
) -> Tuple[TextAreaData, Dict[str, str]]:
    """解析图纸文本区域（标题栏/明细栏/变更栏/技术要求等）。

    优先调用独立文本抽取服务；未启用时回退到本地版面→OCR→结构化管线。

    Args:
        image_path: 图纸影像路径。
        output_dir: 中间产物输出目录。
        api_base: VLM/LLM 服务地址（本地回退路径使用）。
        model: 模型名称。
        token: 调用凭证。
        review_cfg: 审核/解析服务配置；可开关 text-extract。
        job_id: 任务 ID，用于日志关联。
        job_label: 任务可读标签。
        pipeline_script: 本地管线脚本路径，默认使用内置资产。
        layout_weights: 版面检测权重路径。
        raster_dpi: 光栅化 DPI。

    Returns:
        (文本区域结构化数据, 产物路径字典)。
    """
    # 路径 A：已启用 text-extract 服务则走 HTTP，与网关部署一致
    if review_cfg is not None and getattr(review_cfg, "text_extract_enabled", False):
        from drawing_review_service.parse.text_extract_client import call_text_extract_service

        text_areas, artifacts, _warnings = call_text_extract_service(
            review_cfg,
            image_path,
            output_dir,
            job_id=job_id or "",
            job_label=job_label or Path(image_path).name,
            raster_dpi=getattr(review_cfg, "text_raster_dpi", raster_dpi) or raster_dpi,
        )
        return text_areas, artifacts

    # 路径 B：本地版面-OCR-VLM 回退
    from drawing_review_service.parse.text_coord import run_text_coord_parse

    script = pipeline_script or _TEXT_COORD_SCRIPT
    weights = layout_weights or _default_layout_weights(review_cfg)
    return run_text_coord_parse(
        image_path,
        output_dir,
        pipeline_script=script,
        layout_weights=weights,
        llm_api_base=api_base,
        llm_model=model,
        llm_token=token,
        raster_dpi=raster_dpi,
        vlm_retry=getattr(review_cfg, "vlm_retry", None) if review_cfg else None,
        vlm_api_tokens=getattr(review_cfg, "vlm_api_tokens", None) if review_cfg else None,
    )


def _bbox_key(xy: List[float]) -> Tuple[float, float, float, float]:
    """将包围盒坐标四舍五入为可哈希键，用于去重。

    Args:
        xy: 至少含 4 个数值的 [x1, y1, x2, y2]。

    Returns:
        四元组键。
    """
    return tuple(round(float(v), 1) for v in xy[:4])


def _row_bbox(row: Dict[str, Any]) -> List[float]:
    """从标注导出行提取包围盒坐标。

    Args:
        row: dimension 服务导出的单行字典。

    Returns:
        [x1, y1, x2, y2]；无法解析时返回空列表。
    """
    xy = row.get("xyxy")
    if isinstance(xy, (list, tuple)) and len(xy) >= 4:
        return [float(v) for v in xy[:4]]
    # 兼容 detection_box 逗号分隔字符串
    parts = str(row.get("detection_box") or "").split(",")
    if len(parts) >= 4:
        return [float(parts[i]) for i in range(4)]
    return []


def _filter_attribute_ids(raw: Any) -> List[str]:
    """过滤标注属性 ID，去掉空值与 unclassified。

    Args:
        raw: 原始属性 ID 可迭代对象。

    Returns:
        清洗后的属性 ID 列表。
    """
    ids = [str(x) for x in (raw or []) if str(x)]
    return [x for x in ids if x != "unclassified"]


def _parse_row_vlm_json(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """安全解析导出行上的 VLM JSON 字段。

    Args:
        row: 含 ``vlm_json`` 字符串的导出行。

    Returns:
        解析成功返回字典，否则 None。
    """
    raw_json = str(row.get("vlm_json") or "").strip()
    if not raw_json.startswith("{"):
        return None
    try:
        return json.loads(raw_json)
    except json.JSONDecodeError:
        return None


def _infer_class_name(row: Dict[str, Any]) -> str:
    """推断标注类别名称。

    优先使用行内 ``class_name``；若缺失且来源为 YOLO，则尝试从 VLM JSON 的 type 字段补全。

    Args:
        row: dimension 导出行。

    Returns:
        类别名字符串；无法推断时返回空串。
    """
    cls = str(row.get("class_name") or "").strip()
    if cls:
        return cls
    # 非 YOLO 行不从 VLM 猜测类别，避免误标
    if str(row.get("source") or "").upper() != "YOLO":
        return ""
    vlm = _parse_row_vlm_json(row)
    if isinstance(vlm, dict) and vlm.get("type"):
        return str(vlm["type"])
    return ""


def _row_is_skipped(row: Dict[str, Any]) -> bool:
    """判断导出行是否应跳过（已被过滤或打上丢弃标签）。

    Args:
        row: dimension 导出行。

    Returns:
        True 表示本行不进入 AnnotationRecord。
    """
    if row.get("artifact_filtered"):
        return True
    tag = str(row.get("artifact_tag") or "").strip()
    return bool(tag)


def build_annotations_from_rows(
    export_rows: List[Dict[str, Any]],
    *,
    image_path: str,
    crop_out_dir: Path,
) -> List[AnnotationRecord]:
    """将 dimension 服务返回的 rows 转为 AnnotationRecord 列表。

    按来源（YOLO / OCR / CAD）去重与过滤，裁切局部图并规范化展示字段。

    Args:
        export_rows: 标注导出行列表。
        image_path: 用于裁切的图纸影像路径。
        crop_out_dir: 裁切图输出根目录。

    Returns:
        规范化后的 AnnotationRecord 列表。
    """
    records: List[AnnotationRecord] = []
    yolo_bbox_keys: set[Tuple[float, float, float, float]] = set()
    seq = 0
    crop_dir = crop_out_dir / "crops"
    ocr_crop_dir = crop_out_dir / "ocr_crops"
    crop_dir.mkdir(parents=True, exist_ok=True)
    ocr_crop_dir.mkdir(parents=True, exist_ok=True)

    # 按导出行序号稳定遍历，保证 ann_id 可复现
    sorted_rows = sorted(export_rows, key=lambda r: int(r.get("index") or 0))
    for row in sorted_rows:
        if _row_is_skipped(row):
            continue
        bbox = _row_bbox(row)
        if len(bbox) < 4:
            continue
        key = _bbox_key(bbox)
        src = str(row.get("source") or "").upper()
        if src not in ("YOLO", "OCR", "CAD"):
            continue

        attr_ids = _filter_attribute_ids(row.get("dimension_attribute_ids"))
        # OCR 行：若与 YOLO 同框或无属性则跳过，避免重复
        if src == "OCR":
            if key in yolo_bbox_keys or not attr_ids:
                continue
        elif src == "CAD":
            if not attr_ids and not str(row.get("vlm_json") or "").strip().startswith("{"):
                continue
            yolo_bbox_keys.add(key)
        else:
            yolo_bbox_keys.add(key)

        class_name = _infer_class_name(row)
        if src == "CAD" and not class_name:
            class_name = str(row.get("class_name") or row.get("cad_type") or "").strip()
        seq += 1
        ann_id = f"ann_{seq:05d}"
        crop_subdir = ocr_crop_dir if src == "OCR" else crop_dir
        crop_path = save_bbox_crop(image_path, bbox, crop_subdir / f"{ann_id}.png")

        vlm_json = _parse_row_vlm_json(row) if src in ("YOLO", "CAD") or row.get("vlm_json") else None
        confidence = float(row.get("confidence") or 0)
        vlm_summary = str(row.get("summary") or "")

        display_source = resolve_annotation_display_source(
            row_src=src,
            attribute_ids=attr_ids,
            class_name=class_name,
            crop_path=str(crop_path or ""),
        )

        records.append(
            AnnotationRecord(
                annotation_id=ann_id,
                source=display_source,  # type: ignore[arg-type]
                class_name=class_name if src in ("YOLO", "CAD") else "",
                bbox=bbox,
                region=str(row.get("region") or ""),
                content=str(row.get("content") or ""),
                crop_path=crop_path,
                vlm_json=vlm_json,
                confidence=confidence,
                vlm_summary=vlm_summary,
                attribute_ids=attr_ids,
                attributes_zh=str(row.get("dimension_attributes_zh") or ""),
            )
        )

    return records


# 兼容旧测试引用
_build_annotations = build_annotations_from_rows


def _parse_annotations(
    image_path: str,
    output_dir: Path,
    dimension_client: DimensionServiceClient,
    *,
    job_id: Optional[str] = None,
    job_label: Optional[str] = None,
    media_type: str = "image",
    source_path: str = "",
    prt_model_path: str = "",
    prt_model_paths: Optional[List[str]] = None,
    page_1based: int = 1,
    review_cfg: Optional[Any] = None,
) -> Tuple[List[AnnotationRecord], Dict[str, str]]:
    """按媒体类型分发并执行标注信息解析。

    Args:
        image_path: 影像或派生图路径。
        output_dir: 工作目录。
        dimension_client: 尺寸/标注服务客户端。
        job_id: 任务 ID。
        job_label: 任务标签。
        media_type: ``image`` / ``dwg`` / ``prt``。
        source_path: CAD 源路径（DWG/PRT 优先使用）。
        prt_model_path: PRT 主模型路径。
        prt_model_paths: PRT 关联模型路径列表。
        page_1based: 页码（从 1 起）。
        review_cfg: 服务配置。

    Returns:
        (标注记录列表, 产物路径字典)。
    """
    dim_out = output_dir / "annotations"
    dim_out.mkdir(parents=True, exist_ok=True)

    # DWG：走 CAD 源 + 标注消费专用链路
    if media_type == "dwg":
        from drawing_review_service.parse.dwg_annotation import parse_dwg_annotations

        dwg_src = source_path or image_path
        annotations, artifacts, _parse_image_path = parse_dwg_annotations(
            dwg_path=dwg_src,
            work_dir=output_dir,
            dimension_client=dimension_client,
            review_cfg=review_cfg,
            page_1based=page_1based,
            job_id=job_id or "",
            job_label=job_label or "",
        )
        artifacts.setdefault("source_image_path", dwg_src)
        return annotations, artifacts

    # PRT：携带模型路径以支持派生件
    if media_type == "prt":
        from drawing_review_service.parse.prt_annotation import parse_prt_annotations

        prt_src = source_path or image_path
        annotations, artifacts, _parse_image_path = parse_prt_annotations(
            prt_path=prt_src,
            work_dir=output_dir,
            dimension_client=dimension_client,
            review_cfg=review_cfg,
            prt_model_path=prt_model_path,
            prt_model_paths=prt_model_paths,
            page_1based=page_1based,
            job_id=job_id or "",
            job_label=job_label or "",
        )
        artifacts.setdefault("source_image_path", prt_src)
        return annotations, artifacts

    # PDF/图像：上传至 dimension 服务识别
    if not dimension_client.health():
        logger.warning("dimension 服务 health 检查未通过，仍尝试识别")

    try:
        # 优先 /v1/jobs（ARQ）；同机共享盘路径 + 轮询，与 text-extract 对齐
        doc = dimension_client.extract_by_upload(
            image_path,
            output_dir=dim_out,
            job_id=job_id or "",
            job_label=job_label or "",
        )
    except DimensionServiceError:
        raise
    except Exception as e:
        raise DimensionServiceError(f"尺寸识别请求失败: {e}") from e

    pages = doc.get("pages") or []
    page = pages[0] if pages else {}
    rows = [dict(r) for r in (page.get("rows") or []) if isinstance(r, dict)]
    annotations = build_annotations_from_rows(
        rows,
        image_path=image_path,
        crop_out_dir=dim_out,
    )

    artifacts: Dict[str, str] = {
        "annotation_output_dir": str(dim_out),
        "dimension_source_path": str(doc.get("source_path") or ""),
        "dimension_source_type": str(doc.get("source_type") or ""),
        **DimensionServiceClient.page_artifact_meta(doc),
    }
    elapsed = doc.get("elapsed_sec")
    if elapsed is not None:
        artifacts["dimension_elapsed_sec"] = str(elapsed)
    return annotations, artifacts


def parse_text_only(
    image_path: str,
    work_dir: Path,
    *,
    llm_api_base: str,
    llm_model: str,
    llm_token: str,
    review_cfg: Optional[Any] = None,
    job_id: Optional[str] = None,
    job_label: Optional[str] = None,
    media_type: str = "image",
    source_path: str = "",
    prt_model_path: str = "",
    prt_model_paths: Optional[List[str]] = None,
    page_1based: int = 1,
) -> Tuple[TextAreaData, Dict[str, str]]:
    """仅执行文本区域解析（不跑标注轨）。

    按 ``media_type`` 分发到 PDF/图像、DWG 或 PRT 文本抽取实现。

    Args:
        image_path: 影像路径（PDF 光栅页或派生图）。
        work_dir: 工作目录。
        llm_api_base: VLM/LLM 地址。
        llm_model: 模型名。
        llm_token: 调用凭证。
        review_cfg: 服务配置。
        job_id: 任务 ID。
        job_label: 任务标签。
        media_type: ``image`` / ``dwg`` / ``prt``。
        source_path: CAD 源文件路径。
        prt_model_path: PRT 主模型路径。
        prt_model_paths: PRT 关联模型路径。
        page_1based: 页码（从 1 起）。

    Returns:
        (文本区域数据, 中间产物路径字典)。
    """
    if media_type == "dwg":
        from drawing_review_service.parse.dwg_text import parse_dwg_text

        dwg_src = source_path or image_path
        text_areas, artifacts, _img = parse_dwg_text(
            dwg_path=dwg_src,
            work_dir=work_dir,
            review_cfg=review_cfg,
            page_1based=page_1based,
            job_id=job_id or "",
            job_label=job_label or "",
        )
        return text_areas, artifacts

    if media_type == "prt":
        from drawing_review_service.parse.prt_text import parse_prt_text

        prt_src = source_path or image_path
        text_areas, artifacts, _img = parse_prt_text(
            prt_path=prt_src,
            work_dir=work_dir,
            review_cfg=review_cfg,
            prt_model_path=prt_model_path,
            prt_model_paths=prt_model_paths,
            page_1based=page_1based,
            job_id=job_id or "",
            job_label=job_label or "",
        )
        return text_areas, artifacts

    # 默认按 PDF/图像文本轨处理
    if not llm_token and not (review_cfg and getattr(review_cfg, "text_extract_enabled", False)):
        raise ValueError("文本区域解析需要 LLM/VLM API Token")
    dpi = getattr(review_cfg, "text_raster_dpi", 150) if review_cfg else 150
    return _parse_text_regions(
        image_path,
        work_dir,
        api_base=llm_api_base,
        model=llm_model,
        token=llm_token,
        review_cfg=review_cfg,
        job_id=job_id,
        job_label=job_label,
        raster_dpi=dpi,
    )


def parse_annotations_only(
    image_path: str,
    work_dir: Path,
    *,
    dimension_client: DimensionServiceClient,
    job_id: Optional[str] = None,
    job_label: Optional[str] = None,
    media_type: str = "image",
    source_path: str = "",
    prt_model_path: str = "",
    prt_model_paths: Optional[List[str]] = None,
    page_1based: int = 1,
    review_cfg: Optional[Any] = None,
) -> Tuple[List[AnnotationRecord], Dict[str, str]]:
    """仅执行标注信息解析（不跑文本轨）。

    Args:
        image_path: 影像路径。
        work_dir: 工作目录。
        dimension_client: 标注服务客户端。
        job_id: 任务 ID。
        job_label: 任务标签。
        media_type: ``image`` / ``dwg`` / ``prt``。
        source_path: CAD 源路径。
        prt_model_path: PRT 主模型路径。
        prt_model_paths: PRT 关联模型路径。
        page_1based: 页码（从 1 起）。
        review_cfg: 服务配置。

    Returns:
        (标注记录列表, 产物路径字典)。
    """
    return _parse_annotations(
        image_path,
        work_dir,
        dimension_client,
        job_id=job_id,
        job_label=job_label,
        media_type=media_type,
        source_path=source_path,
        prt_model_path=prt_model_path,
        prt_model_paths=prt_model_paths,
        page_1based=page_1based,
        review_cfg=review_cfg,
    )


def parse_drawing(
    image_path: str,
    work_dir: Path,
    *,
    dimension_client: DimensionServiceClient,
    llm_api_base: str,
    llm_model: str,
    llm_token: str,
    skip_text: bool = False,
    skip_annotations: bool = False,
    job_id: Optional[str] = None,
    job_label: Optional[str] = None,
    review_cfg: Optional[Any] = None,
    media_type: str = "image",
    source_path: str = "",
    prt_model_path: str = "",
    prt_model_paths: Optional[List[str]] = None,
    page_1based: int = 1,
) -> UnifiedDrawingModel:
    """对单张图纸执行双路解析并归一化为 UnifiedDrawingModel。

    文本轨与标注轨互不依赖：两轨均需要时并行提交，缩短 wall-clock。

    Args:
        image_path: 图纸影像路径。
        work_dir: 工作目录。
        dimension_client: 标注服务客户端。
        llm_api_base: VLM/LLM 地址。
        llm_model: 模型名。
        llm_token: 调用凭证。
        skip_text: 为 True 时跳过文本轨。
        skip_annotations: 为 True 时跳过标注轨。
        job_id: 任务 ID。
        job_label: 任务标签。
        review_cfg: 服务配置。
        media_type: ``image`` / ``dwg`` / ``prt``。
        source_path: CAD 源路径。
        prt_model_path: PRT 主模型路径。
        prt_model_paths: PRT 关联模型路径。
        page_1based: 页码（从 1 起）。

    Returns:
        合并后的统一图纸模型。
    """
    from concurrent.futures import ThreadPoolExecutor

    log = job_logger(__name__, job_id=job_id, job_label=job_label, stage="parse")
    image_path = str(Path(image_path).expanduser().resolve())
    work_dir.mkdir(parents=True, exist_ok=True)

    text_areas = TextAreaData()
    annotations: List[AnnotationRecord] = []
    artifacts: Dict[str, str] = {"image_path": image_path}

    def _run_text() -> tuple:
        use_remote = review_cfg and getattr(review_cfg, "text_extract_enabled", False)
        if media_type in ("dwg", "prt"):
            if not use_remote:
                raise ValueError(
                    f"{media_type.upper()} 文本轨需要 text_extract_service.enabled=true"
                )
            log.info(
                "正在提取 %s 文本四块（%s-text 消费）",
                media_type.upper(),
                media_type,
            )
            return parse_text_only(
                image_path,
                work_dir,
                llm_api_base=llm_api_base,
                llm_model=llm_model,
                llm_token=llm_token,
                review_cfg=review_cfg,
                job_id=job_id,
                job_label=job_label,
                media_type=media_type,
                source_path=source_path,
                prt_model_path=prt_model_path,
                prt_model_paths=prt_model_paths,
                page_1based=page_1based,
            )
        if not llm_token and not use_remote:
            raise ValueError("文本区域解析需要 LLM/VLM API Token（LLM_API_TOKEN 或 VLM_API_TOKEN）")
        log.info("正在提取文本四块（标题栏/明细栏/变更栏/技术要求）")
        dpi = getattr(review_cfg, "text_raster_dpi", 150) if review_cfg else 150
        return _parse_text_regions(
            image_path,
            work_dir,
            api_base=llm_api_base,
            model=llm_model,
            token=llm_token,
            review_cfg=review_cfg,
            job_id=job_id,
            job_label=job_label,
            raster_dpi=dpi,
        )

    def _run_ann() -> tuple:
        log.info("正在提取标注信息（调用 dimension 标注服务）")
        return _parse_annotations(
            image_path,
            work_dir,
            dimension_client,
            job_id=job_id,
            job_label=job_label,
            media_type=media_type,
            source_path=source_path,
            prt_model_path=prt_model_path,
            prt_model_paths=prt_model_paths,
            page_1based=page_1based,
            review_cfg=review_cfg,
        )

    run_text = not skip_text
    run_ann = not skip_annotations

    if run_text and run_ann:
        log.info("双轨并行：文本四块 + 标注信息")
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="parse-track") as pool:
            fut_text = pool.submit(_run_text)
            fut_ann = pool.submit(_run_ann)
            # 先收齐，任一轨失败则整体失败（与原先串行语义一致）
            text_areas, text_art = fut_text.result()
            annotations, ann_art = fut_ann.result()
        artifacts.update(text_art)
        artifacts.update(ann_art)
        # DWG 标注轨常产出 page.png；PRT 文本轨产出 preview PNG；优先可展示栅格图
        for key in ("parse_image_path", "preview_png", "cad_pdf_path", "image_path"):
            cand = str(ann_art.get(key) or text_art.get(key) or "").strip()
            if cand and Path(cand).is_file() and Path(cand).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                image_path = cand
                artifacts["image_path"] = image_path
                artifacts["parse_image_path"] = image_path
                break
        log.info("文本四块提取完成")
        log.info("标注信息提取完成，共 %d 条", len(annotations))
    elif run_text:
        text_areas, text_art = _run_text()
        artifacts.update(text_art)
        for key in ("parse_image_path", "preview_png", "image_path"):
            cand = str(text_art.get(key) or "").strip()
            if cand and Path(cand).is_file() and Path(cand).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                image_path = cand
                artifacts["image_path"] = image_path
                break
        log.info("文本四块提取完成")
    elif run_ann:
        annotations, ann_art = _run_ann()
        artifacts.update(ann_art)
        if ann_art.get("parse_image_path"):
            image_path = str(ann_art["parse_image_path"])
            artifacts["image_path"] = image_path
        log.info("标注信息提取完成，共 %d 条", len(annotations))

    model_path = work_dir / "unified_drawing.json"
    drawing = UnifiedDrawingModel(
        drawing_id=uuid4().hex[:12],
        image_path=image_path,
        text_areas=text_areas,
        annotations=annotations,
        parse_artifacts=artifacts,
    )
    model_path.write_text(json.dumps(drawing.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    artifacts["unified_model"] = str(model_path)
    drawing.parse_artifacts = artifacts
    return drawing

"""配置加载：无全局可变状态。

从 YAML 文件解析 Pipeline 全量配置，构建各能力模块所需的子配置字典。
路径类字段相对于 ``base_dir`` 解析；VLM API Token 优先环境变量，其次 yaml ``vlm.api_token``。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional

try:
    import yaml
except ImportError as e:
    raise ImportError("请安装 PyYAML: pip install pyyaml") from e

# 服务根目录（dimension_service/），用于默认 base_dir 与相对路径解析。
_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_PIPELINE_ALL = _SERVICE_ROOT.parent
_DEFAULT_CONFIG = Path(__file__).resolve().parent / "default.yaml"
_CENTRAL_CONFIG = _PIPELINE_ALL / "config" / "dimension-service.yaml"


def _resolve_config_path(path: str | Path | None) -> Path:
    """显式参数 > DIMENSION_CONFIG / PIPELINE_CONFIG > 中央 config/dimension-service.yaml > 包内 default.yaml。"""
    if path:
        return Path(path).expanduser().resolve()
    for env_key in ("DIMENSION_CONFIG", "PIPELINE_CONFIG"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            return Path(raw).expanduser().resolve()
    if _CENTRAL_CONFIG.is_file():
        return _CENTRAL_CONFIG.resolve()
    return _DEFAULT_CONFIG.resolve()


def _resolve_path(base: Path, p: str) -> str:
    """将相对路径解析为基于 base 的绝对路径字符串。

    Args:
        base: 路径解析基准目录。
        p: 配置中的路径字符串，可为绝对或相对。

    Returns:
        规范化后的绝对路径字符串。
    """
    path = Path(p)
    if path.is_absolute():
        return str(path)
    return str((base / path).resolve())


def _as_frozenset(items) -> FrozenSet[str]:
    """将可迭代类别名转为小写去空格的不可变集合。

    Args:
        items: 类别名列表或元组；None 视为空。

    Returns:
        小写化后的 ``frozenset``，用于 ROI 类别匹配。
    """
    return frozenset(str(x).strip().lower() for x in (items or []))


def _parse_api_tokens(vlm: Dict[str, Any]) -> List[str]:
    """解析 VLM Token：环境变量优先（Compose），否则 yaml ``api_token`` / ``api_tokens``。"""
    for env_key in ("DIMENSION_VLM_API_TOKEN", "VLM_API_TOKEN", "VLM_API_TOKENS", "LLM_API_TOKEN"):
        env_raw = (os.environ.get(env_key) or "").strip()
        if not env_raw:
            continue
        if env_key.endswith("S") and ("," in env_raw or "\n" in env_raw):
            parts = [p.strip() for p in env_raw.replace("\n", ",").split(",") if p.strip()]
            if parts:
                return parts
        return [env_raw]
    raw = vlm.get("api_token")
    if raw is None:
        raw = vlm.get("api_tokens")
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(t).strip() for t in raw if str(t).strip()]
    s = str(raw).strip()
    return [s] if s else []


def _build_vlm_prompts(vlm: Dict[str, Any]) -> tuple[Dict[str, str], str]:
    """组装 VLM 提示词：按类别提示 + 默认提示，并追加 JSON 规则尾注。

    Args:
        vlm: 配置中 vlm 段字典，含 prompts_by_class、prompt_default、json_rule_footer。

    Returns:
        (prompts_by_class, prompt_default) 元组，均已拼接尾注块。
    """
    footer = (vlm.get("json_rule_footer") or "").strip()
    footer_block = f"\n\n{footer}" if footer else ""
    by_class = vlm.get("prompts_by_class") or {}
    prompts = {str(k): (str(v).rstrip() + footer_block) for k, v in by_class.items()}
    default_body = str(vlm.get("prompt_default") or "").rstrip()
    prompt_default = default_body + footer_block
    return prompts, prompt_default


def _build_vlm_class_name_labels(vlm: Dict[str, Any]) -> Dict[str, str]:
    raw = vlm.get("class_name_labels") or {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if str(k).strip()}


def _parse_crop_orient_skip_classes(crop_orient: Dict[str, Any]) -> frozenset[str]:
    raw = crop_orient.get("skip_classes") or []
    if not isinstance(raw, (list, tuple, set)):
        return frozenset()
    return frozenset(str(x).strip() for x in raw if str(x).strip())


def _build_vlm_prompt_reference_images(
    vlm: Dict[str, Any], base_dir: Path
) -> Dict[str, List[Any]]:
    from dimension_service.modules.vlm.prompts import VlmPromptReferenceImage

    raw = vlm.get("prompt_reference_images") or {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, List[VlmPromptReferenceImage]] = {}
    for class_name, items in raw.items():
        key = str(class_name).strip()
        if not key or not isinstance(items, list):
            continue
        refs: List[VlmPromptReferenceImage] = []
        for item in items:
            if isinstance(item, str):
                rel = str(item).strip()
                caption = ""
            elif isinstance(item, dict):
                rel = str(item.get("image") or item.get("path") or "").strip()
                caption = str(item.get("caption") or "").strip()
            else:
                continue
            if not rel:
                continue
            p = Path(rel).expanduser()
            if not p.is_absolute():
                p = (base_dir / p).resolve()
            if not p.is_file():
                raise FileNotFoundError(
                    f"VLM 参考图不存在: {p}（class={key!r}，请检查 prompt_reference_images）"
                )
            refs.append(VlmPromptReferenceImage(path=p, caption=caption))
        if refs:
            out[key] = refs
    return out


def _build_vlm_user_prompt_settings(vlm: Dict[str, Any]) -> tuple[str, str]:
    from dimension_service.modules.vlm.prompts import (
        _DEFAULT_USER_PROMPT_PREFIX,
        _DEFAULT_USER_PROMPT_SEPARATOR,
    )

    prefix = str(vlm.get("user_prompt_prefix") or _DEFAULT_USER_PROMPT_PREFIX).strip()
    sep_raw = vlm.get("user_prompt_separator")
    separator = (
        _DEFAULT_USER_PROMPT_SEPARATOR
        if sep_raw is None
        else str(sep_raw)
    )
    return prefix, separator


@dataclass
class PipelineConfig:
    """Pipeline 全量配置（不可变视图）。

    由 ``load_config`` 从 YAML 解析填充；``raw`` 保留原始字典供子模块按需读取
    未扁平化的嵌套段（如 ocr_postprocess）。

    Attributes:
        元信息:
            config_path: 实际加载的 YAML 文件绝对路径。
            base_dir: 相对路径解析基准目录（权重、数据等）。
            raw: 原始 YAML 字典，repr 中隐藏。

        版面检测 (layout_detection):
            layout_conf: RT-DETR 置信度阈值。
            roi_classes: 需保留的 ROI 类别名集合（小写），其余区域涂白。
            roi_assign_min_cover: 导出时 OCR 行归属版面的最小覆盖率（当前由导出模块使用）。
            region_outside: 无法归属任何版面区域时的默认区域标签。

        结果合并 (merge):
            ocr_filter_overlap_ratio: OCR 行与 VLM 框交集占 OCR 面积超过此比例时过滤。
            yolo_filter_overlap_ratio: OCR 行与 VLM 框交集占 YOLO 面积超过此比例时过滤。

        VLM 推理 (symbol_detection_vlm.vlm):
            vlm_api_base_url: VLM API 服务基址。
            vlm_model_name: 模型名称。
            vlm_api_tokens: API 令牌列表（来自 yaml ``api_token``）。
            vlm_requests_per_token_per_minute: 单个 key 在限流窗口内最多调用次数。
            vlm_rate_limit_window_sec: 单 key 限流窗口（秒）。
            vlm_max_workers: 批量识别最大并发线程数。
            vlm_retry_max: 401/403/429/502/503/504/网络错误时换 key 的最大重试次数。
            vlm_retry_backoff_sec: 重试间隔基数（秒）；固定间隔或指数退避的底数。
            vlm_retry_max_interval_sec: 单次等待上限（秒）。
            vlm_retry_exponential_backoff: true=指数退避；false=固定 interval（与 text-extract 对齐）。
            vlm_timeout_sec: 单次请求超时（秒）。
            vlm_temperature: 采样温度。
            vlm_top_p: nucleus 采样 top_p。
            vlm_max_tokens: 最大生成 token 数。
            vlm_enable_thinking: 是否启用思考链模式（模型支持时）。
            vlm_validate_output_schema: 是否按 output_schema 规整并校验（false 时仅解析 JSON）。
            vlm_prompts_by_class: 按符号类别定制的提示词。
            vlm_prompt_default: 无类别匹配时的默认提示词。
            vlm_user_prompt_prefix: 发给 VLM 的前置提示模板（占位符 class_label、confidence）。
            vlm_user_prompt_separator: 前置提示与类别任务 prompt 之间的分隔符。
            vlm_class_name_labels: YOLO class_name → 前置提示中的中文描述。
            vlm_crop_orient_enabled: 竖长 VLM 裁剪图是否顺时针旋转 90° 后再送模型。
            vlm_crop_orient_tall_ratio_threshold: 触发旋转的高宽比阈值（h > w * threshold）。
            vlm_crop_orient_skip_classes: 不做旋转的 YOLO class_name 集合。
            vlm_prompt_reference_images: 按类别附加的 VLM 参考图（任务文本 → 参考图 → 待测切片）。
            vlm_output_schema: 期望的 JSON 输出 schema（供提示与校验参考）。

        可视化 (visualization):
            viz_index_font_size: 导出排序框可视化上的序号字号。
            viz_sorted_boxes_line_width: 排序框线宽。
            viz_yolo_line_width: YOLO 符号检测框图线宽。
            viz_yolo_font_size: YOLO 符号检测框图标签字号。

        CLI 默认运行参数 (run):
            run_image_path: 单张图片默认输入路径。
            run_image_dir: 批量模式输入目录。
            run_out_dir: 默认输出目录（单张为结果目录，批量为输出根目录）。

        PDF 转图 (pdf):
            pdf_dpi: API 将 PDF 渲染为 PNG 时的 DPI。
    """

    # --- 元信息 ---
    config_path: Path
    base_dir: Path
    raw: Dict[str, Any] = field(repr=False)

    # --- 版面检测 ---
    layout_conf: float = 0.25
    roi_classes: FrozenSet[str] = field(default_factory=frozenset)
    roi_assign_min_cover: float = 0.15
    region_outside: str = "区外"

    # --- 结果合并 ---
    ocr_filter_overlap_ratio: float = 0.8
    yolo_filter_overlap_ratio: float = 0.9

    # --- 尺寸属性分类 ---
    dimension_classify_enabled: bool = True
    dimension_classify_config_dir: str = ""
    # 兼容旧字段名（等同 config_dir）
    dimension_classify_pool_path: str = ""
    dimension_classify_filter_unclassified: bool = True

    # --- VLM 推理 ---
    vlm_api_base_url: str = ""
    vlm_model_name: str = ""
    vlm_api_tokens: List[str] = field(default_factory=list)
    vlm_requests_per_token_per_minute: int = 50
    vlm_rate_limit_window_sec: int = 60
    vlm_max_workers: int = 4
    vlm_retry_max: int = 3
    vlm_retry_backoff_sec: float = 2.0
    vlm_retry_max_interval_sec: float = 60.0
    vlm_retry_exponential_backoff: bool = False
    vlm_timeout_sec: int = 120
    vlm_temperature: float = 0.01
    vlm_top_p: float = 0.01
    vlm_max_tokens: int = 4096
    vlm_enable_thinking: bool = False
    vlm_validate_output_schema: bool = True
    vlm_prompts_by_class: Dict[str, str] = field(default_factory=dict)
    vlm_prompt_default: str = ""
    vlm_user_prompt_prefix: str = ""
    vlm_user_prompt_separator: str = ""
    vlm_class_name_labels: Dict[str, str] = field(default_factory=dict)
    vlm_crop_orient_enabled: bool = True
    vlm_crop_orient_tall_ratio_threshold: float = 1.2
    vlm_crop_orient_skip_classes: frozenset[str] = field(default_factory=frozenset)
    vlm_prompt_reference_images: Dict[str, List[Any]] = field(default_factory=dict)
    vlm_output_schema: Dict[str, Any] = field(default_factory=dict)

    # --- 可视化 ---
    viz_index_font_size: int = 16
    viz_sorted_boxes_line_width: int = 1
    viz_yolo_line_width: int = 2
    viz_yolo_font_size: int = 16

    # --- CLI 默认运行参数 ---
    run_image_path: str = ""
    run_image_dir: str = ""
    run_out_dir: str = ""

    # --- PDF 转图 ---
    pdf_dpi: int = 300


def _deep_merge_dicts(base: Dict[str, Any], overlay: Dict[str, Any]) -> Dict[str, Any]:
    """无 yaml_loader 时的简易深度合并（overlay 覆盖 base）。"""
    out = dict(base)
    for key, val in overlay.items():
        if key in out and isinstance(out[key], dict) and isinstance(val, dict):
            out[key] = _deep_merge_dicts(out[key], val)
        else:
            out[key] = val
    return out


def load_config(path: str | Path | None = None) -> PipelineConfig:
    """从 YAML 文件加载并扁平化为 PipelineConfig。

    配置文件路径优先级：显式参数 > ``DIMENSION_CONFIG`` / ``PIPELINE_CONFIG`` >
    ``pipeline_all/config/dimension-service.yaml`` > 包内 ``default.yaml``。
    支持 ``_include``（经 ``load_yaml_with_includes``）。
    本机 ``vlm.local.yaml`` 与 ``dimension-service.local.yaml`` 在最终结果上再覆盖一次（同 shared.local）。

    Args:
        path: 配置文件路径；为 None 时按上述优先级解析。

    Returns:
        填充完毕的 PipelineConfig 实例。

    Raises:
        FileNotFoundError: 配置文件不存在。
        ImportError: 未安装 PyYAML。
    """
    cfg_path = _resolve_config_path(path)
    if not cfg_path.is_file():
        raise FileNotFoundError(f"未找到配置文件: {cfg_path}")

    try:
        from drawing_review_service.config.yaml_loader import load_yaml_with_includes

        data = load_yaml_with_includes(cfg_path)
    except Exception:
        # 无 gateway 包或 include 失败时回退到单文件
        with open(cfg_path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

    # 与 shared.local 一致：本机 vlm.local.yaml 最后覆盖
    local_vlm = Path(__file__).resolve().parent / "vlm.local.yaml"
    if local_vlm.is_file() and isinstance(data, dict):
        try:
            from drawing_review_service.config.yaml_loader import deep_merge, load_yaml_with_includes

            data = deep_merge(data, load_yaml_with_includes(local_vlm))
        except Exception:
            with open(local_vlm, encoding="utf-8") as f:
                local_data = yaml.safe_load(f) or {}
            if isinstance(local_data, dict):
                data = _deep_merge_dicts(data, local_data)

    # 中央入口 dimension-service.local.yaml 最后覆盖（worker/池大小等，覆盖入口 yaml 同名字段）
    if cfg_path.resolve() == _CENTRAL_CONFIG.resolve():
        local_svc = _PIPELINE_ALL / "config" / "dimension-service.local.yaml"
        if local_svc.is_file() and isinstance(data, dict):
            try:
                from drawing_review_service.config.yaml_loader import deep_merge, load_yaml_with_includes

                data = deep_merge(data, load_yaml_with_includes(local_svc))
            except Exception:
                with open(local_svc, encoding="utf-8") as f:
                    local_data = yaml.safe_load(f) or {}
                if isinstance(local_data, dict):
                    data = _deep_merge_dicts(data, local_data)

    base_dir = Path(data.get("base_dir") or _SERVICE_ROOT).expanduser().resolve()
    layout_det = data.get("layout_detection") or {}
    symbol_task = data.get("symbol_detection_vlm") or {}
    symbol_det = symbol_task.get("detection") or {}
    vlm = symbol_task.get("vlm") or data.get("vlm") or {}
    merge = data.get("merge") or {}
    dim_cls = data.get("dimension_classify") or {}
    viz = data.get("visualization") or {}
    run = data.get("run") or {}
    pdf = data.get("pdf") or {}
    sym_viz = symbol_det.get("visualization") or {}

    prompts, prompt_default = _build_vlm_prompts(vlm)
    user_prefix, user_separator = _build_vlm_user_prompt_settings(vlm)
    class_name_labels = _build_vlm_class_name_labels(vlm)
    crop_orient = vlm.get("crop_orient") or {}
    if not isinstance(crop_orient, dict):
        crop_orient = {}
    prompt_reference_images = _build_vlm_prompt_reference_images(vlm, base_dir)
    schema = vlm.get("output_schema") or {}

    from drawing_review_service.config.openai_endpoint import (
        normalize_openai_base_url,
        resolve_openai_endpoint,
    )

    vlm_ep = resolve_openai_endpoint(
        vlm,
        role="vlm",
        fallback=data.get("llm") or {},
        default_send_thinking=bool(vlm.get("enable_thinking", False)),
    )

    dim_base = (os.environ.get("DIMENSION_VLM_API_BASE_URL") or "").strip()
    dim_model = (os.environ.get("DIMENSION_VLM_MODEL_NAME") or "").strip()
    vlm_base = normalize_openai_base_url(dim_base) if dim_base else vlm_ep.api_base_url
    vlm_model = dim_model or vlm_ep.model_name or str(vlm.get("model_name", ""))

    return PipelineConfig(
        config_path=cfg_path.resolve(),
        base_dir=base_dir,
        raw=data,
        layout_conf=float(layout_det.get("conf", 0.25)),
        roi_classes=_as_frozenset(layout_det.get("roi_classes") or ["drawing"]),
        ocr_filter_overlap_ratio=float(merge.get("ocr_filter_overlap_ratio", 0.8)),
        yolo_filter_overlap_ratio=float(merge.get("yolo_filter_overlap_ratio", 0.9)),
        dimension_classify_enabled=bool(dim_cls.get("enabled", True)),
        dimension_classify_config_dir=_resolve_path(
            base_dir,
            str(
                dim_cls.get("config_dir")
                or dim_cls.get("pool_path")
                or "config"
            ),
        ),
        dimension_classify_pool_path=_resolve_path(
            base_dir,
            str(
                dim_cls.get("config_dir")
                or dim_cls.get("pool_path")
                or "config"
            ),
        ),
        dimension_classify_filter_unclassified=bool(
            dim_cls.get("filter_unclassified", True)
        ),
        vlm_api_base_url=vlm_base,
        vlm_model_name=vlm_model,
        vlm_api_tokens=_parse_api_tokens(vlm),
        vlm_requests_per_token_per_minute=int(
            vlm.get("requests_per_token_per_minute", 50)
        ),
        vlm_rate_limit_window_sec=int(vlm.get("rate_limit_window_sec", 60)),
        vlm_max_workers=int(vlm.get("max_workers", 8)),
        vlm_retry_max=int(vlm.get("retry_max", 3)),
        vlm_retry_backoff_sec=float(vlm.get("retry_backoff_sec", 2.0)),
        vlm_retry_max_interval_sec=float(vlm.get("retry_max_interval_sec", 60.0)),
        vlm_retry_exponential_backoff=bool(vlm.get("exponential_backoff", False)),
        vlm_timeout_sec=vlm_ep.timeout_sec,
        vlm_temperature=float(vlm.get("temperature", 0.3)),
        vlm_top_p=float(vlm.get("top_p", 0.8)),
        vlm_max_tokens=int(vlm.get("max_tokens", 1024)),
        vlm_enable_thinking=bool(
            vlm.get("enable_thinking", vlm_ep.openai_compat.send_thinking_flags)
        ),
        vlm_validate_output_schema=bool(vlm.get("validate_output_schema", True)),
        vlm_prompts_by_class=prompts,
        vlm_prompt_default=prompt_default,
        vlm_user_prompt_prefix=user_prefix,
        vlm_user_prompt_separator=user_separator,
        vlm_class_name_labels=class_name_labels,
        vlm_crop_orient_enabled=bool(crop_orient.get("enabled", True)),
        vlm_crop_orient_tall_ratio_threshold=float(
            crop_orient.get("tall_ratio_threshold", 1.2)
        ),
        vlm_crop_orient_skip_classes=_parse_crop_orient_skip_classes(crop_orient),
        vlm_prompt_reference_images=prompt_reference_images,
        vlm_output_schema=dict(schema) if isinstance(schema, dict) else {},
        viz_index_font_size=int(viz.get("index_font_size", 16)),
        viz_sorted_boxes_line_width=int(viz.get("sorted_boxes_line_width", 1)),
        viz_yolo_line_width=int(sym_viz.get("line_width", viz.get("yolo_symbols_line_width", 2))),
        viz_yolo_font_size=int(sym_viz.get("font_size", viz.get("yolo_symbols_font_size", 16))),
        run_image_path=str(run.get("image_path") or ""),
        run_image_dir=str(run.get("image_dir") or ""),
        run_out_dir=str(run.get("out_dir") or ""),
        pdf_dpi=int(pdf.get("dpi", 300)),
    )


def _resolve_trained_weights(
    section: Dict[str, Any],
    *,
    default_model_id: str,
    base_dir: Path,
) -> str:
    """自研权重：优先 model_id（registry），否则遗留 weights 路径。"""
    from pipeline_shared.model_registry import resolve_weights_from_section

    return str(
        resolve_weights_from_section(
            section,
            default_model_id=default_model_id,
            weights_key="weights",
            base_dir=base_dir,
            pipeline_all=_PIPELINE_ALL,
        )
    )


def build_layout_detection_config(cfg: PipelineConfig) -> Dict[str, Any]:
    """从 PipelineConfig 构建版面检测模块 config 字典。

    Args:
        cfg: 已加载的 Pipeline 配置。

    Returns:
        含 weights（绝对路径）、conf、infer_imgsz、roi_classes、mask_classes、visualization 的字典。
    """
    ld = cfg.raw.get("layout_detection") or {}
    from pipeline_shared.ai_model_client import load_ai_model_service_url

    # Compose / 现场：AI_MODEL_SERVICE_URL > LAYOUT_API_BASE_URL > yaml / shared
    env_api = (
        (os.environ.get("AI_MODEL_SERVICE_URL") or "").strip()
        or (os.environ.get("LAYOUT_API_BASE_URL") or "").strip()
    )
    default_api = env_api or load_ai_model_service_url(cfg.raw)
    try:
        weights = _resolve_trained_weights(
            ld, default_model_id="layout_rtdetr", base_dir=cfg.base_dir
        )
    except Exception:
        weights = ""
    # env / shared 优先于 docker yaml 里误写的 dimension:8068
    api_base = default_api or str(ld.get("api_base_url") or "").strip()
    return {
        "weights": weights,
        "conf": float(ld.get("conf", cfg.layout_conf)),
        "infer_imgsz": int(ld.get("infer_imgsz", 1280)),
        "roi_classes": list(ld.get("roi_classes") or ["drawing"]),
        "mask_classes": ld.get("mask_classes"),
        "precision": str(ld.get("precision") or "fp16"),
        "contain_suppress": bool(ld.get("contain_suppress", True)),
        "visualization": dict(ld.get("visualization") or {}),
        "inference": str(ld.get("inference") or "http"),
        "api_base_url": api_base.rstrip("/"),
        "api_mode": str(ld.get("api_mode") or "upload"),
        "timeout_sec": int(ld.get("timeout_sec") or 180),
    }


def build_symbol_detection_config(cfg: PipelineConfig) -> Dict[str, Any]:
    """从 PipelineConfig 构建符号检测（YOLO）模块 config 字典。

    Args:
        cfg: 已加载的 Pipeline 配置。

    Returns:
        含 weights、conf、infer_imgsz、slice、merge、visualization 的字典。
    """
    symbol_task = cfg.raw.get("symbol_detection_vlm") or {}
    det = symbol_task.get("detection") or {}
    ld = cfg.raw.get("layout_detection") or {}
    from pipeline_shared.ai_model_client import load_ai_model_service_url

    try:
        weights = _resolve_trained_weights(
            det, default_model_id="symbol_dfine", base_dir=cfg.base_dir
        )
    except Exception:
        weights = ""
    return {
        "weights": weights,
        "conf": float(det.get("conf", 0.25)),
        "infer_imgsz": int(det.get("infer_imgsz", 1280)),
        "slice": dict(det.get("slice") or {}),
        "merge": dict(det.get("merge") or {}),
        "precision": str(det.get("precision") or "fp16"),
        "batch_size": int(det.get("batch_size") or 4),
        "visualization": dict(det.get("visualization") or {}),
        "inference": str(det.get("inference") or ld.get("inference") or "http"),
        "api_base_url": str(
            det.get("api_base_url") or ld.get("api_base_url") or load_ai_model_service_url(cfg.raw)
        ).rstrip("/"),
        "timeout_sec": int(det.get("timeout_sec") or ld.get("timeout_sec") or 180),
    }


def build_ocr_postprocess_config(cfg: PipelineConfig) -> Dict[str, Any]:
    """从 PipelineConfig 构建 OCR 后处理规则 config 字典。

    Args:
        cfg: 已加载的 Pipeline 配置。

    Returns:
        含 enabled、text_corrections、artifact_filter、overlap_dedup、nested_dedup、debug 的字典。
    """
    pp = cfg.raw.get("ocr_postprocess") or {}
    text_corr = pp.get("text_corrections") or {}
    shi_pm = text_corr.get("shi_to_plus_minus") or {}
    strip_minus = text_corr.get("strip_leading_minus") or {}
    artifact = pp.get("artifact_filter") or {}
    blacklist = artifact.get("blacklist") or {}
    overlap = pp.get("overlap_dedup") or {}
    nested = pp.get("nested_dedup") or {}
    debug = pp.get("debug") or {}
    save_log = debug.get("save_postprocess_log", debug.get("save_filtered_log", False))
    return {
        "enabled": bool(pp.get("enabled", False)),
        "text_corrections": {
            "enabled": bool(text_corr.get("enabled", False)),
            "shi_to_plus_minus": {"enabled": bool(shi_pm.get("enabled", False))},
            "strip_leading_minus": {"enabled": bool(strip_minus.get("enabled", False))},
        },
        "artifact_filter": {
            "enabled": bool(artifact.get("enabled", False)),
            "action_mode": str(artifact.get("action_mode", "drop")).strip().lower(),
            "normalize": {
                "strip": bool((artifact.get("normalize") or {}).get("strip", True)),
                "fullwidth_to_halfwidth": bool(
                    (artifact.get("normalize") or {}).get("fullwidth_to_halfwidth", True)
                ),
            },
            "blacklist": {
                "enabled": bool(blacklist.get("enabled", True)),
                "chars": [str(x) for x in (blacklist.get("chars") or [])],
            },
            "whitelist": [str(x) for x in (artifact.get("whitelist") or [])],
        },
        "overlap_dedup": {
            "enabled": bool(overlap.get("enabled", False)),
            "action_mode": str(overlap.get("action_mode", "drop")).strip().lower(),
            "iou_thresh": float(overlap.get("iou_thresh", 0.5)),
        },
        "nested_dedup": {
            "enabled": bool(nested.get("enabled", False)),
            "action_mode": str(nested.get("action_mode", "drop")).strip().lower(),
            "iou_thresh": float(nested.get("iou_thresh", 0.5)),
            "cover_frac": float(nested.get("cover_frac", 0.72)),
            "min_area_ratio": float(nested.get("min_area_ratio", 1.5)),
            "large_pad": float(nested.get("large_pad", 4.0)),
            "min_contained": int(nested.get("min_contained", 1)),
            "rec_high": float(nested.get("rec_high", 0.95)),
        },
        "debug": {"save_postprocess_log": bool(save_log)},
    }

"""text-extract-service 配置加载。"""

from __future__ import annotations

import importlib
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import yaml
except ImportError as e:
    raise ImportError("请安装 PyYAML: pip install pyyaml") from e

from drawing_review_service.config.retry import ApiRetryConfig
from drawing_review_service.config.token_pool import (
    ApiTokenEntry,
    merge_api_token_entries,
    select_api_token_by_time,
    select_api_token_entry_by_time,
)

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_PIPELINE_ALL = _SERVICE_ROOT.parent
_DEFAULT_CONFIG = _SERVICE_ROOT / "config" / "default.yaml"

stdlib_logging = importlib.import_module("logging")
_LOG_LEVELS = {
    "DEBUG": stdlib_logging.DEBUG,
    "INFO": stdlib_logging.INFO,
    "WARNING": stdlib_logging.WARNING,
    "ERROR": stdlib_logging.ERROR,
}


def _resolve_text_extract_redis_url(data: dict) -> str:
    from pipeline_shared.redis_config import resolve_queue_redis_url

    return resolve_queue_redis_url(
        data,
        env_keys=("TEXT_EXTRACT_REDIS_URL", "REDIS_URL"),
        default_db=2,
    )


def _resolve_max_bytes(rot_cfg: dict) -> int:
    if rot_cfg.get("max_mb") is not None:
        return max(0, int(float(rot_cfg["max_mb"]) * 1024 * 1024))
    if rot_cfg.get("max_bytes") is not None:
        return max(0, int(rot_cfg["max_bytes"]))
    return 50 * 1024 * 1024


@dataclass
class TextExtractServiceConfig:
    config_path: Path
    data_dir: Path
    pipeline_all: Path
    pipeline_script: Path
    layout_weights: Optional[Path]
    layout_api_base_url: str
    layout_api_mode: str
    layout_api_timeout_sec: int
    layout_use_http: bool
    raster_dpi: int
    host: str
    port: int
    vlm_api_base_url: str
    vlm_model_name: str
    vlm_api_token: str
    vlm_api_tokens: List[str]
    vlm_api_token_entries: List[ApiTokenEntry]
    vlm_timeout_sec: int
    vlm_retry: ApiRetryConfig
    log_level: int
    log_file: Path
    log_console: bool
    log_rotation_retention_days: int
    log_rotation_max_bytes: int
    log_rotation_backup_count: int
    log_datefmt: str
    queue_enabled: bool
    redis_url: str
    arq_worker_processes: int
    arq_max_jobs: int
    arq_job_timeout_sec: int
    raw: Dict[str, Any]

    def pick_vlm_token(self, *, offset: int = 0) -> str:
        return select_api_token_by_time(self.vlm_api_tokens, offset=offset)

    def pick_vlm_token_entry(self, *, offset: int = 0) -> ApiTokenEntry:
        return select_api_token_entry_by_time(self.vlm_api_token_entries, offset=offset)


def load_config(path: Optional[str | Path] = None) -> TextExtractServiceConfig:
    cfg_path = Path(path or os.environ.get("TEXT_EXTRACT_CONFIG") or _DEFAULT_CONFIG).expanduser().resolve()
    from drawing_review_service.config.yaml_loader import load_yaml_with_includes

    data = load_yaml_with_includes(cfg_path)

    data_dir = Path(data.get("data_dir") or (_SERVICE_ROOT / "data")).expanduser()
    if not data_dir.is_absolute():
        data_dir = (_SERVICE_ROOT / data_dir).resolve()

    pipe_cfg = data.get("pipeline") or {}
    llm = data.get("llm") or {}
    vlm = data.get("vlm") or {}
    srv = data.get("server") or {}
    log_cfg = data.get("logging") or {}
    queue_cfg = data.get("queue") or {}

    # use_dual_panel: true → PDF_USE_DUAL_PANEL=1；已有 env 优先，yaml 仅作默认
    if "use_dual_panel" in pipe_cfg and not str(os.environ.get("PDF_USE_DUAL_PANEL", "")).strip():
        os.environ["PDF_USE_DUAL_PANEL"] = "1" if bool(pipe_cfg.get("use_dual_panel")) else "0"
    if "structure_extract_mode" in pipe_cfg and not str(
        os.environ.get("PDF_STRUCTURE_EXTRACT_MODE", "")
    ).strip():
        os.environ["PDF_STRUCTURE_EXTRACT_MODE"] = str(
            pipe_cfg.get("structure_extract_mode") or "grounded"
        ).strip()

    dwg_text_cfg = data.get("dwg_text") or {}
    if isinstance(dwg_text_cfg, dict):
        if "use_dual_panel" in dwg_text_cfg and not str(os.environ.get("DWG_USE_DUAL_PANEL", "")).strip():
            os.environ["DWG_USE_DUAL_PANEL"] = "1" if bool(dwg_text_cfg.get("use_dual_panel")) else "0"
        if dwg_text_cfg.get("assign_min_overlap") is not None:
            os.environ.setdefault("DWG_ASSIGN_MIN_OVERLAP", str(dwg_text_cfg.get("assign_min_overlap")))
        if dwg_text_cfg.get("assign_tolerance_pt") is not None:
            os.environ.setdefault("DWG_ASSIGN_TOLERANCE_PT", str(dwg_text_cfg.get("assign_tolerance_pt")))

    prt_text_cfg = data.get("prt_text") or {}
    if isinstance(prt_text_cfg, dict):
        if "use_dual_panel" in prt_text_cfg and not str(os.environ.get("PRT_USE_DUAL_PANEL", "")).strip():
            os.environ["PRT_USE_DUAL_PANEL"] = "1" if bool(prt_text_cfg.get("use_dual_panel")) else "0"
        if prt_text_cfg.get("assign_min_overlap") is not None:
            os.environ.setdefault("PRT_ASSIGN_MIN_OVERLAP", str(prt_text_cfg.get("assign_min_overlap")))
        if prt_text_cfg.get("assign_tolerance_pt") is not None:
            os.environ.setdefault("PRT_ASSIGN_TOLERANCE_PT", str(prt_text_cfg.get("assign_tolerance_pt")))
        tech_cfg = prt_text_cfg.get("tech_requirements") or {}
        if isinstance(tech_cfg, dict) and tech_cfg.get("source") is not None:
            if not str(os.environ.get("PRT_TECH_REQUIREMENTS_SOURCE", "")).strip():
                os.environ["PRT_TECH_REQUIREMENTS_SOURCE"] = str(tech_cfg.get("source") or "off").strip()
        mask_cfg = prt_text_cfg.get("mask") or {}
        if isinstance(mask_cfg, dict):
            _mask_env = (
                ("PRT_MASK_SHRINK_PT", "shrink_pt"),
                ("PRT_MASK_SHRINK_RATIO", "shrink_ratio"),
                ("PRT_CROP_PADDING_PT", "crop_padding_pt"),
                ("PRT_MASK_LABEL_MAX_FONT", "label_max_font"),
                ("PRT_MASK_LABEL_PADDING_PX", "label_padding_px"),
                ("PRT_MASK_SKIP_EMPTY_TEXT", "skip_empty_text"),
            )
            for env_key, yaml_key in _mask_env:
                if mask_cfg.get(yaml_key) is not None:
                    val = mask_cfg.get(yaml_key)
                    if isinstance(val, bool):
                        val = "1" if val else "0"
                    os.environ.setdefault(env_key, str(val))

    fewshot_cfg = pipe_cfg.get("table_tag_fewshot") or {}
    if isinstance(fewshot_cfg, dict):
        if "enabled" in fewshot_cfg and not str(os.environ.get("TABLE_TAG_FEWSHOT", "")).strip():
            os.environ["TABLE_TAG_FEWSHOT"] = "1" if bool(fewshot_cfg.get("enabled")) else "0"
        if fewshot_cfg.get("mode") and not str(os.environ.get("TABLE_TAG_FEWSHOT_MODE", "")).strip():
            os.environ["TABLE_TAG_FEWSHOT_MODE"] = str(fewshot_cfg.get("mode") or "light").strip()
        root_rel = str(fewshot_cfg.get("root_dir") or "").strip()
        if root_rel and not str(os.environ.get("TABLE_TAG_FEWSHOT_ROOT", "")).strip():
            root_path = Path(root_rel).expanduser()
            if not root_path.is_absolute():
                # 相对 pipeline_all 或 drawing-intelligence
                cand = (_PIPELINE_ALL / root_path).resolve()
                if not cand.is_dir():
                    cand = (_PIPELINE_ALL.parent / root_path).resolve()
                root_path = cand
            os.environ["TABLE_TAG_FEWSHOT_ROOT"] = str(root_path)

    pp_cfg = pipe_cfg.get("table_tag_postprocess") or {}
    if isinstance(pp_cfg, dict):
        if "enabled" in pp_cfg and not str(os.environ.get("TABLE_TAG_POSTPROCESS", "")).strip():
            os.environ["TABLE_TAG_POSTPROCESS"] = "1" if bool(pp_cfg.get("enabled")) else "0"
        if "rejudge" in pp_cfg and not str(
            os.environ.get("TABLE_TAG_POSTPROCESS_REJUDGE", "")
        ).strip():
            os.environ["TABLE_TAG_POSTPROCESS_REJUDGE"] = (
                "1" if bool(pp_cfg.get("rejudge")) else "0"
            )
        if "include_reason_in_prompt" in pp_cfg and not str(
            os.environ.get("TABLE_TAG_POSTPROCESS_REASON_IN_PROMPT", "")
        ).strip():
            os.environ["TABLE_TAG_POSTPROCESS_REASON_IN_PROMPT"] = (
                "1" if bool(pp_cfg.get("include_reason_in_prompt")) else "0"
            )
        if pp_cfg.get("max_rejudge_rounds") is not None and not str(
            os.environ.get("TABLE_TAG_POSTPROCESS_MAX_REJUDGE", "")
        ).strip():
            os.environ["TABLE_TAG_POSTPROCESS_MAX_REJUDGE"] = str(
                int(pp_cfg.get("max_rejudge_rounds") or 1)
            )
        mode = str(pp_cfg.get("bom_vs_body_ocr_mode") or "").strip().lower()
        if mode and not str(os.environ.get("TABLE_TAG_POSTPROCESS_BOM_OCR_MODE", "")).strip():
            os.environ["TABLE_TAG_POSTPROCESS_BOM_OCR_MODE"] = mode
        add_mode = str(pp_cfg.get("title_add_bom_ocr_mode") or "").strip().lower()
        if add_mode and not str(
            os.environ.get("TABLE_TAG_POSTPROCESS_TITLE_ADD_BOM_MODE", "")
        ).strip():
            os.environ["TABLE_TAG_POSTPROCESS_TITLE_ADD_BOM_MODE"] = add_mode
        for _k, _env in (
            ("bottom_right_margin", "TABLE_TAG_POSTPROCESS_BR_MARGIN"),
            ("large_area_ratio", "TABLE_TAG_POSTPROCESS_LARGE_AREA"),
            ("bom_vs_body_ocr_min_hits", "TABLE_TAG_POSTPROCESS_BOM_OCR_MIN_HITS"),
            (
                "title_add_bom_ocr_min_hits",
                "TABLE_TAG_POSTPROCESS_TITLE_ADD_BOM_MIN_HITS",
            ),
        ):
            if pp_cfg.get(_k) is not None and not str(os.environ.get(_env, "")).strip():
                os.environ[_env] = str(pp_cfg.get(_k))
        rules = pp_cfg.get("rules") or {}
        if isinstance(rules, dict):
            for rule_name, rule_on in rules.items():
                env_key = f"TABLE_TAG_POSTPROCESS_RULE_{str(rule_name).upper()}"
                if not str(os.environ.get(env_key, "")).strip():
                    os.environ[env_key] = "1" if bool(rule_on) else "0"

    extract_fs_cfg = pipe_cfg.get("structure_extract_fewshot") or {}
    if isinstance(extract_fs_cfg, dict):
        if "enabled" in extract_fs_cfg and not str(
            os.environ.get("STRUCTURE_EXTRACT_FEWSHOT", "")
        ).strip():
            os.environ["STRUCTURE_EXTRACT_FEWSHOT"] = (
                "1" if bool(extract_fs_cfg.get("enabled")) else "0"
            )
        if extract_fs_cfg.get("max_shots") is not None and not str(
            os.environ.get("STRUCTURE_EXTRACT_FEWSHOT_MAX", "")
        ).strip():
            os.environ["STRUCTURE_EXTRACT_FEWSHOT_MAX"] = str(
                extract_fs_cfg.get("max_shots") or 2
            )
        root_rel = str(extract_fs_cfg.get("root_dir") or "").strip()
        if root_rel and not str(os.environ.get("STRUCTURE_EXTRACT_FEWSHOT_ROOT", "")).strip():
            root_path = Path(root_rel).expanduser()
            if not root_path.is_absolute():
                cand = (_PIPELINE_ALL / root_path).resolve()
                if not cand.is_dir():
                    cand = (_PIPELINE_ALL.parent / root_path).resolve()
                root_path = cand
            os.environ["STRUCTURE_EXTRACT_FEWSHOT_ROOT"] = str(root_path)

    if "title_block_infer_gb_keys" in pipe_cfg and not str(
        os.environ.get("PDF_TITLE_BLOCK_INFER_GB_KEYS", "")
    ).strip():
        os.environ["PDF_TITLE_BLOCK_INFER_GB_KEYS"] = (
            "1" if bool(pipe_cfg.get("title_block_infer_gb_keys")) else "0"
        )

    pipeline_all = _PIPELINE_ALL
    script_rel = str(pipe_cfg.get("script") or "text_extract_service/pipeline/layout_ocr_vlm_pipeline.py")
    pipeline_script = (pipeline_all / script_rel).resolve()
    from pipeline_shared.model_registry import try_resolve_model_weights

    mid = str(pipe_cfg.get("layout_model_id") or pipe_cfg.get("model_id") or "layout_rtdetr").strip()
    ver = str(pipe_cfg.get("layout_model_version") or pipe_cfg.get("model_version") or "").strip() or None
    # 版面走 AI 模型服务；本仓不再持有 registry / 权重
    layout_weights = try_resolve_model_weights(mid, version=ver)

    layout_api_cfg = dict(data.get("layout_api") or {})
    from pipeline_shared.ai_model_client import load_ai_model_service_url

    layout_api_base_url = str(
        os.environ.get("AI_MODEL_SERVICE_URL")
        or os.environ.get("LAYOUT_API_BASE_URL")
        or data.get("AI_MODEL_SERVICE_URL")
        or load_ai_model_service_url(data)
        or layout_api_cfg.get("base_url")
    ).strip().rstrip("/")
    layout_api_mode = str(layout_api_cfg.get("mode") or "upload").strip().lower()
    layout_api_timeout_sec = int(layout_api_cfg.get("timeout_sec") or 180)
    layout_use_http = bool(layout_api_base_url)

    vlm_token = (os.environ.get("VLM_API_TOKEN") or vlm.get("api_token") or "").strip()
    if vlm_token and not vlm_token.lower().startswith("bearer "):
        vlm_token = f"Bearer {vlm_token}"
    vlm_token_entries = merge_api_token_entries(
        env_keys=("VLM_API_TOKENS", "LLM_API_TOKENS"),
        yaml_tokens=vlm.get("api_tokens") or llm.get("api_tokens"),
        single_yaml=str(vlm.get("api_token") or llm.get("api_token") or ""),
        single_env_keys=("VLM_API_TOKEN", "LLM_API_TOKEN", "VLM_API_KEY"),
    )
    vlm_tokens = [e.token for e in vlm_token_entries]
    if not vlm_tokens and vlm_token:
        vlm_tokens = [vlm_token]
    if not vlm_token and vlm_tokens:
        vlm_token = vlm_tokens[0]

    rot_cfg = log_cfg.get("rotation") or {}
    log_level_name = str(log_cfg.get("level") or "INFO").upper()

    from drawing_review_service.config.openai_endpoint import resolve_openai_endpoint

    vlm_ep = resolve_openai_endpoint(
        vlm,
        role="vlm",
        fallback=llm,
        default_send_thinking=False,
    )

    return TextExtractServiceConfig(
        config_path=cfg_path,
        data_dir=data_dir,
        pipeline_all=pipeline_all,
        pipeline_script=pipeline_script,
        layout_weights=layout_weights,
        layout_api_base_url=layout_api_base_url,
        layout_api_mode=layout_api_mode,
        layout_api_timeout_sec=layout_api_timeout_sec,
        layout_use_http=layout_use_http,
        raster_dpi=int(pipe_cfg.get("raster_dpi") or 150),
        host=str(srv.get("host") or "0.0.0.0"),
        port=int(srv.get("port") or 8070),
        vlm_api_base_url=vlm_ep.api_base_url,
        vlm_model_name=vlm_ep.model_name,
        vlm_api_token=vlm_token,
        vlm_api_tokens=vlm_tokens,
        vlm_api_token_entries=vlm_token_entries,
        vlm_timeout_sec=vlm_ep.timeout_sec,
        vlm_retry=ApiRetryConfig.from_dict(vlm.get("retry")),
        log_level=_LOG_LEVELS.get(log_level_name, stdlib_logging.INFO),
        log_file=(data_dir / str(log_cfg.get("file") or "logs/text_extract.log")).resolve(),
        log_console=bool(log_cfg.get("console", True)),
        log_rotation_retention_days=max(0, int(rot_cfg.get("retention_days") or 0)),
        log_rotation_max_bytes=_resolve_max_bytes(rot_cfg),
        log_rotation_backup_count=max(1, int(rot_cfg.get("backup_count") or 10)),
        log_datefmt=str(log_cfg.get("datefmt") or "%Y-%m-%d %H:%M:%S"),
        queue_enabled=bool(queue_cfg.get("enabled", False)),
        redis_url=_resolve_text_extract_redis_url(data),
        arq_worker_processes=max(1, int(queue_cfg.get("worker_processes") or 1)),
        arq_max_jobs=max(1, int(queue_cfg.get("max_jobs") or 1)),
        arq_job_timeout_sec=max(60, int(queue_cfg.get("job_timeout_sec") or 3600)),
        raw=data,
    )


def build_layout_api_dict(cfg: TextExtractServiceConfig) -> Optional[Dict[str, Any]]:
    if not cfg.layout_use_http:
        return None
    return {
        "base_url": cfg.layout_api_base_url,
        "mode": cfg.layout_api_mode,
        "timeout_sec": cfg.layout_api_timeout_sec,
    }

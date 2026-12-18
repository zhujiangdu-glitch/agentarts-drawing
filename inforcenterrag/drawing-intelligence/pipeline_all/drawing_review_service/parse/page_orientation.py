"""解析前方向校正（gateway 插入点）。"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

from drawing_review_service.logging.job_context import job_logger
from drawing_review_service.parse.orientation_client import (
    OrientationServiceClient,
    OrientationServiceError,
    client_from_review_config,
)

logger = logging.getLogger(__name__)

_DIR_BY_DEG = {0: "上", 90: "右", 180: "下", 270: "左"}

ORIENTATION_ARTIFACT_KEYS = frozenset(
    {
        "source_image_path",
        "upright_image_path",
        "parse_image_path",
        "orientation_enabled",
        "orientation_fallback",
        "detected_rotation_deg",
        "correction_rotation_deg",
        "correction_applied",
        "orientation_input_mode",
        "orientation_work_id",
        "orientation_elapsed_sec",
        "orientation_json",
        "orientation_failed",
        "orientation_error",
    }
)


def extract_orientation_artifacts(artifacts: Dict[str, str]) -> Dict[str, str]:
    """从 parse_artifacts 中提取方向校正相关字段。"""
    return {k: v for k, v in artifacts.items() if k in ORIENTATION_ARTIFACT_KEYS}


def merge_orientation_artifacts(target: Dict[str, str], source: Dict[str, str]) -> None:
    """将方向字段合并进 target（不覆盖已有非空值）。"""
    for k, v in extract_orientation_artifacts(source).items():
        if v:
            target[k] = v


def guess_orientation_json_path(artifacts: Dict[str, str]) -> Optional[Path]:
    """推断 orientation.json 路径（兼容 job 内未写入 artifacts 的旧任务）。"""
    raw = artifacts.get("orientation_json") or ""
    if raw:
        p = Path(raw).expanduser()
        if p.is_file():
            return p.resolve()
    image_path = artifacts.get("image_path") or artifacts.get("dimension_image_path") or ""
    if not image_path:
        return None
    p = Path(image_path).expanduser()
    if p.parent.name == "orientation":
        cand = p.parent / "orientation.json"
        if cand.is_file():
            return cand.resolve()
    return None


def build_orientation_summary(artifacts: Dict[str, str]) -> Dict[str, Any]:
    """构建供 API / 前端使用的方向摘要；优先 artifacts，回退 orientation.json。"""
    if artifacts.get("orientation_enabled") == "true" or artifacts.get("detected_rotation_deg") is not None:
        detected_deg = int(artifacts.get("detected_rotation_deg") or 0)
        return {
            "enabled": artifacts.get("orientation_enabled") == "true",
            "source_image_path": artifacts.get("source_image_path") or "",
            "detected_rotation_deg": detected_deg,
            "detected_dir": _DIR_BY_DEG.get(detected_deg, ""),
            "correction_rotation_deg": int(artifacts.get("correction_rotation_deg") or 0),
            "correction_applied": artifacts.get("correction_applied") == "true",
            "fallback": artifacts.get("orientation_fallback") or "",
            "failed": artifacts.get("orientation_failed") == "true",
            "error": artifacts.get("orientation_error") or "",
        }
    if artifacts.get("orientation_enabled") == "false":
        return {"enabled": False}

    orient_path = guess_orientation_json_path(artifacts)
    if orient_path is None:
        return {}
    try:
        data = json.loads(orient_path.read_text(encoding="utf-8"))
    except Exception:
        return {}

    if data.get("failed"):
        return {
            "enabled": True,
            "source_image_path": str(data.get("source_image_path") or ""),
            "detected_rotation_deg": 0,
            "detected_dir": "",
            "correction_rotation_deg": 0,
            "correction_applied": False,
            "fallback": "",
            "failed": True,
            "error": str(data.get("error") or ""),
        }

    detected_deg = int(data.get("detected_rotation_deg") or 0)
    svc = data.get("service_response") if isinstance(data.get("service_response"), dict) else {}
    detected_dir = str(svc.get("detected_dir") or _DIR_BY_DEG.get(detected_deg, ""))
    return {
        "enabled": bool(data.get("enabled", True)),
        "source_image_path": str(data.get("source_image_path") or ""),
        "detected_rotation_deg": detected_deg,
        "detected_dir": detected_dir,
        "correction_rotation_deg": int(data.get("correction_rotation_deg") or detected_deg),
        "correction_applied": bool(data.get("correction_applied")),
        "fallback": str(data.get("fallback") or ""),
        "failed": False,
        "error": "",
    }


@dataclass
class PageOrientationResult:
    parse_image_path: str
    source_image_path: str
    artifacts: Dict[str, str] = field(default_factory=dict)
    meta: Dict[str, Any] = field(default_factory=dict)


def _artifacts_from_response(data: Dict[str, Any], *, local_paths: Dict[str, str]) -> Dict[str, str]:
    """从服务响应 + 本地落盘路径构建 gateway parse_artifacts。"""
    artifacts: Dict[str, str] = {
        "source_image_path": local_paths.get("source_image_path", ""),
        "upright_image_path": local_paths.get("upright_image_path", ""),
        "parse_image_path": local_paths.get("parse_image_path", ""),
        "orientation_enabled": "true",
        "orientation_fallback": str(data.get("fallback") or ""),
        "detected_rotation_deg": str(int(data.get("detected_rotation_deg") or 0)),
        "correction_rotation_deg": str(int(data.get("correction_rotation_deg") or 0)),
        "correction_applied": "true" if data.get("correction_applied") else "false",
        "orientation_input_mode": str(data.get("input_mode") or ""),
    }
    work_id = data.get("work_id")
    if work_id:
        artifacts["orientation_work_id"] = str(work_id)
    elapsed = data.get("elapsed_sec")
    if elapsed is not None:
        artifacts["orientation_elapsed_sec"] = str(elapsed)
    orient_json = local_paths.get("orientation_json")
    if orient_json:
        artifacts["orientation_json"] = orient_json
    return {k: v for k, v in artifacts.items() if v}


def _write_local_orientation_meta(output_dir: Path, payload: Dict[str, Any]) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "orientation.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def normalize_page_orientation(
    source_path: str,
    output_dir: Path,
    *,
    review_cfg: Any,
    job_id: Optional[str] = None,
    job_label: Optional[str] = None,
    client: Optional[OrientationServiceClient] = None,
) -> PageOrientationResult:
    """调用 orientation-service 校正页面；失败时 fail-open 使用原图。"""
    src = str(Path(source_path).expanduser().resolve())
    log = job_logger(
        __name__,
        job_id=job_id,
        job_label=job_label or Path(src).name,
        stage="parse",
        track="orientation",
    )

    if not getattr(review_cfg, "orientation_service_enabled", False):
        log.info("方向校正已关闭，使用原图")
        return PageOrientationResult(
            parse_image_path=src,
            source_image_path=src,
            artifacts={"source_image_path": src, "parse_image_path": src, "orientation_enabled": "false"},
            meta={"enabled": False},
        )

    orient_dir = Path(output_dir) / "orientation"
    orient_dir.mkdir(parents=True, exist_ok=True)
    svc = client or client_from_review_config(review_cfg)

    try:
        data = svc.correct_auto(src, orient_dir)
        if data.get("input_mode") == "upload":
            upright_local = orient_dir / "page_upright.png"
            parse_path = svc.download_upright(data, upright_local)
        else:
            parse_path = str(data.get("upright_image_path") or src)
            if not Path(parse_path).is_file():
                raise OrientationServiceError(f"校正图不存在: {parse_path}")
        artifacts = _artifacts_from_response(
            data,
            local_paths={
                "source_image_path": src,
                "upright_image_path": parse_path,
                "parse_image_path": parse_path,
            },
        )
        meta = {
            "enabled": True,
            "detected_rotation_deg": int(data.get("detected_rotation_deg") or 0),
            "correction_rotation_deg": int(data.get("correction_rotation_deg") or 0),
            "correction_applied": bool(data.get("correction_applied")),
            "fallback": data.get("fallback"),
            "vote_counts": data.get("vote_counts") or {},
            "tie_break": bool(data.get("tie_break")),
            "n_table_note": int(data.get("n_table_note") or 0),
            "n_used": int(data.get("n_used") or 0),
        }
        local_payload = {
            "source_image_path": src,
            "parse_image_path": parse_path,
            **meta,
            "service_response": data,
        }
        local_path = _write_local_orientation_meta(orient_dir, local_payload)
        artifacts["orientation_json"] = str(local_path)
        log.info(
            "方向校正完成 detected=%s° applied=%s fallback=%s",
            meta["detected_rotation_deg"],
            meta["correction_applied"],
            meta.get("fallback"),
        )
        return PageOrientationResult(
            parse_image_path=parse_path,
            source_image_path=src,
            artifacts=artifacts,
            meta=meta,
        )
    except Exception as e:
        log.warning("方向校正失败，降级使用原图（fail-open）: %s", e)
        fallback_meta = {
            "enabled": True,
            "failed": True,
            "error": str(e),
            "source_image_path": src,
            "parse_image_path": src,
        }
        local_path = _write_local_orientation_meta(orient_dir, fallback_meta)
        return PageOrientationResult(
            parse_image_path=src,
            source_image_path=src,
            artifacts={
                "source_image_path": src,
                "parse_image_path": src,
                "orientation_enabled": "true",
                "orientation_failed": "true",
                "orientation_error": str(e),
                "orientation_json": str(local_path),
            },
            meta=fallback_meta,
        )


def parse_image_path_from_job_work_dir(work_dir: str | Path) -> Optional[str]:
    """从 job 工作目录读取已校正的 parse_image_path（供分轨解析复用）。"""
    orient_json = Path(work_dir) / "parse" / "orientation" / "orientation.json"
    if not orient_json.is_file():
        return None
    try:
        data = json.loads(orient_json.read_text(encoding="utf-8"))
        p = data.get("parse_image_path") or data.get("upright_image_path")
        if p and Path(p).is_file():
            return str(Path(p).resolve())
    except Exception:
        return None
    return None

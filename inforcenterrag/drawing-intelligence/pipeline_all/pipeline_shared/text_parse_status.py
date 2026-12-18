"""文本四块解析结果校验（跨服务共享）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

from pipeline_shared.text_area import TextAreaData


def text_area_has_content(ta: TextAreaData) -> bool:
    if ta.title_block or ta.bom or ta.revisions or ta.additional_block:
        return True
    tech = ta.technical_requirements
    if isinstance(tech, list) and tech:
        return True
    if isinstance(tech, str) and tech.strip():
        return True
    return False


# 兼容旧私有名
_text_area_has_content = text_area_has_content

# 只认四块抽取产物。cad_text_json 是 CAD 导出的输入（标注轨也会写入），
# 不能当作文本轨完成，否则 PRT/DWG 会在 CAD 结束后提前标 done。
_TEXT_PIPELINE_MARKER_KEYS = (
    "text_merged_json",
    "merged_json",
    "title_block_json",
    "text_coord_meta",
)


def text_parse_pipeline_finished(artifacts: Dict[str, str]) -> bool:
    """文本四块 pipeline 是否已落盘完成（含无有效区域的空结果）。

    CAD ``text.json``（``cad_text_json``）不是完成标志。
    """
    if not artifacts:
        return False
    for key in _TEXT_PIPELINE_MARKER_KEYS:
        path = str(artifacts.get(key) or "").strip()
        if path and Path(path).is_file():
            return True
    return False


def load_merged_sources_errors(artifacts: Dict[str, str]) -> List[str]:
    """从 merged.json 的 sources[].error / tables_meta 收集 VLM/网络错误。"""
    merged_path = (
        artifacts.get("text_merged_json")
        or artifacts.get("merged_json")
        or artifacts.get("title_block_json")
        or ""
    )
    if not merged_path or not Path(merged_path).is_file():
        return []
    try:
        merged = json.loads(Path(merged_path).read_text(encoding="utf-8"))
    except Exception:
        return []
    errors: List[str] = []
    for src in merged.get("sources") or []:
        if not isinstance(src, dict):
            continue
        err = str(src.get("error") or "").strip()
        if err:
            crop = src.get("crop_id") or src.get("region_type") or src.get("table_index") or "?"
            errors.append(f"{crop}: {err}")
    for meta in merged.get("tables_meta") or []:
        if not isinstance(meta, dict):
            continue
        err = str(meta.get("error") or "").strip()
        method = str(meta.get("classify_method") or meta.get("method") or "")
        if err:
            errors.append(f"table{meta.get('table_index', '?')}: {err}")
        elif method.endswith("_failed") or "401" in str(meta.get("reason") or ""):
            errors.append(
                f"table{meta.get('table_index', '?')}: {meta.get('reason') or method}"
            )
    return errors


def assess_text_parse_outcome(
    text_areas: TextAreaData,
    artifacts: Dict[str, str],
) -> Tuple[str, str]:
    """返回 (parse_status, error_message)。status 为 done 或 failed。"""
    source_errors = load_merged_sources_errors(artifacts)
    has_content = text_area_has_content(text_areas)
    if has_content:
        if source_errors:
            return "done", f"部分区域提取失败（{len(source_errors)} 项）: {source_errors[0][:200]}"
        return "done", ""
    if source_errors:
        joined = "; ".join(source_errors[:3])
        if len(source_errors) > 3:
            joined += f" …共 {len(source_errors)} 项"
        return "failed", joined
    return "done", ""

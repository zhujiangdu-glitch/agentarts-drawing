# -*- coding: utf-8 -*-
"""从 template-config 拉取文本区字段库。"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

TEXT_REVIEW_AREAS = frozenset({"title_block", "bom", "revisions", "additional_block"})


def fetch_template_fields(
    upstream_url: str,
    review_area: str,
    *,
    timeout_sec: int = 15,
) -> List[str]:
    """返回指定 review_area 的可选字段名列表。"""
    if review_area not in TEXT_REVIEW_AREAS:
        return []

    data: Dict[str, Any] | None = None
    try:
        from drawing_review_service.config import load_config
        from drawing_review_service.template_config.client import fetch_template_config

        data = fetch_template_config(load_config())
    except Exception as e:
        logger.warning("nl_rule_parse 字段库 config-schema 客户端失败 review_area=%s: %s", review_area, e)
        data = None

    if not isinstance(data, dict):
        req = urllib.request.Request(upstream_url, headers={"Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, json.JSONDecodeError, OSError) as e:
            logger.warning(
                "nl_rule_parse 字段库不可用 review_area=%s upstream=%s: %s",
                review_area,
                upstream_url,
                e,
            )
            raise RuntimeError(f"字段库不可用: {e}") from e

    fields_root = data.get("fields") or {}
    raw = fields_root.get(review_area) or []
    out: List[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        elif isinstance(item, dict):
            name = str(item.get("label") or item.get("column_name") or item.get("name") or "").strip()
            if name:
                out.append(name)
    return out


def area_label_zh(review_area: str, area_labels: Dict[str, Any] | None = None) -> str:
    labels = area_labels or {}
    mapping = {
        "title_block": "标题栏",
        "bom": "明细栏",
        "revisions": "变更栏",
        "drawing_area": "绘图区",
        "technical_requirements": "技术要求",
    }
    return str(labels.get(review_area) or mapping.get(review_area) or review_area)

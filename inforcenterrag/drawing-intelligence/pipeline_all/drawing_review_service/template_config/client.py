"""config-schema-service HTTP 客户端（gateway 代理）。"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Tuple

import requests

from drawing_review_service.config.loader import ReviewServiceConfig

logger = logging.getLogger(__name__)

_MIME_BY_SUFFIX = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


class ConfigSchemaServiceError(RuntimeError):
    pass


def _base_url(cfg: ReviewServiceConfig) -> str:
    return cfg.config_schema_base_url.rstrip("/")


def _mime_for_name(name: str) -> str:
    return _MIME_BY_SUFFIX.get(Path(name).suffix.lower(), "application/octet-stream")


def _raise_for_status(r: requests.Response, *, action: str) -> None:
    if r.status_code < 400:
        return
    detail = r.text[:500]
    try:
        body = r.json()
        detail = body.get("detail", detail)
    except Exception:
        pass
    logger.warning(
        "config-schema-service 错误 %s HTTP %s: %s",
        action,
        r.status_code,
        detail,
    )
    raise ConfigSchemaServiceError(f"config-schema-service {action} HTTP {r.status_code}: {detail}")


def fetch_template_config(cfg: ReviewServiceConfig) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/template-config"
    logger.info("请求 config-schema-service GET %s", url)
    try:
        r = requests.get(url, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        logger.warning("config-schema-service 不可达 GET %s: %s", url, e)
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action="GET /v1/template-config")
    return r.json()


def upload_template_config(
    cfg: ReviewServiceConfig,
    files: List[Tuple[str, bytes]],
) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/template-config/upload"
    multipart = [("files", (name, content, _mime_for_name(name))) for name, content in files]
    logger.info("请求 config-schema-service POST %s files=%d", url, len(files))
    try:
        r = requests.post(url, files=multipart, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action="POST /v1/template-config/upload")
    return r.json()


def update_template_fields(cfg: ReviewServiceConfig, body: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/template-config/fields"
    logger.info("请求 config-schema-service PATCH %s area=%s", url, body.get("area"))
    try:
        r = requests.patch(url, json=body, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action="PATCH /v1/template-config/fields")
    return r.json()


def delete_template_config(cfg: ReviewServiceConfig, template_id: str) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/template-config/templates/{template_id}"
    logger.info("请求 config-schema-service DELETE %s", url)
    try:
        r = requests.delete(url, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action=f"DELETE /v1/template-config/templates/{template_id}")
    return r.json()

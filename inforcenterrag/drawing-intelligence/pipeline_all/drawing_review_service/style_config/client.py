"""config-schema-service 样式库 HTTP 客户端（gateway 代理）。"""

from __future__ import annotations

import logging
from typing import Any, Dict

import requests

from drawing_review_service.config.loader import ReviewServiceConfig

logger = logging.getLogger(__name__)


class ConfigSchemaServiceError(RuntimeError):
    pass


def _base_url(cfg: ReviewServiceConfig) -> str:
    return cfg.config_schema_base_url.rstrip("/")


def _raise_for_status(r: requests.Response, *, action: str) -> None:
    if r.status_code < 400:
        return
    detail = r.text[:500]
    try:
        body = r.json()
        detail = body.get("detail", detail)
    except Exception:
        pass
    raise ConfigSchemaServiceError(f"config-schema-service {action} HTTP {r.status_code}: {detail}")


def fetch_style_config(cfg: ReviewServiceConfig) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/style-config"
    logger.info("请求 config-schema-service GET %s", url)
    try:
        r = requests.get(url, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action="GET /v1/style-config")
    return r.json()


def add_style_font(cfg: ReviewServiceConfig, body: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/style-config/fonts"
    try:
        r = requests.post(url, json=body, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action="POST /v1/style-config/fonts")
    return r.json()


def update_style_font(cfg: ReviewServiceConfig, entry_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/style-config/fonts/{entry_id}"
    try:
        r = requests.patch(url, json=body, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action=f"PATCH /v1/style-config/fonts/{entry_id}")
    return r.json()


def delete_style_font(cfg: ReviewServiceConfig, entry_id: str) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/style-config/fonts/{entry_id}"
    try:
        r = requests.delete(url, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action=f"DELETE /v1/style-config/fonts/{entry_id}")
    return r.json()


def add_style_color(cfg: ReviewServiceConfig, body: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/style-config/colors"
    try:
        r = requests.post(url, json=body, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action="POST /v1/style-config/colors")
    return r.json()


def update_style_color(cfg: ReviewServiceConfig, entry_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/style-config/colors/{entry_id}"
    try:
        r = requests.patch(url, json=body, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action=f"PATCH /v1/style-config/colors/{entry_id}")
    return r.json()


def delete_style_color(cfg: ReviewServiceConfig, entry_id: str) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/style-config/colors/{entry_id}"
    try:
        r = requests.delete(url, timeout=cfg.config_schema_timeout_sec)
    except requests.RequestException as e:
        raise ConfigSchemaServiceError(f"config-schema-service 不可达: {e}") from e
    _raise_for_status(r, action=f"DELETE /v1/style-config/colors/{entry_id}")
    return r.json()

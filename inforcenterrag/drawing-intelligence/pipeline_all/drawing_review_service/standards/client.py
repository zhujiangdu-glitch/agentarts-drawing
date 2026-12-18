"""standard-service HTTP 客户端（gateway 代理）。"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

import requests

from drawing_review_service.config.loader import ReviewServiceConfig

logger = logging.getLogger(__name__)


class StandardServiceError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 502, detail: Any = None) -> None:
        super().__init__(message)
        self.status_code = int(status_code or 502)
        self.detail = detail if detail is not None else message


def _base_url(cfg: ReviewServiceConfig) -> str:
    return cfg.standard_service_base_url.rstrip("/")


def _raise_for_status(r: requests.Response, *, action: str) -> None:
    if r.status_code < 400:
        return
    detail: Any = r.text[:500]
    try:
        body = r.json()
        detail = body.get("detail", detail)
    except Exception:
        pass
    raise StandardServiceError(
        f"standard-service {action} HTTP {r.status_code}: {detail}",
        status_code=r.status_code,
        detail=detail,
    )


def list_standards(cfg: ReviewServiceConfig) -> List[Dict[str, Any]]:
    url = f"{_base_url(cfg)}/v1/standards"
    logger.info("请求 standard-service GET %s", url)
    try:
        r = requests.get(url, timeout=cfg.standard_service_timeout_sec)
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action="GET /v1/standards")
    return r.json()


def get_standard(cfg: ReviewServiceConfig, standard_id: str) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/standards/{standard_id}"
    logger.info("请求 standard-service GET %s", url)
    try:
        r = requests.get(url, timeout=cfg.standard_service_timeout_sec)
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action=f"GET /v1/standards/{standard_id}")
    return r.json()


def get_standard_slices(cfg: ReviewServiceConfig, standard_id: str) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/standards/{standard_id}/slices"
    logger.info("请求 standard-service GET %s", url)
    try:
        r = requests.get(url, timeout=cfg.standard_service_timeout_sec)
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action=f"GET /v1/standards/{standard_id}/slices")
    return r.json()


def stream_standard_slice_image(
    cfg: ReviewServiceConfig,
    standard_id: str,
    slice_id: str,
) -> requests.Response:
    """流式拉取切片主图；调用方负责关闭 Response。"""
    url = f"{_base_url(cfg)}/v1/standards/{standard_id}/slices/{slice_id}/image"
    logger.info("请求 standard-service GET %s (stream)", url)
    try:
        r = requests.get(url, stream=True, timeout=cfg.standard_service_timeout_sec)
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    if r.status_code >= 400:
        detail: Any = r.text[:500]
        try:
            body = r.json()
            detail = body.get("detail", detail)
        except Exception:
            pass
        code = r.status_code
        r.close()
        raise StandardServiceError(
            f"standard-service GET /v1/standards/{standard_id}/slices/{slice_id}/image "
            f"HTTP {code}: {detail}",
            status_code=code,
            detail=detail,
        )
    return r


def upload_standard(
    cfg: ReviewServiceConfig,
    *,
    filename: str,
    content: bytes,
    display_name: str,
) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/standards/upload"
    logger.info("请求 standard-service POST %s file=%s", url, filename)
    try:
        r = requests.post(
            url,
            files={"file": (filename, content, "application/pdf")},
            data={"name": display_name},
            timeout=cfg.standard_service_timeout_sec,
        )
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action="POST /v1/standards/upload")
    return r.json()


def update_standard_draft(
    cfg: ReviewServiceConfig,
    standard_id: str,
    draft_id: str,
    body: Dict[str, Any],
) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/standards/{standard_id}/drafts/{draft_id}"
    logger.info("请求 standard-service PUT %s", url)
    try:
        r = requests.put(url, json=body, timeout=cfg.standard_service_timeout_sec)
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action=f"PUT /v1/standards/{standard_id}/drafts/{draft_id}")
    return r.json()


def delete_standard_draft(cfg: ReviewServiceConfig, standard_id: str, draft_id: str) -> Dict[str, bool]:
    url = f"{_base_url(cfg)}/v1/standards/{standard_id}/drafts/{draft_id}"
    logger.info("请求 standard-service DELETE %s", url)
    try:
        r = requests.delete(url, timeout=cfg.standard_service_timeout_sec)
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action=f"DELETE /v1/standards/{standard_id}/drafts/{draft_id}")
    return r.json()


def publish_standard_drafts(
    cfg: ReviewServiceConfig,
    standard_id: str,
    draft_ids: List[str],
    *,
    package_id: str = "all_rules",
) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/standards/{standard_id}/publish"
    logger.info(
        "请求 standard-service POST %s drafts=%d package=%s",
        url,
        len(draft_ids),
        package_id,
    )
    try:
        r = requests.post(
            url,
            json={"draft_ids": draft_ids, "package_id": package_id or "all_rules"},
            timeout=cfg.standard_service_timeout_sec,
        )
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action=f"POST /v1/standards/{standard_id}/publish")
    return r.json()


def resume_standard(
    cfg: ReviewServiceConfig,
    standard_id: str,
    *,
    from_stage: Optional[str] = None,
) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/standards/{standard_id}/resume"
    logger.info("请求 standard-service POST %s from_stage=%s", url, from_stage)
    try:
        r = requests.post(
            url,
            json={"from_stage": from_stage},
            timeout=cfg.standard_service_timeout_sec,
        )
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action=f"POST /v1/standards/{standard_id}/resume")
    return r.json()


def publish_standard_draft_structured(
    cfg: ReviewServiceConfig,
    standard_id: str,
    *,
    draft_id: str,
    package_id: str,
    review_area: str,
    conditions: List[Dict[str, Any]],
) -> Dict[str, Any]:
    url = f"{_base_url(cfg)}/v1/standards/{standard_id}/publish-structured"
    logger.info("请求 standard-service POST %s draft=%s", url, draft_id)
    try:
        r = requests.post(
            url,
            json={
                "draft_id": draft_id,
                "package_id": package_id or "all_rules",
                "review_area": review_area,
                "conditions": conditions,
            },
            timeout=cfg.standard_service_timeout_sec,
        )
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action=f"POST /v1/standards/{standard_id}/publish-structured")
    return r.json()


def delete_standard(cfg: ReviewServiceConfig, standard_id: str) -> Dict[str, bool]:
    url = f"{_base_url(cfg)}/v1/standards/{standard_id}"
    logger.info("请求 standard-service DELETE %s", url)
    try:
        r = requests.delete(url, timeout=cfg.standard_service_timeout_sec)
    except requests.RequestException as e:
        raise StandardServiceError(f"standard-service 不可达: {e}") from e
    _raise_for_status(r, action=f"DELETE /v1/standards/{standard_id}")
    return r.json()

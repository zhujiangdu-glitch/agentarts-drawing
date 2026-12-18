"""模型请求只在返回异常时记日志，不记录成功调用，也不记录密钥。"""

from __future__ import annotations

import logging
from typing import Optional


def log_model_error(
    logger: logging.Logger,
    *,
    kind: str,
    url: str,
    model: str = "",
    status: Optional[int] = None,
    detail: str = "",
) -> None:
    text = " ".join((detail or "").split())
    if len(text) > 500:
        text = text[:500]
    logger.error(
        "模型返回异常 kind=%s model=%s status=%s url=%s detail=%s",
        kind,
        model or "-",
        status if status is not None else "-",
        url,
        text or "-",
    )


def log_model_http_error(
    logger: logging.Logger,
    response,
    *,
    kind: str,
    model: str = "",
) -> None:
    status = getattr(response, "status_code", None)
    body = getattr(response, "text", "") or ""
    url = str(getattr(response, "url", "") or "")
    log_model_error(logger, kind=kind, url=url, model=model, status=status, detail=body)

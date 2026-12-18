"""识图可视化页公开只读（Referer 能力）。"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from starlette.requests import Request

_RECO_PAGE = re.compile(r"^/recognize_agent/([0-9a-f]{32})/?$", re.I)
_RECO_VIEWER = re.compile(r"^/api/recognize/([0-9a-f]{32})/viewer/?$", re.I)
_ID_HEX = re.compile(r"^[0-9a-f]{32}$", re.I)


def normalize_recognition_id(raw: str) -> Optional[str]:
    s = (raw or "").strip().lower()
    if _ID_HEX.fullmatch(s):
        return s
    return None


@lru_cache(maxsize=1)
def _recognize_jobs_dir() -> Path:
    from drawing_review_service.config import load_config

    return load_config().recognition_jobs_dir.resolve()


def public_recognition_id(request: Request) -> Optional[str]:
    if request.method.upper() != "GET":
        return None
    path = request.url.path or ""
    for pat in (_RECO_PAGE, _RECO_VIEWER):
        m = pat.match(path)
        if m:
            return normalize_recognition_id(m.group(1))
    if path == "/api/files":
        ref = request.headers.get("referer") or ""
        ref_path = urlparse(ref).path or ""
        m = _RECO_PAGE.match(ref_path)
        if m:
            return normalize_recognition_id(m.group(1))
    return None


def request_has_public_recognition_access(request: Request, recognition_id: str) -> bool:
    pub = getattr(request.state, "recognition_public_id", None)
    want = normalize_recognition_id(recognition_id)
    return bool(pub and want and pub == want)


def public_file_allowed(recognition_id: str, resolved: Path) -> bool:
    root = _recognize_jobs_dir() / recognition_id
    try:
        target = resolved.resolve()
        root.resolve()
    except OSError:
        return False
    try:
        target.relative_to(root.resolve())
        return True
    except ValueError:
        pass
    staging = load_config_staging()
    if staging:
        try:
            target.relative_to(staging.resolve())
            return True
        except ValueError:
            pass
    return False


def load_config_staging() -> Optional[Path]:
    from drawing_review_service.config import load_config

    cfg = load_config()
    return (cfg.data_dir / "staging").resolve() if cfg.data_dir else None

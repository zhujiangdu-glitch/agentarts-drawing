"""config-schema-service 配置。"""

from __future__ import annotations

import os
from pathlib import Path

from drawing_review_service.config.loader import ReviewServiceConfig, load_config as _load_review_config

_SERVICE_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_CONFIG = _SERVICE_ROOT / "config" / "default.yaml"


def load_config(path: str | Path | None = None) -> ReviewServiceConfig:
    cfg_path = Path(
        path or os.environ.get("CONFIG_SCHEMA_CONFIG") or _DEFAULT_CONFIG
    ).expanduser().resolve()
    return _load_review_config(cfg_path)

"""识图和审图不再校验公司许可，也不再导入 htlicense。

保留原来的函数名，尺寸服务、文本服务和审图服务的调用点不用改。
"""

from __future__ import annotations

from typing import Any, Optional


class LicenseInvalid(Exception):
    """兼容旧的许可异常类型。当前流程不会再抛出它。"""

    def __init__(self, message: str, code: Any = None, label: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.label = label


def is_license_enabled() -> bool:
    return False


def ensure_license(module: Optional[str] = None) -> None:
    del module
    return None


def require_license(module: Optional[str] = None) -> None:
    del module
    return None


def register_license_exception_handler(app: Any) -> None:
    del app
    return None

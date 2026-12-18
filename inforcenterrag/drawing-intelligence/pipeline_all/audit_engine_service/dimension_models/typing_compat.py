# -*- coding: utf-8 -*-
"""类型注解兼容（Python 3.10 无 typing.Self）。"""

from __future__ import annotations

try:
    from typing import Self
except ImportError:  # Python < 3.11
    from typing_extensions import Self

__all__ = ["Self"]

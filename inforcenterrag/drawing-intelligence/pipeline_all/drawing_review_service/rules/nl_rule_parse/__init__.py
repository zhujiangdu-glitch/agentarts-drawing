# -*- coding: utf-8 -*-
"""自然语言规则 → 结构化条件解析 / 智能理解（供规则编辑器使用）。"""

from .parser import parse_natural_language
from .smart_validate import smart_validate_natural_language

__all__ = ["parse_natural_language", "smart_validate_natural_language"]

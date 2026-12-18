"""从标准切片抽取候选条文（gateway 兼容层）。"""

from standard_service.standards.extract import (
    _is_auth_error,
    _should_process_slice,
    extract_candidates_from_manifest,
)

__all__ = [
    "_is_auth_error",
    "_should_process_slice",
    "extract_candidates_from_manifest",
]

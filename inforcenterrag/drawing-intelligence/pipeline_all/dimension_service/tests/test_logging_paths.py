"""测试 dimension_service 日志路径解析（避免 logs/logs 嵌套）。"""

from __future__ import annotations

from pathlib import Path

from dimension_service.utils.logging_setup import _resolve_log_path, setup_logging


def test_resolve_log_path_strips_nested_file_dir(tmp_path):
    path = _resolve_log_path(tmp_path / "logs", "logs/dimension_service.log")
    assert path == (tmp_path / "logs" / "dimension_service.log").resolve()


def test_setup_logging_uses_flat_logs_dir(tmp_path):
    log_path = setup_logging(
        log_dir=tmp_path / "logs",
        log_file="dimension_service.log",
        console=False,
        force=True,
    )
    assert log_path == (tmp_path / "logs" / "dimension_service.log").resolve()
    assert log_path.parent.name == "logs"
    assert log_path.parent.parent == tmp_path.resolve()

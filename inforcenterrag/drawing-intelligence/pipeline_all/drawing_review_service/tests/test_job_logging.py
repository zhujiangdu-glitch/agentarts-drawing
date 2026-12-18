"""任务上下文日志单元测试。"""

from __future__ import annotations

import importlib

logging = importlib.import_module("logging")

from drawing_review_service.logging.job_context import JobLogFormatter, job_logger, setup_job_logging


def test_job_log_formatter_prefix() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello",
        args=(),
        exc_info=None,
    )
    record.job_label = "零件6.pdf"
    record.job_id = "37c8b67b08fd47aba76eaeb029ba9e98"
    record.stage = "parse"
    record.track = "text"
    formatted = JobLogFormatter("%(asctime)s %(levelname)s %(name)s: %(job_ctx)s%(message)s", datefmt="%Y-%m-%d %H:%M:%S").format(record)
    assert "任务=零件6.pdf" in formatted
    assert "id=37c8b67b" in formatted
    assert "阶段=解析" in formatted
    assert "子步骤=文本四块" in formatted
    assert formatted.endswith("hello")
    assert formatted.startswith("20")


def test_job_logger_emits_context(capsys) -> None:
    setup_job_logging(level=logging.INFO, console=True, log_file=None)
    log = job_logger("test.job", job_id="job99", job_label="测试任务", stage="audit")
    log.info("done")
    out = capsys.readouterr().out
    assert "任务=测试任务" in out
    assert "id=job99" in out
    assert "阶段=审核" in out
    assert "done" in out
    assert "INFO" in out

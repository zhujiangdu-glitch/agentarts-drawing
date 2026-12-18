# shared

产品级轻量库（文档 / 可选同步），与运行时 **`pipeline_all/pipeline_shared`** 不同：

| | `packages/shared` | `pipeline_shared` |
|--|-------------------|-------------------|
| 用途 | 如日志工具，与 gateway 模块对齐 | 文本四块 schema / parse_status / regions |
| 导入 | 按需 | `PYTHONPATH=pipeline_all` 下 `import pipeline_shared` |

当前与 `pipeline_all/drawing_review_service/logging/job_context.py` **保持同步**。

| 模块 | 说明 |
|------|------|
| `logging.py` | `job_logger` + `JobLogFormatter` + `setup_job_logging` |


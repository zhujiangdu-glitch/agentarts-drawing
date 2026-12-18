# pipeline_shared

运行时跨服务 **Python 契约**（随 `PYTHONPATH=pipeline_all` 导入）。

**上下游**：text-extract / audit-model / standard / gateway 编排读取解析产物时共用；**不是**独立进程。

| 模块 | 说明 |
|------|------|
| `text_area` | `TextAreaData` 等四块文本结构 |
| `text_parse_status` | 文本轨 parse_status 判定 |
| `text_regions` | 文本区域坐标辅助 |
| `model_registry` | 自研权重 `model_id` → `model_weights/` 路径 |

与产品级 `packages/contracts`（OpenAPI YAML）的区分见 [REPO_AND_SOURCE_OF_TRUTH §4](../../docs/REPO_AND_SOURCE_OF_TRUTH.md)。

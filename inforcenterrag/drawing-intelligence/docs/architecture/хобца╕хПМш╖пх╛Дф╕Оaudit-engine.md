# 审核双路径与 audit-engine

> Gateway **按规则类别自动分流**，无需任务级手动选引擎。

## 1. 两条路径（并存，非互相兜底）

| 路径 | 规则形态 | 执行方 | 端口 |
|------|----------|--------|------|
| **模型审核** | `rule_category=natural_language` | `audit-model-service` | 8071 |
| **代码审核** | `rule_category=structured` | `audit-engine-service` | 8075 |

实现：`drawing_review_service/jobs/manager.py` → `_partition_rules_by_engine` → 分别调用 client，再合并报告。

## 2. 报告区分

每条 `AuditResult` 带 `audit_engine`：

| 值 | 含义 | 报告 UI |
|----|------|---------|
| `model` | 模型审核 | 蓝色「模型审核」徽章 |
| `code` | 代码审核 | 绿色「代码审核」徽章 |

Excel 导出「审核明细」含「审核方式」列。

## 3. 规则编辑器 Schema 数据源

```
浏览器
  → GET gateway /api/rule-editor/schema
  → audit-engine-service GET /v1/rule-editor/schema
  → 权威 YAML：pipeline_all/audit_engine_service/config/drawing_audit_parameter_schema.yaml

浏览器
  → GET gateway /api/text-rule-editor/schema
  → audit-engine-service GET /v1/rule-editor/text-schema
  → 权威 YAML：pipeline_all/audit_engine_service/config/text_audit_parameter_schema.yaml
```

改 YAML 后重启（或热加载）audit-engine 即可；**不再**维护 dimension 侧 JSON 副本，也**不再**在 gateway 维护第二份 text schema。

`dimension-service` 只负责尺寸提取与分类；规则编辑器 schema 不属于其职责。

## 4. 历史名称

文档旧称 `audit-explain-service` 一律以 **`audit-engine-service`** 为准。

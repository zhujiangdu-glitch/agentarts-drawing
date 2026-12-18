# audit-engine-service

结构化规则的**可解释代码审核**（文本区 + 绘图区）。自然语言规则仍走 audit-model-service。

## 状态

| 项 | 说明 |
|----|------|
| 独立进程 | ✅ `pipeline_all/audit_engine_service` :8075 |
| Gateway 调用 | ✅ `POST /v1/audit/run`（`structured` 规则） |
| 核心代码 | ✅ `audit_engine_service/audit/` + `dimension_models/` |

## 代码位置

```
pipeline_all/audit_engine_service/
├── api/               # FastAPI
├── audit/             # 代码审核引擎
├── dimension_models/  # 尺寸参数拆解
├── rule_expand.py     # 结构化规则展开
├── report_map.py      # 聚合为 ReviewReport
└── config/            # drawing/text 审核 schema YAML
```

## 配置

`pipeline_all/config/audit-engine.yaml`；环境变量 `AUDIT_ENGINE_CONFIG`。  
Gateway 下游：`review-gateway.yaml` → `audit.audit_engine_service`。

## 契约

[packages/contracts/audit-engine.openapi.yaml](../../packages/contracts/audit-engine.openapi.yaml)

## 相关

- [服务边界](../../docs/architecture/服务边界与-gateway-职责.md)
- [审核双路径](../../docs/architecture/审核双路径与audit-engine.md)
- [仓库与源码真相](../../docs/REPO_AND_SOURCE_OF_TRUTH.md)

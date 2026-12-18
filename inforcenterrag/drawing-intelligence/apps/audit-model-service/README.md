# audit-model-service

LLM 文本区域审核 + VLM 标注 few-shot 审核。

## 状态（Phase 5 + 6+ c ✅）

| 项 | 说明 |
|----|------|
| 独立进程 | ✅ `pipeline_all/audit_model_service` :8071 |
| Gateway 调用 | ✅ `POST /v1/audit/run` |
| 核心代码 | ✅ `audit_model_service/audit/`；gateway 仅 `audit_model_client` + shim |

## 代码位置

```
pipeline_all/audit_model_service/
├── api/          # FastAPI
└── audit/        # 核心逻辑（已从 gateway 归位）
```

## 配置

`pipeline_all/config/audit-model.yaml`；Token 见 [配置参数说明](../../docs/engineering/配置参数说明.md)。

## 契约

[packages/contracts/audit-model.openapi.yaml](../../packages/contracts/audit-model.openapi.yaml)

## 相关

- [仓库与源码真相](../../docs/REPO_AND_SOURCE_OF_TRUTH.md)
- [IMPLEMENTATION_PLAN](../../docs/IMPLEMENTATION_PLAN.md) — Phase 6+ c / 8

# drawing-intelligence

智能审图产品根（隶属于 **InforCenterRAG** 仓库）。

| | |
|--|--|
| **日常开发 / 测试 / Git** | **本目录**（见 [DEVELOPMENT.md](DEVELOPMENT.md)） |
| **可运行源码（= apps 根）** | `pipeline_all/`（Phase 8：不迁入 `apps/`） |
| **规范与部署** | `docs/`、`deploy/`、`packages/` |
| apps/\* | 仅 README 导航 stub |

旧路径 `Langchain/pipeline_all` 仅作历史对照，请勿长期双改。

## 快速链接

- [开发说明 DEVELOPMENT.md](DEVELOPMENT.md)
- [仓库与源码真相](docs/REPO_AND_SOURCE_OF_TRUTH.md)
- [实施计划](docs/IMPLEMENTATION_PLAN.md)
- [Compose 部署](deploy/README.md)
- [服务边界](docs/architecture/服务边界与-gateway-职责.md)

## 模块地图

| 导航 stub | 实现（`pipeline_all/`） | 端口 |
|-----------|-------------------------|------|
| review-gateway | `drawing_review_service` | 8080 |
| eval-console | `eval_console_service` | 8091 |
| text-extract-service | `text_extract_service` | 8070 |
| dimension-service | `dimension_service` | 8068 |
| audit-model-service | `audit_model_service` | 8071 |
| audit-engine-service | `audit_engine_service` | 8075 |
| config-schema-service | `config_schema_service` | 8072 |
| standard-service | `standard_service` | 8073 |

审核分流：自然语言规则 → 8071；结构化规则 → 8075。见 [审核双路径](docs/architecture/审核双路径与audit-engine.md)。

遗留资产归属：`pipeline_shared/`（运行时共享）、`text_extract_service/assets/`（顶层入口 `text_coord/`）、`standard_service/paper2slices/`（顶层入口 `paper2slices/`）。

## 本地 / Compose

```bash
# 本地：见 DEVELOPMENT.md
export PYTHONPATH=$PWD/pipeline_all

# Compose（build context = 本产品根）
cd deploy && cp .env.example .env && docker compose up -d
```

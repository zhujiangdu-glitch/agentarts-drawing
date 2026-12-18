# 迁移说明

从 `drawing_review_service` 单体到多服务 + 产品根 `drawing-intelligence` 的路径映射与原则。

## 当前状态（Phase 6+ / 8 已完成）

| 维度 | 状态 |
|------|------|
| **独立进程** | text-extract 8070、dimension 8068、audit-model 8071、config-schema 8072、standard 8073 ✅ |
| **Gateway 代理** | `enabled=true` 时 HTTP 转发，`/api/*` 路径不变 ✅ |
| **核心代码归位** | 各 `*_service/` 内；gateway 保留 client + shim ✅ Phase 6+ |
| **apps 认主** | **`pipeline_all/` = apps 根**；`drawing-intelligence/apps/` 仅 README stub ✅ Phase 8 |
| **路径冻结** | Compose / `PYTHONPATH` / 镜像内 `/app/pipeline_all` **不因「目录好看」再迁** |

> 旧文档曾写「6+ 未归位 / Phase 8 物理迁入 apps」——已过时。

## 原则

1. **每步可运行**：保留 fallback（`enabled=false`）或软 import，不一次性删代码。
2. **数据目录不变**：`data/jobs/`、`unified_drawing.json`、`data/rules/` 格式稳定。
3. **契约先行**：HTTP 形状以 `packages/contracts/` 为准；运行时类型见 `pipeline_shared/`。
4. **配置先文档化**：见 [配置参数说明](docs/engineering/配置参数说明.md)。
5. **离线迁移优先路径稳定**：跨机验证见 [MIGRATION_VERIFY.md](deploy/MIGRATION_VERIFY.md)。

## 路径映射（现网）

| 能力 | 进程 | 核心代码 | 导航 stub |
|------|------|----------|-----------|
| review-gateway | :8080 | `pipeline_all/drawing_review_service` | `apps/review-gateway` |
| eval-console | :8091 | `pipeline_all/eval_console_service` | `apps/eval-console` |
| text-extract | :8070 | `pipeline_all/text_extract_service` | `apps/text-extract-service` |
| dimension | :8068 | `pipeline_all/dimension_service` | `apps/dimension-service` |
| audit-model | :8071 | `pipeline_all/audit_model_service/audit` | `apps/audit-model-service` |
| config-schema | :8072 | `pipeline_all/config_schema_service/template_config` | `apps/config-schema-service` |
| standard | :8073 | `pipeline_all/standard_service/standards` | `apps/standard-service` |
| 运行时共享 | — | `pipeline_all/pipeline_shared` | — |
| OpenAPI 契约 | — | `packages/contracts` | — |
| Demo web | gateway 同进程 | `drawing_review_service/web/` | — |

## 遗留资产归属（不独立起进程）

| 目录 | 归属 |
|------|------|
| `text_coord/` | → symlink → `text_extract_service/assets/`（002/fonts/layout_dec；曾用中文名） |
| `paper2slices/` | → symlink → `standard_service/paper2slices/`（`creat_md`） |
| `models_cache/` | 离线权重挂载；不进镜像 |

## Python 包名

```bash
cd drawing-intelligence
export PYTHONPATH="$PWD/pipeline_all"
# 或 cd pipeline_all 后同样 PYTHONPATH=.

python -m drawing_review_service.cli serve --port 8080
python -m text_extract_service
python -m dimension_service.serve
python -m audit_model_service
python -m config_schema_service
python -m standard_service
python -m eval_console_service
```

**保持现包名**；不因 Phase 8 做 rename。远期若物理迁入 `drawing-intelligence/apps/`，另开专项（非本阶段）。

## 配置迁移

| 配置块 | 归属服务 |
|--------|----------|
| `data_dir`, `queue`, 下游 URL | review-gateway |
| `parse.text_extract_service` | gateway → text-extract |
| `parse.dimension_service` | gateway → dimension |
| `audit.audit_model_service` | gateway → audit-model |
| `template_config.config_schema_service` | gateway → config-schema |
| `standards.standard_service` | gateway → standard |
| `llm` / `vlm` | shared.yaml；各服务 `_include` |
| `parse.text_coord_*` | 仅 fallback（enabled=false） |
| `ui.*` | review-gateway |

## 评测

- 业务 Demo：gateway `:8080`
- 量化实验：`eval_console_service` `:8091`（原则见服务内 `PRINCIPLES.md`）
- 历史评测文档索引：`pipeline_all/drawing_review_service/docs/eval/`（若仍存在）

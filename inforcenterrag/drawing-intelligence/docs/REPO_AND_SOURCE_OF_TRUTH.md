# 仓库与源码真相

> 产品根：**`InforCenterRAG/drawing-intelligence/`**（文档 + 部署 + `pipeline_all/` 可运行代码）。  
> Git 仓库：`InforCenterRAG`（TFS）。分机部署暂缓。

## 1. 目录职责（Phase 8）

| 路径 | 角色 |
|------|------|
| `drawing-intelligence/` | **产品根**：docs / deploy / packages / 导航 stub |
| `drawing-intelligence/pipeline_all/` | **= apps 根**：可运行源码真相（`*_service` + 共享/遗留资产） |
| `drawing-intelligence/apps/*/` | **仅 README 导航**，无 Python 实现；指向 `pipeline_all/...` |
| `drawing-intelligence/packages/contracts/` | 跨服务 **OpenAPI / JSON Schema**（对外契约） |
| `drawing-intelligence/packages/shared/` | 产品级轻量库（如日志）；与运行时 `pipeline_shared` 不同 |
| `InforCenterRAG/` 其它目录 | 原 RAG/Chatchat，与审图隔离 |

日常开发 / 测试 / commit：**以本产品根为准**，见 [DEVELOPMENT.md](../DEVELOPMENT.md)。

### 1.1 `pipeline_all/` 内部分层

| 类别 | 路径 | 说明 |
|------|------|------|
| **业务应用** | `*_service/`、`drawing_review_service/` | 独立进程；包名即模块名 |
| **运行时共享** | `pipeline_shared/` | 文本四块 schema / 解析状态 / 区域坐标 |
| **中央配置** | `config/` | `shared.yaml` + 各服务入口 yaml |
| **开源模型缓存** | `models_cache/` | Paddle 等可再生权重；**不进镜像**；Compose 挂载 |
| **自研权重** | `model_weights/` | 版面/目标检测等；`registry.yaml`；**入库** |
| **text-extract 资产** | `text_extract_service/assets/` | 002 VLM / fonts / layout_dec；顶层 `text_coord/` → symlink |
| **standard 切片库** | `standard_service/paper2slices/` | `creat_md`；顶层 `paper2slices/` → symlink |

## 2. 服务对照

| 能力 | 端口 | 实现 | 中央配置 |
|------|------|------|----------|
| gateway | 8080 | `pipeline_all/drawing_review_service` | `config/review-gateway.yaml` |
| eval-console | 8091 | `pipeline_all/eval_console_service` | `config/eval-console.yaml` |
| text-extract | 8070 | `pipeline_all/text_extract_service` | `config/text-extract.yaml` |
| dimension | 8068 | `pipeline_all/dimension_service` | `config/dimension-service.yaml` |
| audit-model | 8071 | `pipeline_all/audit_model_service` | `config/audit-model.yaml` |
| audit-engine | 8075 | `pipeline_all/audit_engine_service` | `config/audit-engine.yaml` |
| config-schema | 8072 | `pipeline_all/config_schema_service` | `config/config-schema.yaml` |
| standard | 8073 | `pipeline_all/standard_service` | `config/standard-service.yaml` |

**共享数据目录**（config-schema / standard 与 gateway 一致）：`pipeline_all/drawing_review_service/data/`（rules / template_config / standards / jobs）。

## 3. 依赖关系（勿当独立服务启动）

```
review-gateway ──HTTP──► text-extract / dimension / audit-model / audit-engine / config-schema / standard
text-extract ──────────► pipeline_shared + assets/ + models_cache + model_weights
dimension ─────────────► pipeline_shared + models_cache + model_weights
standard ──────────────► standard_service/paper2slices/creat_md + models_cache + pipeline_shared（标签）
audit-model ───────────► pipeline_shared
audit-engine ──────────► audit/ + dimension_models/ + config schema YAML
gateway fallback ──────► assets（经 `text_coord/` symlink）+ model_weights（text_extract.enabled=false）
```

## 4. `packages/contracts` vs `pipeline_shared`

| | `packages/contracts` | `pipeline_all/pipeline_shared` |
|--|----------------------|-------------------------------|
| 形态 | OpenAPI YAML / JSON Schema | Python 包（随 PYTHONPATH 导入） |
| 用途 | 跨团队 HTTP / 数据形状对齐 | 服务间共享类型与纯函数 |
| 消费者 | 文档、代码生成、联调对照 | text-extract / audit / standard / gateway |

## 5. 密钥与大文件

- 入库：`shared.yaml`（Token 为空）+ `*.local.yaml.example`
- 本机：`shared.local.yaml` / `vlm.local.yaml`（gitignore）
- 开源缓存 `models_cache/paddlex/`、标准 PDF、jobs：**不入库**
- 自研权重 `model_weights/**`（含 `*.pt`）：**入库**；换版改 `registry.yaml` 的 `active`

## 6. Compose

产品根内布局（**不是**「仓库根并列 pipeline_all」的旧说法）：

```bash
cd drawing-intelligence/deploy
cp .env.example .env   # 填 Token
# build context = 产品根（含 pipeline_all/）
docker compose build
docker compose up -d
```

离线迁移见 [MIGRATION_VERIFY.md](../deploy/MIGRATION_VERIFY.md)；**路径约定冻结为 `…/drawing-intelligence/pipeline_all/`**。

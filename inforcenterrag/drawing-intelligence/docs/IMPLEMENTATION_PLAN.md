# 实施计划

> 每阶段结束 demo 仍可运行。文档要求：**要点突出、简洁通俗**。

## 总览

```
Phase 0–2   文档 / 日志 / 编排基础
Phase 3     Redis + ARQ
Phase 4–5   text-extract、audit-model 独立进程
Phase 6     config-schema、standard 独立进程 + Demo/API 策略
Phase 6+    各服务「代码归位」（核心逻辑迁入服务目录）
Phase 7     Docker Compose 一键启动
Phase 8     契约认主：pipeline_all = apps 根（不物理迁入 drawing-intelligence/apps/）
```

## 进度

| 阶段 | 内容 | 状态 |
|------|------|------|
| 0 | 文档 + contracts 骨架 | ✅ |
| 1 | Monorepo 骨架 + 日志模块 | ✅ |
| 2 | JobManager / 编排 / 审核接入日志 | ✅ |
| 3 | Redis + ARQ | ✅ 基础版 |
| 4 | text-extract 独立（8070） | ✅ 含 ARQ 异步 |
| 5 | audit-model 独立（8071） | ✅ 基础版 |
| 6a | config-schema-service 独立（8072） | ✅ 薄壳 + gateway 代理 |
| 6b | standard-service 独立（8073） | ✅ 薄壳 + gateway 代理 |
| 6c | Gateway API 优先 + 内置 Demo UI | ✅ |
| 7 | Docker Compose（同机） | ✅ 含 GPU / 跨机迁移 |
| 7b | 开源模型离线缓存（P0） | ✅ `models_cache` + 挂载 + 打包脚本 |
| 7c | 自研权重 registry | ✅ `model_weights/` + `pipeline_shared.model_registry`；版面两轨共用 |
| 6+ a | config-schema 代码归位 | ✅ 核心在 `config_schema_service/template_config/`；gateway 保留 client + shim |
| 6+ b | standard 代码归位 | ✅ 核心在 `standard_service/standards/`；gateway 保留 client + shim |
| 6+ c | audit-model 代码归位 | ✅ 核心在 `audit_model_service/audit/`；gateway 保留 `audit_model_client` + shim |
| 6+ d | text-extract 依赖解耦 | ✅ 003 归位 + `pipeline_shared`（TextAreaData / text_parse_status / text_regions） |
| **6+** | **各服务代码归位（总）** | ✅ a–d 完成（gateway fallback 保留可选） |
| 6+ e | 标注 dimension 服务化 | ✅ `dimension_service`（:8068）+ ARQ(DB/3) + 中央配置 |
| **audit-engine** | 结构化规则代码审核（8075） | ✅ `audit_engine_service`；gateway 按 rule_category 分流 |
| **编排增强** | 双轨解析并行 + **分轨审核入队** | ✅ 文本/标注审核分 ARQ job，审完即释放 Worker |
| **生产 hardened** | 资源 limit、健康检查、日志/停机说明、dimension 入栈 | ✅ Compose 已落地（分机部署不做） |
| **8** | **`pipeline_all` = apps 根（文档分层）** | ✅ |
| **8c** | **遗留资产归位**（assets / paper2slices + symlink） | ✅ |

### 当前架构形态（Phase 6 完成后）

| 能力 | 独立进程 | 核心代码位置 | 说明 |
|------|----------|--------------|------|
| 文本四块 | ✅ 8070 | `text_extract_service/` | pipeline 归位；契约在 `pipeline_shared/`；gateway 保留 shim |
| 模型审核 | ✅ 8071 | `audit_model_service/audit/` | gateway 仅 `audit_model_client` + shim |
| 配置管理 | ✅ 8072 | `config_schema_service/template_config/` | gateway client + shim |
| 标准管理 | ✅ 8073 | `standard_service/standards/` | gateway client + shim |
| 标注提取 | ✅ 8068 | `dimension_service/` | 原 latest 归位；gateway `dimension_client` HTTP |
| 审核网关 | ✅ 8080 | `drawing_review_service/` | 编排 + 规则 + Demo |

---

## Phase 3 — Redis + ARQ ✅

- API 只入队，worker 跑 `parse + audit`
- 验收：并发提交不卡 API；`job.json` 格式不变

---

## Phase 4 — text-extract ✅

- `pipeline_all/text_extract_service`（FastAPI + 003 pipeline）
- gateway `parse.text_extract_service.enabled=true` 时 HTTP 调用

---

## Phase 5 — audit-model ✅

- `audit_model_service`，`POST /v1/audit/run`
- gateway `audit.audit_model_service.enabled=true` 时 HTTP 调用

---

## Phase 6 — config / standard / web ✅

| 子项 | 内容 |
|------|------|
| 6a | `config_schema_service`：8072，`/v1/template-config/*` |
| 6b | `standard_service`：8073，`/v1/standards/*` |
| 6c | 维持 `web/` Demo；对外只暴露 gateway `/api/*` |

**薄壳迁移**：先拆进程与 HTTP 边界，**暂不移动** `template_config/`、`standards/` 源码，降低回归风险。

---

## Phase 6+ — 代码归位（下一步开发项）

**目标**：各服务的处理代码物理上位于各自目录，便于开发、审查与部署；gateway 仅保留编排与 HTTP 代理。

### 6+ a — config-schema 代码归位

| 动作 | 从 | 到 |
|------|----|----|
| 迁移模块 | `drawing_review_service/template_config/` | `config_schema_service/`（或 `packages/config_schema/`） |
| gateway 保留 | `template_config/client.py` + 代理路由 | — |
| 共享依赖 | `vlm_helper`、token 池、retry | 抽到 `packages/shared` 或明确公共 import |

**验收**：删除 gateway 内对 `TemplateConfigManager` 的直接 import；8072 单测 + Demo「模板配置」页回归。

### 6+ b — standard 代码归位

| 动作 | 从 | 到 |
|------|----|----|
| 迁移模块 | `drawing_review_service/standards/` | `standard_service/` |
| 发布规则 | 仍写 `{data_dir}/rules/` | 与 gateway 共用 |
| 依赖 | `paper2slices`、`RuleRegistry`、`LlmClient` | 梳理公共库边界 |

**验收**：gateway 不再 import `StandardManager`；8073 单测 + Demo「标准管理」回归。

### 6+ c — audit-model 代码归位 ✅

| 动作 | 从 | 到 |
|------|----|----|
| 迁移模块 | `drawing_review_service/audit/`（除 client） | `audit_model_service/audit/` |
| gateway 保留 | `audit/audit_model_client.py` + shim 重导出 | — |

**验收**：8071 单测 + gateway 审核 fallback 仍可通过 shim 导入 `AuditDispatcher`。

### 6+ d — text-extract 依赖解耦 ✅

**为何 Phase 6+ 未单独强调 text-extract？**  
Phase 4 已是「**完整拆服务**」：FastAPI、ARQ worker、`pipeline/runner.py` 均在 `text_extract_service/` 内，**不属于** 6a/6b/5 那种「仅薄壳、核心仍在 gateway 包」的情况（见上文架构表）。

| 动作 | 说明 | 状态 |
|------|------|------|
| 003 脚本归位 | 迁入 `text_extract_service/pipeline/layout_ocr_vlm_pipeline.py`；旧路径兼容 shim | ✅ |
| 解除对 gateway 包的 import | `TextAreaData` / `text_parse_status` / `text_regions` → `pipeline_all/pipeline_shared/`；gateway 保留再导出 shim | ✅ |
| 删除 gateway fallback | `enabled=false` 时进程内跑 `text_coord.py`（可选，保留离线调试） | 可选，未做 |

**验收**：`pipeline_shared` 可被 text-extract / audit / standard / gateway 导入；`test_text_parse_status` + `test_text_regions` 通过。

### 原则

1. **一步一服务**，每步 demo 可跑  
2. **契约不变**：OpenAPI 与 gateway `/api/*` 路径不变  
3. **数据目录不变**：`data/jobs`、`data/rules` 等保持稳定  
4. 归位后以 Phase 8 确认：`pipeline_all` = apps 根（**不**强制迁入 `drawing-intelligence/apps/`）

---

## Phase 7 — Docker Compose ✅ 基础版（同机）

**做什么**：gateway、gateway-worker、redis、8070–8073/8075 下游同机多容器一键起。

**产物**

- `drawing-intelligence/deploy/Dockerfile`（分步 RUN：base → torch → ml → paddle → paddleocr）
- `drawing-intelligence/deploy/compose.yml`
- `drawing-intelligence/deploy/config/*.docker.yaml`
- `drawing-intelligence/deploy/scripts/build_image.sh`、`verify_stack.sh`
- [deploy/README.md](../deploy/README.md)、[MIGRATION_VERIFY.md](../deploy/MIGRATION_VERIFY.md)
- `pipeline_all/drawing_review_service/path_compat.py`（跨机路径映射）

**验收**

- `docker compose up -d` 后 Demo 页可创建任务、模板配置、标准导入
- 宿主机 `pipeline_all/drawing_review_service/data` 持久化 jobs/rules
- Token 经 `.env` 注入，不进镜像

**范围说明**：当前仅 **同机多容器**；分机部署暂不考虑。

**生产 hardened**：✅ 见上文；文档分层见 Phase 8（`pipeline_all` = apps 根）。  
**Phase 7 延伸**：GPU 镜像已验证；CPU 版已在 `10.0.62.250` 验证通过。

### 6+ e — 标注 dimension 服务化 ✅

- 正式包：`pipeline_all/dimension_service/`（由 `dimension_service_latest` 归位）
- 入口：`scripts/run_all.sh`（API+Worker）/ `run_server.sh` / `python -m dimension_service.serve`（**:8068**）
- 中央配置：`pipeline_all/config/dimension-service.yaml`（`_include` 包内 default + `queue` Redis **DB/3**）
- ARQ：`POST/GET /v1/jobs`；gateway `dimension_client` 优先 jobs 轮询，失败回退 sync upload
- Gateway：`parse.dimension_service.enabled` + `base_url`（默认本机 8068）；`annotation_source` 对齐新属性池 id
- 双轨解析：文本+标注并行提交；规则只需一轨时另一轨后台预跑（不阻塞审核）
- **分轨审核**：`TEXT_AREA` / `KNOWN_ANNOTATION` 各入队独立 ARQ job，审完释放 Worker；`audit_status` 分轨落盘
- 归档：`dimension_service_legacy/`、`dimension_service_new/`

---

## 生产 hardened ✅（同机；分机部署不做）

| 项 | 落地 |
|----|------|
| 资源 limit | `compose.yml` `mem_limit`/`cpus`；与 `queue.worker_processes` **共享容器配额**（见 deploy README §3.1） |
| 健康检查 | 各 HTTP `/health` + Worker Redis 探活；gateway `depends_on: service_healthy` |
| dimension 入栈 | `dimension` + `dimension-worker`；`config/dimension-service.docker.yaml`；Redis `/3` |
| 队列隔离 | `/1` gateway、`/2` text-extract、`/3` dimension |
| 日志/停机 | README §3.4；`verify_stack.sh` 含 8068 |

完成后 → Phase 8（`pipeline_all` = apps 根，路径冻结）。

---

## Phase 8 — `pipeline_all` = apps 根 ✅

**做什么（认主，不搬家）**：在文档与分层上明确可运行应用根是 `pipeline_all/`；`drawing-intelligence/apps/` 仅为命名/导航 stub。

**验收**

- 新人只看 [REPO_AND_SOURCE_OF_TRUTH](REPO_AND_SOURCE_OF_TRUTH.md) 能找到各服务真路径
- 资产已归位：`text_extract_service/assets/`、`standard_service/paper2slices/`（旧顶层路径保留 symlink）
- Compose / `PYTHONPATH` / 镜像内 `/app/pipeline_all` **根路径未改**；树内资产目录可随 Phase 8c 归位

**明确不做**

- 将 `*_service` 物理迁入 `drawing-intelligence/apps/`（远期可选，非本阶段）
- 删除旧路径 symlink（离线机/旧绝对路径仍可能依赖）

### Phase 8c — 遗留资产物理归位 ✅

| 项 | 结果 |
|----|------|
| C10 paper2slices | → `standard_service/paper2slices/`；顶层 symlink |
| C9 vlm 中文目录 | → `text_extract_service/assets/`；顶层入口改名为 **`text_coord/`** symlink |
| C11 真迁 apps/ | **不做**（与「pipeline_all = apps 根」冲突） |

---

## Phase 6c 方案摘要

- `drawing_review_service/web/` = Demo（HTML + JS，`fetch('/api/*')`）
- 文档：[review-gateway-api.md](engineering/review-gateway-api.md)
- **不做**：独立 Vite 工程（除非专职前端接手）

---

## 原则

1. 小步迁移，不一次性搬家  
2. 配置变更同步 [配置参数说明](engineering/配置参数说明.md)  
3. 代码注释写清「为什么」，尤其是编排、异步轨与服务边界（见 `.cursor/rules/`）  
4. Token 不进仓库、不进产物 JSON

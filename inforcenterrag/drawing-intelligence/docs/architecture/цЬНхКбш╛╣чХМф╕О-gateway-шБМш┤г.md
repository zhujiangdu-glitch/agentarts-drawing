# 服务边界与 Gateway 职责

> **认主（Phase 8）**：可运行代码在 `pipeline_all/`（= apps 根）；产品文档与 Compose 在 `drawing-intelligence/`。  
> `apps/*` 仅为导航 stub。详见 [仓库与源码真相](../REPO_AND_SOURCE_OF_TRUTH.md)。

## 1. 服务一览

```
                    ┌─────────────────────────────┐
                    │  浏览器 / 第三方前端 / 脚本   │
                    │  （只调 Gateway /api/*）     │
                    └──────────────┬──────────────┘
                                   │ HTTP
                    ┌──────────────▼──────────────────────────────────┐
                    │         review-gateway (:8080)                   │
                    │  REST · ARQ 入队 · 分轨编排 · 规则 · 报告 · Demo │
                    └─┬────┬────┬────┬────┬────┬──────────────────────┘
                      │    │    │    │    │    │
         ┌────────────┘    │    │    │    │    └────────────┐
         ▼                 ▼    ▼    ▼    ▼                 ▼
  text-extract      dimension  audit-  audit-  config-   standard
  :8070 (+ARQ/2)    :8068      model   engine  schema    :8073
                    (+ARQ/3)   :8071   :8075   :8072
                         Redis（按 DB 隔离队列）

  eval-console :8091 ──HTTP──► gateway（评测编排；独立 UI）
```

| 服务 | 职责 | 实现目录 | 端口 |
|------|------|----------|------|
| **review-gateway** | 对外 REST、编排、规则、报告、Demo | `pipeline_all/drawing_review_service` | 8080 |
| **eval-console** | 量化实验（数据集 / Run / 报告） | `pipeline_all/eval_console_service` | 8091 |
| **text-extract-service** | 版面→OCR→VLM 四块 | `pipeline_all/text_extract_service` | 8070 |
| **dimension-service** | 标注检测与结构化 | `pipeline_all/dimension_service` | 8068 |
| **audit-model-service** | 自然语言规则的 LLM/VLM 审核 | `pipeline_all/audit_model_service` | 8071 |
| **audit-engine-service** | 结构化规则的可解释代码审核 | `pipeline_all/audit_engine_service` | 8075 |
| **config-schema-service** | 模板与审查属性 schema | `pipeline_all/config_schema_service` | 8072 |
| **standard-service** | 标准 PDF 与草稿规则 | `pipeline_all/standard_service` | 8073 |

## 2. 依赖箭头（库 / 数据，非 HTTP）

```
review-gateway
  ├── HTTP → text-extract / dimension / audit-model / audit-engine / config-schema / standard
  ├── 共享盘 → drawing_review_service/data/（jobs · rules · template_config · standards）
  └── fallback 时 → text_extract_service/assets/ + model_weights（经顶层 `text_coord/` symlink）

text-extract  → pipeline_shared + assets/ + models_cache + model_weights
dimension     → pipeline_shared + models_cache + model_weights
audit-model   → pipeline_shared
audit-engine  → 包内 audit/ + dimension_models/ + config schema YAML
config-schema → 共享 data/template_config/
standard      → standard_service/paper2slices/creat_md + models_cache + pipeline_shared（标签）
eval-console  → HTTP gateway；本地 eval/datasets · eval/runs
```

**勿**把 `pipeline_shared`、资产目录、`paper2slices` 当独立服务启动。顶层 `text_coord/`、`paper2slices/` 仅为 **symlink**（导航/兼容入口）。

## 3. review-gateway **包含**

| 模块 | 说明 |
|------|------|
| 任务 API | 上传、创建 Job、查询状态/报告、历史列表 |
| 任务队列入口 | 写入 Redis ARQ（替代 daemon 线程） |
| 编排器 | 分轨解析（text / dimension）+ 分轨审核入队；再聚合报告 |
| **规则中心** | 规则 CRUD、结构化/自然语言录入、与审核任务绑定 |
| 报告 API | 聚合 parse + audit 结果供前端展示（含模型/代码审核标识） |
| 内置 Demo UI | `web/` 挂载在 `/` 与 `/static`；第三方可自写 UI 只调 API |

## 4. review-gateway **不包含**

| 能力 | 归属 |
|------|------|
| 版面检测 / OCR / VLM 四块 pipeline | text-extract-service |
| YOLO 标注检测 | dimension-service |
| LLM/VLM 审核推理 | audit-model-service |
| 尺寸参数拆解、结构化规则判定 | audit-engine-service |
| 模板 VLM 抽字段、schema 管理 | config-schema-service |
| 标准 PDF 切片与 LLM 草稿规则 | standard-service |
| 量化实验控制台 | eval-console-service |
| 独立前端构建工程（可选） | 将来可选；**当前不强制** |

## 5. 两条审核路径

| 路径 | 输入 | 执行方 | 与 GT 对应 |
|------|------|--------|------------|
| **模型审核** | `unified_drawing.json` + 自然语言规则 | audit-model-service | GT-C |
| **代码审核** | 解析产物 + 结构化规则 + schema | audit-engine-service | 可解释判定（不单独量化） |

二者为**并存能力**，非兜底关系。Gateway **按规则 `rule_category` 自动分流**（`natural_language`→model，`structured`→engine），**不提供**任务级手动选引擎。详见 [审核双路径与audit-engine](审核双路径与audit-engine.md)。

## 6. 配置 / 标准 / 标注

配置与标准已独立进程（6a/6b + 归位）；标注为 `dimension-service`（6+ e）。Gateway 仅 HTTP client + 编排。

## 7. 契约：`packages/contracts` vs `pipeline_shared`

| | `packages/contracts` | `pipeline_all/pipeline_shared` |
|--|----------------------|-------------------------------|
| 形态 | OpenAPI YAML / JSON Schema | Python 包 |
| 用途 | 跨团队 HTTP / 数据形状对齐 | 服务间共享类型与纯函数 |
| 消费者 | 文档、代码生成、联调对照 | text-extract / audit / standard / gateway |

跨服务 HTTP 契约目录：`drawing-intelligence/packages/contracts/`。  
运行时共享类型：`pipeline_all/pipeline_shared/`（见该目录 README）。

## 8. 与现有代码映射

| 服务 | 进程 | 核心代码 | 状态 |
|------|------|----------|------|
| review-gateway | :8080 | `drawing_review_service` | ✅ |
| eval-console | :8091 | `eval_console_service` | ✅ |
| text-extract | :8070 | `text_extract_service` + shared + `assets/` | ✅ |
| dimension | :8068 | `dimension_service` | ✅ |
| audit-model | :8071 | `audit_model_service/audit` | ✅ |
| audit-engine | :8075 | `audit_engine_service/audit` | ✅ |
| config-schema | :8072 | `config_schema_service/template_config` | ✅ |
| standard | :8073 | `standard_service/standards` + `paper2slices/` | ✅ |
| Demo web | gateway 同进程 | `drawing_review_service/web` | ✅ |

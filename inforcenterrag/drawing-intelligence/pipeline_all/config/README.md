# 统一配置目录

各业务服务配置集中在此，**Token / LLM / VLM 只维护一份**（`shared.yaml` + 本机 `shared.local.yaml`）。

## 文件说明

| 文件 | 端口 | 用途 |
|------|------|------|
| `shared.yaml` | — | 跨服务：llm（审核）/ vlm（解析）/ logging / 默认 redis / models_cache |
| `shared.local.yaml` | — | 本机生效：`_include` + `llm` + `vlm`（gitignore；见 `.example`） |
| `provider_secrets.local.yaml` | — | 可选：跨平台 Token 仓库（运行时不读；gitignore） |
| `providers/` | — | 提供商预设（autodl、hoteamsoft、seetacloud）；由 local `_include` |
| `review-gateway.yaml` | 8080 | 网关：audit/parse、ARQ 队列（下游 URL 自动推导） |
| `review-gateway.local.yaml` | — | 本机 Gateway：端口、CAD 地址、队列等（gitignore；见 `.example`） |
| `text-extract.yaml` | 8070 | 文本四块：`layout_model_id`、Redis DB/2 |
| `dimension-service.yaml` | 8068 | 标注服务：端口、Redis DB/3（_include 包内 default → vlm.local） |
| `orientation-service.yaml` | 8069 | 方向校正：layout 调 8068、PP-LCNet 投票 |

自研检测权重在同级 **`ai-model-service/model_weights/registry.yaml`**；应用仓只调 HTTP，不再 COPY / 软链权重。
| `audit-model.yaml` | 8071 | 模型审核（自然语言规则）：规则目录、视觉并行参数 |
| `audit-engine.yaml` | 8075 | 代码审核（结构化规则）：schema 路径、日志 |
| `config-schema.yaml` | 8072 | 模板配置：共用 gateway data |
| `standard-service.yaml` | 8073 | 标准管理：共用 gateway data |
| `eval-console.yaml` | 8091 | 量化实验：eval_root、调 gateway |

各 YAML 内已对关键键加行内注释；更完整说明见 [配置参数说明](../../docs/engineering/配置参数说明.md)。

## 用法

服务入口 yaml 通过 `_include` 引用（相对路径）：

```yaml
# drawing_review_service/config/default.yaml
_include: ../../config/review-gateway.yaml
```

环境变量可指向任意入口文件：

- `REVIEW_CONFIG` → `review-gateway.yaml`
- `TEXT_EXTRACT_CONFIG` → `text-extract.yaml`
- `AUDIT_MODEL_CONFIG` → `audit-model.yaml`
- `AUDIT_ENGINE_CONFIG` → `audit-engine.yaml`
- `PIPELINE_CONFIG` / `DIMENSION_CONFIG` → `dimension-service.yaml`
- `ORIENTATION_CONFIG` / `PIPELINE_CONFIG` → `orientation-service.yaml`

## 合并规则

1. 先递归加载 `_include` 文件  
2. 当前文件中的键**覆盖**被 include 的同名键（dict 深度合并）  
3. 禁止循环 `_include`  
4. `*.local.yaml` 不存在则跳过（不报错）

## 新增服务

1. 在 `shared.yaml` 中**不要**重复 token  
2. 新建 `your-service.yaml`，首行 `_include: [shared.yaml, shared.local.yaml]`  
3. 只写该服务独有项（端口、数据目录、日志文件名等），并为键加简短注释  

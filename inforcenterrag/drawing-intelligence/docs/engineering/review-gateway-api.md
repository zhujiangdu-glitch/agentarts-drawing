# review-gateway 对外 API 说明

> 第三方前端、脚本或其它系统**只需对接本 gateway**，无需直接访问 text-extract、audit-model、audit-engine 等下游服务（除非做专项联调）。

## 1. 基址与文档

| 项 | 值 |
|----|-----|
| 默认地址 | `http://127.0.0.1:8080`（以你本地 `serve` 端口为准） |
| API 前缀 | `/api/*` |
| 产物文件 | `/files?path=...`（读 `data/jobs/` 等磁盘路径，gateway 代理） |
| 交互式文档 | `GET /docs`（FastAPI Swagger UI） |
| 健康检查 | `GET /health` |

内置 Demo 页：`GET /` → `web/index.html`（可选；生产可只用 API）。

## 2. 核心流程（审核任务）

```
任意前端  →  POST /api/jobs（或 upload / run-batch）
         →  GET  /api/jobs/{id} 轮询
         →  GET  /api/jobs/{id}/parse、报告字段

gateway Worker  →  text-extract / dimension（解析）
               →  按规则类别分流：
                    natural_language → audit-model-service :8071
                    structured       → audit-engine-service :8075
```

### 常用接口

| 方法 | 路径 | 用途 |
|------|------|------|
| POST | `/api/jobs/upload` | 上传单文件并创建任务 |
| POST | `/api/jobs/run` | 指定规则包，解析+审核 |
| POST | `/api/jobs/parse-batch-file` | 批量：先解析多页 |
| POST | `/api/jobs/{job_id}/rerun` | 对已有 job 重新跑（常仅审核） |
| GET | `/api/jobs` | 历史任务列表 |
| GET | `/api/jobs/{job_id}` | 任务详情（含 status、report 摘要） |
| GET | `/api/jobs/{job_id}/parse` | 解析页：四块文本、标注、可视化数据 |
| GET | `/api/jobs/{job_id}/report/export` | 导出审核报告 |
| DELETE | `/api/jobs/{job_id}` | 删除任务 |

任务状态：`pending` → `parsing` / `auditing` → `done` / `failed`（详见 `architecture/消费链路与任务状态机.md`）。

## 3. 规则中心

| 方法 | 路径 | 用途 |
|------|------|------|
| GET | `/api/rules` | 规则列表 |
| POST | `/api/rules` | 新建规则（自然语言或结构化） |
| PUT | `/api/rules/{rule_id}` | 更新 |
| DELETE | `/api/rules/{rule_id}` | 删除 |
| GET | `/api/rule-packages` | 规则包 |
| GET | `/api/rule-editor/schema` | 绘图区条件编辑器 schema（经 audit-engine） |
| GET | `/api/text-rule-editor/schema` | 文本区条件编辑器 schema（经 audit-engine） |

## 4. 配置管理 / 标准管理

Gateway 对外路径**不变**；下游已独立为微服务时，gateway 按配置 HTTP 代理。

| Gateway 路径 | 下游（enabled=true） | 默认端口 |
|--------------|----------------------|----------|
| `/api/template-config/*` | config-schema-service `/v1/template-config/*` | 8072 |
| `/api/standards/*` | standard-service `/v1/standards/*` | 8073 |

### template-config

| 方法 | Gateway 路径 | 说明 |
|------|--------------|------|
| GET | `/api/template-config` | 字段 schema + 模板列表 + 抽取 job 状态 |
| POST | `/api/template-config/upload` | multipart，一个或多个 PDF |
| PATCH | `/api/template-config/fields` | 更新 title_block / bom / revisions 字段 |
| DELETE | `/api/template-config/templates/{template_id}` | 删除模板 |

### standards

| 方法 | Gateway 路径 | 说明 |
|------|--------------|------|
| GET | `/api/standards` | 标准任务列表 |
| GET | `/api/standards/{id}` | 详情（含草稿） |
| GET | `/api/standards/{id}/slices` | 切片 manifest |
| POST | `/api/standards/upload` | 上传 PDF，**异步**跑切片→抽取→映射 |
| PUT | `/api/standards/{id}/drafts/{draft_id}` | 编辑草稿 |
| DELETE | `/api/standards/{id}/drafts/{draft_id}` | 删除草稿 |
| POST | `/api/standards/{id}/publish` | 发布到 rules 库 |
| DELETE | `/api/standards/{id}` | 删除标准任务 |

配置开关见 `review-gateway.yaml` 中 `template_config.config_schema_service`、`standards.standard_service`（`enabled` 默认 `false` 时 gateway 进程内直接调 Manager）。

契约：`packages/contracts/config-schema.openapi.yaml`、`standard.openapi.yaml`。

## 5. 元信息

`GET /api/meta` 返回 UI 开关等，例如 `ui.report_rerun_enabled`（与 `review-gateway.yaml` 中 `ui` 段一致）。

## 6. 与下游服务的关系

| 服务 | 谁调用 | 前端是否要调 | 默认端口 |
|------|--------|--------------|----------|
| text-extract-service | gateway / worker | **否** | 8070 |
| dimension-service | gateway / worker | **否** | 8068 |
| audit-model-service | gateway / worker | **否** | 8071 |
| audit-engine-service | gateway / worker | **否** | 8075 |
| config-schema-service | gateway 代理 | **否** | 8072 |
| standard-service | gateway 代理 | **否** | 8073 |

前端只认 **gateway 的 `/api/*`** 即可。

## 7. 跨域（CORS）

当前 gateway **未默认开启 CORS**。若前端与 API **不同端口/域名**：

- 开发：用 Nginx 或 Vite 把 `/api` 反代到 gateway；或
- 以后在 gateway 增加可配置的 CORS（按需再做）。

同域部署（Nginx 同一 host 提供静态页 + 反代 `/api`）则无需 CORS。

## 8. 可选方案（将来要给专职前端时）

不必现在做。若需要独立前端工程，参考 `前后端分离与测试部署.md` 中的 Vite 方案；**当前选择是维持 gateway 内置 Demo + 本文档**。

## 9. 契约与类型

- 跨服务 JSON 形状：`packages/contracts/`（text-extract、audit-model、audit-engine、config-schema、standard 等）
- Gateway 聚合模型：见 `data/核心数据结构.md` 中 `job.json`、`unified_drawing`、`ReviewReport`

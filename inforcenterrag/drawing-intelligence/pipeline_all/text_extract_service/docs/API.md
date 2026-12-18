# 文本区域信息提取服务 HTTP API

> 版本：0.1.0  
> 适用对象：前端 / 集成方 / Gateway  
> 服务实现：`text_extract_service/api/app.py`（FastAPI）  
> 交互文档：启动后访问 `http://<host>:8070/docs`（Swagger）  
> 契约草稿：`packages/contracts/text-extract.openapi.yaml`

与 **尺寸识别服务**（`dimension_service/docs/API.md`，端口 **8068**）的 `/v1/jobs` 用法对齐：同机共享盘路径入队、轮询查询；本服务只做**单页页图**的文本四块提取。

---

## 1. 基本信息

| 项 | 说明 |
|----|------|
| 默认地址 | `http://<host>:8070`（见 `config/text-extract.yaml` 的 `server.port`） |
| 协议 | HTTP/HTTPS |
| 数据格式 | JSON；上传接口为 `multipart/form-data` |
| 字符编码 | UTF-8 |
| 支持输入 | **单页页图**（共享路径）或 **上传** 图片/PDF（PDF 按页转 PNG，单次处理一页） |
| 提取内容 | 标题栏 / 明细栏 / 变更栏 / 技术要求（Layout → OCR → VLM） |

### 1.1 启动

在 `drawing-intelligence/pipeline_all` 集成环境下：

```bash
cd pipeline_all
export PYTHONPATH=.

# 推荐：API + Worker 同开（queue.enabled=true 时必须有 Worker）
bash text_extract_service/scripts/run_all.sh

# 或分终端
bash text_extract_service/scripts/run_server.sh
bash text_extract_service/scripts/run_workers.sh

# 等价 API
python -m text_extract_service
```

环境变量（可选）：

| 变量 | 说明 |
|------|------|
| `TEXT_EXTRACT_CONFIG` | 配置文件路径；默认 `text_extract_service/config/default.yaml`（再 `_include` 到 `pipeline_all/config/text-extract.yaml`） |
| `TEXT_EXTRACT_REDIS_URL` | 覆盖 yaml 中 `queue.redis_url` |
| `VLM_API_BASE_URL` / `VLM_MODEL_NAME` / `VLM_API_TOKEN` | 覆盖 VLM 端点与密钥（见 `config/shared.local.yaml`） |

健康检查：

```bash
curl -sS http://127.0.0.1:8070/health
```

### 1.2 配置合并顺序

1. `pipeline_all/config/shared.yaml`（经 `text-extract.yaml` 的 `_include`）
2. `pipeline_all/config/shared.local.yaml`（本机 Token/端点，可选，gitignore）
3. `pipeline_all/config/text-extract.yaml`（端口、队列、pipeline、版面模型）

**页图 DPI**（`text-extract.yaml`）：

```yaml
pipeline:
  raster_dpi: 150   # 请求体 dpi 未传时使用
```

**异步队列**（Gateway 同机集成时常开）：

```yaml
queue:
  enabled: true
  redis_url: redis://127.0.0.1:6379/2   # 与 gateway(/1)、dimension(/3) 分库
  worker_processes: 7
  max_jobs: 1
  job_timeout_sec: 3600
```

队列启用时必须同时有 Worker（`run_all.sh` 或 `run_workers.sh`）。

### 1.3 与 dimension 对照

| 项 | text-extract | dimension |
|----|--------------|-----------|
| 默认端口 | **8070** | **8068** |
| Redis 库（示例） | `/2` | `/3` |
| 主路径 | `POST /v1/jobs` + `GET /v1/jobs/{id}` | 同左 |
| 同步调试 | `POST /v1/extract/sync` | `POST /v1/dimension/extract` 等 |
| 上传 multipart | `POST /v1/extract/upload` | `POST /v1/dimension/extract/upload` |
| 多页 PDF | 上传可传 PDF，**单次只处理一页**（`pages` 取第一页） | 支持 PDF + 多页 `pages` |
| 结果字段 | 顶层 `text_areas` + `artifacts` | 嵌套 `result.pages[]` |

---

## 2. 接口一览

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/health` | 健康检查 |
| `POST` | `/v1/jobs` | 创建文本提取任务（共享路径；队列启用时 **202**） |
| `GET` | `/v1/jobs/{task_id}` | 查询任务状态与结果 |
| `POST` | `/v1/extract/sync` | 按**服务器本地路径**同步提取 |
| `POST` | `/v1/extract/upload` | **上传文件**同步提取（图片或 PDF） |

### 调用方式选型

| 场景 | 推荐接口 |
|------|----------|
| Gateway / 审图服务，页图已在共享盘 | `POST /v1/jobs` + 轮询 `GET /v1/jobs/{task_id}` |
| 前端 / 联调脚本，本地有文件 | `POST /v1/extract/upload` |
| 批处理，路径在服务器 | `POST /v1/extract/sync` 或 `/v1/jobs` |
| 本地调试、关掉队列 | `POST /v1/jobs`（直接 **200**）或 sync / upload |

> **Gateway 行为**：`drawing_review_service.parse.text_extract_client` 只走 `/v1/jobs` + 轮询；`parse.text_extract_service.enabled=false` 时回退进程内 `text_coord`，不调本服务。

### 处理流程（单页）

```
共享盘页图 PNG
  → Layout（RT-DETR 等）裁块
  → OCR（PaddleOCR）
  → VLM 打标 / 四块字段抽取与后处理
  → 写入 output_dir/text_coord/
  → 返回 text_areas + artifacts
```

产物目录结构（相对 `output_dir`）：

```
text_coord/
  coord_meta.json          # 页尺寸、crops、ocr_data、text_area_regions
  page_001/
    stage2_crops/          # 裁片与 meta
    stage3_ocr/            # OCR JSON
    final/merged.json      # 四块合并结果
```

---

## 3. 健康检查

### `GET /health`

**响应示例：**

```json
{
  "status": "ok",
  "service": "text-extract-service",
  "queue": "True"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | `string` | `"ok"` 表示服务正常 |
| `service` | `string` | 服务标识 |
| `queue` | `string` | 字符串 `"True"` / `"False"`，是否启用 ARQ 队列 |

```bash
curl -sS http://127.0.0.1:8070/health
```

---

## 4. 异步任务（共享磁盘路径）

与 dimension `/v1/jobs` 对齐，供 Gateway 等同机集成方使用。

### `POST /v1/jobs`

**请求头：** `Content-Type: application/json`

**请求体：**

```json
{
  "image_path": "/data/staging/job_xxx/pages/page_001.png",
  "output_dir": "/data/staging/job_xxx/pages/page_001",
  "job_id": "optional-custom-id",
  "job_label": "page_001.png",
  "dpi": 150
}
```

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `image_path` | `string` | 是 | — | 服务器可读的**页图**绝对路径 |
| `output_dir` | `string` | 是 | — | 产物根目录；实际写入其下 `text_coord/` |
| `job_id` | `string` | 否 | 自动生成 UUID hex | 自定义任务 id；Gateway 常传入审图 job/page id |
| `job_label` | `string` | 否 | 文件名 | 日志/展示名 |
| `dpi` | `integer` | 否 | 配置 `pipeline.raster_dpi` | 光栅化/坐标相关 DPI |

**响应（`ExtractResponse`）：**

| HTTP | `status` | 说明 |
|------|----------|------|
| `200` | `done` / `failed` | 队列未启用（或无 Redis），**同步**执行完成 |
| `202` | `pending` | 已入队，需轮询 `GET /v1/jobs/{task_id}` |
| `400` | — | 图像路径不存在等 |
| `500` | — | 同步执行异常 |
| `503` | — | 入队失败（如 Redis 不可用） |

**入队成功示例（202）：**

```json
{
  "task_id": "abc123def456",
  "status": "pending",
  "error_message": "",
  "parse_warnings": [],
  "text_areas": {},
  "artifacts": {}
}
```

**同步完成示例（200，`queue.enabled=false`）：**

```json
{
  "task_id": "abc123def456",
  "status": "done",
  "error_message": "",
  "parse_warnings": [],
  "text_areas": {
    "title_block": [
      {
        "label": "图号",
        "value": "ABC-001",
        "ocr_line_indices": [0, 1],
        "box": [100, 200, 400, 260]
      }
    ],
    "bom": [
      {
        "序号": "1",
        "名称": "支承头",
        "单件重量": "1.91",
        "总计重量": "1.91"
      }
    ],
    "revisions": [],
    "technical_requirements": [
      { "text": "未注圆角 R1", "ocr_line_indices": [3] }
    ]
  },
  "artifacts": {
    "text_output_dir": "/data/staging/.../text_coord",
    "text_coord_dir": "/data/staging/.../text_coord/page_001",
    "text_merged_json": "/data/staging/.../text_coord/page_001/final/merged.json",
    "text_coord_meta": "/data/staging/.../text_coord/coord_meta.json",
    "title_block_json": "/data/staging/.../text_coord/page_001/final/merged.json"
  }
}
```

任务元数据持久化在 `text_extract_service/data/tasks/{task_id}.json`（相对服务 `data_dir`）。

```bash
curl -sS -X POST http://127.0.0.1:8070/v1/jobs \
  -H "Content-Type: application/json" \
  -d '{
    "image_path": "/data/staging/page_001.png",
    "output_dir": "/data/staging/page_001",
    "job_id": "demo-page-001",
    "job_label": "page_001.png",
    "dpi": 150
  }'
```

### `GET /v1/jobs/{task_id}`

**响应示例（进行中）：**

```json
{
  "task_id": "abc123def456",
  "status": "running",
  "error_message": "",
  "parse_warnings": [],
  "text_areas": {},
  "artifacts": {}
}
```

**响应示例（完成）：** 同同步完成体，`status` 为 `done` 或 `failed`，并填充 `text_areas` / `artifacts`。

**任务状态：** `pending` → `running` → `done` | `failed`

| HTTP | 说明 |
|------|------|
| `200` | 成功返回任务状态 |
| `404` | 任务不存在 |

**轮询示例（Gateway 典型间隔 2s，总超时默认 900s）：**

```bash
TASK_ID="abc123def456"
curl -sS "http://127.0.0.1:8070/v1/jobs/${TASK_ID}"
```

---

## 5. 同步提取（调试）

### `POST /v1/extract/sync`

行为与 `POST /v1/jobs` 在 **队列关闭** 时相同：校验路径后在线程池中跑完整 pipeline，阻塞至结束。适合小图调试；生产集成优先 `/v1/jobs` 异步。

**请求体：** 同 §4（`ExtractRequest`）。

**响应：** `200` + 完整 `ExtractResponse`；失败 `400`（文件不存在）/ `500`（执行异常）。

```bash
curl -sS -X POST http://127.0.0.1:8070/v1/extract/sync \
  -H "Content-Type: application/json" \
  -d '{
    "image_path": "/data/staging/page_001.png",
    "output_dir": "/data/staging/page_001",
    "dpi": 150
  }'
```

> OpenAPI 契约中该路径可能标为 deprecated，但服务仍保留，便于无 Redis 联调。

---

## 6. 上传文件提取（同步）

### `POST /v1/extract/upload`

通过 `multipart/form-data` 上传图片或 PDF，**无需共享盘路径**。对齐 dimension 的 `/v1/dimension/extract/upload`。

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `file` | `file` | 是 | — | `.pdf` 或常见图片（png/jpg/jpeg/bmp/tif/tiff/webp） |
| `dpi` | `string`/`int` | 否 | 服务 `raster_dpi` | 光栅化 DPI |
| `job_label` | `string` | 否 | 文件名 | 任务展示名 |
| `pages` | `string` | 否 | PDF 默认第 **1** 页 | **仅 PDF**：页码（1-based），如 `"1"` 或 `"1,2"`；**多页时只处理第一页**，其余写入 `parse_warnings` |

每次上传在 `data_dir/uploads/<uuid>/` 下创建独立目录：

```
<data_dir>/uploads/<uuid>/
├── input.png            # 或 input.pdf
├── _pdf_pages/          # PDF 转图（如有）
│   └── page_001.png
└── output/
    └── text_coord/      # 与路径接口相同的产物树
```

**响应：** 与其它接口相同的 `ExtractResponse`；额外常见 artifact 键：

| 键 | 说明 |
|----|------|
| `upload_work_root` | 本次上传工作目录 |
| `upload_image_path` | 实际送入 pipeline 的页图路径 |

| HTTP | 说明 |
|------|------|
| `200` | 提取结束（`status` 可能为 `done` / `failed`） |
| `400` | 空文件、不支持类型、PDF 页码非法等 |
| `500` | pipeline 执行异常 |

**cURL：**

```bash
curl -X POST "http://127.0.0.1:8070/v1/extract/upload" \
  -F "file=@/path/to/page.png" \
  -F "dpi=150"

# PDF 指定第 1 页
curl -X POST "http://127.0.0.1:8070/v1/extract/upload" \
  -F "file=@/path/to/drawing.pdf" \
  -F "pages=1" \
  -F "dpi=150"
```

**前端 fetch：**

```javascript
const form = new FormData();
form.append("file", imageOrPdfFile);
form.append("dpi", "150");
form.append("pages", "1"); // 仅 PDF 需要

const res = await fetch("http://127.0.0.1:8070/v1/extract/upload", {
  method: "POST",
  body: form,
});
const data = await res.json();
// data.text_areas / data.artifacts（顶层，不包在 result）
```

> **注意**：upload 在 **API 进程内同步**执行，耗时可与整页 VLM 相当（建议客户端超时 ≥ 600s）。生产高并发仍优先共享盘 + `/v1/jobs` + Worker。

---

## 7. 响应字段说明

### 7.1 `ExtractResponse` 顶层

| 字段 | 类型 | 说明 |
|------|------|------|
| `task_id` | `string` | 任务 id |
| `status` | `string` | `pending` / `running` / `done` / `failed` |
| `error_message` | `string` | 失败或「部分区域失败」说明；成功多为空 |
| `parse_warnings` | `string[]` | 警告列表（常含 `error_message`） |
| `text_areas` | `object` | 文本区结构化结果，见 §7.2 |
| `artifacts` | `object` | 落盘路径映射，见 §7.3 |

> 与 dimension 不同：结果**不**包在 `result` 里，直接挂在响应顶层。

### 7.2 `text_areas`（文本区）

| 键 | 类型 | 含义 |
|----|------|------|
| `title_block` | `object[]` | 标题栏字段行 |
| `bom` | `object[]` | 明细栏行 |
| `revisions` | `object[]` | 变更栏行 |
| `additional_block` | `object[]` | 附加栏字段行（KV，同标题栏形） |
| `technical_requirements` | `object[]` \| `null` | 技术要求条目 |

#### 标题栏 / 附加栏行（常见）

| 字段 | 说明 |
|------|------|
| `label` | 字段名（标题栏如「图号」「比例」；附加栏如「底图总号」「设计」） |
| `value` | 字段值；可为空 |
| `ocr_line_indices` | 关联 OCR 行下标 |
| `box` | 可选，坐标框 |

#### 明细栏行（常见）

列名为表头中文（如「序号」「名称」「单件重量」「总计重量」等）；后处理会规范化嵌套重量列名。

#### 变更栏行

| 情况 | 说明 |
|------|------|
| 有内容行 | 各列键值对（标记、处数、更改文件号等） |
| 仅表头无记录 | 可能出现 `_header_only: true` 与 `_headers`；审核侧应跳过空内容行 |

#### 技术要求

每项多为 `{ "text": "...", "ocr_line_indices": [...] }`。

### 7.3 `artifacts` 键名

| 键名 | 说明 |
|------|------|
| `text_output_dir` | `.../text_coord` 根目录 |
| `text_coord_dir` | 单页目录 `.../text_coord/page_001` |
| `text_merged_json` | `final/merged.json` |
| `text_coord_meta` | `coord_meta.json`（框、OCR、区域并集） |
| `title_block_json` | 兼容键，当前同 `text_merged_json` |
| `upload_work_root` | 仅 upload：上传工作目录 |
| `upload_image_path` | 仅 upload：送入 pipeline 的页图 |

### 7.4 `status` 判定（解析结果）

由 `pipeline_shared.text_parse_status.assess_text_parse_outcome` 决定：

| 条件 | `status` |
|------|----------|
| 四块任一有内容 | `done`（若部分 crop 有 VLM 错误，`error_message` 提示「部分区域提取失败」） |
| 无内容且 merged `sources` 有错误 | `failed` |
| 无内容且无 source 错误 | `done`（空结果，非异常） |

Worker 异常（权重缺失、未捕获异常等）会将任务标为 `failed` 并写入 `error_message`。

---

## 8. Gateway 集成要点

`review-gateway.yaml`：

```yaml
parse:
  text_extract_service:
    enabled: true
    base_url: http://127.0.0.1:8070
    timeout_sec: 900
```

客户端：`drawing_review_service/parse/text_extract_client.py`

| 行为 | 说明 |
|------|------|
| 提交 | `POST {base_url}/v1/jobs`，body 含 `image_path` / `output_dir` / `job_id` / `job_label` / `dpi` |
| 200 + 终态 | 同步完成，直接解析 |
| 202 / 非终态 | 每约 **2s** 轮询 `GET /v1/jobs/{task_id}`，直到 `done`/`failed` 或超时 |
| 超时 | 默认 **900s**（`timeout_sec`） |
| `failed` 且无 `text_areas` | 抛 `TextExtractServiceError` |

`enabled: false` 时不走 HTTP，使用网关进程内文本解析 fallback。

---

## 9. 超时建议

| 接口 | 建议 |
|------|------|
| `POST /v1/jobs`（仅提交） | 短超时即可（约 60s） |
| `GET /v1/jobs/{id}` 轮询总时长 | Gateway 默认 **900s** |
| `POST /v1/extract/sync` | 单页常需数分钟；生产勿用长连接替代异步 |
| `POST /v1/extract/upload` | 单页 **600s+**（含 PDF 转图） |

复杂图纸或 VLM 限流重试时优先异步 `/v1/jobs`，避免 HTTP 长连接超时。

---

## 10. TypeScript 类型参考

```typescript
type TaskStatus = "pending" | "running" | "done" | "failed";

interface TitleBlockRow {
  label: string;
  value?: string | null;
  ocr_line_indices?: number[];
  box?: number[];
  [key: string]: unknown;
}

interface TextAreas {
  title_block: TitleBlockRow[];
  bom: Record<string, unknown>[];
  revisions: Record<string, unknown>[];
  additional_block: TitleBlockRow[];
  technical_requirements: Array<{ text?: string; ocr_line_indices?: number[] }> | null;
}

interface ExtractResponse {
  task_id: string;
  status: TaskStatus;
  error_message: string;
  parse_warnings: string[];
  text_areas: TextAreas | Record<string, never>;
  artifacts: Record<string, string>;
}

interface ExtractRequest {
  image_path: string;
  output_dir: string;
  job_id?: string;
  job_label?: string;
  dpi?: number | null;
}
```

---

## 11. 相关文档

- 导航 stub：`apps/text-extract-service/README.md`
- 契约草稿：`packages/contracts/text-extract.openapi.yaml`
- 配置示例：`pipeline_all/config/text-extract.yaml`、`config/shared.local.yaml.example`
- Gateway 客户端：`drawing_review_service/parse/text_extract_client.py`
- 对照：尺寸识别 [dimension_service/docs/API.md](../../dimension_service/docs/API.md)

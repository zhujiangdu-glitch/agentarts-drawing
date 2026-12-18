# 尺寸识别服务 HTTP API

> 版本：0.2.0  
> 适用对象：前端 / 集成方 / Gateway  
> 服务实现：`dimension_service/api/app.py`（FastAPI）  
> 交互文档：启动后访问 `http://<host>:8068/docs`（Swagger）

---

## 1. 基本信息

| 项 | 说明 |
|----|------|
| 默认地址 | `http://<host>:8068`（见 `config/dimension-service.yaml` 或 `config/default.yaml` 的 `server.port`） |
| 协议 | HTTP/HTTPS |
| 数据格式 | JSON；上传接口为 `multipart/form-data` |
| 字符编码 | UTF-8 |
| CORS | 已开启（`allow_origins: *`），浏览器跨域直连可用 |
| 支持输入 | **图片**（PNG/JPG 等）或 **PDF**（先转 PNG 再识别） |

### 1.1 启动

在 `drawing-intelligence/pipeline_all` 集成环境下：

```bash
cd pipeline_all
export PYTHONPATH=.

# 推荐：脚本启动（默认加载 config/dimension-service.yaml）
bash dimension_service/scripts/run_server.sh

# 等价
python -m dimension_service.serve
```

环境变量（可选）：

| 变量 | 说明 |
|------|------|
| `PIPELINE_CONFIG` / `DIMENSION_CONFIG` | 配置文件路径；默认 `pipeline_all/config/dimension-service.yaml` |
| `DIMENSION_SERVICE_HOST` | 监听地址，覆盖 yaml 中 `server.host` |
| `DIMENSION_SERVICE_PORT` | 端口，覆盖 yaml 中 `server.port` |

健康检查：

```bash
curl -sS http://127.0.0.1:8068/health
```

### 1.2 配置合并顺序

1. `dimension_service/config/default.yaml`（检测、VLM prompt、分类等）
2. `dimension_service/config/vlm.local.yaml`（本机 VLM 端点/Token，可选）
3. `pipeline_all/config/dimension-service.yaml`（端口、队列等，经 `_include` 合并）

**PDF 转图**（`default.yaml`）：

```yaml
pdf:
  dpi: 150   # 渲染分辨率，越大越清晰但越慢
```

**异步队列**（`dimension-service.yaml`，Gateway 同机集成时常开）：

```yaml
queue:
  enabled: true
  redis_url: redis://127.0.0.1:6379/3
  worker_processes: 1
  max_jobs: 1
  job_timeout_sec: 3600
```

队列启用时需同时启动 Worker（如 `bash dimension_service/scripts/run_all.sh` 或独立 ARQ worker 进程）。

---

## 2. 接口一览

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/health` | 健康检查 |
| `GET` | `/v1/dimension/attribute-types` | 尺寸类型列表 |
| `POST` | `/v1/jobs` | 创建标注提取任务（同机共享路径；队列启用时 **202**） |
| `GET` | `/v1/jobs/{task_id}` | 查询任务状态与结果 |
| `POST` | `/v1/dimension/extract` | 按**服务器本地路径**同步识别（图片或 PDF） |
| `POST` | `/v1/dimension/extract/upload` | **上传文件**同步识别（图片或 PDF） |

### 调用方式选型

| 场景 | 推荐接口 |
|------|----------|
| Gateway / 审图服务，文件已在共享盘 | `POST /v1/jobs` + 轮询 `GET /v1/jobs/{task_id}` |
| 前端上传 PDF/图片 | `POST /v1/dimension/extract/upload` |
| 批处理脚本，路径在服务器 | `POST /v1/dimension/extract` |
| 多页 PDF 只处理部分页 | `extract` / `upload` 传 `pages` |

> **Gateway 行为**：`drawing_review_service.parse.dimension_client` 优先走 `/v1/jobs`；接口不可用（404/连接失败等）时回退 `/v1/dimension/extract/upload`。

### 处理流程（PDF）

```
上传/路径 PDF → 按页渲染为 PNG（PyMuPDF，默认 150 DPI）→ 每页独立跑 pipeline → 按页返回 pages[]
```

单张图片视为 **1 页**，响应结构相同。

> **注意**：`/v1/jobs` 在 Worker 中按**单张页图**执行 pipeline；Gateway 场景通常传入已切好的 PNG 路径。`/v1/dimension/extract` 可直接传入 PDF 并指定 `pages`。

---

## 3. 健康检查

### `GET /health`

**响应示例：**

```json
{
  "status": "ok",
  "service": "dimension-service",
  "queue": "True"
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | `string` | `"ok"` 表示服务正常 |
| `service` | `string` | 服务标识 |
| `queue` | `string` | 字符串 `"True"` / `"False"`，是否启用 ARQ 队列 |

---

## 4. 尺寸类型列表

### `GET /v1/dimension/attribute-types`

返回 `config/dimension_types.yaml` 中的业务尺寸类型（当前 **25 类**，不含 `unclassified` 兜底项）。匹配规则见同目录 `dimension_type_matchers.yaml`。

`items[].id` 与识别结果 `rows[].dimension_attribute_ids[]` 一致。

**请求**：无查询参数。

**响应示例：**

```json
{
  "version": "1.1",
  "count": 25,
  "items": [
    {
      "id": "dimension_tolerance",
      "label_zh": "尺寸公差",
      "label_en": "dimension_tolerance"
    },
    {
      "id": "hole",
      "label_zh": "孔标注",
      "label_en": "hole"
    },
    {
      "id": "geometric_tolerance",
      "label_zh": "形位公差",
      "label_en": "geometric_tolerance"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `version` | `string` | `dimension_types.yaml` 的 `version` |
| `count` | `integer` | `items` 条数 |
| `items` | `array` | 尺寸类型列表 |
| `items[].id` | `string` | 属性 id（如 `hole`、`diameter`） |
| `items[].label_zh` | `string` | 中文标签 |
| `items[].label_en` | `string` | 英文标签 |

```bash
curl -s "http://localhost:8068/v1/dimension/attribute-types"
```

> **规则编辑器 Schema** 不在本服务：由 **audit-engine-service** 提供 `GET /v1/rule-editor/schema`，经 gateway `GET /api/rule-editor/schema` 对外。dimension 仅负责尺寸提取与分类。

---

## 5. 异步任务（共享磁盘路径）

与 text-extract `/v1/jobs` 对齐，供 Gateway 等同机集成方使用。

### `POST /v1/jobs`

**请求头：** `Content-Type: application/json`

**请求体：**

```json
{
  "image_path": "/data/staging/page_001.png",
  "output_dir": "/data/staging/page_001/dimension_out",
  "job_id": "optional-custom-id",
  "job_label": "page_001.png",
  "save_artifacts": true,
  "pages": null
}
```

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `image_path` | `string` | 是 | — | 服务器可读的文件绝对路径（通常为单页 PNG；队列未启用时也可传 PDF） |
| `output_dir` | `string` | 是 | — | 产物输出目录 |
| `job_id` | `string` | 否 | 自动生成 UUID | 自定义任务 id |
| `job_label` | `string` | 否 | `""` | 任务展示名 |
| `save_artifacts` | `boolean` | 否 | `true` | 是否落盘中间产物 |
| `pages` | `int[]` | 否 | 全部页 | 仅 **同步模式**（`queue.enabled=false`）且输入为 PDF 时有效 |

**响应（`JobStatusResponse`）：**

| HTTP | `status` | 说明 |
|------|----------|------|
| `200` | `done` | 队列未启用，同步执行完成；`result` 为完整 `DocumentExtractResponse` |
| `202` | `pending` | 已入队，需轮询 `GET /v1/jobs/{task_id}` |
| `400` | — | 文件不存在等 |
| `503` | — | 入队失败（如 Redis 不可用） |

**入队成功示例（202）：**

```json
{
  "task_id": "abc123def456",
  "status": "pending",
  "error_message": "",
  "result": {}
}
```

**同步完成示例（200）：**

```json
{
  "task_id": "abc123def456",
  "status": "done",
  "error_message": "",
  "result": {
    "source_path": "/data/staging/page_001.png",
    "source_type": "image",
    "page_count": 1,
    "elapsed_sec": 12.3,
    "pages": [ "..." ]
  }
}
```

任务元数据持久化在 `<base_dir>/data/tasks/`。

### `GET /v1/jobs/{task_id}`

**响应示例（进行中）：**

```json
{
  "task_id": "abc123def456",
  "status": "running",
  "error_message": "",
  "result": {}
}
```

**响应示例（完成）：**

```json
{
  "task_id": "abc123def456",
  "status": "done",
  "error_message": "",
  "result": {
    "source_path": "...",
    "source_type": "image",
    "page_count": 1,
    "elapsed_sec": 15.2,
    "pages": [ "..." ]
  }
}
```

**任务状态：** `pending` → `running` → `done` | `failed`

| HTTP | 说明 |
|------|------|
| `200` | 成功返回任务状态 |
| `404` | 任务不存在 |

**轮询示例（Gateway 典型间隔 2s）：**

```bash
TASK_ID="abc123def456"
curl -s "http://localhost:8068/v1/jobs/${TASK_ID}"
```

---

## 6. 按本地路径识别（同步）

### `POST /v1/dimension/extract`

**请求头：** `Content-Type: application/json`

**请求体（图片）：**

```json
{
  "file_path": "/path/to/drawing.png",
  "output_dir": "/path/to/output",
  "save_artifacts": true
}
```

**请求体（PDF，仅第 1、3 页）：**

```json
{
  "file_path": "/path/to/drawing.pdf",
  "output_dir": "/path/to/output",
  "pages": [1, 3],
  "save_artifacts": true
}
```

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `file_path` | `string` | 二选一 | — | 输入文件路径（图片或 `.pdf`） |
| `image_path` | `string` | 二选一 | — | **兼容旧字段**，同 `file_path` |
| `output_dir` | `string` | 否 | 输入同目录下 `output/<stem>/` | 输出根目录 |
| `save_artifacts` | `boolean` | 否 | `true` | 是否落盘中间产物与导出文件 |
| `pages` | `int[]` | 否 | 全部页 | **仅 PDF**：页码从 **1** 开始 |

**cURL：**

```bash
curl -X POST "http://localhost:8068/v1/dimension/extract" \
  -H "Content-Type: application/json" \
  -d '{
    "file_path": "/data/drawing.pdf",
    "output_dir": "/data/output/drawing",
    "pages": [1],
    "save_artifacts": true
  }'
```

| HTTP | 说明 |
|------|------|
| `200` | 成功，返回 `DocumentExtractResponse` |
| `400` | 文件不存在、不支持的类型、PDF 无有效页等 |

---

## 7. 上传文件识别（同步）

### `POST /v1/dimension/extract/upload`

通过 `multipart/form-data` 上传图片或 PDF。

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `file` | `file` | 是 | — | `.pdf` 或常见图片格式 |
| `save_artifacts` | `string` | 否 | `"true"` | `"true"` / `"false"` |
| `pages` | `string` | 否 | 全部页 | **仅 PDF**：逗号分隔，如 `"1,2,3"`（支持中文逗号） |

每次上传在 `base_dir/output/<uuid>/` 下创建独立目录：

```
<base_dir>/output/<uuid>/
├── input.png          # 或 input.pdf
└── output/
    ├── _pdf_pages/    # PDF 转图（如有）
    ├── page_001/      # 各页 pipeline 产物
    ├── input_export.csv
    ├── input_viz.png
    └── ...
```

日志关键字：`上传任务目录已创建`（`logs/dimension_service.log`）。

**cURL：**

```bash
curl -X POST "http://localhost:8068/v1/dimension/extract/upload" \
  -F "file=@/path/to/drawing.pdf" \
  -F "pages=1" \
  -F "save_artifacts=true"
```

**前端 fetch：**

```javascript
const form = new FormData();
form.append("file", pdfFile);
form.append("pages", "1,2");
form.append("save_artifacts", "true");

const res = await fetch("http://localhost:8068/v1/dimension/extract/upload", {
  method: "POST",
  body: form,
});
const data = await res.json();
```

---

## 8. 统一响应体（`DocumentExtractResponse`）

`/v1/dimension/extract`、`/v1/dimension/extract/upload` 及 `/v1/jobs` 完成后的 `result` 均使用该结构。

**单页图片示例：**

```json
{
  "source_path": "/data/drawing.png",
  "source_type": "image",
  "page_count": 1,
  "elapsed_sec": 12.34,
  "pages": [
    {
      "page_index": 1,
      "image_path": "/data/drawing.png",
      "output_dir": "/data/output/drawing",
      "elapsed_sec": 12.1,
      "rows": [],
      "artifact_paths": {
        "masked": "...",
        "export_csv": "...",
        "export_viz": "...",
        "merged_json": "..."
      }
    }
  ]
}
```

**多页 PDF 示例：**

```json
{
  "source_path": ".../output/abc123/input.pdf",
  "source_type": "pdf",
  "page_count": 2,
  "elapsed_sec": 45.6,
  "pages": [
    {
      "page_index": 1,
      "image_path": ".../output/abc123/output/_pdf_pages/input_page_001.png",
      "output_dir": ".../output/abc123/output/page_001",
      "elapsed_sec": 22.0,
      "rows": [],
      "artifact_paths": {}
    }
  ]
}
```

### 8.1 文档级字段

| 字段 | 类型 | 说明 |
|------|------|------|
| `source_path` | `string` | 原始输入路径（upload 为 `output/<uuid>/input.*`） |
| `source_type` | `string` | `"image"` 或 `"pdf"` |
| `page_count` | `integer` | 处理的页数 |
| `elapsed_sec` | `number` | 全流程耗时（秒） |
| `pages` | `array` | 按页结果，前端主要消费此字段 |

### 8.2 页级字段（`pages[]`）

| 字段 | 类型 | 说明 |
|------|------|------|
| `page_index` | `integer` | 页码，从 **1** 开始 |
| `image_path` | `string` | 本页参与识别的 PNG 路径 |
| `output_dir` | `string` | 本页输出目录 |
| `elapsed_sec` | `number` | 本页识别耗时（秒） |
| `rows` | `array` | 尺寸/符号识别结果 |
| `artifact_paths` | `object` | 产出文件路径；`save_artifacts=false` 时为空 |

### 8.3 `rows[]` 单条记录（`ExportRowResponse`）

| 字段 | 类型 | 说明 |
|------|------|------|
| `index` | `integer` | 页内序号，从 `1` 开始 |
| `region` | `string` | 版面区域，如 `drawing#1`、`区外` |
| `source` | `string` | `"OCR"` 或 `"YOLO"` |
| `content` | `string` | 展示用主文本 |
| `vlm_json` | `string` | YOLO 行的 VLM JSON 字符串（如 `type=hole` 时含 `raw_text`）；OCR 为空 |
| `summary` | `string` | VLM 中文摘要；OCR 为空 |
| `confidence` | `number` | 置信度，约 `0~1` |
| `artifact_tag` | `string` | OCR 后处理标记；空串表示正常 |
| `detection_box` | `string` | `"x1,y1,x2,y2"` 像素坐标 |
| `dimension_attribute_ids` | `string[]` | 命中的属性 id（可多标签，如 `["diameter","dimension_tolerance"]`） |
| `dimension_attributes_zh` | `string` | 中文标签，`;` 分隔 |
| `dimension_attributes_en` | `string` | 英文标签，`;` 分隔 |
| `dimension_type` | `string` | 兼容字段：首个中文标签 |

> 分类由 `dimension_types.yaml` + `dimension_type_matchers.yaml` 驱动；默认过滤仅命中 `unclassified` 的 OCR 噪声。详见 [说明文档.md](./说明文档.md)。

#### `artifact_tag` 取值

| 值 | 含义 |
|----|------|
| `""` | 正常 |
| `伪影` | 伪影黑名单 |
| `重叠` | OCR 框重叠 |
| `嵌套` | 被更大框包含 |
| `过滤` | 其他过滤规则 |

#### `detection_box` 解析

```javascript
function parseBox(detectionBox) {
  const [x1, y1, x2, y2] = detectionBox.split(",").map(Number);
  return { x1, y1, x2, y2, width: x2 - x1, height: y2 - y1 };
}
```

> PDF 多页时，坐标相对于**该页转图后的 PNG**。

### 8.4 `artifact_paths` 常见键名

| 键名 | 说明 |
|------|------|
| `masked` | ROI 涂白工作图 |
| `export_csv` | 导出 CSV |
| `export_viz` | 带序号可视化图 |
| `merged_json` | OCR/YOLO 合并中间 JSON |
| `vlm_timing` | VLM 耗时统计（启用时） |
| `vlm_results` | VLM 原始结果 JSON（启用时） |

---

## 9. 前端集成要点

### 9.1 读取结果

```javascript
const rows = data.pages[0]?.rows ?? [];

for (const page of data.pages ?? []) {
  console.log(`第 ${page.page_index} 页`, page.rows.length, "条");
}
```

### 9.2 超时建议

| 接口 | 建议超时 |
|------|----------|
| `/v1/dimension/extract/upload` | 单页 **120s+**，多页 PDF 按页数增加 |
| `/v1/jobs` 轮询 | Gateway 默认 **900s**（可配置 `dimension_service.timeout_sec`） |

大 PDF 或生产环境优先使用 `/v1/jobs` 异步模式，避免 HTTP 长连接超时。

### 9.3 TypeScript 类型参考

```typescript
interface ExportRow {
  index: number;
  region: string;
  source: "OCR" | "YOLO";
  content: string;
  vlm_json: string;
  summary: string;
  confidence: number;
  artifact_tag: string;
  detection_box: string;
  dimension_attribute_ids: string[];
  dimension_attributes_zh: string;
  dimension_attributes_en: string;
  dimension_type: string;
}

interface PageExtractResult {
  page_index: number;
  image_path: string;
  output_dir: string;
  elapsed_sec: number;
  rows: ExportRow[];
  artifact_paths: Record<string, string>;
}

interface DocumentExtractResponse {
  source_path: string;
  source_type: "image" | "pdf";
  page_count: number;
  elapsed_sec: number;
  pages: PageExtractResult[];
}

interface JobStatusResponse {
  task_id: string;
  status: "pending" | "running" | "done" | "failed";
  error_message: string;
  result: DocumentExtractResponse | Record<string, never>;
}
```

---

## 10. layout / symbol 模型 API（纯检测）

供 DWG/PRT 源图纸消费等下游调用；**不**走完整 dimension pipeline，**不**落盘掩码/可视化。

专用调用日志：`logs/layout_symbol_api.log`（见 `default.yaml` → `model_api_logging`）。
DWG/PRT 绘图区消费日志：`logs/dwg_drawing_parse.log`、`logs/prt_drawing_parse.log`（见 `drawing_parse_logging`）。

### 10.1 版面检测

**路径调用**

```http
POST /v1/layout/detect
Content-Type: application/json

{
  "image_path": "/abs/path/page.png",
  "conf": 0.5
}
```

**上传调用**

```http
POST /v1/layout/detect/upload
Content-Type: multipart/form-data

file=<image>
conf=0.5          # 可选，省略则用 default.yaml layout_detection.conf
```

### 10.2 特殊标注检测

输入为调用方准备好的**单张工作图**（原图或 layout 涂白后的 masked 图均可；服务不执行 layout）。

**路径调用**

```http
POST /v1/symbol/detect
Content-Type: application/json

{
  "image_path": "/abs/path/working.png",
  "conf": 0.25,
  "slice_enabled": true
}
```

**上传调用**

```http
POST /v1/symbol/detect/upload
Content-Type: multipart/form-data

file=<image>
conf=0.25              # 可选
slice_enabled=true     # 可选；true 时 tile/merge 等读 default.yaml
```

### 10.3 统一响应

```json
{
  "detections": [
    { "bbox": [x1, y1, x2, y2], "confidence": 0.87, "label": "drawing" }
  ],
  "meta": {
    "image_path": "/abs/path/page.png",
    "image_width": 3308,
    "image_height": 2339,
    "coordinate": { "unit": "pixel", "origin": "top-left", "format": "xyxy" },
    "model_id": "layout_rtdetr",
    "model_version": "v4",
    "elapsed_sec": 1.23,
    "params": { "conf": 0.5 }
  }
}
```

---

## 11. DWG 源图纸标注消费

PDF + CAD 标注 JSON 联合消费，输出与 PDF 侧接近的 `export_rows`（供审核模块使用）。

配置见 `default.yaml` → `dwg_drawing:`（过滤阈值、layout/symbol 参数、分类策略等）。

内部统一**像素坐标、原点左上**；源 JSON 的 PDF pt（左下原点）在 pipeline 内自动换算。

### 11.1 路径调用

```http
POST /v1/dwg-drawing/extract
Content-Type: application/json

{
  "pdf_path": "/abs/path/drawing.pdf",
  "json_path": "/abs/path/drawing.json",
  "output_dir": "/abs/path/output/drawing_dwg",
  "pages": [1, 2]
}
```

| 字段 | 说明 |
|------|------|
| `pdf_path` / `file_path` | PDF 绝对路径（二选一） |
| `json_path` | CAD 标注 JSON 绝对路径（必填） |
| `output_dir` | 产物目录；省略则 `<pdf_dir>/output/<stem>_dwg` |
| `pages` | 页码（从 1 开始）；省略则全部页 |

### 11.2 上传调用

```http
POST /v1/dwg-drawing/extract/upload
Content-Type: multipart/form-data

pdf_file=<pdf>
json_file=<json>
pages=1,2          # 可选
```

### 11.3 响应示例

```json
{
  "pdf_path": "/abs/drawing.pdf",
  "json_path": "/abs/drawing.json",
  "page_count": 2,
  "elapsed_sec": 12.5,
  "coordinate": { "unit": "pixel", "origin": "top-left", "format": "xyxy" },
  "pages": [
    {
      "page_index": 1,
      "image_path": "/abs/output/drawing_dwg/page_001/page.png",
      "output_dir": "/abs/output/drawing_dwg/page_001",
      "elapsed_sec": 6.2,
      "rows": [
        {
          "index": 1,
          "region": "drawing#1",
          "source": "CAD",
          "content": "100",
          "detection_box": "[120.0, 80.0, 180.0, 110.0]",
          "dimension_attribute_ids": ["linear_dimension"],
          "dimension_attributes_zh": "线性尺寸",
          "merge_origin": "merged"
        }
      ],
      "stats": {
        "ingest": { "raw_count": 50, "after_dedupe": 45 },
        "merge": { "merged": 12, "cad_only": 30, "symbol_only": 3 },
        "export_count": 45
      },
      "artifact_paths": {
        "page_png": "...",
        "masked_png": "...",
        "export_rows": ".../export_rows.json"
      }
    }
  ]
}
```

### 11.4 处理流程（初版）

1. 解析 JSON → 大面积过滤 → 同坐标合并  
2. PDF 光栅化 → layout 检测 → 保留落在绘图区内的标注  
3. 绘图区涂白 → symbol 检测  
4. symbol 与源框关联（源框 **90%** 面积落入 symbol 视为匹配；匹配成功 **bbox 用 symbol 框**，见 `source_in_symbol_ratio`）  
5. 分类：统一走 `dimension_classify` + `dimension_type_matchers.yaml`（CAD `type` 对应 `cad_types` 规则）  
6. 输出 `export_rows`（每页 `page_XXX/export_rows.json`）

相关配置项：

| 配置键 | 默认 | 说明 |
|--------|------|------|
| `filter.max_bbox_area_ratio` | 0.45 | 水印/整页块过滤 |
| `layout.drawing_keep_min_cover` | 0.8 | 标注须落在 drawing 区内 |
| `symbol.source_in_symbol_ratio` | 0.9 | 源框匹配 symbol 阈值 |
| `symbol.keep_symbol_only` | false | true 时保留无 CAD 匹配的 symbol，并走 VLM 识别（失败回退 YOLO label） |
| `symbol.drop_unmatched_cad_types` | [] | 未匹配源框按类型丢弃；含 `*` 表示全部丢弃 |

---

## 12. 前端测试页

仓库内 `dimension_service/前端测试/` 提供静态测试页：上传图片/PDF、检测框与结果列表联动。

```bash
cd dimension_service/前端测试 && python serve.py   # 默认 http://0.0.0.0:8765
```

详见 [前端测试/README.md](../前端测试/README.md)。

---

## 13. 相关文档

- DWG 源图纸消费开发说明：[DWG_DRAWING.md](./DWG_DRAWING.md)
- 服务架构与配置：[说明文档.md](./说明文档.md)
- 快速入门：[README.md](../README.md)
- Gateway 客户端：`drawing_review_service/parse/dimension_client.py`

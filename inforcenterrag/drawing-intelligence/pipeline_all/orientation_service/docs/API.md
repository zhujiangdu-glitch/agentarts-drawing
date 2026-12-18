# orientation-service 集成 API

**Base URL**：`http://<host>:8069` · **Swagger**：`/docs`  
**依赖**：dimension-service（默认 `:8068`）须可达，否则 `502`  
**输入**：单张 raster 图（PNG/JPG/BMP/WebP/TIFF 等）；PDF 请先转图

算法、gateway、部署配置见 [README.md](./README.md)。

---

## 集成模式

| 模式 | 端点 | 适用 |
|------|------|------|
| **path** | `POST /v1/orientation/correct` | 与服务端共享绝对路径（同机 / NFS） |
| **upload** | `POST /v1/orientation/correct/upload` | 仅 HTTP；multipart 上传，`artifact_urls` 下载结果 |

`work_id`：orientation 内部任务 ID（upload 用于 artifact URL）。  
**客户端超时**：≥ 180s（首次含模型加载）。

---

## 端点一览

| 方法 | 路径 | Content-Type |
|------|------|--------------|
| GET | `/health` | — |
| POST | `/v1/orientation/correct` | `application/json` |
| POST | `/v1/orientation/correct/upload` | `multipart/form-data` |
| GET | `/v1/orientation/artifacts/{work_id}/upright` | — → `image/png` |
| GET | `/v1/orientation/artifacts/{work_id}/orientation.json` | — → `application/json` |

---

## `GET /health`

**响应 200**

| 字段 | 类型 | 说明 |
|------|------|------|
| `status` | string | 固定 `"ok"` |

---

## `POST /v1/orientation/correct`（path 模式）

调用方与服务端须能访问**相同绝对路径**。

### 请求体

| 字段 | 必填 | 类型 | 约束 | 说明 |
|------|------|------|------|------|
| `image_path` | 是 | string | 服务端可读绝对路径 | 原图路径 |
| `output_dir` | 否 | string | 绝对路径 | 输出目录；省略则 `{storage.base_dir}/jobs/{work_id}/` |
| `layout_conf` | 否 | float | 0.0 ~ 1.0 | 版面检测置信度；默认 `0.5` |

```json
{
  "image_path": "/abs/path/to/page.png",
  "output_dir": "/abs/path/to/output",
  "layout_conf": 0.5
}
```

### 响应 200 — `OrientationPathResponse`

在 **VoteFields**（见下）基础上增加 path 专有字段：

| 字段 | 类型 | 说明 |
|------|------|------|
| `input_mode` | string | 固定 `"path"` |
| `work_id` | string | 任务 ID；多为 `output_dir` 目录名 |
| `source_image_path` | string | 请求原图绝对路径 |
| `upright_image_path` | string | 校正图绝对路径；`correction_applied=false` 时可能无文件 |
| `orientation_json` | string | metadata 文件绝对路径 |

**完整示例**

```json
{
  "input_mode": "path",
  "work_id": "orientation",
  "source_image_path": "/abs/page.png",
  "upright_image_path": "/abs/out/page_upright.png",
  "orientation_json": "/abs/out/orientation.json",
  "detected_rotation_deg": 90,
  "correction_rotation_deg": 90,
  "correction_applied": true,
  "detected_dir": "右",
  "fallback": null,
  "n_table_note": 4,
  "n_used": 4,
  "vote_counts": { "0": 0, "90": 3, "180": 1, "270": 0 },
  "tie_break": false,
  "slices": [
    {
      "i": 0,
      "label": "table",
      "area_ratio": 0.14,
      "bbox": [60.0, 345.0, 784.0, 3047.0],
      "pred_deg": 90,
      "pred_dir": "右",
      "score": 0.9238
    }
  ],
  "elapsed_sec": 8.42,
  "error": null
}
```

**落盘**（`output_dir` 下）：`page_upright.png`（需校正时）、`orientation.json`（与响应字段一致并含 `work_id`）。

```bash
curl -s -X POST http://127.0.0.1:8069/v1/orientation/correct \
  -H "Content-Type: application/json" \
  -d '{"image_path":"/abs/page.png","output_dir":"/abs/out","layout_conf":0.5}'
```

---

## `POST /v1/orientation/correct/upload`（upload 模式）

无共享文件系统；响应**不含**服务端本地路径。

### 请求 — multipart/form-data

| 字段 | 必填 | 类型 | 约束 | 说明 |
|------|------|------|------|------|
| `file` | 是 | file | 支持的图像格式 | 原图 |
| `layout_conf` | 否 | string | `"0"` ~ `"1"` | 版面阈值；默认服务配置 |

### 响应 200 — `OrientationUploadResponse`

在 **VoteFields** 基础上增加：

| 字段 | 类型 | 说明 |
|------|------|------|
| `input_mode` | string | 固定 `"upload"` |
| `work_id` | string | 任务 ID；用于 artifact URL |
| `artifact_urls` | object | 产物下载 URL |
| `artifact_urls.upright` | string | 校正图 PNG |
| `artifact_urls.orientation_json` | string | 完整 metadata JSON |

**完整示例**

```json
{
  "input_mode": "upload",
  "work_id": "f3a1b2c4d5e6789012345678abcdef01",
  "detected_rotation_deg": 90,
  "correction_rotation_deg": 90,
  "correction_applied": true,
  "detected_dir": "右",
  "fallback": null,
  "n_table_note": 4,
  "n_used": 4,
  "vote_counts": { "0": 0, "90": 4, "180": 0, "270": 0 },
  "tie_break": false,
  "slices": [],
  "elapsed_sec": 12.5,
  "error": null,
  "artifact_urls": {
    "upright": "http://127.0.0.1:8069/v1/orientation/artifacts/f3a1b2.../upright",
    "orientation_json": "http://127.0.0.1:8069/v1/orientation/artifacts/f3a1b2.../orientation.json"
  }
}
```

**调用流程**：`POST correct/upload` → 读 `detected_rotation_deg` → `GET artifact_urls.upright` 下载校正图。

```bash
curl -s -X POST http://127.0.0.1:8069/v1/orientation/correct/upload \
  -F "file=@drawing.png" -F "layout_conf=0.5"
```

---

## 共用响应结构 — VoteFields

path 与 upload 校正接口均包含以下字段：

| 字段 | 类型 | 说明 |
|------|------|------|
| `detected_rotation_deg` | int | 原图相对正向的**顺时针**偏转：`0` / `90` / `180` / `270` |
| `correction_rotation_deg` | int | 与 `detected_rotation_deg` 相同 |
| `correction_applied` | bool | 是否生成校正图；0° 时为 `false` |
| `detected_dir` | string | `上` / `右` / `下` / `左` |
| `fallback` | string \| null | 正常为 `null`；`no_note_or_table` 无 table/note；`crop_empty` 切片无效 |
| `n_table_note` | int | 版面中 table+note 总数 |
| `n_used` | int | 参与投票区域数（≤ `vote.top_k`，默认 5） |
| `vote_counts` | object | 各角度票数，键 `"0"`/`"90"`/`"180"`/`"270"` |
| `tie_break` | bool | 是否触发并列优先级（上 > 左 > 下 > 右） |
| `slices` | array | 各投票区域详情，见下表 |
| `elapsed_sec` | float \| null | 处理耗时（秒） |
| `error` | string \| null | 成功为 `null` |

### `slices[]` 元素

| 字段 | 类型 | 说明 |
|------|------|------|
| `i` | int | 候选序号 |
| `label` | string | `table` / `note` |
| `area_ratio` | float | 占全图面积比 |
| `bbox` | [float×4] | `[x1, y1, x2, y2]` 像素坐标 |
| `pred_deg` | int | 该块预测角度 |
| `pred_dir` | string | 该块预测方位 |
| `score` | float \| null | 模型置信度 |

---

## 产物下载（upload 模式）

路径参数：`work_id` — 来自 upload 响应。

| 方法 | 路径 | 200 响应 | 404 |
|------|------|----------|-----|
| GET | `/v1/orientation/artifacts/{work_id}/upright` | PNG 字节流 | 任务不存在或未生成校正图 |
| GET | `/v1/orientation/artifacts/{work_id}/orientation.json` | JSON 文件 | 任务不存在 |

---

## 错误响应

失败时 body 为 FastAPI 标准格式：`{"detail": "<message>"}`

| HTTP | 场景 |
|------|------|
| 400 | `image_path` 不存在、不支持的图像、`layout_conf` 越界 |
| 404 | `work_id` 或 artifact 不存在 |
| 502 | dimension layout 不可达或返回错误 |
| 500 | 服务内部异常 |

> `detected_rotation_deg=0` 为正常业务结果，HTTP 仍为 200。

---

## 部署要点

- upload 模式须配置 `server.public_base_url`（或 `ORIENTATION_PUBLIC_BASE_URL`），保证 `artifact_urls` 对外可访问。
- 跨机：orientation 侧 `layout_service.mode: upload`；调用方用 upload API 即可。

配置项与环境变量详见 [README.md#配置](./README.md#配置)。

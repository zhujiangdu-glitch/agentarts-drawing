## **1. 概述**

> **仓库维护位置**：`InforCenterRAG/drawing-intelligence/pipeline_all/drawing_review_service/docs/CAD源图纸解析服务接口.md`  
> （由 CAD 专机接口说明同步；DWG/PRT 消费侧以本文为准。2026-09 起补充 DWG `text_runs`。）

### **1.1 文档范围**



本文档定义 **CAD 源图纸解析服务** 的 HTTP 接口规范，适用于 DWG、PRT 两类源文件的解析与产物交付。



解析服务部署于 **CAD 专机**；主服务（Gateway / dimension-service）通过 HTTP 调用，**无需在审图侧安装 CAD 环境**。



### **1.2 服务划分**



| 服务实例     | 源文件格式  | 说明          |
| -------- | ------ | ----------- |
| DWG 解析服务 | `.dwg` | AutoCAD 系图纸 |
| PRT 解析服务 | `.prt` | NX 系图纸      |



两套服务采用 **相同的 URL 路径与请求/响应结构**，仅 \`source\_format\` 及 JSON Schema 细节不同。下文未特别说明时，路径对两类服务均适用。



### **1.3 与下游系统的关系**



解析服务输出 **原始结构化数据**（绘图区、文本区）及 **对齐 PDF**，供主服务进一步处理：



* 绘图区 JSON → 标注消费（layout、symbol、分类等）

* 文本区 JSON → 文本区域归属与打标

\- 上述产物 **不可直接** 提交审核模块



***



## **2. 解析产物**



单次解析任务在 **同一坐标系** 下生成以下三类产物：



| 产物     | 文件名（约定）           | 内容                                |
| ------ | ----------------- | --------------------------------- |
| 对齐 PDF | `drawing.pdf`     | 与 JSON 中 `bbox` 坐标一致的 PDF 光栅/矢量输出 |
| 绘图区数据  | `dimensions.json` | 主图区域标注（尺寸、公差、GD\&T 等）             |
| 文本区数据  | `text.json`       | 标题栏、明细表、技术要求等文本区域                 |



### **2.1 坐标系约定**



| 属性    | 值                                |
| ----- | -------------------------------- |
| 单位    | `pdf_pt`（PDF 点，1 pt = 1/72 inch） |
| 原点    | 页面左下角                            |
| Y 轴方向 | 向上                               |
| 页码字段  | `page_index`，从 **0** 开始          |



***



## **3. 接口总览**



| 接口         | 方法     | 路径                                                  |
| ---------- | ------ | --------------------------------------------------- |
| 健康检查       | `GET`  | `/health`                                           |
| 创建解析任务     | `POST` | `/v1/parse/jobs`                                    |
| 查询任务状态     | `GET`  | `/v1/parse/jobs/{job_id}`                           |
| 获取绘图区 JSON | `GET`  | `/v1/parse/jobs/{job_id}/artifacts/dimensions.json` |
| 获取文本区 JSON | `GET`  | `/v1/parse/jobs/{job_id}/artifacts/text.json`       |
| 获取对齐 PDF   | `GET`  | `/v1/parse/jobs/{job_id}/artifacts/drawing.pdf`     |



### **3.1 调用流程**



主服务通过 `POST /v1/parse/jobs` 上传源文件创建任务，轮询 `GET /v1/parse/jobs/{job_id}` 获取状态与产物 URL，再下载文件。详见 \[§4 交互流程]。



### **3.2 产物交付方式**



三类产物均通过 **URL 下载**；`GET /v1/parse/jobs/{job_id}` 仅返回状态与链接，**不在响应体中内嵌 JSON 或 PDF 内容**。



`running` 期间产物**渐进就绪**；若任务最终 `failed`，**已生成的产物仍可通过同一机制获取**。轮询响应通过 `artifacts_ready` 标识各产物是否可下载，并通过 `artifacts` 返回已就绪产物的 URL（未就绪的不出现对应字段）。



| 产物       | 轮询响应字段                                | 就绪标识                              | 下载路径                                |
| -------- | ------------------------------------- | --------------------------------- | ----------------------------------- |
| 绘图区 JSON | `artifacts.dimensions_json_url`<br /> | `artifacts_ready.dimensions_json` | `GET .../artifacts/dimensions.json` |
| 文本区 JSON | `artifacts.text_json_url`             | `artifacts_ready.text_json`       | `GET .../artifacts/text.json`       |
| 对齐 PDF   | `artifacts.pdf_url`                   | `artifacts_ready.pdf`             | `GET .../artifacts/drawing.pdf`     |



三份产物均就绪后，任务状态变为 `succeeded`。



***



## **4. 交互流程**



```plain&#x20;text
客户端（Gateway）                    CAD 解析服务
       │                                    │
       │  POST /v1/parse/jobs               │
       │ ─────────────────────────────────► │
       │  ◄── 202 { job_id, status }        │
       │                                    │  队列调度、CAD 导出
       │  GET /v1/parse/jobs/{job_id}      │  （建议间隔 2s）
       │ ─────────────────────────────────► │
       │  ◄── status: running | succeeded   │
       │      running 时 artifacts_ready     │
       │      标识已就绪产物 URL              │
       │                                    │
       │  产物就绪即可下载（不必等 succeeded）：  │
       │  · GET artifacts/drawing.pdf          │
       │  · GET artifacts/text.json            │
       │  · GET artifacts/dimensions.json      │
       │  未就绪 → 404                         │
       │                                    │
       │  三份齐全 → status: succeeded         │
       ▼
  主服务后处理 → 审核
```



***



## **5. 接口定义**



### **5.1 `GET /health`**



检测服务可用性。



**响应体：**



```json
{
  "status": "ok",
  "service": "dwg-source"
}
```



| 字段        | 类型     | 说明                               |
| --------- | ------ | -------------------------------- |
| `status`  | string | 固定为 `ok` 表示正常                    |
| `service` | string | 服务标识：`dwg-source` 或 `prt-source` |



***



### **5.2 `POST /v1/parse/jobs`**



创建解析任务。单次任务导出 PDF、`dimensions.json`、`text.json` 三份产物。



```http
POST /v1/parse/jobs
Content-Type: multipart/form-data
```



| 字段                | 类型     | 必填 | 说明                                  |
| ----------------- | ------ | -- | ----------------------------------- |
| `file`            | file   | 是  | 源图纸文件（`.dwg` 或 `.prt`）              |
| `pages`           | string | 否  | 待解析页码，逗号分隔，如 `0` 或 `0,1`。为空时默认解析全部页 |
| `coordinate_unit` | string | 否  | 坐标单位，默认 `pdf_pt`                    |



#### **响应**



**HTTP 202 Accepted**



```json
{
  "job_id": "dwg_a1b2c3",
  "status": "queued"
}
```



***



### **5.3 `GET /v1/parse/jobs/{job_id}`**



查询任务状态。`running` / `failed` 期间返回 `artifacts_ready` 与已就绪产物的下载链接；三份产物均就绪后返回 `succeeded` 及完整链接。



#### **路径参数**



| 参数       | 说明           |
| -------- | ------------ |
| `job_id` | 创建任务时返回的任务标识 |



#### **响应 — 处理中（产物渐进就绪）**



```json
{
  "job_id": "dwg_a1b2c3",
  "status": "running",
  "error": null,
  "artifacts_ready": {
    "pdf": true,
    "dimensions_json": false,
    "text_json": true
  },
  "artifacts": {
    "pdf_url": "/v1/parse/jobs/dwg_a1b2c3/artifacts/drawing.pdf",
    "text_json_url": "/v1/parse/jobs/dwg_a1b2c3/artifacts/text.json"
  }
}
```



| 字段                                | 类型      | 说明                        |
| --------------------------------- | ------- | ------------------------- |
| `artifacts_ready.pdf`             | boolean | 对齐 PDF 是否可下载              |
| `artifacts_ready.dimensions_json` | boolean | 绘图区 JSON 是否可下载            |
| `artifacts_ready.text_json`       | boolean | 文本区 JSON 是否可下载            |
| `artifacts`                       | object  | 仅包含已就绪产物的 URL；未就绪的不出现对应字段 |



`artifacts_ready` 与 `artifacts` 在 **`running`、`failed` 响应中均可能出现**（`succeeded` 时三份均已就绪，仅返回完整 `artifacts` 即可）。客户端根据 `artifacts_ready` 判断哪些 URL 可下载；对未就绪产物发起 GET 将返回 **404**。



#### **响应 — 成功**



```json
{
  "job_id": "dwg_a1b2c3",
  "status": "succeeded",
  "source_format": "DWG",
  "coordinate_unit": "pdf_pt",
  "page_count": 1,
  "error": null,
  "artifacts": {
    "pdf_url": "/v1/parse/jobs/dwg_a1b2c3/artifacts/drawing.pdf",
    "dimensions_json_url": "/v1/parse/jobs/dwg_a1b2c3/artifacts/dimensions.json",
    "text_json_url": "/v1/parse/jobs/dwg_a1b2c3/artifacts/text.json"
  },
  "stats": {
    "dimension_count": 86,
    "text_cell_count": 120
  }
}
```



| 字段                              | 类型     | 说明            |
| ------------------------------- | ------ | ------------- |
| `artifacts.pdf_url`             | string | 对齐 PDF 下载地址   |
| `artifacts.dimensions_json_url` | string | 绘图区 JSON 下载地址 |
| `artifacts.text_json_url`       | string | 文本区 JSON 下载地址 |



客户端须对以上 URL 分别发起 `GET` 请求获取产物内容。



#### **响应 — 失败**



任务未能完成（源文件打不开、某一导出步骤失败、页码无效等）。**仍返回 `artifacts_ready` 与已生成产物的 URL**，便于客户端捞取部分结果或排查。



**部分失败**（例：PDF、文本区已导出，绘图区失败）：



```json
{
  "job_id": "dwg_a1b2c3",
  "status": "failed",
  "error": "绘图区导出失败：CAD 超时",
  "artifacts_ready": {
    "pdf": true,
    "dimensions_json": false,
    "text_json": true
  },
  "artifacts": {
    "pdf_url": "/v1/parse/jobs/dwg_a1b2c3/artifacts/drawing.pdf",
    "text_json_url": "/v1/parse/jobs/dwg_a1b2c3/artifacts/text.json"
  }
}
```



**完全失败**（例：源文件损坏，尚未产出任何文件）：



```json
{
  "job_id": "dwg_a1b2c3",
  "status": "failed",
  "error": "无法打开源文件：文件损坏",
  "artifacts_ready": {
    "pdf": false,
    "dimensions_json": false,
    "text_json": false
  }
}
```



完全失败时无 `artifacts` 字段（或为空对象）；部分失败时 `artifacts` 仅含已就绪项，与 `running` 规则相同。



#### **任务状态枚举**



| `status`    | 说明                                                              |
| ----------- | --------------------------------------------------------------- |
| `queued`    | 已入队，等待执行                                                        |
| `running`   | 执行中；部分产物可能已就绪，见 `artifacts_ready`                               |
| `succeeded` | 三份产物均已就绪，均可下载                                                   |
| `failed`    |  任务未完整成功，详见 `error`；**仍返回 `artifacts_ready` 与已就绪产物的 URL**（可能为零） |



***



### **5.4 产物下载接口**



通过 §5.3 返回的 URL 或以下固定路径获取产物文件。产物一旦就绪即可下载（`running`、`succeeded`、或 `failed` 中已就绪的部分）；未就绪时返回 **404 Not Found**。



```http
GET /v1/parse/jobs/{job_id}/artifacts/dimensions.json
GET /v1/parse/jobs/{job_id}/artifacts/text.json
GET /v1/parse/jobs/{job_id}/artifacts/drawing.pdf
```



| 路径                    | Content-Type                      | 说明     |
| --------------------- | --------------------------------- | ------ |
| `.../dimensions.json` | `application/json; charset=utf-8` | 就绪后可下载 |
| `.../text.json`       | `application/json; charset=utf-8` | 就绪后可下载 |
| `.../drawing.pdf`     | `application/pdf`                 | 就绪后可下载 |



`failed` 时不应仅靠固定路径猜测哪些文件存在；**以 §5.3 轮询返回的 `artifacts_ready` 与 `artifacts` 为准**。已就绪 URL 可正常 GET；最终未生成的产物持续 404。



***





## **6. 数据格式**



绘图区/文本区的数据格式按照前期约定。



### **6.1 绘图区（`dimensions.json`）**



#### **6.1.1 顶层结构**



DWG 与 PRT 共用以下结构：



```json
{
  "meta": {
    "source_file": "string",
    "source_format": "DWG | PRT"
  },
  "pages": [
    {
      "page_index": 0,
      "dimensions": {
        "<中文类别名>": [ { ...标注对象... } ]
      }
    }
  ]
}
```



* `dimensions` 的键为中文类别名（如 `直径标注`、`形位公差`）。

* 每条标注对象至少包含：`bbox`、`layer`、`raw_text`、`type`。

* 扩展字段依 `type` 而定（如 `prefix`、`base_value`、`feature`、`datum` 等）。

#### **6.1.2 DWG 与 PRT 差异**



| 字段           | DWG                                        | PRT     |
| ------------ | ------------------------------------------ | ------- |
| `bbox`       | 必填，`[x1, y1, x2, y2]`                      | 同左      |
| `layer`      | 必填                                         | 同左      |
| `raw_text`   | 必填                                         | 同左      |
| `type`       | 必填                                         | 同左      |
| `sourcetype` |  **必填**，CAD 实体类型（如 `AcDbAlignedDimension`） | **不存在** |



### **6.2 文本区（`text.json`）**



DWG 与 PRT 采用 **不同 Schema**。



#### **6.2.1 DWG**



扁平 `cells` 结构，无表格层级：



```json
{
  "pages": [
    {
      "page_index": "0",
      "cells": [
        {
          "text": "string",
          "bbox": [x1, y1, x2, y2],
          "font": {
            "family": "string",
            "size_pt": number,
            "color": "string"
          },
          "text_runs": []
        }
      ]
    }
  ]
}
```

**`text_runs`（DWG，2026-09 起）**

| 约定 | 说明 |
|------|------|
| 何时出现 | 同一 cell 内存在 **多于 1 个** 字体/字号/颜色切片时输出非空数组；否则为 `[]` 或不携带有效切片 |
| 作用 | 描述 MText 等混排片段；外层 `font` / `text` 仍保留（`text` 为全文拼接，`font` 多为代表值，可能与某一 run 不一致） |
| 字段 | `run_id`、`text`、`font`、`font_size`（如 `"14pt"`）、`font_color`、`role`（如 `AcDbMText`） |

示例（标题 14pt + 正文 11pt）：

```json
{
  "text": "技术要求:\r\n1.一般线性尺寸公差按GB/T1804-m级;",
  "font": { "family": "simsun.ttf", "size_pt": "11", "color": "#FFFFFF" },
  "text_runs": [
    {
      "run_id": 0,
      "text": "技术要求:",
      "font": "SimSun",
      "font_size": "14pt",
      "font_color": "#000000",
      "role": "AcDbMText"
    },
    {
      "run_id": 1,
      "text": "1.一般线性尺寸公差按GB/T1804-m级;",
      "font": "SimSun",
      "font_size": "11pt",
      "font_color": "#000000",
      "role": "AcDbMText"
    }
  ]
}
```



#### **6.2.2 PRT**



表格层级结构，支持合并单元格：



```json
{
  "pages": [
    {
      "page_index": 0,
      "tables": [
        {
          "table_index": 0,
          "cells": [
            {
              "cell_index": 0,
              "text": "string",
              "row": 0,
              "col": 0,
              "row_end": 0,
              "col_end": 0,
              "bbox": [x1, y1, x2, y2],
              "font": {
                "family": "string",
                "size_pt": number,
                "color": "string"
              }
            }
          ]
        }
      ]
    }
  ]
}
```



#### **6.2.3 格式差异汇总**



| 属性              | DWG                | PRT                             |
| --------------- | ------------------ | ------------------------------- |
| 数据结构            | `pages[].cells[]`  | `pages[].tables[].cells[]`      |
| `page_index` 类型 | string（样例中为 `"0"`） | number                          |
| 行列信息            | 无                  | `row`、`col`、`row_end`、`col_end` |
| `font.color` 格式 | 如 `#FFFFFF`        | 如 `r=0,g=255,b=0`               |
| `text_runs`     | 混排时非空（见上）         | 当前文档未约定（以线上 PRT Schema 为准）     |



***





## **7. 通用约定**

| 项目      | 约定                                                                           |
| ------- | ---------------------------------------------------------------------------- |
| 协议      | HTTP/1.1                                                                     |
| 字符编码    | JSON 产物 UTF-8（无 BOM）                                                         |
| 请求/响应格式 | JSON（文件上传除外）                                                                 |
| 坐标单位    | `pdf_pt`，左下原点，Y 向上                                                           |
| 页码      | 请求参数 `pages` 与 JSON `page_index` 均从 0 起；省略 `pages` = 解析全部页                   |
| 轮询间隔    | 建议 2s；对 429/502/503/504 可重试                                                  |
| 单次解析产物  | PDF + `dimensions.json` + `text.json`，坐标系一致                                  |
| 产物获取    | 通过 `artifacts.*_url` 下载；`running` / `failed` 见 `artifacts_ready`；轮询响应不内嵌文件内容 |
| 未就绪产物   | 对应 artifact GET 返回 404                                                       |
| 任务完成    | `succeeded` = 三份均已就绪；`failed` = 未完整成功，但 **仍须返回 `artifacts_ready` 与已就绪 URL**  |
| 源文件提交   | 仅支持 `multipart/form-data` 上传                                                 |



***



## **8. 请求示例**

```bash
# 健康检查
curl -s http://{host}:{port}/health

# 创建解析任务（省略 pages → 解析全部页）
curl -s -X POST http://{host}:{port}/v1/parse/jobs \
  -F "file=@drawing.dwg"

# 仅解析第 1 页（page_index=0）
curl -s -X POST http://{host}:{port}/v1/parse/jobs \
  -F "file=@drawing.dwg" \
  -F "pages=0"

# 查询任务状态（running / failed 时见 artifacts_ready 与已就绪 URL）
curl -s http://{host}:{port}/v1/parse/jobs/{job_id}

# 产物就绪即可下载（running / succeeded 均可；未就绪返回 404）
curl -s -o dimensions.json \
  http://{host}:{port}/v1/parse/jobs/{job_id}/artifacts/dimensions.json
curl -s -o text.json \
  http://{host}:{port}/v1/parse/jobs/{job_id}/artifacts/text.json
curl -s -o drawing.pdf \
  http://{host}:{port}/v1/parse/jobs/{job_id}/artifacts/drawing.pdf
```


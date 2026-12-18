# DWG 源图纸消费 — Gateway 编排开发说明

## 目标

上传 `.dwg` 后，在 Demo UI **「图纸解析」** 页卡的 **「绘图区」** 子页签下，展示标注解析结果（与 PDF 链路同一套 `unified_drawing.json` → `/api/jobs/{id}/parse` 接口）。

## 数据流

```
前端上传 .dwg
    ↓
review-gateway 暂存（staging）
    ↓
标注轨解析（ARQ 或同步）
    ├─① CAD 解析服务  POST /v1/parse/jobs  → 轮询 → 下载 drawing.pdf + dimensions.json
    ├─② dimension-service  POST /v1/dwg-drawing/extract（PDF + JSON → export_rows）
    ├─③ 标注轨 dimension-service POST /v1/dwg-drawing/extract
    └─③ 文本轨 text-extract POST /v1/dwg-text/extract
    ↓
GET /api/jobs/{job_id}/parse  → 前端「图纸解析 / 绘图区」
```

文本四块轨：**已上线**（`text.json` → `/v1/dwg-text/extract` → `text_areas`）；与标注轨共享 `cad_source/`（`ensure_cad_artifacts` 幂等，仅 POST 一次 CAD 解析）。

CAD 上游接口契约见：[CAD源图纸解析服务接口.md](./CAD源图纸解析服务接口.md)（含 DWG `text_runs` 混排字段说明）。

**`text_runs`（DWG）**：cell 内混字体/字号/颜色时，下游以 `text_runs` 为准（`table_io` 归一化覆盖外层 `font`；`cell_styles` 透传 runs；UI 可展示混排芯片）。

## 新增/修改模块

| 模块 | 说明 |
|------|------|
| `parse/cad_source_client.py` | CAD 解析服务 HTTP 客户端（创建任务、轮询、下载产物） |
| `parse/cad_artifacts.py` | CAD 解析幂等缓存（双轨共享 `cad_source/`） |
| `parse/dwg_text.py` | 串联 CAD 产物 + `/v1/dwg-text/extract` |
| `parse/dwg_annotation.py` | 标注轨（可选复用 `cad_art`） |
| `parse/input_resolver.py` | 识别 `.dwg` / `.prt`，`media_type=dwg` |
| `parse/orchestrator.py` | `media_type=dwg` 时分流；`source=CAD` 行纳入标注列表 |
| `parse/dimension_client.py` | `extract_dwg_by_path()` 调 `/v1/dwg-drawing/extract` |
| `jobs/manager.py` | 上传暂存、解析轨 DWG 分支、跳过 DWG 文本轨 |
| `config/review-gateway.yaml` | `parse.cad_parse_service` 配置段 |

## 配置

`pipeline_all/config/review-gateway.yaml`：

```yaml
parse:
  cad_parse_service:
    enabled: true
    base_url: http://10.0.62.20:18761
    timeout_sec: 900
    poll_interval_sec: 2.0
  dimension_service:
    enabled: true
    base_url: http://127.0.0.1:8068
```

环境变量覆盖：`CAD_PARSE_SERVICE_URL`、`DIMENSION_SERVICE_URL`。

## 产物目录（单任务）

```
data/jobs/{job_id}/parse/
├── cad_source/              # 两轨共享（ensure_cad_artifacts）
│   ├── drawing.pdf
│   ├── dimensions.json
│   └── text.json
├── annotations/             # dwg-drawing 消费产物
└── text/                    # dwg-text 消费产物（layout/structure/final/merged.json）
```

## 依赖服务

1. **CAD 解析服务**（:18761）— 必须可达  
   - 当前部署 API：`POST /api/v1/jobs` → 轮询 `GET /api/v1/jobs/{jobId}` → 下载 `files[].downloadUrl`  
   - 产物名：`drawing.pdf`、`dimension.json`（gateway 落盘为 `dimensions.json`）、`text.json`  
   - 设计文档形态（`/v1/parse/jobs`）可通过 `api_style: legacy` 切换  
2. **dimension-service**（:8068）— 必须可达，负责 `/v1/dwg-drawing/extract`

## 使用方式

1. 启动 gateway（:8080）、dimension-service（:8068）、text-extract（:8070）  
2. 确认 CAD 解析服务健康：`GET http://10.0.62.20:18761/health`  
3. Demo UI 上传 `.dwg`，选择含 **标注类规则** 的规则包，提交任务  
4. 打开任务 → **图纸解析** → **绘图区** / **文本区**  

测试样本：`OCR/源图纸消费/源图纸测试包/dwg_all/`

## 已知限制（初版）

- 多页 DWG：暂按单页任务处理（`page_count=1`），多页扩展需先 CAD 解析拿页数再拆 job  
- 文本四块：依赖 text-extract `/v1/dwg-text/extract`；配置见 `config/text-extract.yaml` → `dwg_text:`  
- PRT：输入识别已预留 `.prt`，编排与 DWG 共用接口，需另测  

## 后续

- eval-console DWG 文本数据集跑批
- cell 可视化：`text_extract_service/dwg_text/debug/cell_viz`（8092，测试用）  

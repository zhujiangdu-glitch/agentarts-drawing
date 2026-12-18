# DWG 源图纸标注消费 — 开发说明（初版）

## 做什么

把 **PDF 图纸 + CAD 解析 JSON** 合并成审核模块能用的 **标注列表（export_rows）**。

和 PDF 主流程（OCR + VLM）分开：DWG 链路在 `dimension_service/dwg_drawing/`，通过 `/v1/dwg-drawing/extract` 对外提供。

## 数据怎么流

```
JSON 解析 ──→ 大面积过滤 ──→ 同坐标合并
                    ↓
PDF 光栅化 ──→ layout 检测 ──→ 只留绘图区内的标注
                    ↓
              绘图区涂白 ──→ symbol 检测
                    ↓
         symbol 与源框关联（1:1 直接合并；多 CAD→1 symbol 走冲突 VLM）
                    ↓
    分类（统一 dimension_classify + dimension_type_matchers.yaml）
                    ↓
              export_rows 输出
```

## 关键决策（已落地）

| 项 | 方案 |
|----|------|
| 配置位置 | `config/default.yaml` → `dwg_drawing:` |
| 坐标 | 内部统一像素、**原点左上**；JSON 为 PDF pt 左下，pipeline 内换算 |
| symbol 匹配 | 源框 **90% 面积** 落在 symbol 内算匹配（`source_in_symbol_ratio`）；匹配成功后 **bbox 以 symbol 框为准** |
| 仅 symbol 无源框 | 默认**丢弃**（`keep_symbol_only: false`）；为 true 时保留并**走 VLM** 识别 |
| 源框无 symbol | 默认保留；`drop_unmatched_cad_types` 指定类型丢弃，含 `*` 表示全部丢弃 |
| 分类 | 与 PDF 共用 **`dimension_type_matchers.yaml`**；导出前 **CAD 字段打包为 `vlm_json`**（与 VLM schema 同形） |
| 合并形态 | `UnifiedAnnotation`（中间）→ 最终 **一条 export_row** |
| 源框内部合并时机 | **symbol 引入之前**（ingest：同坐标多类别合并为一条） |
| symbol 关联时机 | symbol 检测之后；1:1 匹配则 **bbox 用 symbol 框**，content 用源 `raw_text` |
| 多 CAD→1 symbol | 不重复输出；裁 **symbol 切片** + YOLO 类别走 VLM（`conflict_vlm.enabled`） |
| 强制 VLM 类别 | `conflict_vlm.force_yolo_classes`：1:1 匹配也走 VLM（**不受** enabled 开关限制） |
| 信任 CAD 类型 | `symbol.trust_cad_types`：匹配时丢弃 symbol，保留 CAD 框（1:1 或冲突组内**全部** CAD 均在集合中） |
| VLM 冲突有效 | **bbox/class 用 YOLO**，结构化 **`vlm_json` 用 VLM 输出** |
| VLM 冲突拒绝 | 回退为 **最优 CAD 框**（覆盖比最大，其次 raw_text 最长） |
| 1 CAD→多 symbol | 取 **覆盖比最大** 的 symbol |

冲突策略见 `dwg_drawing/conflict_vlm.py`；产物 `page_*/conflict_vlm.json`。

## 目录结构（tfs）

```
dimension_service/
├── dwg_drawing/          # 核心逻辑
│   ├── ingest.py         # JSON 解析、过滤、去重
│   ├── raster.py         # PDF 光栅化、涂白
│   ├── model_client.py   # 调 layout/symbol API
│   ├── merge.py          # 绘图区过滤、symbol 合并、冲突分组
│   ├── conflict_vlm.py   # 多 CAD→1 symbol：VLM 消歧
│   ├── classify_adapter.py  # 转 export_row + 统一 dimension_classify
│   └── pipeline.py       # 编排
├── api/dwg_drawing_routes.py
└── docs/API.md           # 第 11 节接口说明
```

## 怎么调用

```bash
curl -X POST http://127.0.0.1:8068/v1/dwg-drawing/extract \
  -H 'Content-Type: application/json' \
  -d '{
    "pdf_path": "/path/to/drawing.pdf",
    "json_path": "/path/to/drawing.json"
  }'
```

## 前端验证（不在 tfs）

测试页：`/home/ht0820/OCR/dwg_test_viewer`（端口 8768）

- 阶段1：layout / symbol 检测可视化  
- 阶段2：调用 `/v1/dwg-drawing/extract`，展示消费结果框  

## 后续待办

- 用 DWG819 全量样本验证冲突 VLM 命中率  
- PRT 链路：`prt_drawing/` 薄封装 + `/v1/prt-drawing/extract`（核心与 DWG 共用 `dwg_drawing/`）
- 按需接入异步 jobs 队列  

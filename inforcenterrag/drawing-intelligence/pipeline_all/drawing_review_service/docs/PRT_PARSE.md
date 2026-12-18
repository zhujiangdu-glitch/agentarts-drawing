# PRT 源图纸解析（文本轨）

## PDF / PRT 打标是否同一套？

**是。** PRT 在线文本轨直接复用 PDF 轨 **Stage4a**：

| 环节 | PRT 文本轨 | 参考 |
|------|-----------|------|
| 打标 | `pipeline/stage4a_tag.classify_table_crop_stage4a`（共用） | `prt_text/classify.py` 转调 |
| 标签规范 | `pipeline_shared.text_table_core.tags.normalize_table_tags` | 与 PDF/DWG 一致 |
| VLM 凭证 | `pipeline/vlm_runtime.get_vlm_endpoint`（读 text-extract 配置） | 禁止空 Key 硬编码 |
| HTTP | `POST /v1/prt-text/extract` | 镜像 `/v1/dwg-text/extract` |
| Gateway | `parse/prt_text.py` → `call_prt_text_extract_service` | `media_type=prt` |
| 预览图 | CAD `drawing.pdf` → `parse/preview/page_XXX.png` | 避免前端直接加载 `.prt` |

**不要**使用离线四类（标题栏|明细表|变更栏|other）。

---

## 定区策略（已实现）

1. **有 CAD `pages[].tables[]`**（`source_layout=fragmented`）→ 每表 union bbox 为一个 logical region，**不做 Layout**。
2. **仅扁平 `pages[].cells[]`**（`:18762` 样机现状）→ **`layout_fallback=true`** 时复用 `dwg_text.layout_assign.assign_page` 定区。
3. 光栅 PDF → 每 region 裁切 → Stage4a 打标 → 按 tags 结构化。
4. **技术要求**：PRT CAD 默认无非 table；`prt_text.tech_requirements.source=pdf`（默认）时在表格结构化后补跑 PDF note 轨（`notes_only`，只写 `technical_requirements`）。`source=off` 则关闭。

配置：`config/text-extract.yaml` → `prt_text:`

```yaml
prt_text:
  layout_fallback: true
  tech_requirements:
    source: pdf   # pdf | off；可用 PRT_TECH_REQUIREMENTS_SOURCE 覆盖
  mask:
    shrink_pt: 0.5
    shrink_ratio: 0.08
    crop_padding_pt: 2.0
```

环境变量（可选覆盖 yaml）：`PRT_MASK_SHRINK_PT`、`PRT_MASK_SHRINK_RATIO`、`PRT_CROP_PADDING_PT` 等（见 `text_extract_service/config/loader.py`）。

---

## 结构化策略

| 标签 | 有 row/col | 无 row/col（线上样机） |
|------|-----------|---------------------|
| `title_block` / `additional_block` | mask（内缩置白+重填）+ VLM → KV | 同左 |
| `bom` / `revisions*` | `extract_tabular_rows` 规则聚合 | 降级 VLM（参考 `dwg_text.structure_runner`） |

mask 参数默认对齐离线 PRT：`shrink_pt=0.5`, `shrink_ratio=0.08`, `crop_padding_pt=2.0`。

产物路径（单页）：`parse/text/page_001/structure/tables/tableN/{crop,whiten,masked,classify}.png/json`

---

## P0 样机结论（2026-08-27，`:18762`）

任务：`prt-20260827080201-3e132a7b`（样例 `210300492_s_210300492-004-dwg1.prt`）

### `*_table.json` Schema（当前线上）

```json
{
  "meta": { "source_format": "PRT" },
  "pages": [{
    "page_index": 0,
    "cells": [{ "bbox": [...], "text": "...", "font": { "family", "size_pt", "color" } }]
  }]
}
```

- **有** `pages[].cells[]`（扁平，本样例 57 格）
- **无** `tables[]`
- **无** `row` / `col`

### Schema 缺口与 Layout 兜底

| 假设 | 现状 | 审图侧处理 |
|------|------|-----------|
| 已有表结构 → 不做 Layout | 线上无 tables | `layout_fallback` → Layout 定区 |
| 明细/变更靠 row/col | 无行列 | bom/rev 走 VLM 降级 |
| 标题/附加 mask+VLM | 可行 | 已实现，mask 可配 |

**建议与 CAD 对齐**：恢复 `pages[].tables[].cells[]` + 合并行列，可减少 Layout 依赖、启用规则聚合。

样机落盘：`drawing_review_service/docs/prt_cad_probe_210300492/`

---

## 8093 PRT cell 可视化

- 模块：`text_extract_service/prt_text/debug/cell_viz/`
- 筛选：`media_type=prt` 的 8080 Gateway 任务
- 展示：table/cell 叠加 + `structure/tables/tableN` 下 crop/whiten/masked/classify
- 启动：

```bash
cd pipeline_all
python -m text_extract_service.prt_text.debug.cell_viz.cli serve --port 8093
```

或 `scripts/run_local_stack.sh`（`prt_text.debug.cell_viz_enabled=true` 时自动起 8093）。

---

## 相关文件

| 路径 | 说明 |
|------|------|
| `text_extract_service/prt_text/pipeline.py` | 主入口 `run_prt_text_extract` |
| `text_extract_service/prt_text/pdf_note_tech.py` | 技术要求 PDF note 适配器 |
| `text_extract_service/api/prt_text_routes.py` | `/v1/prt-text/extract` |
| `drawing_review_service/parse/prt_text.py` | Gateway 编排 |
| `config/text-extract.yaml` | `prt_text` 配置块 |

离线中文键 JSON（`表格[].Tables{}`）可在 `prt_text/table_io.py` 中归一化为 pages 形态。

# GT 完整性编排（从零建库）

评估范围 = **事先约定「该图上该点名的对象」**（不以推理审核行为评估范围）。

## 标注轨

评估范围 = **GT-B 目标检测** → `gt/instances.json`。  
OCR 区检可选；细类在 **GT-G** 在线录入。

## 文本轨（在线标注）

| 步骤 | 说明 |
|------|------|
| **GT-A（必须）** | 版面 table/note/drawing；后继打标/应审的锚点 |
| **打标 GT（GT-T）** | 溯源「table 分类打标」真值页；细标签多选（明细组互斥）：`title_block` / `bom` / `bom_body_only` / `revisions` / `additional_block` / `other`；note 固定技术要求；落盘 `gt/table_tags.json`。历史细标 `revisions_header_only`（约 424 份旧 GT）**读时 normalize 映射为 `revisions`**，不强制批量改盘；新旧 node_check 标签分布不可直接比。 |
| **GT-E** | 「四块字段结构化」真值页：无真值时默认预填推理；表单增删改（标题=字段名/取值；明细/变更=行列；技术要求=条文）；落盘 `gt/text_fields.json` |
| **GT-D** | 暂不做真值，只展示 OCR pred |

文本「应审/应跳过」：规则 `target_area` ∈（打标 GT ∪ GT-E 非空块）。见完整性页「文本规则应审 / 应跳过」。

文本「漏提/多提」：真值认定的语义块 vs 推理四块非空对照（完整性页「文本块存在性对齐」）。

## 上传约定

| 内容 | 槽位 / 后缀 | 落盘 |
|------|-------------|------|
| 图纸 | `drawings` | `source.*` |
| 版面检测 | `gt_a` / `{stem}_layout.json` | `gt/layout.json` |
| 目标检测 | `gt_b` / `{stem}_annotation.json` | `gt/annotations.json` + **自动** `gt/instances.json` |
| OCR 区检 | `gt_ocr_det` / `{stem}_ocr_det.json` | `gt/ocr_regions.json` + 刷新 instances |

## Run 后产物

`eval/runs/{run_id}/drawings/{id}/gt_align.json`：

- `align` / `expected` / `completeness`：标注检测与应审
- `expected_text`：文本规则应审 / 应跳过
- `text_area_align`：文本块漏提 FN / 多提 FP
- `text_audit_completeness`：期望应审 vs 实际送审（多送/少送）+ 内容不一致溯源（对照 GT-E → OCR/VLM推导）

API：`GET .../completeness?recompute=1`  
保存打标：`PUT .../table-tags`；保存 GT-E：`PUT .../gt-e`；保存 GT-G：`PUT .../gt-g`。

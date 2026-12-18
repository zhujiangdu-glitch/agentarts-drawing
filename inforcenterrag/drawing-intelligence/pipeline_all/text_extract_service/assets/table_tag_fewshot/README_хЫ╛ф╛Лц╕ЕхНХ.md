# Table 打标 Few-shot 图例库（消费清单）

根目录：`pipeline_all/text_extract_service/assets/table_tag_fewshot/`（纳入 git；原 `tmp/fewshot打标样例` 仅草稿）

## 版式约定（已与业务对齐）

1. **有标题栏 ⇒ 变更区通常一并粘连**（空表头也算变更区存在 → `revisions`）。
2. **明细主列**通常在标题栏正上方粘连；不要用「画面只有明细、无标题」教 `bom`。
3. **不纳入图例**：仅标题无变更、标题+明细却无变更、明细仅空表头行等极端情况。
4. **例外**：`bom_body_only`（明细续列）常被版面裁成独立 crop，可无标题栏。
5. 已删除标签：`bom_header_only` / 明细仅表头（并入 `bom`）；`revisions_header_only` / 变更仅表头（读时映射 → `revisions`，同 bom_header_only 先例）。

合法 tags：`title_block` | `bom` | `bom_body_only` | `revisions` | `additional_block` | `other`

---

## 纳入消费（ready）

| 目录 | tags | 切图 | 检查结论 |
|------|------|------|----------|
| `01_title_rev_header` | `title_block` + `revisions` | `image.png` | ✅ 标题+空变更粘连，无明细 |
| `02_title_rev_bom` | `title_block` + `revisions` + `bom` | `image.png` | ✅ 标题+空变更+上方明细主列 |
| `04_bom_body_only` | `bom_body_only` | `image.png` | ✅ 无表头续列 |
| `06_title_revisions_data` | `title_block` + `revisions` | `image.png` | ✅ 标题+有数据变更（对比 01） |
| `07_additional_block` | `additional_block` | `image1.png`, `image_2.png` | ✅ 档案竖条 + 签署竖条两变体 |
| `08_other_pipe_table` | `other` | `image.png`, `image_1.png` | ✅ 参数表负例两张 |
| `10_additional_vs_title_sign` | 见 meta | `image.png` | ⚠️ **对比示意**：整图含标题栏；消费时优先只取左侧附加栏，或仅作文案对照（`usage=contrast_legend`） |

每个目录的权威字段见 `meta.json`（`status` / `crop_files` / `in_shot_set`）。

---

## 已停用（skipped，无切图、不消费）

| 目录 | 原因 |
|------|------|
| `03_title_bom` | 有标题通常有变更区，标题+明细且无变更极少见 |
| `05_title_only` | 「几乎只有标题栏」不存在 |
| `09_title_bom_empty_rows` | 明细空表头行几乎不出现，未提供切图 |

---

## 其它文件

| 路径 | 说明 |
|------|------|
| 根目录 `image.png` | 早期多框总览示意，**不入 shot 集**（可选人读） |
| 各目录 `SKIPPED.txt` | 停用说明 |

---

## 消费开发建议（下一步）

### 已落地：轻量 few-shot（当前默认）

每次 table 打标请求附加 **约 3 张** 固定图 + 待判 crop：

1. 根目录 `image.png`（整图色框总览说明书）
2. `01_title_rev_header/`（标题+变更正例；文案强调**禁止漏 revisions**）
3. `04_bom_body_only/`（明细续列正例；文案强调**禁止误标 bom**）

配置见 `pipeline_all/config/text-extract.yaml` → `pipeline.table_tag_fewshot`：

- `enabled: true` / `TABLE_TAG_FEWSHOT=1`
- `mode: light`
- 改开关或更换图例后需 **重启 text-extract worker**（会清 few-shot 进程内缓存）

加载实现：`pipeline/table_tag_fewshot.py` → `_light_shot_specs` / `format_fewshot_prompt_block`。  
打标 prompt 接入：`layout_ocr_vlm_pipeline.build_table_tag_vlm_prompt`（`fewshot_block`）。

全量多图 shot 池（02/06/07/08…）**仍可选扩展**，等轻量对照稳定后再开。

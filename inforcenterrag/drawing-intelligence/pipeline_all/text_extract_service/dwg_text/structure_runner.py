#!/usr/bin/env python3
"""DWG 逻辑区结构化：打标 + 切图/cells JSON 分轮 id 组合 → merged.json。

上游：dwg_layout_assign（Layout table/note 框 + 全量/碎表 cells 归属）。
下游：prt_table_review_service 审核 UI。

主路径（不做 OCR、不置白重填）：
  1) note 区默认技术要求；table 区细化分类 tags
  2) 按粗类型分轮抽取（header_only / 续列注入主列表头）
  3) **路径 B（默认）**：VLM 只吃原切图 + cells JSON（无双面板）；id_panel 仅人工对照
     环境变量 DWG_USE_DUAL_PANEL=1 可恢复明细/变更双面板
  4) JSON 回绑文本/字体/颜色 → merged.json
"""

from __future__ import annotations

import base64
import json
import os
import re
from io import BytesIO
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageFont

from text_extract_service.dwg_text.cell_enrich import (
    CROP_PADDING_PT,
    box_from_cell_ids,
    crop_bounds_with_padding,
    enrich_title_block,
    normalize_cell_ids,
    pdf_bbox_to_crop_px,
    styles_are_uniform,
    styles_for_cell_ids,
)
from text_extract_service.dwg_text.vlm_utils import crop_table_from_page, parse_json_from_vlm
from pipeline_shared.text_table_core.dual_panel import dwg_needs_dual_panel
from pipeline_shared.text_table_core.postprocess import (
    apply_revision_header_cell_gate,
    ensure_bom_from_cells,
    filter_invented_revision_rows,
    reconcile_tags_with_reason,
    refine_tags_with_cell_hints,
)
from pipeline_shared.text_table_core.tags import normalize_table_tags

VLM_TIMEOUT = int(os.environ.get("DWG_VLM_TIMEOUT", "300"))
MAX_CELLS_IN_PROMPT = 500
DUAL_GAP_PX = 6

_DEFAULT_VLM_API_BASE = "https://www.autodl.art/api/v1"
_DEFAULT_VLM_MODEL = "qwen3-vl-plus"
_DEFAULT_VLM_TOKEN = "4yRajPMr2Nf81jhqC1H0vR29MvLykvbRnWdgQwKTW9ATWC4K"

_PRT_DATA_DIR = Path(__file__).resolve().parent
_FONT_CANDIDATES = (
    str(_PRT_DATA_DIR / "文本区域信息提取/text_extract_service/assets/fonts/NotoSansCJKsc-Regular.otf"),
    str(_PRT_DATA_DIR / "vlm提取文本区域坐标/fonts/NotoSansCJKsc-Regular.otf"),
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)

_FONT_CACHE: dict[int, ImageFont.ImageFont] = {}

EXTRACT_TYPE_ORDER = ("变更栏", "明细表", "标题栏")

# 细化内容标签（落盘用英文 key）——对齐真值：标题栏/明细栏/明细仅表头/明细续列/变更栏/其它
CONTENT_TAGS = (
    "title_block",
    "revisions",
    "bom_header_only",
    "bom",
    "bom_body_only",
    "other",
)
# UI / 人工对照用中文（与真值表一致；抽取分轮仍用 TAG_TO_TABLE_TYPE 粗类型）
TAG_DISPLAY_ZH = {
    "title_block": "标题栏",
    "revisions": "变更栏",
    "revisions_header_only": "变更栏",  # 历史细标读映射
    "bom": "明细栏",
    "bom_header_only": "明细仅表头",
    "bom_body_only": "明细续列",
    "other": "其它",
    "technical_requirements": "技术要求",
}
TAG_TO_TABLE_TYPE = {
    "title_block": "标题栏",
    "revisions_header_only": "变更栏",  # 历史细标读映射
    "revisions": "变更栏",
    "bom_header_only": "明细表",
    "bom": "明细表",
    "bom_body_only": "明细表",
    "other": "other",
    "technical_requirements": "技术要求",
}
_TAG_ALIAS = {
    "title_block": "title_block",
    "title": "title_block",
    "标题栏": "title_block",
    "revisions": "revisions",
    "revision": "revisions",
    "变更栏": "revisions",
    "变更区": "revisions",
    "revisions_header_only": "revisions",
    "变更栏仅表头": "revisions",
    "变更仅表头": "revisions",
    "仅变更表头": "revisions",
    "bom": "bom",
    "parts_list": "bom",
    "明细表": "bom",
    "明细栏": "bom",
    "bom_header_only": "bom_header_only",
    "明细仅表头": "bom_header_only",
    "仅明细表头": "bom_header_only",
    "明细栏仅表头": "bom_header_only",
    "bom_body_only": "bom_body_only",
    "明细续列": "bom_body_only",
    "明细仅表体": "bom_body_only",
    "明细栏续列": "bom_body_only",
    "other": "other",
    "其它": "other",
    "其他": "other",
    "杂质": "other",
    "杂质/其它": "other",
    "无关": "other",
    "unknown": "other",
    "technical_requirements": "technical_requirements",
    "技术要求": "technical_requirements",
}
# 同组互斥：明细续列不可与明细栏/明细仅表头并存
_BOM_GROUP = ("bom", "bom_body_only", "bom_header_only")

# 双面板：满血变更 / 满血明细 / 续列
TAGS_NEED_DUAL_PANEL = frozenset({"revisions", "bom", "bom_body_only"})
# 兼容旧接口
TYPES_NEED_DUAL_PANEL = frozenset({"明细表", "变更栏"})

_FOCUS_SUFFIX = (
    "\n【本轮任务边界】本裁片经分类可能同时含多种表格（{all_types}）。"
    "本轮**只抽取「{focus_type}」**；图中其它类型内容一律忽略，禁止混入本轮 JSON。\n"
)

_IMAGE_DESC_CROP = (
    "输入为表格区域 **原切图**（无右侧 id 面板）。\n"
)
_IMAGE_DESC_DUAL = (
    "输入为 **左右等宽双面板**：左=原切图；右=白底参考图，按布局标注 [id]原文"
    "（id 与附加 JSON 一致）。\n"
)

TITLE_VLM_PROMPT = (
    "你是工程图纸标题栏结构化助手。\n"
    "{image_desc}"
    "附加 JSON 为各 cell 真值（id, text）。\n\n"
    "任务：输出 title_block 数组。每项：\n"
    "  - label：字段名展示文本（可为 null）；中英并列标签请合并书写，如「质量/weight」\n"
    "  - value：字段值（可为 null）\n"
    "  - label_ids：组成 label 的 cell 短 id 列表（可多个，如质量+weight）\n"
    "  - value_ids：组成 value 的 cell 短 id 列表\n"
    "  - cell_ids：label_ids ∪ value_ids（便于定位）\n\n"
    "规则（求准，禁止臆造）：\n"
    "  - 依据切图布局与 id 对照配对；不得输出坐标；禁止翻译。\n"
    "  - **禁止自行推理/补全 label**：图上没有写出的字段名就不要 invent（如公司名旁无「单位」二字 → label 必须为 null，只填 value）。\n"
    "  - 判定某 cell 是 key 就只进 label_ids；是 value 就只进 value_ids；**允许单边**：可以只有 label 没有 value，或只有 value 没有 label。\n"
    "  - label / value 文本必须来自对应 cell 的原文（可拼接），不得用常识改写。\n"
    "  - 碎块合并：同一语义标签的中/英拆成多 cell 时，全部放入 label_ids。\n"
    "  - 签名栏（设计/制图/校对/审核/工艺/标准化/批准）属于标题栏，不是变更栏。\n"
    "  - 不要输出明细表行或变更记录行。\n\n"
    "cells JSON：\n{cells_json}\n\n"
    '只返回 JSON：{{"title_block":[{{"label":null,"value":"某某公司",'
    '"label_ids":[],"value_ids":["14"],"cell_ids":["14"]}}]}}'
)

BOM_VLM_PROMPT = (
    "你是工程图纸明细表(BOM)结构化助手。\n"
    "{image_desc}"
    "附加 JSON 为各 cell 真值。\n\n"
    "{bom_extra}"
    "任务：\n"
    "  1) 输出 headers：表头列名有序数组（与图上一致，**不得漏列**）；\n"
    "  2) 输出 bom 数组。每一数据行一项：用 headers 中的列名作键，值为原文；\n"
    "     cell_ids：该行涉及的全部短 id；跳过纯表头行；全空数据行可省略。\n\n"
    "【复合/分层表头 — 必须拆列】\n"
    "  - 父表头下有多个子列时，必须拆成独立列名，不得合并成一个父名、也不得丢弃。\n"
    "  - 例：父「重量」下有「单件」「总计」→ headers 写「单件重量」「总计重量」"
    "（或图上原文拼接：单件+重量 / 总计+重量）。\n"
    "  - 即便这些列的数据格全空，headers 仍必须保留；数据行对应键填 null。\n"
    "不得输出坐标。不要输出标题栏键值对或变更记录。\n\n"
    "cells JSON：\n{cells_json}\n\n"
    '只返回 JSON：{{"headers":["序号","代号","名称","数量","材料","单件重量","总计重量","备注"],'
    '"bom":[{{"序号":"1","代号":"...","名称":"...","数量":"1","材料":"...",'
    '"单件重量":null,"总计重量":null,"备注":null,"cell_ids":["0","1"]}}]}}'
)

REVISIONS_VLM_PROMPT = (
    "你是工程图纸变更栏结构化助手。\n"
    "{image_desc}"
    "附加 JSON 为各 cell 真值。\n\n"
    "{rev_extra}"
    "任务：输出 revisions 数组。表头 key 与图上列名一致"
    "（常见：标记/处数/分区/更改文件号/签名/年月日/日期/版本 等）。\n"
    "【禁止臆造】cells/图上看不到的列名或空表头行一律不要输出；"
    "找不到变更表头原文时 revisions 必须为 []。\n"
    "不得输出坐标。不要输出标题栏键值或明细表行。\n\n"
    "cells JSON：\n{cells_json}\n\n"
    '只返回 JSON：{{"revisions":[{{"更改文件号":"A","签名":null,"日期":"2023.05",'
    '"cell_ids":["12","20"]}}]}}'
)

TECH_VLM_PROMPT = (
    "你是工程图纸技术要求结构化助手。\n"
    "{image_desc}"
    "版面检测已将本区标为 note（技术要求/备注）；无需再分类。\n"
    "附加 JSON 为各 cell 真值（id, text）。\n\n"
    "任务：输出 technical_requirements 数组。每项：\n"
    "  - text：条文展示文本（可合并多 cell，保持原图语言，禁止翻译）\n"
    "  - cell_ids：组成该条的短 id 列表\n"
    "输出裁片内全部条文，尽量不遗漏；标题行（技术要求/备注）可单独一条。\n"
    "【行内水平空隙 — 按字宽写入空格】以原图为准；以本行邻近汉字宽度为「1 字宽」。\n"
    "  · 正常「数字后空一字」→ text 只留 1 个半角空格；\n"
    "  · 两段文字间空隙明显大于 1 字宽（序号↔正文、正文↔正文皆同）→ "
    "估约几个字宽就插入几个**全角空格**（U+3000「　」，四舍五入，至少 2）；"
    "禁止用半角空格凑长空，禁止压成单空格。\n"
    "  · cells 的 text 常无空格，勿被带偏；以图上真实空隙为准。\n"
    "不得输出坐标。\n\n"
    "cells JSON：\n{cells_json}\n\n"
    '只返回 JSON：{{"technical_requirements":[{{"text":"2.　　　　　部分着工程面漆，颜色随工程","cell_ids":["0","1"]}}]}}'
)

CLASSIFY_PROMPT = (
    "当前为一块机械工程图纸的 **table** 裁片原图（请直接看图中表头与版式）。\n"
    "角色：机械工程图纸版面分析员。\n\n"
    "任务：**只做内容打标**，判断本裁片包含哪些语义区域（可多选）。\n\n"
    "可选标签（只用英文 key；括号内为中文真值名）：\n"
    "  - title_block（标题栏）：图名/图号/比例/重量/材料、签名栏等。有即标，二值即可。\n"
    "  - revisions（变更栏）：有表头或有数据一律 revisions；空表头也算变更区存在。\n"
    "  - bom_header_only（明细仅表头）：明细栏**仅有表头**、无零件数据行。\n"
    "  - bom（明细栏）：明细主列（有表头，通常在标题栏正上方；可有数据）。\n"
    "  - bom_body_only（明细续列）：无表头、只有表体，常在主列左侧且底边与主列平齐。\n"
    "  - other（杂质/其它）：以上皆不是。\n\n"
    "【互斥】bom_header_only / bom / bom_body_only 只选最贴切的一个。\n"
    "【共存】title_block 可与变更/明细标签同选（一块裁片可同时含三者）。\n"
    "【禁止】other 不得与任何其它标签同选。\n\n"
    "【明细栏判定 — 严格】\n"
    "  1) 表头关键字：通常含 序号、图号或标准号（或代号）、名称、数量、材料、重量、备注。"
    "**若缺少「数量」与「材料」两列，大概率不是 bom**。\n"
    "  2) 表头位置：带「序号、名称」的表头行 **一定在表格最底部**（颠倒表）。\n"
    "  3) 生长方向：数据由下往上；序号底小顶大。\n"
    "  4) 左侧续列无表头、仅有内容 → 标 bom_body_only（不要标 other，也不要标 bom）。\n"
    "  5) 禁止标 bom 的杂项：管口表、接管表、法兰表、材料汇总、参数表、焊缝表等。\n\n"
    "【标题栏 / 签名栏 / 变更栏】\n"
    "  - 签名栏（设计/制图/校对/审核/工艺/标准化/批准）属 title_block，不是 revisions。"
    "勿把签名栏的「签字/日期」误当成变更表头。\n"
    "  - **变更仅表头位置（强制）**：须在**标题栏区域左上方**看到一行横向变更列表头"
    "（语义类似：标记 / 处数 / 分区 / 更改文件号 / 签字 / 日期，措辞可略有出入）。\n"
    "    · 仅当该行表头**真实画在图上**（有数据或无数据）→ revisions；空表头也算变更区。\n"
    "    · 标题栏上方空白、或仅有签名栏而无变更列表头行 → **不要**标 revisions。\n"
    "    · 禁止「凭常识/模板」臆造变更表头；图上看不到就不要写进理由、也不要进 tags。\n"
    "  - 同裁片可同时含 title_block +（真实存在的）revisions + 上方 bom。\n\n"
    "【tags 与理由必须一致 — 强制】\n"
    "  - 理由里写到的每个**真实存在**的语义区，都必须出现在 tags 中。\n"
    "  - 例：理由写「符合 bom 定义 / 有明细主列 / 明细栏」→ tags 必须含 bom 或 bom_header_only。\n"
    "  - 例：理由写「左上方变更表头/空变更表头」且图上确有该行 → tags 须含 revisions；"
    "若图上没有，理由也不应写、tags 也不要带。\n"
    "  - 禁止「理由描述有明细但 tags 漏标」或「理由先承认再否定标签」。\n\n"
    "规则：有标题/明细/变更任一块 → 不要标 other；只输出 JSON。\n"
    "{cells_block}"
    "输出示例：\n"
    '{"tags":["title_block","revisions","bom"],'
    '"置信度":0.95,"理由":"右下标题+空变更表头，上方明细主列"}\n'
    '{"tags":["bom_body_only"],"置信度":0.9,"理由":"左侧续列无表头仅表体"}\n'
    '{"tags":["other"],"置信度":0.85,"理由":"管口表，缺数量/材料列"}\n'
    "兼容：也可用字段「类型」代替 tags（中文或英文均可）。"
)


def build_classify_prompt(cells: list[dict] | None = None) -> str:
    """对齐 text_extract_service 打标 prompt；可选附带 DWG cells 文本作弱参考。"""
    cells_block = ""
    if cells:
        texts: list[str] = []
        for c in cells:
            t = re.sub(r"\s+", " ", str(c.get("text") or "").strip())
            if not t:
                continue
            texts.append(t)
            if len(texts) >= 80:
                break
        if texts:
            cells_block = (
                f"\nDWG cells 文本摘要（{len(texts)} 条，弱参考，以图为准；"
                "勿仅凭常识补标签）：\n"
                f"{json.dumps(texts, ensure_ascii=False)}\n\n"
            )
    return CLASSIFY_PROMPT.replace("{cells_block}", cells_block)


def classify_region_crop(
    crop_path: Path,
    cells: list[dict] | None = None,
) -> dict[str, Any]:
    """对 Layout table 裁片做细标签打标（共用 Stage4a）。"""
    from text_extract_service.pipeline.stage4a_tag import classify_table_crop_stage4a

    try:
        cls = classify_table_crop_stage4a(crop_path, cells=cells)
        reason = str(cls.get("reason") or "")
        tags = normalize_table_tags(cls.get("tags"))
        tags = reconcile_tags_with_reason(tags, reason)
        tags = refine_tags_with_cell_hints(tags, cells, reason=reason)
        tags = normalize_table_tags(tags)
        types = tags_to_table_types(tags)
        return {
            "tags": tags,
            "tag_labels": tags_to_display_labels(tags),
            "table_type": types[0],
            "table_types": types,
            "confidence": float(cls.get("confidence", 0.7)),
            "reason": reason,
            "method": str(cls.get("method") or "stage4a_vlm"),
            "raw_response": cls.get("raw_response", ""),
            "error": cls.get("error"),
        }
    except Exception as exc:
        return {
            "tags": ["other"],
            "tag_labels": tags_to_display_labels(["other"]),
            "table_type": "other",
            "table_types": ["other"],
            "confidence": 0.0,
            "reason": str(exc),
            "method": "stage4a_vlm_failed",
            "raw_response": "",
            "error": str(exc),
        }


_BOM_HEADER_HINTS = (
    "序号", "代号", "图号", "标准号", "名称", "数量", "材料", "重量", "备注", "单件", "总计",
)
_BOM_FORBIDDEN_HINTS = (
    "管口", "接管", "法兰", "焊缝", "材料汇总", "参数表", "技术要求",
)
# 弱提示：签名栏也常见，单独出现不足以认定变更表头
_REVISION_HEADER_HINTS_WEAK = ("签字", "签名", "年月日", "日期", "版本")
# 强提示：变更列表头专有（标题栏左上方横排）
_REVISION_HEADER_HINTS_STRONG = (
    "标记", "处数", "分区", "更改文件号", "更改文件", "修改文件号", "更改",
)
_REVISION_HEADER_HINTS = _REVISION_HEADER_HINTS_STRONG + _REVISION_HEADER_HINTS_WEAK


def _reconcile_tags_with_reason(tags: list[str], reason: str) -> list[str]:
    """理由与 tags 对账：理由写到的语义区尽量进 tags（纠正漏标）。

    变更仅表头：仅「理由承认」时补标；是否保留最终以 cell 空间证据门控为准
    （见 _apply_revision_header_cell_gate），避免把签名栏「签字/日期」误当成变更表头。
    """
    if not reason:
        return tags
    text = reason.lower()
    zh = reason
    out = list(tags)

    def _has_any(*keys: str) -> bool:
        return any(k in out for k in keys)

    # 明细：理由承认 bom / 明细主列 / 符合 bom → 补 bom*
    bom_pos = any(
        k in zh for k in (
            "明细栏", "明细表", "明细主列", "明细列", "有明细",
            "符合 bom", "符合bom", "符合`bom`",
            "bom 定义", "bom定义", "`bom`定义", "bom 定义",
        )
    ) or (
        "bom" in text
        and "bom_body" not in text
        and "不是 bom" not in zh
        and "不是bom" not in zh
        and "非 bom" not in zh
    )
    bom_header_pos = any(k in zh for k in ("明细仅表头", "仅有明细表头", "bom_header_only"))
    bom_body_pos = any(k in zh for k in ("明细续列", "续列", "bom_body_only", "无表头仅表体"))
    bom_neg = any(k in zh for k in ("不是 bom", "不是bom", "非明细", "禁止标 bom", "管口表"))

    if not bom_neg:
        if bom_body_pos and not _has_any("bom", "bom_header_only", "bom_body_only"):
            out.append("bom_body_only")
        elif bom_header_pos and not _has_any("bom", "bom_header_only", "bom_body_only"):
            out.append("bom_header_only")
        elif bom_pos and not _has_any("bom", "bom_header_only", "bom_body_only"):
            out.append("bom")

    # 变更仅表头：理由提到才补；无 cell 证据时后续 gate 会摘掉
    rev_header_mentioned = any(
        k in zh for k in (
            "变更仅表头", "变更栏仅表头", "变更栏表头", "空变更", "变更表头",
            "revisions_header_only", "仅有表头", "仅表头空",
        )
    ) or ("变更" in zh and "表头" in zh)
    rev_data_mentioned = any(
        k in zh for k in ("有变更数据", "变更数据行", "实质变更", "有数据行的变更")
    )
    if (rev_header_mentioned or rev_data_mentioned) and "revisions" not in out:
        out.append("revisions")

    if any(k in zh for k in ("标题栏", "title_block", "图名", "图号", "签名栏")):
        if "title_block" not in out:
            out.append("title_block")

    return out


def _cell_text_clean(c: dict) -> str:
    return re.sub(r"\s+", "", str(c.get("text") or ""))


def _cell_bbox(c: dict) -> tuple[float, float, float, float] | None:
    for key in ("bbox_pdf", "bbox", "pdf_bbox"):
        b = c.get(key)
        if isinstance(b, (list, tuple)) and len(b) >= 4:
            try:
                return float(b[0]), float(b[1]), float(b[2]), float(b[3])
            except (TypeError, ValueError):
                continue
    return None


def _revision_header_cell_evidence(cells: list[dict] | None) -> bool:
    """是否存在「标题栏左上方」变更列表头的 cell 证据。

    规则：至少命中 2 个强提示词（标记/处数/分区/更改文件号…）；
    若有 bbox，这些命中格应大致同排、且偏裁片左侧（相对标题栏区左上方）。
    """
    if not cells:
        return False
    hits: list[tuple[dict, str, bool]] = []
    for c in cells:
        t = _cell_text_clean(c)
        if not t:
            continue
        strong = any(h in t for h in _REVISION_HEADER_HINTS_STRONG)
        weak = any(h in t for h in _REVISION_HEADER_HINTS_WEAK)
        if strong or weak:
            hits.append((c, t, strong))
    strong_n = sum(1 for _, _, s in hits if s)
    if strong_n < 2:
        return False

    strong_cells = [c for c, _, s in hits if s]
    boxes = [_cell_bbox(c) for c in strong_cells]
    boxes = [b for b in boxes if b is not None]
    if len(boxes) < 2:
        # 无坐标时仅靠强提示词（≥2）放行
        return True

    # 同排：y 中心接近
    yc = [0.5 * (b[1] + b[3]) for b in boxes]
    y_span = max(yc) - min(yc)
    row_h = max((b[3] - b[1]) for b in boxes) or 1.0
    if y_span > max(3.0 * row_h, 18.0):
        return False

    # 偏左：相对整页/裁片 cell 包络，强提示格重心在左半
    all_boxes = [_cell_bbox(c) for c in cells]
    all_boxes = [b for b in all_boxes if b is not None]
    if not all_boxes:
        return True
    xmin = min(b[0] for b in all_boxes)
    xmax = max(b[2] for b in all_boxes)
    width = max(xmax - xmin, 1.0)
    mean_x = sum(0.5 * (b[0] + b[2]) for b in boxes) / len(boxes)
    # 标题栏左上方：变更表头通常落在左 60% 内
    return (mean_x - xmin) / width <= 0.60


def _apply_revision_header_cell_gate(
    tags: list[str],
    cells: list[dict] | None,
) -> list[str]:
    """有证据才可保留/补 revisions*；无证据则摘掉（防签名栏误标）。"""
    out = list(tags)
    ok = _revision_header_cell_evidence(cells)
    if ok:
        if "revisions" not in out:
            out.append("revisions")
        return out
    return [t for t in out if t != "revisions"]


def _ensure_bom_from_cells(
    tags: list[str],
    cells: list[dict] | None,
) -> list[str]:
    """cell 同时出现数量+材料(+序号/名称) 且无 bom* 时补 bom。"""
    if not cells:
        return tags
    blob = "".join(_cell_text_clean(c) for c in cells if _cell_text_clean(c))
    if not blob:
        return tags
    if any(t in tags for t in ("bom", "bom_header_only", "bom_body_only")):
        return tags
    if any(k in blob for k in ("管口", "接管", "法兰", "焊缝", "材料汇总", "参数表")):
        return tags
    if "数量" in blob and "材料" in blob and (
        "序号" in blob or "名称" in blob or "代号" in blob or "图号" in blob
    ):
        return list(tags) + ["bom"]
    return tags


def _ensure_revision_header_from_cells(
    tags: list[str],
    cells: list[dict] | None,
) -> list[str]:
    """兼容旧名：转调证据门控。"""
    return _apply_revision_header_cell_gate(tags, cells)


def _filter_invented_revision_rows(
    rows: list[dict],
    region_cells: list[dict] | None,
) -> list[dict]:
    """无变更表头 cell 证据时丢弃全部 revisions 行（防分类误标导致硬编空表）。"""
    if not rows:
        return rows
    if _revision_header_cell_evidence(region_cells):
        return rows
    return []

def _refine_tags_with_cell_hints(
    tags: list[str],
    cells: list[dict] | None,
) -> list[str]:
    """用 DWG cell 文本做轻量纠偏（对齐 text_extract 明细严格判定）。"""
    if not cells or not tags:
        return tags
    blob = " ".join(
        re.sub(r"\s+", "", str(c.get("text") or ""))
        for c in cells
        if str(c.get("text") or "").strip()
    )
    if not blob:
        return tags
    out = list(tags)
    has_qty = "数量" in blob
    has_mat = "材料" in blob
    # 杂表关键字：出现且较像管口类时才降级（避免「技术要求」误伤同页）
    forbidden = any(k in blob for k in ("管口", "接管", "法兰", "焊缝", "材料汇总", "参数表"))
    bomish = any(t in out for t in ("bom", "bom_header_only", "bom_body_only"))
    if bomish and (forbidden or ("bom" in out and not (has_qty and has_mat))):
        if forbidden or ("bom" in out and not (has_qty and has_mat)):
            # 仅去掉主列 bom；header_only/body_only 保留（续列本就常无数量/材料字）
            if forbidden:
                out = [t for t in out if t not in {"bom", "bom_header_only", "bom_body_only"}]
            else:
                out = [t for t in out if t != "bom"]
            if not out:
                out = ["other"]
            elif "other" in out and len(out) > 1:
                out = [t for t in out if t != "other"]
    return out or ["other"]


def _collapse_mutex_group(tags: list[str], group: tuple[str, ...]) -> list[str]:
    """同组只保留优先级最高的一个（group 顺序即优先级）。"""
    present = [t for t in group if t in tags]
    if len(present) <= 1:
        return tags
    keep = present[0]
    drop = set(group) - {keep}
    return [t for t in tags if t not in drop]


def normalize_content_tags(raw: Any) -> list[str]:
    """解析分类输出 → 细化 tags；兼容旧「类型」中文列表；强制互斥规则。"""
    if isinstance(raw, dict):
        raw = raw.get("tags") or raw.get("类型") or raw.get("labels") or []
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    out: list[str] = []
    for item in items:
        s = str(item or "").strip()
        if not s:
            continue
        tag = _TAG_ALIAS.get(s) or _TAG_ALIAS.get(s.lower())
        if tag and tag not in out:
            out.append(tag)
    if not out:
        return ["other"]
    out = _collapse_mutex_group(out, _BOM_GROUP)
    if "other" in out and len(out) > 1:
        out = [t for t in out if t != "other"]
    return out or ["other"]


def tags_to_display_labels(tags: list[str]) -> list[str]:
    """细化 tags → 真值中文标签（供 UI / classify 落盘）。"""
    labels: list[str] = []
    for tag in tags:
        zh = TAG_DISPLAY_ZH.get(tag)
        if zh and zh not in labels:
            labels.append(zh)
    return labels or ["其它"]


def tags_to_table_types(tags: list[str]) -> list[str]:
    """细化 tags → 旧分轮用粗类型（标题栏/明细表/变更栏）。"""
    types: list[str] = []
    for tag in tags:
        tt = TAG_TO_TABLE_TYPE.get(tag)
        if tt and tt != "other" and tt not in types:
            types.append(tt)
    if not types:
        return ["other"]
    order = {"变更栏": 0, "明细表": 1, "标题栏": 2, "技术要求": 3}
    return sorted(types, key=lambda x: order.get(x, 9))


def _normalize_table_types(raw: Any) -> list[str]:
    """兼容旧调用：先走细化 tags 再映射。"""
    return tags_to_table_types(normalize_content_tags(raw))


def _attach_tag_labels(payload: dict[str, Any], tags: list[str]) -> dict[str, Any]:
    payload["tags"] = list(tags)
    payload["tag_labels"] = tags_to_display_labels(tags)
    return payload


def needs_dual_panel(
    table_types: list[str] | None = None,
    *,
    tags: list[str] | None = None,
    yaml_enabled: bool = False,
) -> bool:
    """是否把双面板送给 VLM（默认路径 B 关闭）。"""
    if tags is not None:
        return dwg_needs_dual_panel(tags=tags, yaml_enabled=yaml_enabled)
    legacy = frozenset({"明细表", "变更栏"})
    if not (_flag_on_legacy() or yaml_enabled):
        return False
    return any(t in legacy for t in (table_types or []))


def _flag_on_legacy() -> bool:
    import os
    flag = os.environ.get("DWG_USE_DUAL_PANEL", "").strip().lower()
    return flag in {"1", "true", "yes", "on"}


def _bom_extra_for_tags(tags: list[str], *, shared_headers: list[str] | None) -> str:
    if "bom_body_only" in tags:
        headers = shared_headers or []
        if headers:
            return (
                "【本区为明细续列 bom_body_only】无表头。"
                f"必须使用主列已确定的表头（按列序）作为 key：{json.dumps(headers, ensure_ascii=False)}。"
                "headers 字段请原样回传该数组；只输出续列数据行。\n\n"
            )
        return (
            "【本区为明细续列 bom_body_only】无表头。"
            "若下方未提供主列表头，请根据列位推断常见明细列名，并在 headers 中给出有序数组。\n\n"
        )
    if "bom_header_only" in tags:
        return (
            "【分类：bom_header_only】仅有表头、无零件数据。"
            "请完整输出 headers（含复合表头拆列，如单件重量/总计重量）；bom 数组应为 []。\n\n"
        )
    return (
        "【明细主列】请同时给出 headers 与数据行。"
        "若零件过多存在左侧无表头续列，本区仍只负责主列（有表头侧）。\n\n"
    )


def _rev_extra_for_tags(tags: list[str]) -> str:
    if "revisions" not in tags:
        return ""
    return (
        "【分类：revisions】有表头或有数据一律 revisions；空表头也算变更区。\n"
        "  - 有实质数据行 → 只输出数据行（禁止把表头当数据行）；缺列 → null；附 cell_ids。\n"
        "  - 仅有表头、无数据 → 可输出恰好 1 行表头 key、值全 null，设 \"_header_only\": true；"
        "cell_ids 须指向表头短 id。\n"
        "  - 若找不到变更表头原文（常见误标：签名栏当变更栏）→ "
        "revisions 必须返回 []，禁止编造表头列名或空占位行。\n\n"
    )


def _build_type_prompt(
    template: str,
    *,
    cells_json: str,
    focus_type: str,
    all_types: list[str],
    use_dual_panel: bool,
    tags: list[str] | None = None,
    shared_bom_headers: list[str] | None = None,
) -> str:
    tags = tags or []
    image_desc = _IMAGE_DESC_DUAL if use_dual_panel else _IMAGE_DESC_CROP
    bom_extra = _bom_extra_for_tags(tags, shared_headers=shared_bom_headers)
    rev_extra = _rev_extra_for_tags(tags)
    body = template.format_map({
        "cells_json": cells_json,
        "image_desc": image_desc,
        "bom_extra": bom_extra,
        "rev_extra": rev_extra,
    })
    if len(all_types) <= 1:
        return body
    return body + _FOCUS_SUFFIX.format(
        all_types="、".join(all_types),
        focus_type=focus_type,
    )


def _headers_from_bom_payload(vlm_raw: dict[str, Any], rows: list[dict]) -> list[str]:
    raw_h = vlm_raw.get("headers")
    if isinstance(raw_h, list) and raw_h:
        return [str(x).strip() for x in raw_h if str(x).strip()]
    skip = {
        "cell_ids", "box_page_norm", "cell_styles", "cell_styles_uniform",
        "font", "font_size", "font_color", "_source_table_index", "_header_only",
        "_source_region", "label_ids", "value_ids",
    }
    for row in rows:
        if not isinstance(row, dict):
            continue
        keys = [k for k in row.keys() if k not in skip and not str(k).startswith("_")]
        if keys:
            return keys
    return []


def _extract_sort_key(tags: list[str]) -> tuple[int, int]:
    """主列 bom 先于续列 bom_body_only，便于传递 headers。"""
    if "bom" in tags or "bom_header_only" in tags:
        return (0, 0)
    if "bom_body_only" in tags:
        return (1, 0)
    return (0, 1)


def _vlm_config() -> tuple[str, str, str]:
    # 与 PNG/PDF 共用 get_vlm_endpoint（认 VLM_API_TOKEN / 配置文件），避免只配 TOKEN 时 DWG 落到硬编码 KEY
    try:
        from text_extract_service.pipeline.vlm_runtime import get_vlm_endpoint

        api_base, model_name, token = get_vlm_endpoint()
        if api_base and model_name and token:
            return api_base, model_name, token
    except Exception:
        pass
    api_base = os.environ.get("VLM_API_BASE_URL", _DEFAULT_VLM_API_BASE).rstrip("/")
    model_name = os.environ.get("VLM_MODEL_NAME", _DEFAULT_VLM_MODEL)
    raw_key = (
        os.environ.get("VLM_API_TOKEN")
        or os.environ.get("VLM_API_KEY")
        or _DEFAULT_VLM_TOKEN
    )
    token = raw_key if raw_key.lower().startswith("bearer ") else f"Bearer {raw_key}"
    return api_base, model_name, token


def _vlm_send_thinking_flags() -> bool:
    flag = os.environ.get("VLM_SEND_THINKING_FLAGS", "").strip().lower()
    if flag in {"1", "true", "yes"}:
        return True
    if flag in {"0", "false", "no"}:
        return False
    base = os.environ.get("VLM_API_BASE_URL", _DEFAULT_VLM_API_BASE).lower()
    return "hoteamsoft" in base


def _log(msg: str) -> None:
    print(msg, flush=True)


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _image_to_data_uri(img: Image.Image) -> str:
    buf = BytesIO()
    img.save(buf, format="PNG")
    return f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}"


def _resolve_font(size: int = 14) -> ImageFont.ImageFont:
    cached = _FONT_CACHE.get(size)
    if cached is not None:
        return cached
    for path in _FONT_CANDIDATES:
        if not Path(path).is_file():
            continue
        try:
            font = ImageFont.truetype(path, size=size)
            _FONT_CACHE[size] = font
            return font
        except Exception:
            continue
    font = ImageFont.load_default()
    _FONT_CACHE[size] = font
    return font


def _text_size(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> tuple[int, int]:
    box = draw.textbbox((0, 0), text, font=font)
    return box[2] - box[0], box[3] - box[1]


def _cells_prompt_payload(cells: list[dict], *, short_id: bool = True) -> str:
    payload = []
    for c in cells:
        if not str(c.get("text") or "").strip():
            continue
        cid = str(c.get("cell_index", str(c["id"]).split("_")[-1])) if short_id else str(c["id"])
        payload.append({"id": cid, "text": c["text"]})
        if len(payload) >= MAX_CELLS_IN_PROMPT:
            break
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _short_id(cell: dict) -> str:
    return str(cell.get("cell_index", str(cell.get("id", "")).split("_")[-1]))


def render_dwg_id_panel(
    width: int,
    height: int,
    cells: list[dict],
    crop_bounds: tuple[float, float, float, float],
    *,
    page_h: float,
    scale: float,
) -> Image.Image:
    """白底同尺寸参考图：按 crop 内相对位置标注 [id]文本。

    注意：
    - 贴字小框（宽仅数 px）仍锚在原位置，禁止改丢到左上角流式区；
    - 长文本不得「按字宽居中外扩」再 clamp 到 x=0（会造成明显左漂）。
    """
    panel = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(panel)
    overflow: list[dict] = []

    for cell in cells:
        text = str(cell.get("text") or "").strip()
        if not text:
            continue
        bbox = cell.get("bbox_pdf") or cell.get("pdf_rect")
        if not bbox or len(bbox) < 4:
            overflow.append(cell)
            continue
        if float(bbox[2]) <= float(bbox[0]) or float(bbox[3]) <= float(bbox[1]):
            overflow.append(cell)
            continue
        box = pdf_bbox_to_crop_px(tuple(bbox[:4]), crop_bounds, page_h, scale)
        if not box:
            overflow.append(cell)
            continue
        x0, y0, x1, y1 = box
        # 完全落在裁片外才进 overflow
        if x1 < 0 or y1 < 0 or x0 > width or y0 > height:
            overflow.append(cell)
            continue

        x0 = max(0.0, min(float(width - 1), x0))
        y0 = max(0.0, min(float(height - 1), y0))
        x1 = max(x0 + 1.0, min(float(width), x1))
        y1 = max(y0 + 1.0, min(float(height), y1))
        bw, bh = x1 - x0, y1 - y0

        text_one = re.sub(r"\s+", " ", text)
        label = f"[{_short_id(cell)}]{text_one}"

        # 按框高/宽尽量放大：[id]文本尽量填满 bbox（绿框标的是 DWG 原始范围）
        # 小框允许略超出框宽，但仍锚在框左上
        max_by_h = max(10, int(bh * 0.92)) if bh >= 6 else 12
        max_by_w = max(10, int(bw * 0.85)) if bw >= 12 else max_by_h
        # 大框不再卡 16px；上限随框走，硬顶 64
        hi = max(10, min(64, max(max_by_h, max_by_w)))
        lo = 8
        best = lo
        best_font = _resolve_font(lo)
        # 目标：字高 ≤ bh*0.95 且字宽 ≤ max(bw, 略超出)；优先用框内
        avail_w = max(bw * 1.15, min(width - x0 - 2, max(bw, 24.0)))
        avail_h = max(bh * 0.98, 10.0)
        while lo <= hi:
            mid = (lo + hi) // 2
            font = _resolve_font(mid)
            tw, th = _text_size(draw, label, font)
            if tw <= avail_w and th <= avail_h:
                best = mid
                best_font = font
                lo = mid + 1
            else:
                hi = mid - 1
        font = best_font
        font_size = best
        tw, th = _text_size(draw, label, font)
        # 仍过宽则截断
        if tw > avail_w:
            while len(label) > 4 and _text_size(draw, label, font)[0] > avail_w:
                label = label[:-2] + "…"
                if label.endswith("……"):
                    label = label[:-1]

        # 绿框：标出 DWG cell 的几何范围，便于 id↔区域对照（非 VLM 必读）
        draw.rectangle([x0, y0, x1, y1], outline=(0, 150, 0), width=1)
        # 垂直方向在框内居中一点，水平仍从左起
        ty = y0 + max(0.0, (bh - th) / 2.0)
        draw.text((x0 + 1, ty), label, fill=(20, 20, 180), font=font)

    # 无有效框的少数 cell：放到底部流式区（避免与空间布局抢左上角）
    if overflow:
        y = float(height - 4)
        x = 4.0
        font_flow = _resolve_font(11)
        for cell in reversed(overflow):
            text = re.sub(r"\s+", " ", str(cell.get("text") or "").strip())
            label = f"[{_short_id(cell)}]{text}"
            tw, th = _text_size(draw, label, font_flow)
            y -= th + 3
            if y < height * 0.55:
                break
            if x + tw > width - 4:
                x = 4.0
                y -= 2
            draw.text((x, y), label, fill=(180, 80, 20), font=font_flow)
            x += tw + 12

    return panel


def build_dwg_dual_panel(
    crop_img: Image.Image,
    cells: list[dict],
    crop_bounds: tuple[float, float, float, float],
    *,
    page_h: float,
    scale: float,
    out_path: Path | None = None,
    gap_px: int = DUAL_GAP_PX,
) -> Image.Image:
    """左原切图 + 右白底 [id]文本，供 VLM。"""
    crop = crop_img.convert("RGB")
    w, h = crop.size
    panel = render_dwg_id_panel(w, h, cells, crop_bounds, page_h=page_h, scale=scale)
    dual = Image.new("RGB", (w * 2 + gap_px, h), (235, 235, 235))
    dual.paste(crop, (0, 0))
    dual.paste(panel, (w + gap_px, 0))
    draw = ImageDraw.Draw(dual)
    sep = w + gap_px // 2
    draw.line([(sep, 0), (sep, h)], fill=(160, 160, 160), width=max(1, gap_px))
    banner = _resolve_font(12)
    draw.text((4, 2), "原图", fill=(80, 80, 80), font=banner)
    draw.text((w + gap_px + 4, 2), "ID参考", fill=(80, 80, 80), font=banner)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        dual.save(out_path)
    return dual


def _vlm_http_headers(token: str) -> dict:
    from text_extract_service.pipeline.vlm_runtime import vlm_http_headers

    return vlm_http_headers(token)


def call_vlm_json(
    image_path: Path,
    prompt: str,
    *,
    timeout: int = VLM_TIMEOUT,
) -> dict[str, Any]:
    api_base, model_name, token = _vlm_config()
    data_uri = _image_to_data_uri(Image.open(image_path).convert("RGB"))
    payload: dict[str, Any] = {
        "model": model_name,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ],
        }],
        "temperature": 0,
    }
    if _vlm_send_thinking_flags():
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    resp = requests.post(
        f"{api_base}/chat/completions",
        headers=_vlm_http_headers(token),
        json=payload,
        timeout=timeout,
    )
    if resp.status_code >= 400:
        import logging

        from pipeline_shared.model_log import log_model_http_error

        log_model_http_error(logging.getLogger(__name__), resp, kind="text_vlm", model=model_name)
    resp.raise_for_status()
    content = resp.json()["choices"][0]["message"]["content"]
    parsed = parse_json_from_vlm(content)
    parsed["_raw_response"] = content
    return parsed


def _join_cell_texts(ids: list[str], cells_by_id: dict[str, dict], table_index: int) -> str:
    norm = normalize_cell_ids([str(x) for x in ids if x is not None], table_index)
    parts: list[str] = []
    for cid in norm:
        cell = cells_by_id.get(cid)
        if not cell:
            continue
        t = re.sub(r"\s+", " ", str(cell.get("text") or "").strip())
        if t and t not in parts:
            parts.append(t)
    return "/".join(parts) if parts else ""


def _normalize_title_rows(
    rows: list[dict],
    cells_by_id: dict[str, dict],
    *,
    table_index: int,
) -> list[dict]:
    """统一 label_ids/value_ids → cell_ids；label/value 以 cell 真值为准，禁止臆造 key。"""
    out: list[dict] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        label_ids = row.get("label_ids") or []
        value_ids = row.get("value_ids") or []
        cell_ids = row.get("cell_ids") or []
        if isinstance(label_ids, str):
            label_ids = [label_ids]
        if isinstance(value_ids, str):
            value_ids = [value_ids]
        if isinstance(cell_ids, str):
            cell_ids = [cell_ids]
        label_ids = [str(x) for x in label_ids if x is not None and str(x).strip()]
        value_ids = [str(x) for x in value_ids if x is not None and str(x).strip()]
        if not cell_ids:
            cell_ids = list(label_ids) + [x for x in value_ids if x not in label_ids]
        else:
            cell_ids = [str(x) for x in cell_ids if x is not None and str(x).strip()]

        # 模型常漏写 value_ids：仅有 cell_ids 且无 label_ids 时，视为纯 value
        if not label_ids and not value_ids and cell_ids:
            value_ids = list(cell_ids)

        # 有 label_ids → 用 cell 原文作 label；无 label_ids → 强制 label=null（丢掉模型自造 key）
        if label_ids:
            label = _join_cell_texts(label_ids, cells_by_id, table_index) or None
        else:
            label = None

        if value_ids:
            value = _join_cell_texts(value_ids, cells_by_id, table_index)
            if value == "":
                value = None
        else:
            value = None

        if not label_ids and not value_ids:
            continue

        out.append({
            "label": label,
            "value": value,
            "label_ids": label_ids,
            "value_ids": value_ids,
            "cell_ids": cell_ids or (label_ids + [x for x in value_ids if x not in label_ids]),
        })
    return out


def _align_bom_rows_to_headers(
    rows: list[dict],
    headers: list[str],
) -> list[dict]:
    """保证每行含全部 headers 键（缺列补 null），避免复合表头列被丢掉。"""
    if not headers:
        return rows
    aligned: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        nr = dict(row)
        for h in headers:
            if h not in nr:
                nr[h] = None
        aligned.append(nr)
    return aligned


def _enrich_generic_rows(
    rows: list[dict],
    cells_by_id: dict[str, dict],
    page_w: float,
    page_h: float,
    *,
    table_index: int,
) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        cell_ids = row.get("cell_ids") or []
        if isinstance(cell_ids, str):
            cell_ids = [cell_ids]
        cell_ids = normalize_cell_ids([str(x) for x in cell_ids if x is not None], table_index)
        record = {
            k: v for k, v in row.items()
            if k not in {"cell_ids", "box_page_norm", "_fonts", "label_ids", "value_ids"}
        }
        record["cell_ids"] = cell_ids
        styles = styles_for_cell_ids(cell_ids, cells_by_id)
        # 技术要求等：VLM 常把一整格拆成多句；按句文案过滤 text_runs，便于前端逐条展示
        row_text = str(record.get("text") or "").strip()
        if row_text:
            styles = [_filter_style_runs_for_text(s, row_text) for s in styles]
        if styles:
            record["cell_styles"] = styles
            record["cell_styles_uniform"] = styles_are_uniform(styles)
        bb = box_from_cell_ids(cell_ids, cells_by_id, page_w, page_h)
        if bb is not None:
            record["box_page_norm"] = bb
        # 代表值：取首个有样式的 cell（有 text_runs 时以 runs 为准，已在 snapshot 中处理）
        for snap in styles:
            if snap.get("missing"):
                continue
            if snap.get("font") is not None:
                record.setdefault("font", snap.get("font"))
            if snap.get("font_size") is not None:
                record.setdefault("font_size", snap.get("font_size"))
            if snap.get("font_color") is not None:
                record.setdefault("font_color", snap.get("font_color"))
            if snap.get("text_runs"):
                record.setdefault("text_runs", list(snap.get("text_runs") or []))
                if snap.get("text_runs_mixed") is not None:
                    record.setdefault("text_runs_mixed", snap.get("text_runs_mixed"))
            break
        record["_source_table_index"] = table_index
        out.append(record)
    return out


def _norm_run_match_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "").replace("\r", "").replace("\n", ""))


def _filter_style_runs_for_text(style: dict[str, Any], row_text: str) -> dict[str, Any]:
    """若 style 带 text_runs，尽量只保留与本行文案匹配的片段。"""
    runs = style.get("text_runs")
    if not isinstance(runs, list) or len(runs) <= 1:
        return style
    needle = _norm_run_match_text(row_text)
    if not needle:
        return style
    matched = []
    for r in runs:
        if not isinstance(r, dict):
            continue
        rt = _norm_run_match_text(r.get("text"))
        if not rt:
            continue
        # 避免单字/过短片段误命中（如「侧」）
        if len(rt) < 2 and rt != needle:
            continue
        if rt == needle or rt in needle or (len(needle) >= 4 and needle in rt):
            matched.append(r)
    if not matched:
        return style
    # 若多个命中，去掉被更长命中完全覆盖的短片段
    matched_sorted = sorted(matched, key=lambda x: len(_norm_run_match_text(x.get("text"))), reverse=True)
    kept: list[dict[str, Any]] = []
    kept_norms: list[str] = []
    for r in matched_sorted:
        rt = _norm_run_match_text(r.get("text"))
        if any(rt != kn and rt in kn for kn in kept_norms):
            continue
        kept.append(r)
        kept_norms.append(rt)
    kept.sort(key=lambda x: int(x.get("run_id") or 0))
    out = dict(style)
    out["text_runs"] = kept
    from text_extract_service.dwg_text.table_io import (
        primary_font_from_text_runs,
        text_runs_are_mixed,
    )

    pf, ps, pc = primary_font_from_text_runs(kept)
    if pf is not None:
        out["font"] = pf
    if ps is not None:
        out["font_size"] = ps
    if pc is not None:
        out["font_color"] = pc
    out["text_runs_mixed"] = text_runs_are_mixed(kept)
    return out


def _run_typed_extract_passes(
    *,
    vlm_image_path: Path,
    table_dir: Path,
    table_types: list[str],
    tags: list[str],
    cells: list[dict],
    all_cells_by_id: dict[str, dict],
    page_w: float,
    page_h: float,
    table_index: int,
    merged: dict[str, Any],
    use_dual_panel: bool,
    shared_bom_headers: list[str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[str] | None]:
    """按类型分轮调用 VLM；每轮独立 try。

    返回 (extract 字段增量, passes, 本区解析出的 bom headers 或 None)。
    """
    cells_json = _cells_prompt_payload(cells)
    extract_parts: dict[str, Any] = {}
    passes: list[dict[str, Any]] = []
    out_headers: list[str] | None = None

    specs: dict[str, tuple[str, str, str]] = {
        "标题栏": (TITLE_VLM_PROMPT, "vlm_title_raw.json", "title_block"),
        "明细表": (BOM_VLM_PROMPT, "vlm_bom_raw.json", "bom"),
        "变更栏": (REVISIONS_VLM_PROMPT, "vlm_revisions_raw.json", "revisions"),
    }

    for focus_type in EXTRACT_TYPE_ORDER:
        if focus_type not in table_types:
            continue
        template, raw_name, result_key = specs[focus_type]
        pass_meta: dict[str, Any] = {
            "type": focus_type,
            "result_key": result_key,
            "status": "pending",
            "vlm_image": "dual_panel" if use_dual_panel else "crop",
            "tags": tags,
        }
        try:
            prompt = _build_type_prompt(
                template,
                cells_json=cells_json,
                focus_type=focus_type,
                all_types=table_types,
                use_dual_panel=use_dual_panel,
                tags=tags,
                shared_bom_headers=shared_bom_headers,
            )
            _log(
                f"  [extract] region{table_index} 分轮抽取 → {focus_type} "
                f"tags={tags} image={'dual' if use_dual_panel else 'crop'}"
            )
            vlm_raw = call_vlm_json(vlm_image_path, prompt)
            raw_path = table_dir / raw_name
            _write_json(raw_path, vlm_raw)
            pass_meta["raw_path"] = str(raw_path.resolve())

            if focus_type == "标题栏":
                normalized = _normalize_title_rows(
                    vlm_raw.get("title_block") or [],
                    all_cells_by_id,
                    table_index=table_index,
                )
                rows = enrich_title_block(
                    normalized,
                    all_cells_by_id,
                    page_w,
                    page_h,
                    table_index=table_index,
                )
                merged["title_block"].extend(rows)
                extract_parts["title_block"] = rows
            elif focus_type == "明细表":
                headers = _headers_from_bom_payload(vlm_raw, vlm_raw.get("bom") or [])
                rows = _enrich_generic_rows(
                    vlm_raw.get("bom") or [],
                    all_cells_by_id,
                    page_w,
                    page_h,
                    table_index=table_index,
                )
                rows = _align_bom_rows_to_headers(rows, headers)
                for r in rows:
                    r["_source_region"] = table_index
                    if "bom_body_only" in tags:
                        r["_bom_role"] = "continuation"
                    elif "bom" in tags or "bom_header_only" in tags:
                        r["_bom_role"] = "primary"
                merged["bom"].extend(rows)
                extract_parts["bom"] = rows
                if headers:
                    extract_parts["bom_headers"] = headers
                    out_headers = headers
                    # 主列 headers 优先进入页面共享
                    if "bom_body_only" not in tags:
                        pass
            else:  # 变更栏
                rows = _enrich_generic_rows(
                    vlm_raw.get("revisions") or [],
                    all_cells_by_id,
                    page_w,
                    page_h,
                    table_index=table_index,
                )
                rows = _filter_invented_revision_rows(rows, cells)
                merged["revisions"].extend(rows)
                extract_parts["revisions"] = rows

            pass_meta["status"] = "ok"
            pass_meta["row_count"] = len(rows)
        except Exception as exc:
            pass_meta["status"] = "failed"
            pass_meta["error"] = str(exc)
            _log(f"  [WARN] region{table_index} 分轮抽取失败 ({focus_type}): {exc}")
        passes.append(pass_meta)

    return extract_parts, passes, out_headers


def structure_page_regions(
    page_img: Image.Image,
    *,
    page_w: float,
    page_h: float,
    scale: float,
    logical_regions: list[dict[str, Any]],
    unassigned: list[dict[str, Any]],
    output_dir: Path,
    source_json: str,
    source_pdf: str,
    run_vlm: bool = True,
) -> dict[str, Any]:
    """分类(细化 tags) → 条件双面板 → 分轮抽取 → 写出 merged.json。

    Args:
        page_img: 本页光栅图（PIL）。
        page_w: 页宽（PDF pt）。
        page_h: 页高（PDF pt）。
        scale: PDF pt → 像素缩放比。
        logical_regions: Layout 归属后的逻辑区域列表（含 cells）。
        unassigned: 未归属 cell 列表。
        output_dir: 结构化产物目录（tables / final）。
        source_json: 源 text.json 路径（写入 merged 元数据）。
        source_pdf: 源 PDF 路径（写入 merged 元数据）。
        run_vlm: 是否调用 VLM 分类/抽取；False 时跳过抽取。

    Returns:
        含 ``merged`` / ``merged_path`` / ``tables`` 的结果字典。
    """
    tables_root = output_dir / "tables"
    tables_root.mkdir(parents=True, exist_ok=True)

    merged: dict[str, Any] = {
        "source_json": source_json,
        "source_pdf": source_pdf,
        "page_size": {"width": page_w, "height": page_h},
        "title_block": [],
        "bom": [],
        "revisions": [],
        "technical_requirements": [],
        "tables_meta": [],
        "assignment": {
            "region_count": len(logical_regions),
            "unassigned_count": len(unassigned),
            "unassigned_ids": [
                c.get("dwg_orig_id") or c.get("id") for c in unassigned
            ],
        },
        "structure_method": "typed_passes_path_b_crop_cells_json",
    }

    all_cells_by_id: dict[str, dict] = {}
    tables_bundle: list[dict[str, Any]] = []
    classify_tables: list[dict[str, Any]] = []
    work_items: list[dict[str, Any]] = []

    # —— 阶段 1：裁切 + 分类（收集 work_items，主列先于续列抽取）——
    for region in logical_regions:
        ti = int(region["region_index"])
        cells = list(region.get("cells") or [])
        for c in cells:
            all_cells_by_id[c["id"]] = c

        bounds = tuple(region.get("pdf_rect") or region.get("layout_pdf_rect") or (0, 0, 0, 0))
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            continue

        crop_bounds = crop_bounds_with_padding(bounds)  # type: ignore[arg-type]
        crop_img = crop_table_from_page(
            page_img, bounds, page_h=page_h, scale=scale, padding_pt=CROP_PADDING_PT,  # type: ignore[arg-type]
        )

        table_dir = tables_root / f"table{ti}"
        table_dir.mkdir(parents=True, exist_ok=True)
        crop_path = table_dir / "crop.png"
        crop_img.save(crop_path)

        region_type = str(region.get("region_type") or "table").lower()
        # note：默认技术要求，跳过 table 分类
        if region_type == "note":
            cls = {
                "tags": ["technical_requirements"],
                "tag_labels": ["技术要求"],
                "table_type": "技术要求",
                "table_types": ["技术要求"],
                "confidence": float(region.get("layout_confidence") or 1.0),
                "reason": "layout note → 技术要求",
                "method": "layout_note",
            }
            tags = ["technical_requirements"]
            table_types = ["技术要求"]
            table_type = "技术要求"
        elif run_vlm:
            cls = classify_region_crop(crop_path, cells=cells)
            tags = list(cls.get("tags") or normalize_content_tags(cls.get("table_types")))
            table_types = list(cls.get("table_types") or tags_to_table_types(tags))
            table_type = table_types[0] if table_types else "other"
        else:
            cls = {
                "tags": ["other"],
                "tag_labels": ["其它"],
                "table_type": "other",
                "table_types": ["other"],
                "confidence": 0.0,
                "reason": "run_vlm=false",
                "method": "skipped",
            }
            tags = ["other"]
            table_types = ["other"]
            table_type = "other"
        cls["tags"] = tags
        cls["tag_labels"] = tags_to_display_labels(tags)
        cls["table_types"] = table_types
        cls["table_type"] = table_type
        cls["region_type"] = region_type
        _write_json(table_dir / "classify.json", cls)

        corners = {
            "bottom_left": [bounds[0], bounds[1]],
            "top_right": [bounds[2], bounds[3]],
        }
        classify_tables.append({
            "table_index": ti,
            "region_type": region_type,
            "tags": tags,
            "tag_labels": tags_to_display_labels(tags),
            "table_type": table_type,
            "table_types": table_types,
            "confidence": cls.get("confidence", 0),
            "reason": cls.get("reason", ""),
            "method": cls.get("method", "vlm"),
            "pdf_rect": list(bounds),
            "corners_pdf_pt": corners,
            "crop_path": str(crop_path.resolve()),
            "orig_table_indices": region.get("orig_table_indices") or [],
            "cell_count": len(cells),
        })

        if (table_types == ["other"] and region_type != "note") or not cells:
            merged["tables_meta"].append({
                "table_index": ti,
                "tags": tags,
                "tag_labels": tags_to_display_labels(tags),
                "table_type": table_type,
                "table_types": table_types,
                "cell_count": len(cells),
                "classify_method": cls.get("method"),
                "skipped": True,
                "orig_table_indices": region.get("orig_table_indices") or [],
            })
            tables_bundle.append({
                "table_index": ti,
                "tags": tags,
                "tag_labels": tags_to_display_labels(tags),
                "table_type": table_type,
                "table_types": table_types,
                "confidence": cls.get("confidence", 0),
                "reason": cls.get("reason", ""),
                "method": cls.get("method"),
                "pdf_rect": list(bounds),
                "corners_pdf_pt": corners,
                "skipped": True,
                "artifacts": {
                    "classify_crop": str(crop_path.resolve()),
                    "crop": str(crop_path.resolve()),
                },
                "cells": cells,
                "extract": {"skipped": table_type},
                "orig_table_indices": region.get("orig_table_indices") or [],
            })
            continue

        for c in cells:
            bbox = c.get("bbox_pdf") or c.get("pdf_rect")
            if not bbox:
                continue
            box = pdf_bbox_to_crop_px(tuple(bbox[:4]), crop_bounds, page_h, scale)
            if box:
                c["box_crop"] = [round(v, 2) for v in box]

        use_dual = needs_dual_panel(tags=tags) if region_type != "note" else False
        work_items.append({
            "ti": ti,
            "region_type": region_type,
            "tags": tags,
            "table_types": table_types,
            "table_type": table_type,
            "cls": cls,
            "cells": cells,
            "bounds": bounds,
            "corners": corners,
            "crop_bounds": crop_bounds,
            "crop_img": crop_img,
            "crop_path": crop_path,
            "table_dir": table_dir,
            "use_dual": use_dual,
            "orig_table_indices": region.get("orig_table_indices") or [],
        })

    work_items.sort(key=lambda w: (_extract_sort_key(w["tags"]), w["ti"]))
    shared_bom_headers: list[str] | None = None

    # —— 阶段 2：按序抽取（主列 headers → 续列；条件双面板）——
    for item in work_items:
        ti = item["ti"]
        region_type = item.get("region_type") or "table"
        tags = item["tags"]
        table_types = item["table_types"]
        table_type = item["table_type"]
        cls = item["cls"]
        cells = item["cells"]
        use_dual = item["use_dual"]
        table_dir = item["table_dir"]
        crop_path = item["crop_path"]
        crop_img = item["crop_img"]
        crop_bounds = item["crop_bounds"]

        dual_path = table_dir / "dual_panel.png"
        id_panel_path = table_dir / "id_panel.png"
        render_dwg_id_panel(
            crop_img.width, crop_img.height, cells, crop_bounds, page_h=page_h, scale=scale,
        ).save(id_panel_path)
        if use_dual:
            build_dwg_dual_panel(
                crop_img, cells, crop_bounds,
                page_h=page_h, scale=scale, out_path=dual_path,
            )
            vlm_image_path = dual_path
        else:
            vlm_image_path = crop_path

        cells_payload = {
            "table_index": ti,
            "region_type": region_type,
            "tags": tags,
            "tag_labels": tags_to_display_labels(tags),
            "table_type": table_type,
            "table_types": table_types,
            "crop_bounds_pdf": list(crop_bounds),
            "scale": scale,
            "cells": cells,
            "structure_method": "typed_passes_path_b_crop_cells_json",
            "use_dual_panel": use_dual,
            "shared_bom_headers": shared_bom_headers,
            "orig_table_indices": item["orig_table_indices"],
        }
        _write_json(table_dir / "cells.json", cells_payload)

        extract: dict[str, Any] = {
            "table_index": ti,
            "region_type": region_type,
            "tags": tags,
            "tag_labels": tags_to_display_labels(tags),
            "table_type": table_type,
            "table_types": table_types,
            "structure_method": "typed_passes_path_b_crop_cells_json",
            "extract_mode": "note_tech" if region_type == "note" else "per_type_pass",
            "use_dual_panel": use_dual,
        }
        if run_vlm and region_type == "note":
            try:
                prompt = TECH_VLM_PROMPT.format(
                    image_desc=_IMAGE_DESC_CROP,
                    cells_json=_cells_prompt_payload(cells),
                )
                _log(f"  [extract] region{ti} note → 技术要求 (crop+cells JSON)")
                vlm_raw = call_vlm_json(vlm_image_path, prompt)
                _write_json(table_dir / "vlm_tech_raw.json", vlm_raw)
                tech_rows = _enrich_generic_rows(
                    [
                        {
                            "text": r.get("text"),
                            "cell_ids": r.get("cell_ids") or [],
                        }
                        for r in (vlm_raw.get("technical_requirements") or [])
                        if isinstance(r, dict)
                    ],
                    all_cells_by_id,
                    page_w,
                    page_h,
                    table_index=ti,
                )
                merged["technical_requirements"].extend(tech_rows)
                extract["technical_requirements"] = tech_rows
                extract["passes"] = [{
                    "type": "技术要求",
                    "result_key": "technical_requirements",
                    "status": "ok",
                    "row_count": len(tech_rows),
                    "vlm_image": "crop",
                }]
            except Exception as exc:
                extract["error"] = str(exc)
                extract["passes"] = [{
                    "type": "技术要求",
                    "status": "failed",
                    "error": str(exc),
                }]
                _log(f"  [WARN] region{ti} 技术要求抽取失败: {exc}")
        elif run_vlm:
            parts, passes, headers = _run_typed_extract_passes(
                vlm_image_path=vlm_image_path,
                table_dir=table_dir,
                table_types=table_types,
                tags=tags,
                cells=cells,
                all_cells_by_id=all_cells_by_id,
                page_w=page_w,
                page_h=page_h,
                table_index=ti,
                merged=merged,
                use_dual_panel=use_dual,
                shared_bom_headers=shared_bom_headers,
            )
            extract.update(parts)
            extract["passes"] = passes
            if headers and "bom_body_only" not in tags:
                shared_bom_headers = headers
                extract["bom_headers_shared"] = True
            elif headers and "bom_body_only" in tags and not shared_bom_headers:
                shared_bom_headers = headers
            failed = [p for p in passes if p.get("status") == "failed"]
            if failed and len(failed) == len(passes):
                extract["error"] = "; ".join(
                    f"{p['type']}:{p.get('error', '')}" for p in failed
                )
            elif failed:
                extract["partial_errors"] = [
                    {"type": p["type"], "error": p.get("error")} for p in failed
                ]
        else:
            extract["skipped"] = "run_vlm=false"

        _write_json(table_dir / "extract.json", extract)
        merged["tables_meta"].append({
            "table_index": ti,
            "region_type": region_type,
            "tags": tags,
            "tag_labels": tags_to_display_labels(tags),
            "table_type": table_type,
            "table_types": table_types,
            "cell_count": len(cells),
            "classify_method": cls.get("method"),
            "artifacts_dir": str(table_dir.resolve()),
            "orig_table_indices": item["orig_table_indices"],
            "structure_method": "typed_passes_path_b_crop_cells_json",
            "use_dual_panel": use_dual,
            "extract_passes": [
                {"type": p["type"], "status": p["status"]}
                for p in (extract.get("passes") or [])
            ],
        })

        artifacts = {
            "crop": str(crop_path.resolve()),
            "id_panel": str(id_panel_path.resolve()),
            "cells_json": str((table_dir / "cells.json").resolve()),
            "extract_json": str((table_dir / "extract.json").resolve()),
            "classify_crop": str(crop_path.resolve()),
            "vlm_image": str(vlm_image_path.resolve()),
        }
        if use_dual and dual_path.is_file():
            artifacts["dual_panel"] = str(dual_path.resolve())

        tables_bundle.append({
            "table_index": ti,
            "region_type": region_type,
            "tags": tags,
            "tag_labels": tags_to_display_labels(tags),
            "table_type": table_type,
            "table_types": table_types,
            "confidence": cls.get("confidence", 0),
            "reason": cls.get("reason", ""),
            "method": cls.get("method"),
            "pdf_rect": list(item["bounds"]),
            "corners_pdf_pt": item["corners"],
            "artifacts": artifacts,
            "cells": cells,
            "extract": extract,
            "structure_method": "typed_passes_path_b_crop_cells_json",
            "use_dual_panel": use_dual,
            "orig_table_indices": item["orig_table_indices"],
        })

    if shared_bom_headers:
        merged["bom_headers"] = shared_bom_headers
        merged["bom"] = _align_bom_rows_to_headers(merged.get("bom") or [], shared_bom_headers)

    tables_bundle.sort(key=lambda t: int(t.get("table_index", 0)))

    # —— 阶段 3：落盘 merged.json + 分类汇总 ——
    final_dir = output_dir / "final"
    final_dir.mkdir(parents=True, exist_ok=True)
    merged_path = final_dir / "merged.json"
    _write_json(merged_path, merged)

    classify_entry = {
        "pdf": source_pdf,
        "json": source_json,
        "page_w": page_w,
        "page_h": page_h,
        "tables": classify_tables,
    }
    _write_json(output_dir / "table_vlm_classify.json", [classify_entry])

    return {
        "merged": merged,
        "merged_path": str(merged_path.resolve()),
        "tables": tables_bundle,
        "classify": classify_entry,
    }

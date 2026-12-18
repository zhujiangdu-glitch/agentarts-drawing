"""真值文件命名约定：`{图纸stem}_{suffix}.*` 与源文件按 stem 关联。

七类后缀（与真值体系 GT-A～G 对齐）：

| GT | 后缀（任选其一，最长优先） | 落盘 |
|----|---------------------------|------|
| A  | `_layout` | gt/layout.json（LabelMe）或 layout.yolo.txt |
| B  | `_annotation` `_annotations` `_symbols` | gt/annotations.json |
| C  | `_audit` 或 `_audit_{rule_id}` | gt/audit/{rule_id}.json |
| D  | `_text_ocr` | gt/text_ocr.json |
| E  | `_text_fields` | gt/text_fields.json |
| F  | `_annotation_ocr` `_ann_ocr` | gt/annotation_ocr.json |
| G  | `_annotation_vlm` `_ann_vlm` | gt/annotation_vlm.json |
| 标注全量包 | `_annotation_parse` `_ann_parse` | gt/annotation_parse.json（并拆 B/F/G） |
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# 最长优先
_GT_SUFFIX_RULES: List[Tuple[str, str, str]] = [
    # (suffix, gt_key, target_filename_or_special)
    ("_text_fields", "E", "text_fields.json"),
    ("_text_ocr", "D", "text_ocr.json"),
    ("_annotation_parse", "ANN_PARSE", "annotation_parse.json"),
    ("_ann_parse", "ANN_PARSE", "annotation_parse.json"),
    ("_annotation_vlm", "G", "annotation_vlm.json"),
    ("_ann_vlm", "G", "annotation_vlm.json"),
    # OCR 区检（混合 LabelMe：yolo 镜像 + OCR 小框）须在 _annotation_ocr 之前
    ("_ocr_det", "OCR_DET", "ocr_regions.json"),
    ("_ann_ocr_det", "OCR_DET", "ocr_regions.json"),
    ("_annotation_ocr", "F", "annotation_ocr.json"),
    ("_ann_ocr", "F", "annotation_ocr.json"),
    ("_annotations", "B", "annotations.json"),
    ("_annotation", "B", "annotations.json"),
    ("_symbols", "B", "annotations.json"),
    ("_layout", "A", "layout.json"),
    ("_audit", "C", "audit"),  # special
]

DRAWING_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
GT_EXTS = {".json", ".txt"}  # txt = YOLO；json = LabelMe / 结构化

# data_test 版面 / 特殊标注 YOLO 类别（无 yaml 时的默认）
LAYOUT_CLASS_NAMES = {0: "drawing", 1: "note", 2: "table", 3: "3d_project"}
SYMBOL_CLASS_NAMES = {
    0: "尺寸公差",
    1: "形位公差",
    2: "孔标注",
    3: "表面粗糙度",
    4: "剖视图名称",
    5: "局部视图名称",
    6: "参考尺寸",
    7: "理论正确尺寸",
    8: "焊缝符号",
    9: "基准",
}

GT_SLOT_HELP = [
    {
        "key": "A",
        "suffix": "_layout",
        "label": "GT-A 版面检测",
        "meaning": "标题栏/明细/技术要求/绘图区等区域框在哪（LabelMe 或 YOLO）",
        "accept": ".json,.txt",
    },
    {
        "key": "B",
        "suffix": "_annotation",
        "label": "GT-B 标注检测",
        "meaning": "特殊符号/标注实例的框与类别（尺寸公差、形位公差等）",
        "accept": ".json,.txt",
    },
    {
        "key": "OCR_DET",
        "suffix": "_ocr_det",
        "label": "OCR 区检（可选）",
        "meaning": "混合 LabelMe：yolo=与GT-B对齐的检测框；OCR=框内文字区。入库后挂到 instances.json",
        "accept": ".json",
    },
    {
        "key": "C",
        "suffix": "_audit",
        "label": "GT-C 模型审核",
        "meaning": "某张图在某条规则/实例下应 PASS、FAIL 或 SKIP（端到端审核真值，当前重点）",
        "accept": ".json",
    },
    {
        "key": "D",
        "suffix": "_text_ocr",
        "label": "GT-D 文本区 OCR",
        "meaning": "table/note 裁片内文本行是否正确（割裂行，无字段关联）",
        "accept": ".json",
    },
    {
        "key": "E",
        "suffix": "_text_fields",
        "label": "GT-E 文本区字段结构化",
        "meaning": "标题栏/明细/变更/技术要求中「字段名↔取值」是否关联正确",
        "accept": ".json",
    },
    {
        "key": "ANN_PARSE",
        "suffix": "_annotation_parse",
        "label": "标注解析全量包",
        "meaning": "同事交付的扩展 LabelMe（检测+OCR+recognition）；入库自动拆成 B/F/G，供标注真值送审",
        "accept": ".json",
    },
    {
        "key": "F",
        "suffix": "_annotation_ocr",
        "label": "GT-F 标注区 OCR",
        "meaning": "标注框内 content 文本（优先用全量包上传；本槽兼容旧文件）",
        "accept": ".json",
    },
    {
        "key": "G",
        "suffix": "_annotation_vlm",
        "label": "GT-G 标注 VLM 参数",
        "meaning": "标注工程参数（优先用全量包；本槽兼容旧文件）",
        "accept": ".json",
    },
]


def stem_key(filename: str) -> str:
    """用于关联的规范化 stem（去路径、去扩展名）。"""
    return Path(filename).name.rsplit(".", 1)[0] if filename else ""


def parse_gt_filename(filename: str) -> Optional[Dict[str, Any]]:
    """若文件名带真值后缀，返回 {stem, gt_key, target, rule_id?}；否则 None。"""
    name = Path(filename).name
    stem_full = Path(name).stem  # 去掉最后一个扩展名
    # _audit_{rule_id}
    m = re.match(r"^(?P<stem>.+)_audit_(?P<rid>[A-Za-z0-9_\-]+)$", stem_full)
    if m:
        return {
            "stem": m.group("stem"),
            "gt_key": "C",
            "target": "audit",
            "rule_id": m.group("rid"),
            "original": name,
        }
    for suffix, gt_key, target in _GT_SUFFIX_RULES:
        if stem_full.endswith(suffix):
            return {
                "stem": stem_full[: -len(suffix)],
                "gt_key": gt_key,
                "target": target,
                "rule_id": "default" if gt_key == "C" else None,
                "original": name,
            }
    return None


def is_drawing_filename(filename: str) -> bool:
    ext = Path(filename).suffix.lower()
    if ext not in DRAWING_EXTS:
        return False
    # 带真值后缀的不应当图纸
    return parse_gt_filename(filename) is None


def classify_uploads(
    files: List[Tuple[str, bytes]],
) -> Tuple[List[Tuple[str, bytes]], List[Dict[str, Any]]]:
    """拆成 drawings 与 gt 条目。gt 条目含 parse 信息 + content。"""
    drawings: List[Tuple[str, bytes]] = []
    gts: List[Dict[str, Any]] = []
    for filename, content in files:
        if not filename or not content:
            continue
        base = Path(filename).name
        info = parse_gt_filename(base)
        if info:
            gts.append({**info, "content": content, "ext": Path(base).suffix.lower()})
            continue
        if is_drawing_filename(base):
            drawings.append((base, content))
            continue
        # 未知：若是 json/txt 但无后缀，记入未关联
        if Path(base).suffix.lower() in GT_EXTS:
            gts.append(
                {
                    "stem": "",
                    "gt_key": "?",
                    "target": "",
                    "rule_id": None,
                    "original": base,
                    "content": content,
                    "ext": Path(base).suffix.lower(),
                    "unmatched": True,
                }
            )
    return drawings, gts


def yolo_txt_to_labelme(
    text: str,
    *,
    image_width: int,
    image_height: int,
    class_names: Dict[int, str],
    image_path: str = "source.png",
) -> Dict[str, Any]:
    """YOLO 归一化 cx,cy,w,h → LabelMe rectangle shapes。"""
    shapes = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 5:
            continue
        cls_id = int(float(parts[0]))
        cx, cy, bw, bh = map(float, parts[1:5])
        x1 = (cx - bw / 2) * image_width
        y1 = (cy - bh / 2) * image_height
        x2 = (cx + bw / 2) * image_width
        y2 = (cy + bh / 2) * image_height
        label = class_names.get(cls_id, str(cls_id))
        shapes.append(
            {
                "label": label,
                "points": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]],
                "group_id": None,
                "shape_type": "rectangle",
                "flags": {},
            }
        )
    return {
        "version": "4.5.0",
        "flags": {},
        "shapes": shapes,
        "imagePath": image_path,
        "imageData": None,
        "imageHeight": image_height,
        "imageWidth": image_width,
        "_source": "yolo_txt",
    }


def default_class_names(gt_key: str) -> Dict[int, str]:
    if gt_key == "A":
        return LAYOUT_CLASS_NAMES
    if gt_key == "B":
        return SYMBOL_CLASS_NAMES
    return {}

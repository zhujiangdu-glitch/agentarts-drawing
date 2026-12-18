"""跨模块共享数据结构（服务级）。

本模块定义 OCR 与 VLM 流水线之间传递的不可变数据契约，供编排层与各能力模块统一引用。

注意：不可命名为 ``types.py``，会与 Python 标准库 ``types`` 模块冲突（尤其在当前目录直接运行脚本时）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Tuple

# 检测框坐标：(x1, y1, x2, y2)，均为原图像素坐标，左上-右下。
Box = Tuple[float, float, float, float]


@dataclass
class OcrRawResult:
    """OCR 引擎原始输出（后处理之前）。

    Attributes:
        texts: 识别文本列表，与 boxes、scores 一一对应。
        boxes: 文本框坐标列表，每项为 Box。
        scores: 置信度列表，与 texts 一一对应。
        stats: 引擎侧统计信息（如耗时、识别行数等），键值由具体引擎决定。
    """

    texts: List[str]
    boxes: List[Box]
    scores: List[float]
    stats: Dict[str, Any] = field(default_factory=dict)


@dataclass
class OcrRow:
    """OCR 后处理之后的一行识别结果。

    Attributes:
        text: 最终文本内容（可能经纠错、过滤规则处理）。
        box: 文本框坐标。
        score: 识别置信度。
        filtered: 是否被后处理规则标记为过滤（保留记录供审计）。
        filter_rule: 触发过滤的规则名称；未过滤时为空字符串。
    """

    text: str
    box: Box
    score: float
    filtered: bool = False
    filter_rule: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典，供 JSON 导出与跨模块传递。

        Returns:
            含 text、box、score 的字典；若 filtered 为 True 则附加 filtered 与 filter_rule。
        """
        d: Dict[str, Any] = {
            "text": self.text,
            "box": list(self.box),
            "score": self.score,
        }
        if self.filtered:
            d["filtered"] = True
            d["filter_rule"] = self.filter_rule
        return d

    @classmethod
    def from_dict(cls, row: Dict[str, Any]) -> "OcrRow":
        """从字典反序列化为 OcrRow。

        Args:
            row: 含 text、box、score 等键的字典；缺失字段使用安全默认值。

        Returns:
            对应的 OcrRow 实例。
        """
        box = row.get("box") or [0.0, 0.0, 0.0, 0.0]
        return cls(
            text=str(row.get("text") or ""),
            box=(float(box[0]), float(box[1]), float(box[2]), float(box[3])),
            score=float(row.get("score", 0)),
            filtered=bool(row.get("filtered")),
            filter_rule=str(row.get("filter_rule") or ""),
        )


@dataclass
class VlmJob:
    """VLM 裁剪识别任务（由符号检测模块产出）。

    Attributes:
        index: 任务序号，用于与 VLM 批量结果对齐。
        crop_path: 裁剪图磁盘路径。
        crop_name: 裁剪图文件名（不含目录）。
        det: 原始检测字典（含 class_name、xyxy、confidence 等）。
        xyxy: 检测框坐标 [x1, y1, x2, y2]。
    """

    index: int
    crop_path: str
    crop_name: str
    det: Dict[str, Any]
    xyxy: List[float]


@dataclass
class OcrPipelineResult:
    """OCR 模块完整输出：原始结果 + 后处理结果。

    Attributes:
        raw: 引擎原始输出，未经后处理规则修改。
        rows: 后处理后的行列表（含被标记过滤的行）。
        postprocess_report: 后处理统计报告（去重数、过滤数、规则命中等）。
    """

    raw: OcrRawResult
    rows: List[OcrRow]
    postprocess_report: Dict[str, Any] = field(default_factory=dict)

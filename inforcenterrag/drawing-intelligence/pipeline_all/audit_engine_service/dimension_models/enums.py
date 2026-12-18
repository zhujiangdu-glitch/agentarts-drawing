# -*- coding: utf-8 -*-
"""属性池 id 与识别来源枚举。"""

from __future__ import annotations

from enum import Enum


class AttributeId(str, Enum):
    """
    属性池 ``dimension_types.yaml`` / ``dimension_type_matchers.yaml`` 中类型 id 的枚举。

    每个具体尺寸模型子类通过 ``attribute_id`` 类变量与本枚举成员一一对应。
    ``UNCLASSIFIED`` 为未命中任何规则时的兜底标签，一般不设专属业务子类。
    """

    DIMENSION_TOLERANCE = "dimension_tolerance"
    """尺寸公差（对称 / 非对称偏差、配合代号；见 tolerance_kinds）。"""

    GEOMETRIC_TOLERANCE = "geometric_tolerance"
    """形位公差框格。"""

    HOLE = "hole"
    """孔标注（光孔、螺纹孔、沉孔等）。"""

    THREAD = "thread"
    """螺纹规格（M、Rc、Rp 等）。"""

    ROUGHNESS = "roughness"
    """表面粗糙度。"""

    DIAMETER = "diameter"
    """直径标注（Φ）。"""

    RADIUS = "radius"
    """半径标注（R）。"""

    SPHERE_DIAMETER = "sphere_diameter"
    """球直径（SΦ）。"""

    SPHERE_RADIUS = "sphere_radius"
    """球半径（SR）。"""

    CHAMFER = "chamfer"
    """倒角（C）。"""

    ANGLE = "angle"
    """角度（°）。"""

    ARC = "arc"
    """弧长（⌒）。"""

    SQUARE = "square"
    """正方形（□）。"""

    LINEAR_DIMENSION = "linear_dimension"
    """纯数字线性尺寸。"""

    THICKNESS = "thickness"
    """厚度（t）。"""

    SECTION_VIEW_NAME = "section_view_name"
    """剖视图名称。"""

    DETAIL_VIEW_NAME = "detail_view_name"
    """放大图 / 局部视图名称。"""

    REFERENCE_DIMENSION = "reference_dimension"
    """参考尺寸（括号包裹）。"""

    THEORETICALLY_EXACT_DIMENSION = "theoretically_exact_dimension"
    """理论正确尺寸（方框包裹）。"""

    TAPER = "taper"
    """锥度。"""

    SLOPE = "slope"
    """斜度。"""

    WELD_SYMBOL = "weld_symbol"
    """焊缝符号。"""

    EQS = "eqs"
    """均布（EQS）。"""

    CENTER_HOLE = "center_hole"
    """中心孔符号。"""

    DATUM = "datum"
    """基准符号。"""

    UNCLASSIFIED = "unclassified"
    """未分类（兜底）。"""


class Source(str, Enum):
    """
    尺寸标注的识别来源，与上游 pipeline 导出的「来源」列语义一致。
    """

    OCR = "OCR"
    """版面检测 + OCR 文本行识别路径。"""

    YOLO = "YOLO"
    """目标检测框 +（可选）VLM 结构化识别路径。"""

    @classmethod
    def from_value(cls, value: str) -> Source:
        """
        从字符串解析来源，大小写不敏感。

        Parameters
        ----------
        value :
            如 ``"OCR"``、``"yolo"``、``"YOLO"``；无法识别时默认为 OCR。

        Returns
        -------
        Source
            解析后的枚举成员。
        """
        s = (value or "").strip().upper()
        if s == "YOLO":
            return cls.YOLO
        return cls.OCR

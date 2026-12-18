# -*- coding: utf-8 -*-
"""尺寸标注结构化数据基类（尺寸提取下游的统一父类）。"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, fields
from typing import Any, ClassVar, Dict, List, Mapping, Optional, Sequence, Union

from .typing_compat import Self

from .enums import AttributeId, Source


@dataclass
class DimensionAnnotationBase(ABC):
    """
    尺寸标注结构化数据基类。

    定位
    ----
    本类处于 **尺寸识别 / 属性分类** 之后，是 **参数提取与规则审核** 的上游数据载体。
    上游 pipeline 完成 OCR、YOLO、VLM 等识别后，将原文、结构化 JSON、分类标签、
    检测框等写入本类公共字段；各类型子类在此基础上承载该类别专属的业务参数。

    约定
    ----
    - 每个具体子类通过类变量 ``attribute_id`` 与属性池中的单一 id 对应。
    - ``all_attribute_ids`` 保留该标注行的全部分类标签（可多标签）；
      ``attribute_id`` 仅表示 **当前模型实例** 所代表的那一种尺寸类型。
    - ``parse_ok`` / ``parse_errors`` 由子类 ``parse()`` 在填充业务字段后写入。
    - 实例化具体子类时，``__post_init__`` 会自动调用 ``parse()``；若之后修改
      ``raw_text`` / ``raw_json``，需手动再次调用 ``parse()``。
    - 基类 **不绑定** 某一种固定输入格式；溯源字段由上游适配层赋值，
      业务字段由各类模型内部的 ``parse()`` 从 ``raw_text`` / ``raw_json`` 解析。
    """

    attribute_id: ClassVar[AttributeId]
    """与属性池 ``attributes[].id`` 一一对应的类型标识，由子类声明。"""

    # ------------------------------------------------------------------
    # 溯源：记录该标注来自哪张图、哪个检测框、哪次识别结果
    # ------------------------------------------------------------------

    index: int = field(
        default=0,
        metadata={
            "description": (
                "标注在导出表或批处理结果中的行序号（从 0 或 1 起均可，"
                "由上游约定；用于回溯到原始导出行）。"
            )
        },
    )
    region: str = field(
        default="",
        metadata={
            "description": (
                "标注所属区域标识，例如 drawing#1"
            )
        },
    )
    source: Source = field(
        default=Source.OCR,
        metadata={
            "description": (
                "识别来源：OCR 文本行，或 YOLO 检测框 + VLM 结构化结果。"
            )
        },
    )
    raw_text: str = field(
        default="",
        metadata={
            "description": (
                "可见原文。OCR 路径为 recognition.text；"
                "VLM 路径为 JSON 根节点 raw_text（形位公差为 | 分隔框格串等）。"
            )
        },
    )
    trailing_note: str = field(
        default="",
        metadata={
            "description": (
                "尾部括号附注（如 243(镀铬区) 中的「镀铬区」）。"
                "由基类从 raw_text 统一拆解；不参与参考尺寸 (65) 等括号即本体写法。"
                "raw_text 保持 OCR 原文不变。"
            )
        },
    )
    raw_json: Optional[Dict[str, Any]] = field(
        default=None,
        metadata={
            "description": (
                "YOLO + VLM 路径下的结构化识别结果（JSON 对象）。"
                "OCR 纯文本路径一般为 None。"
                "其中 type=\"dimension\" 表示 **尺寸公差** VLM 输出，不是普通尺寸类型名。"
            )
        },
    )
    summary: str = field(
        default="",
        metadata={
            "description": (
                "VLM 或后处理生成的自然语言摘要，便于人工复核；"
                "不参与多数自动审核规则，但可用于日志与报告展示。"
            )
        },
    )
    confidence: Optional[float] = field(
        default=None,
        metadata={
            "description": (
                "识别置信度：OCR 为文本行 score，YOLO 为检测 conf，"
                "VLM 无统一分值时可留空。"
            )
        },
    )
    artifact_tag: str = field(
        default="",
        metadata={
            "description": (
                "OCR 或后处理流水线附加的标记（如疑似乱码、合并行、低质量裁剪等），供审核侧过滤或降权。"
            )
        },
    )
    all_attribute_ids: List[str] = field(
        default_factory=list,
        metadata={
            "description": (
                "该标注行命中的全部属性池 id 列表（可多标签，如 hole + thread + diameter）。"
                "与当前模型的 attribute_id 区分：后者仅表示本实例所建模的单一种类。"
            )
        },
    )
    bbox: Optional[List[float]] = field(
        default=None,
        metadata={
            "description": (
                "标注在源图上的轴对齐边界框 [x1, y1, x2, y2]，"
                "坐标系与上游检测一致（通常为像素 xyxy）。"
            )
        },
    )

    # ------------------------------------------------------------------
    # 解析状态：参数提取是否成功、失败原因
    # ------------------------------------------------------------------

    parse_ok: bool = field(
        default=False,
        metadata={
            "description": (
                "参数提取器是否已成功解析出本模型关心的结构化业务字段。"
                "为 False 时规则引擎通常跳过数值校验或仅做存在性检查。"
            )
        },
    )
    parse_errors: List[str] = field(
        default_factory=list,
        metadata={
            "description": (
                "解析失败、字段缺失或软校验告警信息列表；"
                "每条为可读中文或英文说明，供审核报告与调试使用。"
            )
        },
    )

    def __post_init__(self) -> None:
        """
        dataclass 初始化完成后自动解析业务字段。

        流程
        ----
        1. 校验不得直接实例化抽象基类；
        2. 调用子类 ``parse()``，从 ``raw_text`` / ``raw_json`` 填充业务字段。

        若构造后修改了溯源字段，请再次调用 ``parse()`` 刷新结果。

        Raises
        ------
        TypeError
            当试图 ``DimensionAnnotationBase(...)`` 直接构造时抛出。
        """
        if type(self) is DimensionAnnotationBase:
            raise TypeError(
                "DimensionAnnotationBase 为抽象基类，请使用具体尺寸类型子类"
            )
        self._apply_trailing_note_split()
        self.parse()

    def _apply_trailing_note_split(self) -> None:
        """从 raw_text 拆解尾部括号附注，写入 trailing_note（不改 raw_text）。"""
        from .parse_utils import split_trailing_note

        _, note = split_trailing_note(self.raw_text)
        self.trailing_note = note

    def text_for_parse(self) -> str:
        """去掉尾部括号附注后的主体，供子类 parse() 与分类规则匹配。"""
        from .parse_utils import peel_trailing_note_for_match

        return peel_trailing_note_for_match(self.raw_text)

    @property
    def model_attribute_id(self) -> AttributeId:
        """
        返回当前实例对应模型的属性池 id。

        Returns
        -------
        AttributeId
            取自子类声明的 ``attribute_id`` 类变量。
        """
        return type(self).attribute_id

    @abstractmethod
    def parse(self) -> Self:
        """
        从 ``raw_text`` / ``raw_json`` 解析本类型业务字段，并更新 ``parse_ok``。

        子类必须实现。典型流程：重置解析状态 → 优先 VLM 字段 → 回退 OCR 正则
        → 写入业务字段 → 标记成功或失败。

        Returns
        -------
        Self
            返回自身；构造时由 ``__post_init__`` 自动调用，也可手动重复调用。
        """

    def _reset_parse(self) -> None:
        """清空解析状态，``parse()`` 开始时调用。"""
        self.parse_ok = False
        self.parse_errors = []

    def _mark_parse_success(self) -> None:
        """标记解析成功。"""
        self.parse_ok = True
        self.parse_errors = []

    def _mark_parse_failure(self, *errors: str) -> None:
        """
        标记解析失败并记录原因。

        Parameters
        ----------
        *errors :
            一条或多条可读错误说明。
        """
        self.parse_ok = False
        self.parse_errors = [e for e in errors if e]

    def _parse_success_extra(self) -> bool:
        """
        子类可覆盖：schema 条件满足后的额外解析成功判定。

        用于焊缝符号 VLM ``is_valid``、中心孔文本标记等 schema 难以表达的规则。
        """
        return True

    def _finalize_parse(self) -> Self:
        """
        按 ``dimension_parameter_schema.yaml`` 的 ``parse_requirements`` 写入 ``parse_ok``。

        子类 ``parse()`` 在填充业务字段后调用；勿再手写 ``_mark_parse_success``。
        """
        from .parameter_schema_index import evaluate_parse_requirements

        type_id = self.model_attribute_id.value
        ok, errors = evaluate_parse_requirements(
            type_id,
            business_params=self.business_fields(),
            base_params=self.base_fields(),
            raw_text=str(self.raw_text or ""),
        )
        if ok and self._parse_success_extra():
            self._mark_parse_success()
        else:
            if not errors and not self._parse_success_extra():
                errors = ["未满足类型解析附加条件"]
            self._mark_parse_failure(*(errors or ["未能从原文解析必需参数"]))
        return self

    def business_fields(self) -> Dict[str, Any]:
        """
        收集子类专属业务字段，不含基类溯源与解析状态字段。

        用于规则引擎只消费「提取参数」、日志对比、单元测试断言等场景。

        Returns
        -------
        dict
            键为字段名，值为当前实例上的字段值；仅包含子类扩展字段。
        """
        base_names = {f.name for f in fields(DimensionAnnotationBase)}
        return {
            f.name: getattr(self, f.name)
            for f in fields(self)
            if f.name not in base_names
        }

    def base_fields(self) -> Dict[str, Any]:
        """
        收集基类公共字段（溯源、解析状态等），不含子类业务字段。

        Returns
        -------
        dict
            键为 ``DimensionAnnotationBase`` 字段名；``Source`` 枚举序列化为字符串。
        """
        base_names = {f.name for f in fields(DimensionAnnotationBase)}
        out: Dict[str, Any] = {}
        for f in fields(self):
            if f.name not in base_names:
                continue
            val = getattr(self, f.name)
            if isinstance(val, Source):
                val = val.value
            out[f.name] = val
        return out

    def to_dict(self) -> Dict[str, Any]:
        """
        将实例转为可 JSON 序列化的扁平字典。

        ``Source`` 枚举序列化为其字符串值；``raw_json`` 为 None 时仍保留键
        （值为 null），便于下游统一 schema。额外写入 ``attribute_id`` 键。

        Returns
        -------
        dict
            包含基类、子类全部 dataclass 字段及 ``attribute_id``。
        """
        out: Dict[str, Any] = {}
        for f in fields(self):
            val = getattr(self, f.name)
            if isinstance(val, Source):
                val = val.value
            out[f.name] = val
        out["attribute_id"] = self.model_attribute_id.value
        return out

    @classmethod
    def split_attribute_ids(
        cls,
        tags: Union[str, Sequence[str], None],
    ) -> List[str]:
        """
        将属性标签字符串或序列规范化为去重后的 id 列表。

        支持分号分隔字符串（如 ``"hole;thread;diameter"``）或已拆好的列表；
        去除空白、空串，并保持首次出现顺序。

        Parameters
        ----------
        tags :
            属性 id 字符串、字符串序列，或 None（视为无标签）。

        Returns
        -------
        list[str]
            规范化后的属性池 id 列表，可能为空。
        """
        if tags is None:
            return []
        if isinstance(tags, str):
            parts = [p.strip() for p in tags.split(";")]
        else:
            parts = [str(p).strip() for p in tags]
        seen: set[str] = set()
        out: List[str] = []
        for p in parts:
            if p and p not in seen:
                seen.add(p)
                out.append(p)
        return out

    @staticmethod
    def parse_bbox(text: str) -> Optional[List[float]]:
        """
        解析 ``x1,y1,x2,y2`` 形式的边界框文本。

        Parameters
        ----------
        text :
            逗号分隔的四个浮点数字符串；空串或格式错误时返回 None。

        Returns
        -------
        list[float] | None
            长度为 4 的 ``[x1, y1, x2, y2]``，或 None。
        """
        s = (text or "").strip()
        if not s:
            return None
        parts = [p.strip() for p in s.split(",")]
        if len(parts) != 4:
            return None
        try:
            return [float(parts[i]) for i in range(4)]
        except ValueError:
            return None

    @staticmethod
    def try_parse_json(text: str) -> Optional[Dict[str, Any]]:
        """
        尝试将字符串解析为 JSON 对象。

        非 JSON、解析失败或根节点非对象时返回 None，不抛异常。

        Parameters
        ----------
        text :
            待解析字符串；通常以 ``{`` 开头才视为 JSON。

        Returns
        -------
        dict | None
            解析成功且根为 dict 时返回该对象，否则 None。
        """
        s = (text or "").strip()
        if not s.startswith("{"):
            return None
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            return None
        return obj if isinstance(obj, dict) else None

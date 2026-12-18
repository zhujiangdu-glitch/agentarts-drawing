# -*- coding: utf-8 -*-
"""属性 id → 尺寸模型类注册表。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Dict, Type

from .enums import AttributeId

if TYPE_CHECKING:
    from .dimension_base import DimensionAnnotationBase

MODEL_REGISTRY: Dict[AttributeId, Type["DimensionAnnotationBase"]] = {}
"""
属性池 id 到具体模型类的映射。

参数提取或审核模块在运行时通过 ``MODEL_REGISTRY[AttributeId.HOLE]`` 等
取得对应子类，再实例化并填充业务字段。
"""


def register_model(
    model_cls: Type["DimensionAnnotationBase"],
) -> Type["DimensionAnnotationBase"]:
    """
    装饰器：将尺寸模型子类登记到 ``MODEL_REGISTRY``。

    同一 ``attribute_id`` 重复注册时后者覆盖前者；通常每个 id 仅对应一个子类。

    Parameters
    ----------
    model_cls :
        继承 ``DimensionAnnotationBase`` 且已声明 ``attribute_id`` 的子类。

    Returns
    -------
    type
        原样返回 ``model_cls``，以便链式装饰 ``@register_model``。

    Raises
    ------
    TypeError
        子类未声明 ``attribute_id`` 或类型不是 ``AttributeId`` 时抛出。
    """
    aid = model_cls.attribute_id
    if not isinstance(aid, AttributeId):
        raise TypeError(f"{model_cls.__name__}.attribute_id 必须为 AttributeId")
    MODEL_REGISTRY[aid] = model_cls
    return model_cls

# -*- coding: utf-8 -*-
"""工程图尺寸标注结构化数据模型（尺寸提取下游）。"""

from .dimension_base import DimensionAnnotationBase
from .enums import AttributeId, Source
from .registry import MODEL_REGISTRY, register_model

from .angle import AngleModel
from .arc import ArcModel
from .center_hole import CenterHoleModel
from .chamfer import ChamferModel
from .datum import DatumModel
from .detail_view_name import DetailViewNameModel
from .diameter import DiameterModel
from .dimension_tolerance import (
    KIND_ASYMMETRIC,
    KIND_FIT,
    KIND_SYMMETRIC,
    DimensionToleranceModel,
    classify_tolerance_kinds,
)
from .eqs import EqsModel
from .geometric_tolerance import GeometricToleranceModel
from .hole import HoleModel
from .hole_segments import (
    ALL_FEATURE_KINDS,
    ConicalCounterboreSegment,
    CylindricalCounterboreSegment,
    HoleSegment,
    OtherHoleSegment,
    SpotFaceSegment,
    ThreadedHoleSegment,
    ThroughHoleSegment,
)
from .linear_dimension import LinearDimensionModel
from .radius import RadiusModel
from .reference_dimension import ReferenceDimensionModel
from .roughness import RoughnessModel
from .section_view_name import SectionViewNameModel
from .slope import SlopeModel
from .sphere_diameter import SphereDiameterModel
from .sphere_radius import SphereRadiusModel
from .square import SquareModel
from .theoretically_exact_dimension import TheoreticallyExactDimensionModel
from .taper import TaperModel
from .thickness import ThicknessModel
from .thread import ThreadModel
from .unclassified import UnclassifiedModel
from .weld_symbol import WeldSymbolModel

__all__ = [
    "AngleModel",
    "ArcModel",
    "AttributeId",
    "CenterHoleModel",
    "ChamferModel",
    "DatumModel",
    "DetailViewNameModel",
    "DiameterModel",
    "DimensionAnnotationBase",
    "DimensionToleranceModel",
    "KIND_ASYMMETRIC",
    "KIND_FIT",
    "KIND_SYMMETRIC",
    "classify_tolerance_kinds",
    "EqsModel",
    "GeometricToleranceModel",
    "HoleModel",
    "HoleSegment",
    "ThroughHoleSegment",
    "ThreadedHoleSegment",
    "CylindricalCounterboreSegment",
    "ConicalCounterboreSegment",
    "SpotFaceSegment",
    "OtherHoleSegment",
    "ALL_FEATURE_KINDS",
    "LinearDimensionModel",
    "MODEL_REGISTRY",
    "RadiusModel",
    "ReferenceDimensionModel",
    "RoughnessModel",
    "Source",
    "SectionViewNameModel",
    "SlopeModel",
    "SphereDiameterModel",
    "SphereRadiusModel",
    "SquareModel",
    "TaperModel",
    "TheoreticallyExactDimensionModel",
    "ThicknessModel",
    "ThreadModel",
    "UnclassifiedModel",
    "WeldSymbolModel",
    "register_model",
]

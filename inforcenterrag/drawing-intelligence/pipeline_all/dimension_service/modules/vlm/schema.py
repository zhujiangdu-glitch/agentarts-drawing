"""VLM 输出 JSON schema 校验与规整。

职责：
    依据配置中的 output_schema，将模型输出的松散 JSON 规整为固定键集合、补全派生字段
    （如 raw_text、line_text），并校验是否满足 variant 约束。

在 pipeline 中的位置：
    由 parser.normalize_vlm_output 调用；校验通过后的 JSON 进入 result_export 合并流程。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from dimension_service.modules.dimension_classify.text_utils import normalize_latex_diameter_symbol


def _is_non_empty_str(val: Any) -> bool:
    """判断值是否为非空字符串（strip 后）。"""
    return isinstance(val, str) and bool(val.strip())


def _str_field(val: Any) -> str:
    """将任意值安全转为 strip 后的字符串；None 返回空串。"""
    if val is None:
        return ""
    return str(val).strip() if isinstance(val, str) else str(val)


# 形位公差中文 feature → 标准符号（用于补全 raw_text）
_FEATURE_TO_SYMBOL: Dict[str, str] = {
    "直线度": "—",
    "平面度": "▱",
    "圆度": "○",
    "圆柱度": "/○/",
    "线轮廓度": "⌒",
    "面轮廓度": "⌒",
    "平行度": "//",
    "垂直度": "⊥",
    "倾斜度": "∠",
    "位置度": "⊕",
    "同轴度": "◎",
    "对称度": "≡",
    "圆跳动": "↗",
    "全跳动": "↗↗",
}


def _derive_gdt_raw_text(frame: Dict[str, Any]) -> str:
    """从形位公差帧字段派生 raw_text。

    优先 raw_text，其次兼容旧字段 row_raw；否则用 feature 映射符号与 tolerance、datum 拼接。
    """
    existing = _str_field(frame.get("raw_text")) or _str_field(frame.get("row_raw"))
    if existing:
        return existing
    feature = _str_field(frame.get("feature"))
    sym = _FEATURE_TO_SYMBOL.get(feature, feature)
    tol = _str_field(frame.get("tolerance"))
    dat = _str_field(frame.get("datum"))
    return "|".join([sym, tol, dat])


def _derive_dimension_raw_text(dim: Dict[str, Any]) -> str:
    """从尺寸字段派生 raw_text（优先已有 raw_text / 旧 raw_latex，否则拼装）。"""
    existing = _str_field(dim.get("raw_text")) or _str_field(dim.get("raw_latex"))
    if existing:
        return existing
    prefix = _str_field(dim.get("prefix"))
    base = _str_field(dim.get("base_value"))
    fit = _str_field(dim.get("fit_code"))
    upper = _str_field(dim.get("upper_val"))
    lower = _str_field(dim.get("lower_val"))

    body_parts: List[str] = []
    if prefix:
        body_parts.append(prefix)
    if base:
        if body_parts and not body_parts[-1].endswith(" "):
            body_parts.append(" ")
        body_parts.append(base)
    body = "".join(body_parts).strip() or base
    if fit:
        body = f"{body}{fit}"
    text = body
    if upper:
        text += f"^{{{upper}}}"
    if lower:
        text += f"_{{{lower}}}"
    return text


def _derive_hole_line_text(step: Dict[str, Any], qty: str = "", include_qty: bool = True) -> str:
    """从孔标注步骤字段派生单行文本 line_text（flat variant 兼容）。"""
    existing = _str_field(step.get("line_text"))
    if existing:
        return existing
    modifier = _str_field(step.get("modifier"))
    spec = _str_field(step.get("specification") or step.get("feature_text"))
    depth = _str_field(step.get("depth"))
    counter = _str_field(step.get("counterbore_text"))
    q = _str_field(qty)
    parts: List[str] = []
    if include_qty and q and spec:
        if spec[0].isdigit() or "x" in spec.lower() or "-" in spec:
            parts.append(spec)
        else:
            parts.append(f"{q}-{spec}")
    elif spec:
        parts.append(spec)
    if modifier:
        parts.append(modifier)
    if depth:
        parts.append(depth if any(c in depth for c in "↧↓") else f"↧ {depth}")
    if counter:
        parts.append(counter)
    return " ".join(parts).strip()


def _content_family(variant: Dict[str, Any]) -> str:
    """从 variant 的 type_must 取得 JSON type，用于派生 raw_text 等。"""
    return _str_field(variant.get("type_must"))


def _postprocess_vlm_strings(obj: Dict[str, Any], arrays: Dict[str, Any]) -> None:
    """VLM 字符串字段后处理（就地修改）。"""
    for key, val in list(obj.items()):
        if isinstance(val, str):
            obj[key] = normalize_latex_diameter_symbol(val)
        elif isinstance(val, list) and key in arrays:
            for item in val:
                if isinstance(item, dict):
                    for ik, iv in item.items():
                        if isinstance(iv, str):
                            item[ik] = normalize_latex_diameter_symbol(iv)


def _canonicalize_vlm_object(
    obj: Dict[str, Any],
    variant: Dict[str, Any],
    expected_class: str,
) -> Dict[str, Any]:
    """将模型输出规整为 variant 规定的键集合。

    缺键补空串、剔除多余键；仅输出 ``required_keys``（含其中的 arrays）。
    """
    del expected_class  # 保留签名兼容
    required = [str(k) for k in (variant.get("required_keys") or [])]
    bool_fields = [str(k) for k in (variant.get("bool_fields") or [])]
    string_fields = set(str(k) for k in (variant.get("string_fields") or []))
    arrays = variant.get("arrays") or {}
    family = _content_family(variant)
    out: Dict[str, Any] = {}

    # 旧字段别名 → 新契约
    if "raw_text" in required:
        if not _str_field(obj.get("raw_text")):
            alias = _str_field(obj.get("row_raw")) or _str_field(obj.get("raw_latex"))
            if alias:
                obj = {**obj, "raw_text": alias}

    for key in required:
        if key in arrays:
            continue
        val = obj.get(key)
        if key == "type":
            out[key] = _str_field(val) or _str_field(variant.get("type_must"))
        elif key in bool_fields:
            out[key] = bool(val)
        elif key in string_fields:
            out[key] = _str_field(val)
        else:
            out[key] = val if val is not None else ""

    for field in bool_fields:
        if field in required and field not in out:
            out[field] = bool(obj.get(field))

    qty = _str_field(obj.get("qty"))
    for arr_name, spec in arrays.items():
        if arr_name not in required:
            continue
        item_keys = [str(k) for k in (spec.get("item_keys") or [])]
        raw_arr = obj.get(arr_name)
        items: List[Dict[str, str]] = []
        if isinstance(raw_arr, list):
            for idx, raw_item in enumerate(raw_arr):
                item_in = raw_item if isinstance(raw_item, dict) else {}
                item = {k: _str_field(item_in.get(k)) for k in item_keys}
                if family == "gdt" and arr_name == "frames" and "raw_text" in item_keys:
                    item["raw_text"] = _derive_gdt_raw_text(item)
                elif family == "hole" and arr_name == "steps" and "line_text" in item_keys:
                    item["line_text"] = _derive_hole_line_text(
                        item, qty, include_qty=(idx == 0)
                    )
                items.append(item)
        out[arr_name] = items

    # 扁平结构派生补全
    if family == "gdt" and "frames" not in required and "raw_text" in required:
        flat = {
            "feature": out.get("feature", _str_field(obj.get("feature"))),
            "tolerance": out.get("tolerance", _str_field(obj.get("tolerance"))),
            "datum": out.get("datum", _str_field(obj.get("datum"))),
            "raw_text": out.get("raw_text", _str_field(obj.get("raw_text"))),
            "row_raw": _str_field(obj.get("row_raw")),
        }
        out["raw_text"] = _derive_gdt_raw_text(flat)
    elif family == "dimension" and "raw_text" in required:
        out["raw_text"] = _derive_dimension_raw_text({**obj, **out})
    elif family == "hole" and "line_text" in required and "steps" not in out:
        out["line_text"] = _derive_hole_line_text(obj, qty)
        if "raw_text" in required and not _str_field(out.get("raw_text")):
            out["raw_text"] = _str_field(out.get("line_text"))

    _postprocess_vlm_strings(out, arrays)

    # 仅保留 required 键，避免 string_fields 额外键破坏严格匹配
    return {k: out.get(k, "" if k not in arrays else []) for k in required}


def _variant_has_content(obj: Dict[str, Any], variant: Dict[str, Any]) -> bool:
    """检查对象是否满足 variant 的 min_content_any 非空约束。

    规则可为字段名字符串，或 ``{"array": ..., "fields": [...]}`` 表示数组项内字段。

    Args:
        obj: 已规整的对象。
        variant: schema 变体定义。

    Returns:
        至少一项规则对应字段非空则返回 True；无规则时默认 True。
    """
    rules = variant.get("min_content_any") or []
    if not rules:
        return True
    for rule in rules:
        if isinstance(rule, str):
            if _is_non_empty_str(obj.get(rule)):
                return True
            continue
        if isinstance(rule, dict) and rule.get("array"):
            arr_name = str(rule["array"])
            fields = list(rule.get("fields") or [])
            arr = obj.get(arr_name)
            if not isinstance(arr, list):
                continue
            for item in arr:
                if not isinstance(item, dict):
                    continue
                for f in fields:
                    if _is_non_empty_str(item.get(f)):
                        return True
    return False


def _object_matches_variant(obj: Dict[str, Any], variant: Dict[str, Any]) -> bool:
    """判断对象是否完全符合某一 schema variant 的结构与类型约束。

    校验项：type_must、required_keys 键集合、string_fields 类型、arrays 长度与项结构。

    Args:
        obj: 待校验对象。
        variant: schema 变体定义。

    Returns:
        全部约束满足且 min_content_any 通过时返回 True。
    """
    type_must = variant.get("type_must")
    if type_must and obj.get("type") != type_must:
        return False
    required = [str(k) for k in (variant.get("required_keys") or [])]
    if set(obj.keys()) != set(required):
        return False
    if obj.get("type") is not None and not isinstance(obj.get("type"), str):
        return False
    for field in variant.get("string_fields") or []:
        if field not in obj or not isinstance(obj[field], str):
            return False
    for field in variant.get("bool_fields") or []:
        if field not in obj or not isinstance(obj[field], bool):
            return False
    for arr_name, spec in (variant.get("arrays") or {}).items():
        arr = obj.get(arr_name)
        if not isinstance(arr, list):
            return False
        min_items = int(spec.get("min_items", 1))
        if len(arr) < min_items:
            return False
        max_items = spec.get("max_items")
        if max_items is not None and len(arr) > int(max_items):
            return False
        item_keys = [str(k) for k in (spec.get("item_keys") or [])]
        item_strings = [str(k) for k in (spec.get("item_string_fields") or item_keys)]
        for item in arr:
            if not isinstance(item, dict):
                return False
            if set(item.keys()) != set(item_keys):
                return False
            for f in item_strings:
                if f not in item or not isinstance(item[f], str):
                    return False
    return _variant_has_content(obj, variant)


def validate_vlm_output_object(
    obj: Dict[str, Any],
    expected_class: str,
    output_schema: Optional[Dict[str, Any]] = None,
) -> bool:
    """按配置 output_schema 校验 VLM 解析后的对象。

    未知类别回退到 schema 中的 ``other`` 定义；任一 variant 匹配即通过。

    Args:
        obj: 已解析的 VLM JSON 对象。
        expected_class: YOLO 检测类别。
        output_schema: 输出结构定义；None 时使用空 schema（恒为 False）。

    Returns:
        是否通过校验。
    """
    schema_map = output_schema or {}
    class_key = expected_class if expected_class in schema_map else "other"
    class_def = schema_map.get(class_key) or schema_map.get("other") or {}
    variants = class_def.get("variants") or []
    if not variants:
        return False
    return any(_object_matches_variant(obj, v) for v in variants)


def normalize_vlm_object(
    obj: Dict[str, Any],
    expected_class: str,
    output_schema: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """规整并校验 VLM 对象，返回紧凑 JSON 字符串。

    依次尝试各类别下的 variant：先规整再匹配，首个通过的 variant 输出序列化结果。

    Args:
        obj: 模型输出的原始 JSON 对象。
        expected_class: YOLO 检测类别。
        output_schema: 输出结构定义。

    Returns:
        仅含 schema 字段的紧凑 JSON 字符串；无匹配 variant 时返回 None。
    """
    schema_map = output_schema or {}
    class_key = expected_class if expected_class in schema_map else "other"
    class_def = schema_map.get(class_key) or schema_map.get("other") or {}
    variants = class_def.get("variants") or []
    if not variants:
        return None

    obj = dict(obj)
    obj.pop("symbol_raw", None)

    for variant in variants:
        type_must = variant.get("type_must")
        obj_type = _str_field(obj.get("type"))
        # type 明确不符时跳过该 variant，避免错误匹配
        if type_must and obj_type and obj_type != type_must:
            continue
        canonical = _canonicalize_vlm_object(obj, variant, class_key)
        if _object_matches_variant(canonical, variant):
            return json.dumps(canonical, ensure_ascii=False, separators=(",", ":"))
    return None


def _build_vlm_prompts(vlm: Dict[str, Any]) -> tuple[str, Dict[str, str], str]:
    """从配置构建带统一 JSON 规则尾注的 prompt 字典。

    供 config.loader 复用；将 json_rule_footer 追加到各类别 prompt 末尾。

    Args:
        vlm: 配置中的 vlm 节字典。

    Returns:
        ``(footer_block, prompts_by_class, prompt_default)`` 三元组。
    """
    footer = (vlm.get("json_rule_footer") or "").strip()
    footer_block = f"\n\n{footer}" if footer else ""
    by_class = vlm.get("prompts_by_class") or {}
    prompts = {str(k): (str(v).rstrip() + footer_block) for k, v in by_class.items()}
    default_body = str(vlm.get("prompt_default") or "").rstrip()
    prompt_default = default_body + footer_block
    return footer_block, prompts, prompt_default


__all__ = [
    "validate_vlm_output_object",
    "normalize_vlm_object",
]

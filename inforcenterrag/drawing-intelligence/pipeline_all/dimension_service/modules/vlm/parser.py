"""VLM 响应解析。

职责：
    从模型原始文本响应中拆分描述与 JSON 载荷，去除 Markdown 围栏，并调用 schema
    模块完成规整校验。

在 pipeline 中的位置：
    由 VlmClient 在每次 HTTP 响应后调用，输出供 result_export 合并使用的 JSON 字符串。
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from .schema import normalize_vlm_object

logger = logging.getLogger("dimension_service.pipeline.dimension_pipeline")


def strip_markdown_fence(s: str) -> str:
    """去除字符串首尾的 Markdown 代码围栏（``` 或 ```json）。

    Args:
        s: 可能含围栏的原始字符串。

    Returns:
        去除围栏后的内容。
    """
    s = s.strip()
    if not s.startswith("```"):
        return s
    lines = s.split("\n")
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def clean_vlm_summary(s: str) -> str:
    """清洗模型描述文本，去除前缀/后缀标记。

    Args:
        s: 原始描述字符串。

    Returns:
        去除 ``【描述】`` 前缀、尾部 ``【结论】`` 段并 strip 后的文本。
    """
    s = s.strip()
    s = re.sub(r"^【描述】\s*", "", s)
    s = re.sub(r"\s*【结论】.*$", "", s, flags=re.DOTALL)
    return s.strip()


def extract_balanced_json(s: str) -> Optional[str]:
    """从字符串起始位置提取首个括号平衡的 JSON 对象子串。

    通过逐字符追踪花括号深度与字符串转义状态，避免贪婪正则截断嵌套 JSON。

    Args:
        s: 以 ``{`` 开头的字符串片段。

    Returns:
        完整 JSON 对象子串；括号不匹配时返回 None。
    """
    s = s.strip()
    if not s.startswith("{"):
        return None
    depth = 0
    in_str = False
    esc = False
    for i, ch in enumerate(s):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return s[: i + 1]
    return None


def find_first_json_object(s: str) -> Optional[Tuple[int, str]]:
    """
    从左到右查找首个可 ``json.loads`` 为 dict 的平衡 ``{...}``。

    避免 ``rfind('{')`` 误命中 ``raw_text`` 内 LaTeX（如 ``_{+0.3}``）导致截错。
    """
    for i, ch in enumerate(s):
        if ch != "{":
            continue
        obj_str = extract_balanced_json(s[i:])
        if not obj_str:
            continue
        try:
            obj = json.loads(obj_str)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return i, obj_str
    return None


def split_vlm_response(raw: str) -> tuple[Optional[str], str]:
    """将 VLM 原始响应拆分为描述文本与 JSON/否定载荷。

    支持多种模型输出格式：纯「无」、围栏 JSON、尾部 JSON、末行「无」等。

    Args:
        raw: 模型返回的完整文本内容。

    Returns:
        ``(summary, payload)`` 元组；summary 可为 None，payload 为 JSON 字符串或 ``"无"``。
    """
    s = raw.strip()
    if s == "无":
        return None, "无"

    # 优先：```json ... ``` 围栏；围栏内用平衡括号提取，避免 .*? 在 LaTeX } 处截断
    fence_head = re.search(r"```(?:json)?\s*", s, re.IGNORECASE)
    if fence_head:
        after = s[fence_head.end() :]
        # 去掉结尾围栏便于提取
        after_stripped = re.sub(r"\s*```\s*$", "", after, count=1)
        hit = find_first_json_object(after_stripped)
        if hit is not None:
            _idx, obj_str = hit
            summary = clean_vlm_summary(s[: fence_head.start()])
            return summary or None, obj_str

    # 回退：全文从左找首个合法 JSON 对象（描述在前、JSON 在后的常见格式）
    hit = find_first_json_object(s)
    if hit is not None:
        brace_idx, obj_str = hit
        summary = clean_vlm_summary(s[:brace_idx])
        return summary or None, obj_str

    # 末行单独输出「无」
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    if lines and lines[-1] == "无":
        summary = clean_vlm_summary("\n".join(lines[:-1]))
        return summary or None, "无"

    # 全文含「无」但无 JSON 结构
    if "无" in s and "{" not in s:
        summary = clean_vlm_summary(s.replace("无", ""))
        return summary or None, "无"

    return clean_vlm_summary(s) or None, s


def _log_vlm_reject(reason: str, expected_class: str, raw: str, detail: str = "") -> None:
    """记录 VLM 原始输出未通过解析或 schema 校验。"""
    suffix = f" detail={detail}" if detail else ""
    logger.error(
        "VLM 输出未通过校验: %s class=%s%s\n原始输出:\n%s",
        reason,
        expected_class,
        suffix,
        raw,
    )


def normalize_vlm_output(
    raw: Optional[str],
    expected_class: str,
    output_schema: Dict[str, Any],
    *,
    validate_output_schema: bool = True,
) -> tuple[str, Optional[str]]:
    """将 VLM 原始响应解析为 JSON 字符串。

    ``validate_output_schema=True``（默认）时按 schema 规整并校验，失败返回 ``"无"``；
    ``False`` 时仅解析 JSON，保留模型原始字段（非法 JSON / 非对象仍返回 ``"无"``）。

    Args:
        raw: 模型原始文本；None 或空视为无效。
        expected_class: YOLO 检测类别，用于选取对应 schema variant。
        output_schema: 输出 JSON 结构定义（来自配置 vlm.output_schema）。
        validate_output_schema: 是否启用 output_schema 规整与校验。

    Returns:
        ``(vlm_out, summary)`` 元组；vlm_out 为 JSON 字符串或 ``"无"``。
    """
    if raw is None:
        return "无", None
    s = raw.strip()
    if s == "无":
        return "无", None

    summary, payload = split_vlm_response(s)
    if payload == "无":
        return "无", summary
    if not payload:
        return "无", summary

    payload = strip_markdown_fence(payload)
    try:
        obj = json.loads(payload)
    except json.JSONDecodeError as e:
        _log_vlm_reject("JSON 解析失败", expected_class, s, str(e))
        return "无", summary
    if not isinstance(obj, dict):
        _log_vlm_reject("JSON 根节点不是对象", expected_class, s)
        return "无", summary

    if not validate_output_schema:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":")), summary

    normalized = normalize_vlm_object(obj, expected_class, output_schema)
    if normalized is None:
        _log_vlm_reject(
            "未匹配 output_schema",
            expected_class,
            s,
            f"parsed_type={obj.get('type')!r}",
        )
        return "无", summary
    return normalized, summary


def format_raw_content_lines(obj: Dict[str, Any], expected_class: str) -> List[str]:
    """按类别提取 VLM 对象中的「原始内容」字段，用于日志展示。

    Args:
        obj: 已解析的 VLM JSON 对象。
        expected_class: YOLO 检测类别（保留参数，实际以 JSON type 为准）。

    Returns:
        每行一条 ``字段名: 值`` 的字符串列表。
    """
    lines: List[str] = []
    raw_text = (obj.get("raw_text") or "").strip()
    if raw_text:
        lines.append(f"raw_text: {raw_text}")
        return lines

    # 兼容旧字段
    vlm_type = str(obj.get("type") or "").strip()
    if vlm_type == "dimension":
        latex = (obj.get("raw_latex") or "").strip()
        if latex:
            lines.append(f"raw_latex: {latex}")
    elif vlm_type == "hole":
        if isinstance(obj.get("steps"), list):
            for i, step in enumerate(obj["steps"], start=1):
                if not isinstance(step, dict):
                    continue
                text = (step.get("line_text") or "").strip()
                if text:
                    lines.append(f"line_text[{i}]: {text}")
        elif (obj.get("line_text") or "").strip():
            lines.append(f"line_text: {obj.get('line_text')}")
    elif vlm_type == "gdt":
        if isinstance(obj.get("frames"), list):
            for i, frame in enumerate(obj["frames"], start=1):
                if not isinstance(frame, dict):
                    continue
                row = (frame.get("raw_text") or frame.get("row_raw") or "").strip()
                if row:
                    lines.append(f"frame[{i}] raw_text: {row}")
        else:
            row = (obj.get("raw_text") or obj.get("row_raw") or "").strip()
            if row:
                lines.append(f"raw_text: {row}")
    return lines

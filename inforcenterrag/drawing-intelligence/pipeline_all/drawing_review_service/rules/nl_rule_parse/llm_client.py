# -*- coding: utf-8 -*-
"""OpenAI 兼容 Chat Completions 客户端（JSON 输出）。"""

from __future__ import annotations

import json
import logging
import socket
import urllib.error
import urllib.request
from datetime import datetime
from typing import Any, Dict

from .config import DEFAULT_NL_RULE_LLM_CONFIG_PATH, LlmConfig, load_llm_config

logger = logging.getLogger(__name__)

LABEL_PHASE: Dict[str, str] = {
    "preflight": "预检（文本区）",
    "preflight_drawing": "预检（绘图区）",
    "text_parse": "解析（文本区）",
    "drawing_parse": "解析（绘图区）",
    "smart_validate": "智能理解",
    "nl_overlap_semantic": "NL 重复/冲突·语义关系",
}


def strip_markdown_fence(text: str) -> str:
    t = (text or "").strip()
    if not t.startswith("```"):
        return t
    lines = t.split("\n")
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    while lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def parse_json_object(text: str) -> Dict[str, Any]:
    s = strip_markdown_fence(text or "")
    if not s:
        raise ValueError("模型输出为空")
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    pos = 0
    while pos < len(s):
        i = s.find("{", pos)
        if i < 0:
            break
        try:
            obj, end = dec.raw_decode(s, i)
        except json.JSONDecodeError:
            pos = i + 1
            continue
        if isinstance(obj, dict):
            return obj
        pos = end if end > pos else i + 1
    raise ValueError(f"未找到合法 JSON 对象: {(text or '')[:200]}")


def _phase_label(label: str) -> str:
    return LABEL_PHASE.get(label, label)


def _rule_snippet(text: str, *, limit: int = 120) -> str:
    s = " ".join(str(text or "").split())
    if len(s) <= limit:
        return s
    return f"{s[: limit - 3]}..."


def chat_json(
    system_prompt: str,
    user_prompt: str,
    *,
    config: LlmConfig | None = None,
    label: str = "chat",
    source_text: str = "",
) -> Dict[str, Any]:
    cfg = config or load_llm_config()
    if not cfg.enabled:
        msg = (
            f"未配置规则解析 LLM API Token：请在 {DEFAULT_NL_RULE_LLM_CONFIG_PATH} 的 "
            "llm.api_token 中设置（与标注 VLM 配置已分离）"
        )
        logger.warning(
            "nl_rule_parse LLM 未配置 label=%s phase=%s",
            label,
            _phase_label(label),
        )
        raise RuntimeError(msg)

    url = f"{cfg.api_base_url}/chat/completions"
    payload: Dict[str, Any] = {
        "model": cfg.model_name,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": 4096,
        "stream": False,
        "response_format": {"type": "json_object"},
    }
    payload.update(cfg.thinking_request_fields())
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    token = cfg.pick_token()
    headers = {
        "Content-Type": "application/json",
        "Authorization": token if token.startswith("Bearer ") else f"Bearer {token}",
    }

    def _log_llm_output(parsed: Dict[str, Any]) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rule_text = (source_text or "").strip() or "—"
        tag = f"[nl_rule_parse:{label}]"
        print(f"{tag} 时间: {now}", flush=True)
        print(f"{tag} 阶段: {_phase_label(label)}", flush=True)
        print(
            f"{tag} 思考模式: enable_thinking={payload.get('enable_thinking', '(未传)')}",
            flush=True,
        )
        print(f"{tag} 规则: {rule_text}", flush=True)
        print(json.dumps(parsed, ensure_ascii=False, indent=2), flush=True)
        logger.info(
            "nl_rule_parse LLM 成功 label=%s phase=%s model=%s timeout_sec=%s rule_snippet=%s",
            label,
            _phase_label(label),
            cfg.model_name,
            cfg.timeout_sec,
            _rule_snippet(source_text),
        )

    def _log_llm_failure(kind: str, detail: str) -> None:
        logger.warning(
            "nl_rule_parse LLM 失败 kind=%s label=%s phase=%s model=%s url=%s timeout_sec=%s rule_snippet=%s detail=%s",
            kind,
            label,
            _phase_label(label),
            cfg.model_name,
            url,
            cfg.timeout_sec,
            _rule_snippet(source_text),
            detail,
        )

    def _post(data: bytes) -> Dict[str, Any]:
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=cfg.timeout_sec) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        content = (raw.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        parsed = parse_json_object(content)
        _log_llm_output(parsed)
        return parsed

    try:
        return _post(body)
    except urllib.error.HTTPError as e:
        body_snip = e.read().decode("utf-8", errors="replace")[:300]
        if e.code not in (400, 422):
            _log_llm_failure("http", f"HTTP {e.code}: {body_snip}")
            raise RuntimeError(f"LLM 请求失败 HTTP {e.code}: {body_snip}") from e
        payload.pop("response_format", None)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            return _post(body)
        except urllib.error.HTTPError as e2:
            body_snip2 = e2.read().decode("utf-8", errors="replace")[:300]
            _log_llm_failure("http_retry", f"HTTP {e2.code}: {body_snip2}")
            raise RuntimeError(f"LLM 请求失败 HTTP {e2.code}: {body_snip2}") from e2
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        kind = "timeout" if isinstance(reason, socket.timeout) else "network"
        _log_llm_failure(kind, str(reason))
        raise
    except ValueError as e:
        _log_llm_failure("bad_json", str(e))
        raise

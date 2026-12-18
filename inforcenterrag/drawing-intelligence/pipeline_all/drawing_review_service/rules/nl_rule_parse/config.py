# -*- coding: utf-8 -*-
"""自然语言规则解析 — LLM 连接配置（优先复用 DI shared.yaml）。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import List

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

_SERVICE_ROOT = Path(__file__).resolve().parents[2]  # drawing_review_service
_PIPELINE_ALL = _SERVICE_ROOT.parent
DEFAULT_NL_RULE_LLM_CONFIG_PATH = _PIPELINE_ALL / "config" / "shared.yaml"
NL_RULE_LLM_CONFIG_ENV = "NL_RULE_LLM_CONFIG"

_token_rr_index = 0


@dataclass(frozen=True)
class LlmConfig:
    api_base_url: str
    api_tokens: List[str]
    model_name: str
    timeout_sec: int = 120
    enable_thinking: bool = False
    send_thinking_flags: bool = False
    config_path: str = ""

    def thinking_request_fields(self) -> dict:
        """返回请求体中的 Qwen 思考链控制字段。

        enable_thinking=False 时**始终**显式传 false：AutoDL 等公有云网关若省略字段，
        模型会默认开启思考链（显著拖慢 JSON 预检/解析）。
        enable_thinking=True 时仅在 send_thinking_flags 为真时携带（部分严格 OpenAI 兼容端点会拒未知键）。
        """
        if not self.enable_thinking:
            return {
                "chat_template_kwargs": {"enable_thinking": False},
                "enable_thinking": False,
            }
        if not self.send_thinking_flags:
            return {}
        return {
            "chat_template_kwargs": {"enable_thinking": True},
            "enable_thinking": True,
        }

    @property
    def enabled(self) -> bool:
        return bool(self.api_base_url and self.api_tokens and self.model_name)

    def pick_token(self) -> str:
        """轮询选取 API Token（支持多 key）。"""
        global _token_rr_index
        if not self.api_tokens:
            return ""
        token = self.api_tokens[_token_rr_index % len(self.api_tokens)]
        _token_rr_index += 1
        return token


def resolve_nl_rule_llm_config_path(config_path: Path | str | None = None) -> Path:
    """解析规则解析 LLM 配置文件路径（参数 > 环境变量 > shared.local > shared）。"""
    if config_path:
        return Path(config_path).expanduser().resolve()
    env_path = os.environ.get(NL_RULE_LLM_CONFIG_ENV, "").strip()
    if env_path:
        return Path(env_path).expanduser().resolve()
    local = _PIPELINE_ALL / "config" / "shared.local.yaml"
    if local.is_file():
        return local.resolve()
    return DEFAULT_NL_RULE_LLM_CONFIG_PATH.resolve()


def _parse_api_tokens(section: dict) -> List[str]:
    raw = section.get("api_tokens")
    if raw is None:
        raw = section.get("api_token")
    if isinstance(raw, list):
        out: List[str] = []
        for item in raw:
            if isinstance(item, dict):
                tok = str(item.get("token") or "").strip()
            else:
                tok = str(item or "").strip()
            if tok:
                # DI shared 里常不带 Bearer；OpenAI 兼容头再拼
                out.append(tok)
        return out
    if isinstance(raw, str) and raw.strip():
        return [raw.strip()]
    return []


def _load_yaml_merged(path: Path) -> dict:
    """加载 LLM 配置：与 gateway 一致处理 ``_include``（含 providers/*.yaml）。

    旧实现只做浅合并，会丢掉 shared.local 里的 ``_include: providers/autodl.yaml``，
    导致 api_base 仍是华天、Token 却是 AutoDL → HTTP 401「无效的令牌」。
    """
    if yaml is None:
        raise RuntimeError("PyYAML 未安装，无法加载 LLM 配置")
    if not path.is_file():
        raise FileNotFoundError(f"未找到规则解析 LLM 配置文件: {path}")

    try:
        from drawing_review_service.config.yaml_loader import deep_merge, load_yaml_with_includes

        # shared.local：先 shared.yaml，再 local（及其 provider include）
        if path.name == "shared.local.yaml":
            base: dict = {}
            if DEFAULT_NL_RULE_LLM_CONFIG_PATH.is_file():
                base = load_yaml_with_includes(DEFAULT_NL_RULE_LLM_CONFIG_PATH)
            local = load_yaml_with_includes(path)
            return deep_merge(base, local) if isinstance(base, dict) else local
        return load_yaml_with_includes(path)
    except Exception:
        # 无 yaml_loader 时回退浅合并（兼容极简环境）
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if path.name == "shared.local.yaml" and DEFAULT_NL_RULE_LLM_CONFIG_PATH.is_file():
            with open(DEFAULT_NL_RULE_LLM_CONFIG_PATH, encoding="utf-8") as f:
                base_data = yaml.safe_load(f) or {}
            merged = dict(base_data)
            for k, v in (data or {}).items():
                if k == "_include":
                    continue
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k] = {**merged[k], **v}
                else:
                    merged[k] = v
            return merged
        return data if isinstance(data, dict) else {}


def load_llm_config(config_path: Path | str | None = None) -> LlmConfig:
    """从 DI shared.yaml / shared.local.yaml 加载规则解析 LLM 连接参数。"""
    path = resolve_nl_rule_llm_config_path(config_path)
    data = _load_yaml_merged(path)

    llm = data.get("nl_rule_parse") or data.get("llm") or {}

    base = str(
        os.environ.get("LLM_API_BASE_URL")
        or llm.get("api_base_url")
        or "http://ai.hoteamsoft.com:8801/v1"
    ).rstrip("/")
    model = str(
        os.environ.get("LLM_MODEL_NAME") or llm.get("model_name") or "Qwen3.6-35B-A3B"
    ).strip()
    tokens = _parse_api_tokens(llm)
    # 环境变量可注入单 key
    env_tok = os.environ.get("LLM_API_TOKEN") or os.environ.get("LLM_API_TOKENS") or ""
    if env_tok.strip() and not tokens:
        tokens = [t.strip() for t in env_tok.split(",") if t.strip()]
    timeout = int(llm.get("timeout_sec") or 120)
    openai_compat = llm.get("openai_compat") or {}
    # enable_thinking：业务开关，是否开启思考；默认关（JSON 解析/预检不宜开思考）
    enable_thinking = bool(llm.get("enable_thinking", False))
    # send_thinking_flags：是否在 HTTP 请求体携带 Qwen 扩展字段（与是否思考无关）
    send_thinking_flags = bool(
        openai_compat.get("send_thinking_flags", llm.get("send_thinking_flags", False))
    )

    return LlmConfig(
        api_base_url=base,
        api_tokens=tokens,
        model_name=model,
        timeout_sec=timeout,
        enable_thinking=enable_thinking,
        send_thinking_flags=send_thinking_flags,
        config_path=str(path),
    )

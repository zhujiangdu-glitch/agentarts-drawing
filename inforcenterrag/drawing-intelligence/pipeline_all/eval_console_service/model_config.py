"""[SHARED-DATA] 量化控制台：读取当前生效 LLM/VLM，供 Run 页展示与报告落盘。

产品约定：开发者在 shared.local.yaml 选择 providers/* 预设并填 Token，**重启服务**后全局生效；
本模块不负责前端热切换。创建 Run 时用 for_manifest() 快照写入 manifest / 报告。

- providers/*.yaml：hoteamsoft / autodl / seetacloud 三套固化预设
- shared.local.yaml：仅当前生效的 ``_include`` + ``llm`` + ``vlm``
  （llm=文本审核；vlm=解析/打标/视觉审核，可拆开模型）
- provider_secrets.local.yaml（可选）：跨平台 Token 仓库，运行时不读
- snapshot_effective()：当前合并配置（Token 脱敏）
- apply_provider / probe_*：保留作运维脚本能力，控制台 UI 第一期不用
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import yaml
except ImportError as e:
    raise ImportError("请安装 PyYAML: pip install pyyaml") from e

import requests

from drawing_review_service.config.loader import load_config

_PIPELINE_ALL = Path(__file__).resolve().parents[1]
_CONFIG_DIR = _PIPELINE_ALL / "config"
_PROVIDERS_DIR = _CONFIG_DIR / "providers"
_LOCAL_PATH = _CONFIG_DIR / "shared.local.yaml"
_SECRETS_PATH = _CONFIG_DIR / "provider_secrets.local.yaml"

_PROVIDER_LABELS = {
    "hoteamsoft": "内网 Hoteamsoft",
    "autodl": "AutoDL 公有云",
    "seetacloud": "SeetaCloud / 私域 vLLM",
}

_PROVIDER_ORDER = ("hoteamsoft", "autodl", "seetacloud")


def config_dir() -> Path:
    return _CONFIG_DIR


def local_path() -> Path:
    return _LOCAL_PATH


def _is_placeholder_token(token: str) -> bool:
    t = (token or "").strip()
    if not t:
        return False
    # 去掉 Bearer 前缀再判断
    if t.lower().startswith("bearer "):
        t = t[7:].strip()
    return t.upper() in ("EMPTY", "NONE", "NA", "-")


def _mask_token(token: str) -> str:
    t = (token or "").strip()
    if not t:
        return ""
    if _is_placeholder_token(t):
        return "EMPTY"
    if len(t) <= 8:
        return "***"
    return f"{t[:4]}…{t[-4:]}"


def _token_stats(tokens: List[str]) -> Dict[str, Any]:
    cleaned = [str(t).strip() for t in (tokens or []) if str(t).strip()]
    n = len(cleaned)
    placeholder = bool(cleaned) and all(_is_placeholder_token(t) for t in cleaned)
    return {
        "token_configured": n > 0,
        "token_count": n,
        "token_preview": _mask_token(cleaned[0]) if n else "",
        "token_placeholder": placeholder,
    }


def _read_yaml(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def _retry_summary(block: Dict[str, Any]) -> Dict[str, Any]:
    r = block.get("retry") if isinstance(block.get("retry"), dict) else {}
    oc = block.get("openai_compat") if isinstance(block.get("openai_compat"), dict) else {}
    return {
        "max_attempts": r.get("max_attempts"),
        "interval_sec": r.get("interval_sec"),
        "exponential_backoff": r.get("exponential_backoff"),
        "rotate_token_on_retry": r.get("rotate_token_on_retry"),
        "send_thinking_flags": oc.get("send_thinking_flags"),
        "timeout_sec": block.get("timeout_sec"),
    }


def list_providers() -> List[Dict[str, Any]]:
    """扫描 config/providers/*.yaml，返回可选预设（含重试/thinking 摘要）。"""
    by_id: Dict[str, Dict[str, Any]] = {}
    if not _PROVIDERS_DIR.is_dir():
        return []
    for p in _PROVIDERS_DIR.glob("*.yaml"):
        pid = p.stem
        raw = _read_yaml(p)
        llm = raw.get("llm") or {}
        vlm = raw.get("vlm") or {}
        by_id[pid] = {
            "id": pid,
            "label": _PROVIDER_LABELS.get(pid, pid),
            "file": f"providers/{pid}.yaml",
            "llm": {
                "provider": llm.get("provider") or pid,
                "model_name": llm.get("model_name") or "",
                "api_base_url": llm.get("api_base_url") or "",
                **_retry_summary(llm if isinstance(llm, dict) else {}),
            },
            "vlm": {
                "provider": vlm.get("provider") or pid,
                "model_name": vlm.get("model_name") or "",
                "api_base_url": vlm.get("api_base_url") or "",
                **_retry_summary(vlm if isinstance(vlm, dict) else {}),
            },
        }
    ordered = [by_id[k] for k in _PROVIDER_ORDER if k in by_id]
    for k, v in sorted(by_id.items()):
        if k not in _PROVIDER_ORDER:
            ordered.append(v)
    return ordered


def detect_provider_id(local: Optional[Dict[str, Any]] = None) -> str:
    """从 shared.local 的 _include 推断当前预设；否则用生效配置的 provider。"""
    data = local if local is not None else _read_yaml(_LOCAL_PATH)
    includes = data.get("_include") or []
    if isinstance(includes, str):
        includes = [includes]
    for inc in includes:
        s = str(inc).replace("\\", "/")
        m = re.search(r"providers/([A-Za-z0-9_-]+)\.ya?ml$", s)
        if m:
            return m.group(1)
    try:
        cfg = load_config()
        return str(cfg.vlm_provider or cfg.llm_provider or "")
    except Exception:  # noqa: BLE001
        return ""


def _secrets_meta(secrets: Dict[str, Any]) -> Dict[str, Any]:
    """各平台 Token 是否已存（不回显明文）。"""
    out: Dict[str, Any] = {}
    for pid, raw in (secrets or {}).items():
        if not isinstance(raw, dict):
            continue
        tokens = raw.get("llm_api_tokens") or []
        entries = _normalize_token_entries(tokens)
        n = len(entries)
        vlm_tok = str(raw.get("vlm_api_token") or "").strip()
        llm_placeholder = bool(entries) and all(_is_placeholder_token(e["token"]) for e in entries)
        out[str(pid)] = {
            "llm_token_count": n,
            "vlm_token_configured": bool(vlm_tok),
            "llm_token_placeholder": llm_placeholder,
            "vlm_token_placeholder": _is_placeholder_token(vlm_tok) if vlm_tok else False,
            "llm_model_name": str(raw.get("llm_model_name") or ""),
            "vlm_model_name": str(raw.get("vlm_model_name") or ""),
            "llm_token_preview": _mask_token(entries[0]["token"]) if n else "",
            "vlm_token_preview": _mask_token(vlm_tok) if vlm_tok else "",
            "needs_real_token": str(pid) not in ("seetacloud",),
        }
    return out


def _retry_payload(retry: Any) -> Dict[str, Any]:
    return {
        "max_attempts": int(getattr(retry, "max_attempts", 0) or 0),
        "interval_sec": float(getattr(retry, "interval_sec", 0) or 0),
        "max_interval_sec": float(getattr(retry, "max_interval_sec", 0) or 0),
        "exponential_backoff": bool(getattr(retry, "exponential_backoff", False)),
        "rotate_token_on_retry": bool(getattr(retry, "rotate_token_on_retry", False)),
    }


def _load_provider_secrets() -> Dict[str, Any]:
    """跨平台 Token 仓库：优先独立文件，兼容旧版写在 shared.local 内的 provider_secrets。"""
    data = _read_yaml(_SECRETS_PATH)
    if data:
        nested = data.get("provider_secrets")
        if isinstance(nested, dict) and nested:
            return {str(k): dict(v) for k, v in nested.items() if isinstance(v, dict)}
        return {
            str(k): dict(v)
            for k, v in data.items()
            if isinstance(v, dict) and k != "provider_secrets"
        }
    local = _read_yaml(_LOCAL_PATH)
    raw = local.get("provider_secrets")
    if isinstance(raw, dict):
        return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}
    return {}


def _write_provider_secrets(secrets: Dict[str, Any]) -> None:
    header = (
        "# 可选：各平台 Token 仓库（gitignore）。运行时服务不读本文件。\n"
        "# 日常请只改 shared.local.yaml 顶层的 llm / vlm。\n"
    )
    body = yaml.safe_dump(secrets, allow_unicode=True, sort_keys=False, default_flow_style=False)
    _SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    _SECRETS_PATH.write_text(header + body, encoding="utf-8")


def snapshot_effective() -> Dict[str, Any]:
    """合并后的当前生效 LLM/VLM（供 UI 与 Run manifest）。"""
    cfg = load_config()
    local = _read_yaml(_LOCAL_PATH)
    provider_id = detect_provider_id(local)
    secrets = _load_provider_secrets()
    llm_tok = _token_stats(list(cfg.llm_api_tokens or []))
    vlm_tok = _token_stats(list(cfg.vlm_api_tokens or []))
    llm_retry = _retry_payload(cfg.llm_retry)
    vlm_retry = _retry_payload(cfg.vlm_retry)
    return {
        "provider_id": provider_id,
        "local_path": str(_LOCAL_PATH),
        "local_exists": _LOCAL_PATH.is_file(),
        "secrets_path": str(_SECRETS_PATH),
        "secrets_meta": _secrets_meta(secrets),
        "roles": {
            "llm": "文本审核（纯语义）",
            "vlm": "文本解析/打标/视觉审核（多模态）",
        },
        "llm": {
            "provider": cfg.llm_provider,
            "model_name": cfg.llm_model_name,
            "api_base_url": cfg.llm_api_base_url,
            "timeout_sec": cfg.llm_timeout_sec,
            "send_thinking_flags": bool(cfg.llm_openai_compat.send_thinking_flags),
            "retry": llm_retry,
            "retry_max_attempts": llm_retry["max_attempts"],
            "retry_interval_sec": llm_retry["interval_sec"],
            "role": "文本审核",
            **llm_tok,
        },
        "vlm": {
            "provider": cfg.vlm_provider,
            "model_name": cfg.vlm_model_name,
            "api_base_url": cfg.vlm_api_base_url,
            "timeout_sec": cfg.vlm_timeout_sec,
            "send_thinking_flags": bool(cfg.vlm_openai_compat.send_thinking_flags),
            "retry": vlm_retry,
            "retry_max_attempts": vlm_retry["max_attempts"],
            "retry_interval_sec": vlm_retry["interval_sec"],
            "role": "解析/打标",
            **vlm_tok,
        },
        "note": (
            "请在 shared.local.yaml 配置 _include + llm（审核）+ vlm（解析）；"
            "二者 model_name 可不同。改后重启服务。控制台只读展示。"
        ),
    }


def for_manifest() -> Dict[str, Any]:
    """写入 Run manifest / 报告的精简快照（无 Token）。"""
    snap = snapshot_effective()
    llm = snap.get("llm") or {}
    vlm = snap.get("vlm") or {}

    def _side(block: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "provider": block.get("provider") or "",
            "model_name": block.get("model_name") or "",
            "api_base_url": block.get("api_base_url") or "",
            "timeout_sec": block.get("timeout_sec"),
            "send_thinking_flags": bool(block.get("send_thinking_flags")),
        }

    return {
        "provider_id": snap.get("provider_id") or "",
        "llm": _side(llm if isinstance(llm, dict) else {}),
        "vlm": _side(vlm if isinstance(vlm, dict) else {}),
    }


def parse_token_lines(text: str) -> List[Dict[str, str]]:
    """解析多行 Token：每行 ``token`` 或 ``id|token``。"""
    entries: List[Dict[str, str]] = []
    for i, line in enumerate((text or "").splitlines(), start=1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if "|" in s:
            tid, tok = s.split("|", 1)
            tid, tok = tid.strip(), tok.strip()
        else:
            tid, tok = f"key-{i}", s
        if tok:
            entries.append({"id": tid or f"key-{i}", "token": tok})
    return entries


def _normalize_token_entries(raw: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    for i, item in enumerate(raw, start=1):
        if isinstance(item, str) and item.strip():
            out.append({"id": f"key-{i}", "token": item.strip()})
        elif isinstance(item, dict):
            tok = str(item.get("token") or "").strip()
            if not tok:
                continue
            tid = str(item.get("id") or f"key-{i}").strip() or f"key-{i}"
            out.append({"id": tid, "token": tok})
    return out


def apply_provider(
    provider_id: str,
    *,
    llm_model_name: str = "",
    vlm_model_name: str = "",
    llm_api_token: str = "",
    vlm_api_token: str = "",
    llm_api_tokens_text: str = "",
) -> Dict[str, Any]:
    """写入生效配置到 shared.local；跨平台 Token 仓库写入 provider_secrets.local.yaml。

    shared.local 只保留当前 ``_include`` + ``llm`` + ``vlm``，避免与库存密钥混在一起。
    llm / vlm 的 model_name 可分别指定（审核与解析拆开）。
    """
    pid = (provider_id or "").strip()
    preset = _PROVIDERS_DIR / f"{pid}.yaml"
    if not preset.is_file():
        raise ValueError(f"未知提供商预设: {pid}")

    existing = _read_yaml(_LOCAL_PATH)
    secrets = _load_provider_secrets()
    entry: Dict[str, Any] = dict(secrets.get(pid) or {})

    # 多行 Token 池优先；否则单行 llm_api_token；再否则保留分仓原值
    lines = (llm_api_tokens_text or "").strip()
    if lines:
        entry["llm_api_tokens"] = parse_token_lines(lines)
    else:
        single = (llm_api_token or "").strip()
        if single:
            entry["llm_api_tokens"] = [{"id": f"{pid}-1", "token": single}]
        elif not entry.get("llm_api_tokens"):
            old_llm = existing.get("llm") if isinstance(existing.get("llm"), dict) else {}
            migrated = _normalize_token_entries(old_llm.get("api_tokens"))
            if migrated:
                entry["llm_api_tokens"] = migrated
            elif pid == "seetacloud":
                entry["llm_api_tokens"] = [{"id": f"{pid}-1", "token": "EMPTY"}]

    new_vlm = (vlm_api_token or "").strip()
    if new_vlm:
        entry["vlm_api_token"] = new_vlm
    elif "vlm_api_token" not in entry or entry.get("vlm_api_token") in (None, ""):
        old_vlm = existing.get("vlm") if isinstance(existing.get("vlm"), dict) else {}
        if old_vlm.get("api_token") not in (None, ""):
            entry["vlm_api_token"] = old_vlm["api_token"]
        elif pid == "seetacloud":
            entry["vlm_api_token"] = "EMPTY"

    # 允许只改一侧模型名；另一侧保留仓库/当前生效值
    llm_model = (llm_model_name or "").strip()
    vlm_model = (vlm_model_name or "").strip()
    if llm_model:
        entry["llm_model_name"] = llm_model
    elif not str(entry.get("llm_model_name") or "").strip():
        old_llm = existing.get("llm") if isinstance(existing.get("llm"), dict) else {}
        if old_llm.get("model_name"):
            entry["llm_model_name"] = str(old_llm["model_name"]).strip()
    if vlm_model:
        entry["vlm_model_name"] = vlm_model
    elif not str(entry.get("vlm_model_name") or "").strip():
        old_vlm = existing.get("vlm") if isinstance(existing.get("vlm"), dict) else {}
        if old_vlm.get("model_name"):
            entry["vlm_model_name"] = str(old_vlm["model_name"]).strip()

    secrets[pid] = entry
    _write_provider_secrets(secrets)

    llm_tokens = _normalize_token_entries(entry.get("llm_api_tokens"))
    vlm_tok = str(entry.get("vlm_api_token") or "").strip()
    if not vlm_tok and llm_tokens:
        vlm_tok = llm_tokens[0]["token"]

    llm_block: Dict[str, Any] = {}
    vlm_block: Dict[str, Any] = {}
    if llm_tokens:
        llm_block["api_tokens"] = llm_tokens
    act_llm_model = str(entry.get("llm_model_name") or "").strip()
    act_vlm_model = str(entry.get("vlm_model_name") or "").strip()
    if act_llm_model:
        llm_block["model_name"] = act_llm_model
    if vlm_tok:
        vlm_block["api_token"] = vlm_tok
    if act_vlm_model:
        vlm_block["model_name"] = act_vlm_model

    out: Dict[str, Any] = {"_include": [f"providers/{pid}.yaml"]}
    if llm_block:
        out["llm"] = llm_block
    if vlm_block:
        out["vlm"] = vlm_block

    header = (
        "# 本机生效配置（gitignore）。改后需重启相关服务。\n"
        f"# provider={pid}\n"
        "# llm=文本审核；vlm=解析/打标/视觉审核（model_name 可不同）\n"
        "# 跨平台 Token 仓库见 provider_secrets.local.yaml（运行时不读）\n"
    )
    body = yaml.safe_dump(out, allow_unicode=True, sort_keys=False, default_flow_style=False)
    _LOCAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    _LOCAL_PATH.write_text(header + body, encoding="utf-8")
    return snapshot_effective()


def _auth_header(token: str) -> Dict[str, str]:
    t = (token or "").strip()
    if not t:
        return {}
    if t.lower().startswith("bearer "):
        return {"Authorization": t}
    return {"Authorization": f"Bearer {t}"}


def _chat_completion(
    *,
    api_base_url: str,
    model: str,
    token: str,
    messages: List[Dict[str, Any]],
    timeout_sec: float,
    send_thinking_flags: bool,
) -> Tuple[bool, str, float, Dict[str, Any]]:
    """调用 OpenAI 兼容 chat/completions；返回 ok, text_or_err, latency_ms, meta。"""
    base = (api_base_url or "").rstrip("/")
    url = f"{base}/chat/completions"
    headers = {"Content-Type": "application/json", **_auth_header(token)}
    body: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_tokens": 256,
        "temperature": 0.1,
        "stream": False,
    }
    if send_thinking_flags:
        # 与内网 Qwen 网关约定对齐（公有云/seetacloud 预设为 false，不会带上）
        body["chat_template_kwargs"] = {"enable_thinking": False}
    t0 = time.perf_counter()
    try:
        r = requests.post(url, headers=headers, json=body, timeout=max(5.0, float(timeout_sec)))
        ms = (time.perf_counter() - t0) * 1000.0
        if r.status_code >= 400:
            return False, (r.text or r.reason)[:800], ms, {"status_code": r.status_code, "url": url}
        data = r.json() if r.content else {}
        choices = data.get("choices") or []
        content = ""
        if choices:
            msg = (choices[0] or {}).get("message") or {}
            content = str(msg.get("content") or "")
        return True, content, ms, {"status_code": r.status_code, "url": url, "usage": data.get("usage")}
    except Exception as exc:  # noqa: BLE001
        ms = (time.perf_counter() - t0) * 1000.0
        return False, str(exc), ms, {"url": url}


def probe_text(prompt: str = "") -> Dict[str, Any]:
    """用当前生效 LLM 做文本通路验证。"""
    cfg = load_config()
    text = (prompt or "").strip() or "请用一句话介绍你自己。"
    token = (cfg.llm_api_tokens or [""])[0]
    ok, content, ms, meta = _chat_completion(
        api_base_url=cfg.llm_api_base_url,
        model=cfg.llm_model_name,
        token=token,
        messages=[{"role": "user", "content": text}],
        timeout_sec=cfg.llm_timeout_sec,
        send_thinking_flags=bool(cfg.llm_openai_compat.send_thinking_flags),
    )
    return {
        "ok": ok,
        "kind": "text",
        "role": "llm",
        "provider": cfg.llm_provider,
        "model_name": cfg.llm_model_name,
        "api_base_url": cfg.llm_api_base_url,
        "prompt": text,
        "latency_ms": round(ms, 1),
        "response_preview": (content or "")[:1200],
        "error": "" if ok else content,
        "meta": meta,
    }


def probe_image(
    prompt: str = "",
    *,
    image_base64: str = "",
    image_mime: str = "image/png",
) -> Dict[str, Any]:
    """用当前生效 VLM 做识图通路验证。"""
    cfg = load_config()
    text = (prompt or "").strip() or "用一句话描述这张图里有什么。"
    b64 = (image_base64 or "").strip()
    if b64.startswith("data:"):
        # data:image/png;base64,xxxx
        try:
            header, b64 = b64.split(",", 1)
            if "image/" in header:
                image_mime = header.split(";")[0].split(":")[-1] or image_mime
        except ValueError:
            pass
    if not b64:
        # 1x1 PNG，仅测通协议
        b64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        image_mime = "image/png"
        text = (prompt or "").strip() or "这是一张测试图，请只回复：ok"
    token = (cfg.vlm_api_tokens or cfg.llm_api_tokens or [""])[0]
    content_parts: List[Dict[str, Any]] = [
        {"type": "image_url", "image_url": {"url": f"data:{image_mime};base64,{b64}"}},
        {"type": "text", "text": text},
    ]
    ok, content, ms, meta = _chat_completion(
        api_base_url=cfg.vlm_api_base_url,
        model=cfg.vlm_model_name,
        token=token,
        messages=[{"role": "user", "content": content_parts}],
        timeout_sec=cfg.vlm_timeout_sec,
        send_thinking_flags=bool(cfg.vlm_openai_compat.send_thinking_flags),
    )
    return {
        "ok": ok,
        "kind": "image",
        "role": "vlm",
        "provider": cfg.vlm_provider,
        "model_name": cfg.vlm_model_name,
        "api_base_url": cfg.vlm_api_base_url,
        "prompt": text,
        "used_placeholder_image": not bool((image_base64 or "").strip()),
        "latency_ms": round(ms, 1),
        "response_preview": (content or "")[:1200],
        "error": "" if ok else content,
        "meta": meta,
    }
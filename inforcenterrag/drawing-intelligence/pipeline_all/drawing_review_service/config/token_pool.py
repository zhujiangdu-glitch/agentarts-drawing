"""多 API Key 轮询选取（按时间戳均分），支持配置 id 便于日志追踪。"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable, List, Sequence


@dataclass(frozen=True)
class ApiTokenEntry:
    """单条 API Key：token_id 仅用于日志，勿写入产物 JSON。"""

    token_id: str
    token: str


def normalize_bearer_token(raw: str) -> str:
    t = (raw or "").strip()
    if not t:
        return ""
    return t if t.lower().startswith("bearer ") else f"Bearer {t}"


def parse_api_token_yaml_item(item: object, *, default_id: str) -> ApiTokenEntry | None:
    """解析 yaml 中单条 token：字符串或 {id, token}。"""
    if isinstance(item, dict):
        token_id = str(item.get("id") or default_id).strip() or default_id
        raw = str(item.get("token") or item.get("value") or "").strip()
    else:
        token_id = default_id
        raw = str(item or "").strip()
    token = normalize_bearer_token(raw)
    if not token:
        return None
    return ApiTokenEntry(token_id=token_id, token=token)


def parse_api_tokens_from_env(*env_keys: str) -> List[ApiTokenEntry]:
    """从环境变量读取多个 token（逗号/分号/换行分隔），自动编号 key-N。"""
    for key in env_keys:
        raw = (os.environ.get(key) or "").strip()
        if not raw:
            continue
        parts = [p.strip() for p in raw.replace(";", ",").replace("\n", ",").split(",") if p.strip()]
        entries: List[ApiTokenEntry] = []
        for i, part in enumerate(parts):
            token = normalize_bearer_token(part)
            if token:
                entries.append(ApiTokenEntry(token_id=f"key-{i + 1}", token=token))
        if entries:
            return entries
    return []


def merge_api_token_entries(
    *,
    env_keys: Sequence[str],
    yaml_tokens: Sequence[object] | None,
    single_yaml: str = "",
    single_env_keys: Sequence[str] = (),
) -> List[ApiTokenEntry]:
    """合并环境变量与配置文件中的 token，按 token 值去重并保持首次出现的 id。"""
    entries: List[ApiTokenEntry] = []
    seen: set[str] = set()

    def add(entry: ApiTokenEntry) -> None:
        if entry.token in seen:
            return
        seen.add(entry.token)
        entries.append(entry)

    for entry in parse_api_tokens_from_env(*env_keys):
        add(entry)

    yaml_idx = 0
    for item in yaml_tokens or []:
        yaml_idx += 1
        parsed = parse_api_token_yaml_item(item, default_id=f"key-{yaml_idx}")
        if parsed:
            add(parsed)

    if not entries:
        for key in single_env_keys:
            env = (os.environ.get(key) or "").strip()
            if env:
                add(ApiTokenEntry(token_id="key-1", token=normalize_bearer_token(env)))
                break

    if not entries and single_yaml:
        add(ApiTokenEntry(token_id="key-1", token=normalize_bearer_token(single_yaml)))

    return entries


def merge_api_tokens(
    *,
    env_keys: Sequence[str],
    yaml_tokens: Sequence[object] | None,
    single_yaml: str = "",
    single_env_keys: Sequence[str] = (),
) -> List[str]:
    """兼容旧接口：仅返回 Bearer token 字符串列表。"""
    return [e.token for e in merge_api_token_entries(
        env_keys=env_keys,
        yaml_tokens=yaml_tokens,
        single_yaml=single_yaml,
        single_env_keys=single_env_keys,
    )]


def token_values(entries: Sequence[ApiTokenEntry]) -> List[str]:
    return [e.token for e in entries]


def coalesce_token_entries(
    *,
    api_tokens: Sequence[str] | None = None,
    api_token_entries: Sequence[ApiTokenEntry] | None = None,
) -> List[ApiTokenEntry]:
    """客户端构造：优先显式 entries，否则由 token 列表自动生成 key-N。"""
    if api_token_entries:
        return list(api_token_entries)
    out: List[ApiTokenEntry] = []
    for i, raw in enumerate(api_tokens or []):
        token = normalize_bearer_token(str(raw))
        if token:
            out.append(ApiTokenEntry(token_id=f"key-{i + 1}", token=token))
    return out


def select_api_token_entry_by_time(
    entries: Sequence[ApiTokenEntry],
    *,
    offset: int = 0,
) -> ApiTokenEntry:
    """按当前秒级时间戳对 key 数量取模（用于并发请求间负载均衡）。"""
    if not entries:
        return ApiTokenEntry(token_id="", token="")
    if len(entries) == 1:
        return entries[0]
    idx = (int(time.time()) + int(offset)) % len(entries)
    return entries[idx]


def default_token_base_index(entries: Sequence[ApiTokenEntry]) -> int:
    """重试循环开始时固定起点，避免 sleep 期间 time 前进抵消 attempt 偏移。"""
    if not entries:
        return 0
    return int(time.time()) % len(entries)


def select_api_token_entry_for_attempt(
    entries: Sequence[ApiTokenEntry],
    attempt: int,
    *,
    rotate_on_retry: bool,
    base_idx: int | None = None,
) -> ApiTokenEntry:
    """同一 HTTP 重试链内选 key：rotate 时按 base_idx+attempt 轮换，否则按时间或固定 base。"""
    if not entries:
        return ApiTokenEntry(token_id="", token="")
    if len(entries) == 1:
        return entries[0]
    root = base_idx if base_idx is not None else int(time.time()) % len(entries)
    if rotate_on_retry:
        idx = (root + int(attempt)) % len(entries)
    else:
        idx = root if base_idx is not None else (int(time.time()) % len(entries))
    return entries[idx]


def select_api_token_by_time(tokens: Sequence[str], *, offset: int = 0) -> str:
    """兼容旧接口。"""
    entries = coalesce_token_entries(api_tokens=list(tokens))
    return select_api_token_entry_by_time(entries, offset=offset).token


def token_id_for_attempt(
    entries: Sequence[ApiTokenEntry],
    attempt: int,
    *,
    rotate_on_retry: bool,
    base_idx: int | None = None,
) -> str:
    return select_api_token_entry_for_attempt(
        entries,
        attempt,
        rotate_on_retry=rotate_on_retry,
        base_idx=base_idx,
    ).token_id


def lookup_token_id(entries: Sequence[ApiTokenEntry], token: str) -> str:
    """按 token 字符串反查配置 id；未命中时用末尾几位作匿名标记。"""
    norm = normalize_bearer_token(token)
    for entry in entries:
        if entry.token == norm:
            return entry.token_id
    if norm:
        return f"key(?{norm[-6:]})"
    return "unknown"


def pick_token_for_attempt(
    entries: Sequence[ApiTokenEntry],
    attempt: int,
    *,
    rotate_on_retry: bool,
    fallback_token: str = "",
    base_idx: int | None = None,
) -> ApiTokenEntry:
    """选取本次 HTTP 尝试使用的 token 条目。"""
    if entries:
        return select_api_token_entry_for_attempt(
            entries,
            attempt,
            rotate_on_retry=rotate_on_retry,
            base_idx=base_idx,
        )
    tok = normalize_bearer_token(fallback_token)
    if tok:
        return ApiTokenEntry(token_id=lookup_token_id([], tok), token=tok)
    return ApiTokenEntry(token_id="unknown", token="")


def make_token_id_logger(
    entries: Sequence[ApiTokenEntry],
    *,
    rotate_on_retry: bool,
    label: str = "LLM/VLM",
) -> Callable[[int], None]:
    """返回可在每次 HTTP 尝试前调用的日志函数（attempt 从 0 起）。"""
    import importlib

    stdlib_logging = importlib.import_module("logging")
    log = stdlib_logging.getLogger(__name__)

    def _log(attempt: int) -> None:
        tid = token_id_for_attempt(entries, attempt, rotate_on_retry=rotate_on_retry)
        if tid:
            log.info("%s 使用 api_key=%s（第 %d 次尝试）", label, tid, attempt + 1)

    return _log

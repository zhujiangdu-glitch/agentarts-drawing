"""跨主机 / 容器路径兼容（A→B 迁移、宿主机与 Docker 前缀差异）。

few-shot 示例图约定：相对 ``rules_dir`` 存储为
``_examples/{rule_id}/{kind}/{filename}``；读写时再解析为绝对路径。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

_DATA_MARKER = "drawing_review_service/data/"
_PIPE_MARKER = "pipeline_all/"
_EXAMPLES_PREFIX = "_examples/"
_RULES_EXAMPLES_PREFIX = "rules/_examples/"


def example_storage_relpath(rule_id: str, kind: str, filename: str) -> str:
    """生成落库用的 rules_dir 相对路径。"""
    name = Path(str(filename or "example.bin")).name or "example.bin"
    return f"{_EXAMPLES_PREFIX}{rule_id}/{kind}/{name}"


def extract_examples_relpath(raw: str) -> Optional[str]:
    """
    从绝对/相对路径中抽出 ``_examples/...`` 相对段。

    兼容历史绝对路径（含无权访问的旧主机前缀）。
    """
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip().replace("\\", "/")
    if not s:
        return None
    if s.startswith(_EXAMPLES_PREFIX):
        return s
    if s.startswith(_RULES_EXAMPLES_PREFIX):
        return _EXAMPLES_PREFIX + s[len(_RULES_EXAMPLES_PREFIX) :]
    marker = "/" + _EXAMPLES_PREFIX
    if marker in s:
        return _EXAMPLES_PREFIX + s.split(marker, 1)[1]
    if "/rules/_examples/" in s:
        return _EXAMPLES_PREFIX + s.split("/rules/_examples/", 1)[1]
    return None


def to_stored_example_path(raw: str, *, rules_dir: Path) -> Optional[str]:
    """将任意已知形式规范为 rules_dir 相对路径；无法规范则返回 None。"""
    rel = extract_examples_relpath(raw)
    if rel:
        return rel
    try:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            return None
        return str(p.resolve().relative_to(rules_dir.resolve())).replace("\\", "/")
    except (OSError, ValueError):
        return None


def resolve_example_img_path(
    raw: str,
    *,
    rules_dir: Path,
    data_dir: Optional[Path] = None,
    pipeline_root: Optional[Path] = None,
) -> Optional[str]:
    """
    解析示例图为可读绝对路径；不可读或不存在返回 None。

    优先用 ``_examples/...`` 相对段拼到当前 rules_dir，避免先 stat 无权旧绝对路径。
    """
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw:
        return None

    candidates: list[Path] = []
    rel = extract_examples_relpath(raw)
    if rel:
        candidates.append(Path(rules_dir) / rel)
        if data_dir is not None:
            candidates.append(Path(data_dir) / "rules" / rel)

    p = Path(raw).expanduser()
    if p.is_absolute():
        candidates.append(p)
    else:
        candidates.append(Path(rules_dir) / raw)
        if data_dir is not None:
            candidates.append(Path(data_dir) / raw)

    if data_dir is not None and pipeline_root is not None:
        remapped = remap_stored_path(raw, data_dir=data_dir, pipeline_root=pipeline_root)
        if remapped and remapped != raw:
            candidates.append(Path(remapped))

    seen: set[str] = set()
    for c in candidates:
        key = str(c)
        if key in seen:
            continue
        seen.add(key)
        try:
            rp = c.resolve()
            if rp.is_file():
                return str(rp)
        except OSError:
            continue
    return None


def _rel_after_data_marker(s: str) -> str | None:
    if _DATA_MARKER in s:
        return s.split(_DATA_MARKER, 1)[1]
    return None


def _rel_after_pipeline_marker(s: str) -> str | None:
    if _PIPE_MARKER not in s:
        return None
    idx = s.index(_PIPE_MARKER)
    return s[idx + len(_PIPE_MARKER) :]


def _candidate_paths(raw: str, *, data_dir: Path, pipeline_root: Path) -> list[Path]:
    candidates: list[Path] = []
    # 示例相对路径优先，避免先碰无权绝对路径
    ex_rel = extract_examples_relpath(raw)
    if ex_rel:
        candidates.append(data_dir / "rules" / ex_rel)
        candidates.append(pipeline_root / "drawing_review_service" / "data" / "rules" / ex_rel)

    expanded = Path(raw).expanduser()
    candidates.append(expanded)
    rel = _rel_after_data_marker(str(expanded))
    if rel:
        candidates.append(data_dir / rel)
    rel2 = _rel_after_pipeline_marker(str(expanded) if expanded.is_absolute() else raw)
    if not rel2:
        rel2 = _rel_after_pipeline_marker(raw)
    if rel2:
        candidates.append(pipeline_root / rel2)
    if not expanded.is_absolute() and raw.startswith(_EXAMPLES_PREFIX):
        candidates.append(data_dir / "rules" / raw)
    return candidates


def _looks_like_path_value(value: str) -> bool:
    """粗筛：整段必须像「单条路径」，避免把含路径片段的长 JSON/正文当路径。"""
    if not value or len(value) > 4096:
        return False
    s = value.strip()
    if not s or s[0] in "[{":
        return False
    if "\n" in s or s.count("/jobs/") > 1:
        return False
    return "/" in s or s.endswith(".pdf")


def remap_stored_path(raw: str, *, data_dir: Path, pipeline_root: Path) -> str:
    """将历史绝对路径 / 相对示例路径映射到当前环境的可读绝对路径。"""
    if not raw or not isinstance(raw, str):
        return raw
    if not _looks_like_path_value(raw) and not raw.strip().startswith(_EXAMPLES_PREFIX):
        return raw
    for c in _candidate_paths(raw, data_dir=data_dir, pipeline_root=pipeline_root):
        try:
            p = c.resolve()
        except OSError:
            continue
        try:
            if p.is_file() or p.is_dir():
                return str(p)
        except OSError:
            # 超长伪路径 / 无权路径：跳过该候选，勿拖垮整个 API
            continue
    rel = _rel_after_data_marker(raw)
    if rel:
        try:
            return str((data_dir / rel).resolve())
        except OSError:
            return str(data_dir / rel)
    ex_rel = extract_examples_relpath(raw)
    if ex_rel:
        try:
            return str((data_dir / "rules" / ex_rel).resolve())
        except OSError:
            return str(data_dir / "rules" / ex_rel)
    rel2 = _rel_after_pipeline_marker(raw)
    if rel2:
        try:
            return str((pipeline_root / rel2).resolve())
        except OSError:
            return str(pipeline_root / rel2)
    return raw


def resolve_serve_path(
    raw: str,
    *,
    data_dir: Path,
    pipeline_root: Path,
    allowed_roots: Iterable[Path],
) -> Path:
    """解析 /api/files 请求路径，文件须位于 allowed_roots 之下。"""
    roots = [r.resolve() for r in allowed_roots]
    seen: set[str] = set()
    for c in _candidate_paths(raw, data_dir=data_dir, pipeline_root=pipeline_root):
        key = str(c)
        if key in seen:
            continue
        seen.add(key)
        try:
            p = c.resolve()
        except OSError:
            continue
        try:
            if not p.is_file():
                continue
        except OSError:
            continue
        for root in roots:
            try:
                p.relative_to(root)
                return p
            except ValueError:
                continue
    raise FileNotFoundError(raw)


_PATH_KEY_HINTS = ("path", "_path", "_dir", "dir", "pdf")


def _should_normalize_path(key: str, value: str) -> bool:
    if not value or not isinstance(value, str):
        return False
    if value.strip().startswith(_EXAMPLES_PREFIX):
        return True
    if not _looks_like_path_value(value):
        return False
    if _DATA_MARKER in value:
        return True
    if _PIPE_MARKER in value and any(
        x in value for x in ("/jobs/", "/standards/", "/rules/", "/staging/", "/template_config/")
    ):
        return True
    k = key.lower()
    return any(k == h or k.endswith(h) for h in _PATH_KEY_HINTS) and ("/" in value or value.endswith(".pdf"))


def normalize_api_paths(obj: Any, *, data_dir: Path, pipeline_root: Path) -> Any:
    if isinstance(obj, Mapping):
        return {
            k: (
                remap_stored_path(v, data_dir=data_dir, pipeline_root=pipeline_root)
                if isinstance(v, str) and _should_normalize_path(str(k), v)
                else normalize_api_paths(v, data_dir=data_dir, pipeline_root=pipeline_root)
            )
            for k, v in obj.items()
        }
    if isinstance(obj, Sequence) and not isinstance(obj, (str, bytes)):
        return [normalize_api_paths(x, data_dir=data_dir, pipeline_root=pipeline_root) for x in obj]
    return obj


def migrate_rule_example_paths(rules_dir: Path) -> dict[str, int]:
    """
    将 rules_dir 下规则 JSON 中的 few-shot img_path 规范为相对路径。

    Returns
    -------
    dict
        scanned / updated_rules / updated_paths
    """
    import json

    scanned = 0
    updated_rules = 0
    updated_paths = 0
    rules_dir = Path(rules_dir)
    for p in sorted(rules_dir.glob("*.json")):
        if p.name.startswith("_"):
            continue
        scanned += 1
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        fs = data.get("few_shot_examples")
        if not isinstance(fs, dict):
            continue
        changed = False
        for _kind, items in fs.items():
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                raw = item.get("img_path")
                if not isinstance(raw, str) or not raw.strip():
                    continue
                stored = to_stored_example_path(raw, rules_dir=rules_dir)
                if stored and stored != raw:
                    item["img_path"] = stored
                    changed = True
                    updated_paths += 1
        if changed:
            p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            updated_rules += 1
    return {"scanned": scanned, "updated_rules": updated_rules, "updated_paths": updated_paths}

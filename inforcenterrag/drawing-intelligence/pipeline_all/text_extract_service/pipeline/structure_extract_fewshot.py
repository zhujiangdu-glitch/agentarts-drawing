"""Stage4b 结构化抽取视觉 few-shot：按业务标签组合精确附带区域提示图。

与打标 few-shot 共用 ``assets/table_tag_fewshot`` 子目录切图。
按 crop 的业务标签组合选 **一张** 最匹配的说明图（禁止抄示例图文字）。
"""

from __future__ import annotations

import base64
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

TAG_TITLE = "title_block"
TAG_BOM = "bom"
TAG_BOM_BODY_ONLY = "bom_body_only"
TAG_REVISIONS = "revisions"
TAG_REVISIONS_HEADER_ONLY = "revisions_header_only"  # 历史细标，读时并入 revisions
TAG_ADDITIONAL = "additional_block"

_LOCK = threading.Lock()
# cache_key -> (uris, captions)
_CACHE: Dict[str, Tuple[List[str], List[Dict[str, Any]]]] = {}

_CAPTION_BY_DIR: Dict[str, str] = {
    "01_title_rev_header": "标题栏 + 变更栏表头粘连样貌（空变更也算变更区）。",
    "02_title_rev_bom": "标题栏 + 变更栏表头 + 上方明细主列粘连样貌。",
    "04_bom_body_only": "明细续列（无表头、仅表体）样貌。",
    "06_title_revisions_data": "标题栏 + 有数据变更栏样貌。",
    "07_additional_block": "附加栏竖条（档案号/签署等）样貌。",
}


@dataclass(frozen=True)
class ExtractFewshotShot:
    path: Path
    role: str
    caption: str
    tags: Tuple[str, ...] = ()
    subdir: str = ""


def structure_extract_fewshot_enabled() -> bool:
    flag = os.environ.get("STRUCTURE_EXTRACT_FEWSHOT", "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    if flag in ("1", "true", "yes", "on"):
        return True
    return False


def resolve_structure_extract_fewshot_root() -> Path:
    raw = (os.environ.get("STRUCTURE_EXTRACT_FEWSHOT_ROOT") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    from text_extract_service.pipeline.table_tag_fewshot import resolve_fewshot_root

    return resolve_fewshot_root()


def _file_to_data_uri(path: Path) -> str:
    data = path.read_bytes()
    b64 = base64.b64encode(data).decode("utf-8")
    suffix = path.suffix.lower()
    mime = "image/jpeg" if suffix in (".jpg", ".jpeg") else "image/png"
    return f"data:{mime};base64,{b64}"


def _shot_from_subdir(root: Path, subdir: str) -> Optional[ExtractFewshotShot]:
    d = root / subdir
    if not d.is_dir():
        return None
    crop_names = ["image.png", "image1.png", "image_2.png", "image_1.png"]
    meta_tags: Tuple[str, ...] = ()
    meta_path = d / "meta.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if str(meta.get("status") or "").lower() == "skipped":
                return None
            if meta.get("in_shot_set") is False:
                return None
            if isinstance(meta.get("tags"), list) and meta["tags"]:
                meta_tags = tuple(str(t) for t in meta["tags"])
            files = meta.get("crop_files") or []
            if isinstance(files, list) and files:
                crop_names = [str(x) for x in files]
        except Exception:
            pass
    for name in crop_names:
        p = d / name
        if p.is_file():
            cap = _CAPTION_BY_DIR.get(subdir) or f"区域提示图（{subdir}）。"
            return ExtractFewshotShot(
                path=p,
                role="region_tip",
                caption=f"【示例·非本图·区域提示】{cap}仅参考版式与字段布局，禁止抄写其上文字。",
                tags=meta_tags,
                subdir=subdir,
            )
    return None


def _has_revisions(tag_set: set[str]) -> bool:
    """含 revisions 或历史 revisions_header_only（读路径 normalize 前）。"""
    return TAG_REVISIONS in tag_set or TAG_REVISIONS_HEADER_ONLY in tag_set


def _select_shot_dirs_for_tags(tags: Sequence[str], *, max_shots: int = 1) -> List[str]:
    """按业务标签组合精确映射说明图目录（优先一张）。

    组合规则（与 table_tag_fewshot 资产对齐）：
    - 标题栏 + 变更栏（含空表头）+ 明细栏 → ``02_title_rev_bom``
    - 标题栏 + 变更栏（无明细）→ ``01_title_rev_header``
    - 仅变更栏 → ``01_title_rev_header``
    - 仅明细续列 → ``04_bom_body_only``
    - 附加栏 → ``07_additional_block``
    """
    tag_set = {str(t) for t in (tags or []) if t}
    if not tag_set:
        return []

    has_title = TAG_TITLE in tag_set
    has_bom = TAG_BOM in tag_set
    has_bom_body = TAG_BOM_BODY_ONLY in tag_set and not has_bom
    has_rev = _has_revisions(tag_set)
    has_add = TAG_ADDITIONAL in tag_set

    chosen: List[str] = []

    # 附加栏单独裁片
    if has_add and not (has_title or has_bom or has_bom_body or has_rev):
        chosen.append("07_additional_block")
    # 明细续列（无标题粘连）
    elif has_bom_body and not has_title:
        chosen.append("04_bom_body_only")
    # 标题 + 变更 + 明细
    elif has_title and has_bom and has_rev:
        chosen.append("02_title_rev_bom")
    # 标题 + 变更（无明细）
    elif has_title and has_rev and not has_bom:
        chosen.append("01_title_rev_header")
    # 标题 + 明细（缺变更标签时仍用 02，版式通常粘连变更表头）
    elif has_title and has_bom:
        chosen.append("02_title_rev_bom")
    elif has_title:
        chosen.append("01_title_rev_header")
    elif has_bom:
        chosen.append("02_title_rev_bom")
    elif has_bom_body:
        chosen.append("04_bom_body_only")
    elif has_rev:
        chosen.append("01_title_rev_header")
    elif has_add:
        chosen.append("07_additional_block")

    return chosen[: max(0, max_shots)]


def load_structure_extract_fewshot_for_tags(
    tags: Sequence[str],
    *,
    max_shots: int = 1,
    force_reload: bool = False,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """按 crop tags 返回 (data_uri 列表, caption 元信息)。未启用或无匹配图时返回空。"""
    if not structure_extract_fewshot_enabled():
        return [], []
    tag_key = ",".join(sorted({str(t) for t in (tags or []) if t}))
    cache_key = f"{tag_key}|{max_shots}"
    with _LOCK:
        if not force_reload and cache_key in _CACHE:
            return _CACHE[cache_key]
        root = resolve_structure_extract_fewshot_root()
        try:
            max_n = int(os.environ.get("STRUCTURE_EXTRACT_FEWSHOT_MAX") or max_shots)
        except (TypeError, ValueError):
            max_n = max_shots
        max_n = max(0, min(2, max_n))
        dirs = _select_shot_dirs_for_tags(tags, max_shots=max_n)
        uris: List[str] = []
        captions: List[Dict[str, Any]] = []
        for i, sub in enumerate(dirs, start=1):
            shot = _shot_from_subdir(root, sub)
            if not shot:
                continue
            try:
                uris.append(_file_to_data_uri(shot.path))
            except Exception:
                continue
            captions.append(
                {
                    "index": i,
                    "role": shot.role,
                    "path": str(shot.path),
                    "caption": shot.caption,
                    "tags": list(shot.tags),
                    "subdir": shot.subdir,
                }
            )
        _CACHE[cache_key] = (uris, captions)
        return _CACHE[cache_key]


def format_structure_extract_fewshot_prompt_block(captions: List[Dict[str, Any]]) -> str:
    if not captions:
        return ""
    lines = [
        "【视觉示例 — 仅参考，非待抽取图】",
        f"本请求中前 {len(captions)} 张图为区域提示样例；**最后一张**才是待结构化抽取的裁片。",
        "提示图只帮助对齐区域版式与字段布局语义；**禁止**把提示图上的文字/数字抄进输出。",
        "请只对最后一张按业务标签输出结构化 JSON。",
    ]
    for c in captions:
        lines.append(f"  - 第 {c.get('index')} 张：{c.get('caption')}")
    lines.append("")
    return "\n".join(lines)


def clear_structure_extract_fewshot_cache() -> None:
    with _LOCK:
        _CACHE.clear()

"""Table 打标视觉 few-shot（轻量）：title+变更表头正例 + 附加栏样例。

多图全量 shot 池实验延后；本模块只加载少量固定图，降低 VLM 压力。
"""

from __future__ import annotations

import base64
import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_LOCK = threading.Lock()
_CACHE: Optional[Tuple[List[str], List[Dict[str, Any]]]] = None  # (uris, captions)


@dataclass(frozen=True)
class FewshotShot:
    """单张示例图 + 文案说明（与多模态顺序一一对应）。"""

    path: Path
    role: str
    caption: str
    tags: Tuple[str, ...] = ()


def fewshot_enabled() -> bool:
    flag = os.environ.get("TABLE_TAG_FEWSHOT", "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    if flag in ("1", "true", "yes", "on"):
        return True
    # 未设 env 时默认关闭，由 yaml 注入后再开
    return False


def resolve_fewshot_root() -> Path:
    raw = (os.environ.get("TABLE_TAG_FEWSHOT_ROOT") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    # 正式落盘：text_extract_service/assets/table_tag_fewshot（纳入版本库）
    here = Path(__file__).resolve()
    assets = (here.parents[1] / "assets" / "table_tag_fewshot").resolve()
    if assets.is_dir():
        return assets
    # 兼容旧测试路径 drawing-intelligence/tmp/fewshot打标样例
    legacy = (here.parents[3] / "tmp" / "fewshot打标样例").resolve()
    return legacy


def _file_to_data_uri(path: Path) -> str:
    data = path.read_bytes()
    b64 = base64.b64encode(data).decode("utf-8")
    suffix = path.suffix.lower()
    mime = "image/jpeg" if suffix in (".jpg", ".jpeg") else "image/png"
    return f"data:{mime};base64,{b64}"


def _shots_from_dir(
    root: Path,
    subdir: str,
    *,
    role: str,
    default_tags: Tuple[str, ...],
    caption_prefix: str,
    max_crops: int = 2,
) -> List[FewshotShot]:
    d = root / subdir
    if not d.is_dir():
        return []
    meta_tags = default_tags
    crop_names = ["image.png", "image1.png", "image_2.png"]
    meta_path = d / "meta.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(meta.get("tags"), list) and meta["tags"]:
                meta_tags = tuple(str(t) for t in meta["tags"])
            files = meta.get("crop_files") or []
            if isinstance(files, list) and files:
                crop_names = [str(x) for x in files]
        except Exception:
            pass
    shots: List[FewshotShot] = []
    seen = set()
    for name in crop_names:
        if len(shots) >= max_crops:
            break
        p = d / name
        if not p.is_file() or str(p) in seen:
            continue
        seen.add(str(p))
        shots.append(
            FewshotShot(
                path=p,
                role=role,
                caption=f"{caption_prefix}期望 tags={list(meta_tags)}。",
                tags=meta_tags,
            )
        )
    return shots


def _light_shot_specs(root: Path) -> List[FewshotShot]:
    """轻量集：总览图例 + 两类易错正例（兼负向警示文案）。

    1) 根目录 image.png — 色框图例说明书
    2) 01_title_rev_header — 标题+变更必须同选（防漏 revisions）
    3) 04_bom_body_only — 明细续列（防误标 bom）
    """
    shots: List[FewshotShot] = []
    overview = root / "image.png"
    if overview.is_file():
        shots.append(
            FewshotShot(
                path=overview,
                role="overview_legend",
                caption=(
                    "【示例·非本图·标签图例总览】本图仅用色框示意各标签「长什么样」："
                    "标题栏 / 变更栏（含仅表头）/ 明细栏 / 明细续列等版式外观。"
                    "这是图例说明书，不是待判定裁片；组合须看待判裁片本身。"
                    "右下含图名图号+签署格的大块格网 = 标题栏（常再加变更仅表头），"
                    "**禁止**标 other。"
                    "只有裁片上方确有序号/名称/数量/材料明细表头才加 bom。"
                    "仅当小表主体是模数/齿数/节距等参数、且无图名图号签署栏时才标 other。"
                ),
                tags=(),
            )
        )
    # 负例对 (2)：标题+变更粘连 → 必须双标；禁止只标 title_block
    shots.extend(
        _shots_from_dir(
            root,
            "01_title_rev_header",
            role="pos_title_rev",
            default_tags=("title_block", "revisions"),
            caption_prefix=(
                "【正例·标题栏+变更栏】右下标题与变更表头粘连；"
                "空变更表头也必须标 revisions。"
                "**负向警示**：禁止只标 title_block 而漏 revisions；"
                "禁止把变更列表头写进标题栏字段。"
            ),
            max_crops=1,
        )
    )
    # 负例对 (1)：续列无表头 → bom_body_only；禁止标 bom
    shots.extend(
        _shots_from_dir(
            root,
            "04_bom_body_only",
            role="pos_bom_body_only",
            default_tags=("bom_body_only",),
            caption_prefix=(
                "【正例·明细续列】独立裁片、无表头、只有表体。"
                "**负向警示**：禁止标 bom（明细主列）；禁止标 other；"
                "与主列的区别是「有无序号/名称/数量/材料表头」。"
            ),
            max_crops=1,
        )
    )
    return shots


def load_table_tag_fewshot_images(
    *,
    force_reload: bool = False,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """返回 (data_uri 列表, caption 元信息列表)。未启用或无图时返回空。"""
    global _CACHE
    if not fewshot_enabled():
        return [], []
    with _LOCK:
        if _CACHE is not None and not force_reload:
            return _CACHE
        root = resolve_fewshot_root()
        mode = (os.environ.get("TABLE_TAG_FEWSHOT_MODE") or "light").strip().lower()
        if mode != "light":
            # 全量多图模式暂未实现，回退 light
            mode = "light"
        specs = _light_shot_specs(root) if mode == "light" else []
        uris: List[str] = []
        captions: List[Dict[str, Any]] = []
        for i, shot in enumerate(specs, start=1):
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
                }
            )
        _CACHE = (uris, captions)
        return _CACHE


def format_fewshot_prompt_block(captions: List[Dict[str, Any]]) -> str:
    if not captions:
        return ""
    lines = [
        "【视觉示例 — 仅参考，非待判图】",
        f"本请求中前 {len(captions)} 张图为固定图例；**最后一张**才是待判定的 table 裁片。",
        "图例只展示外观与易错对照；**禁止**把图例上的框组合原样套到待判图。",
        "请只对最后一张输出 tags，并仔细观察其粘连关系后再决定多标签组合。",
        "重点对照：① 标题+变更须同选 revisions；② 无表头续列标 bom_body_only 而非 bom。",
    ]
    for c in captions:
        lines.append(f"  - 第 {c.get('index')} 张：{c.get('caption')}")
    lines.append("")
    return "\n".join(lines)


def clear_fewshot_cache() -> None:
    global _CACHE
    with _LOCK:
        _CACHE = None

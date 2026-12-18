"""将多条正例/反例示例图按组合并为带标注的拼图，供 VLM few-shot 使用。"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

from drawing_review_service.models.schemas import FewShotExample
from drawing_review_service.path_compat import resolve_example_img_path

logger = logging.getLogger(__name__)

LabelPair = Tuple[str, str]


@dataclass(frozen=True)
class ExampleMergeConfig:
    enabled: bool = True
    group_size: int = 3
    min_count_to_merge: int = 2
    max_total: int = 8
    cell_height: int = 180
    label_height: int = 30
    padding: int = 10
    gap: int = 8


def _load_label_font(size: int = 18) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        p = Path(path)
        if not p.is_file():
            continue
        try:
            return ImageFont.truetype(str(p), size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def _fit_image(img: Image.Image, *, max_w: int, max_h: int) -> Image.Image:
    img = img.convert("RGB")
    w, h = img.size
    if w <= 0 or h <= 0:
        return Image.new("RGB", (max_w, max_h), (255, 255, 255))
    scale = min(max_w / w, max_h / h, 1.0)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    if (nw, nh) != (w, h):
        img = img.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (max_w, max_h), (255, 255, 255))
    ox, oy = (max_w - nw) // 2, (max_h - nh) // 2
    canvas.paste(img, (ox, oy))
    return canvas


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    box: Tuple[int, int, int, int],
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    fill: Tuple[int, int, int] = (30, 30, 30),
) -> None:
    x0, y0, x1, y1 = box
    try:
        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    except Exception:
        tw, th = draw.textsize(text, font=font)  # type: ignore[attr-defined]
    x = x0 + max(0, (x1 - x0 - tw) // 2)
    y = y0 + max(0, (y1 - y0 - th) // 2)
    draw.text((x, y), text, font=font, fill=fill)


def _render_merge_group(
    group: Sequence[Tuple[str, str, str]],
    *,
    cfg: ExampleMergeConfig,
) -> Image.Image:
    """group: [(path, label, description), ...]"""
    n = len(group)
    if n <= 0:
        raise ValueError("empty merge group")

    font = _load_label_font(18)
    cell_w = cfg.cell_height
    img_h = cfg.cell_height
    label_h = cfg.label_height
    row_w = n * cell_w + (n - 1) * cfg.gap + 2 * cfg.padding
    row_h = label_h + img_h + 2 * cfg.padding
    canvas = Image.new("RGB", (row_w, row_h), (248, 249, 252))
    draw = ImageDraw.Draw(canvas)

    for idx, (path, label, _desc) in enumerate(group):
        x0 = cfg.padding + idx * (cell_w + cfg.gap)
        label_box = (x0, cfg.padding, x0 + cell_w, cfg.padding + label_h)
        _draw_centered_text(draw, label, box=label_box, font=font, fill=(37, 99, 235))

        try:
            with Image.open(path) as raw:
                tile = _fit_image(raw, max_w=cell_w, max_h=img_h)
        except Exception as e:
            logger.warning("合并示例图读取失败 %s: %s", path, e)
            tile = Image.new("RGB", (cell_w, img_h), (230, 230, 230))
            tdraw = ImageDraw.Draw(tile)
            _draw_centered_text(tdraw, "?", box=(0, 0, cell_w, img_h), font=font)

        y_img = cfg.padding + label_h
        canvas.paste(tile, (x0, y_img))

        draw.rectangle(
            (x0, y_img, x0 + cell_w - 1, y_img + img_h - 1),
            outline=(200, 210, 225),
            width=1,
        )

    return canvas


def _group_signature(paths: Sequence[str], *, label_prefix: str, group_size: int) -> str:
    parts = [label_prefix, str(group_size)]
    for p in paths:
        path = Path(p)
        try:
            stat = path.stat()
            parts.append(f"{path.resolve()}:{stat.st_mtime_ns}:{stat.st_size}")
        except OSError:
            parts.append(str(path))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _resolve_example_file(
    img_path: str,
    *,
    rules_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    pipeline_root: Optional[Path] = None,
) -> Optional[str]:
    """解析示例图路径；不可读返回 None（吞掉 PermissionError）。"""
    raw = str(img_path or "").strip()
    if not raw:
        return None
    if rules_dir is not None:
        return resolve_example_img_path(
            raw,
            rules_dir=rules_dir,
            data_dir=data_dir,
            pipeline_root=pipeline_root,
        )
    try:
        p = Path(raw)
        return str(p.resolve()) if p.is_file() else None
    except OSError:
        return None


def merge_example_images(
    examples: Sequence[FewShotExample],
    *,
    label_prefix: str,
    rule_id: str,
    cache_dir: Optional[Path],
    cfg: ExampleMergeConfig,
    rules_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    pipeline_root: Optional[Path] = None,
) -> List[LabelPair]:
    """
    将示例图按 group_size 张合并为一张拼图，每张子图标注 label_prefix+序号。
    仅 1 张时不合并；少于 min_count_to_merge 时也不合并。
    """
    valid: List[FewShotExample] = []
    for ex in examples:
        resolved = _resolve_example_file(
            ex.img_path,
            rules_dir=rules_dir,
            data_dir=data_dir,
            pipeline_root=pipeline_root,
        )
        if not resolved:
            continue
        valid.append(FewShotExample(img_path=resolved, description=ex.description or ""))
    if not cfg.enabled or len(valid) < cfg.min_count_to_merge:
        return [(ex.img_path, ex.description or "") for ex in valid]

    out: List[LabelPair] = []
    group_size = max(1, int(cfg.group_size))
    start_index = 1

    for gi in range(0, len(valid), group_size):
        chunk = valid[gi : gi + group_size]
        labels = [f"{label_prefix}{start_index + i}" for i in range(len(chunk))]
        start_index += len(chunk)

        group_items = [
            (ex.img_path, labels[i], ex.description or "")
            for i, ex in enumerate(chunk)
        ]
        merged = _render_merge_group(group_items, cfg=cfg)

        desc_parts = [
            f"{labels[i]}{('：' + ex.description) if ex.description else ''}"
            for i, ex in enumerate(chunk)
        ]
        merged_desc = "；".join(desc_parts)

        dest_path: Path
        if cache_dir is not None:
            cache_dir.mkdir(parents=True, exist_ok=True)
            sig = _group_signature([ex.img_path for ex in chunk], label_prefix=label_prefix, group_size=group_size)
            dest_path = cache_dir / f"{rule_id}_{label_prefix}_{gi // group_size:02d}_{sig}.jpg"
            if not dest_path.is_file():
                merged.save(dest_path, format="JPEG", quality=92)
        else:
            buf = BytesIO()
            merged.save(buf, format="JPEG", quality=92)
            dest_path = Path(f"/tmp/drs_merge_{rule_id}_{gi}.jpg")
            dest_path.write_bytes(buf.getvalue())

        tag = "正例拼图" if label_prefix.startswith("真值") else "反例拼图"
        out.append((str(dest_path.resolve()), f"[{tag}] {merged_desc}"))

    return out


def build_few_shot_pairs(
    rule_id: str,
    few_shot: dict,
    *,
    cache_root: Optional[Path],
    cfg: ExampleMergeConfig,
    rules_dir: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    pipeline_root: Optional[Path] = None,
) -> List[LabelPair]:
    """组装 reference + 合并后正例 + 合并后反例，并应用总数上限。"""
    pairs: List[LabelPair] = []
    cache_dir = (cache_root / rule_id / "merged") if cache_root else None
    resolve_kw = {
        "rules_dir": rules_dir,
        "data_dir": data_dir,
        "pipeline_root": pipeline_root,
    }

    for ex in few_shot.get("reference") or []:
        resolved = _resolve_example_file(ex.img_path, **resolve_kw)
        if resolved:
            pairs.append((resolved, f"[标准说明] {ex.description or ''}"))

    pos_examples = list(few_shot.get("positive") or [])
    if pos_examples:
        pairs.extend(
            merge_example_images(
                pos_examples,
                label_prefix="真值",
                rule_id=rule_id,
                cache_dir=cache_dir,
                cfg=cfg,
                **resolve_kw,
            )
        )

    neg_examples = list(few_shot.get("negative") or [])
    if neg_examples:
        pairs.extend(
            merge_example_images(
                neg_examples,
                label_prefix="反例",
                rule_id=rule_id,
                cache_dir=cache_dir,
                cfg=cfg,
                **resolve_kw,
            )
        )

    max_total = max(1, int(cfg.max_total))
    if len(pairs) > max_total:
        logger.info(
            "规则 %s few-shot 示例 %d 张，截断为 %d 张",
            rule_id,
            len(pairs),
            max_total,
        )
        pairs = pairs[:max_total]
    return pairs

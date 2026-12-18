from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# 001drawing_kb 根目录（creat_md 的上一级）
PACKAGE_ROOT = Path(__file__).resolve().parent.parent

# ---------- CLI / 流水线默认路径（可在本文件直接改） ----------
DEFAULT_PDF = PACKAGE_ROOT / "demo_markdown" / "GBT 14665-2012 CAD制图规则.pdf"
# DEFAULT_PDF = PACKAGE_ROOT / "demo_markdown" / "GBT 10609.1-2008 明细表.pdf"
# DEFAULT_PDF = PACKAGE_ROOT / "demo_markdown" / "GBT 4458.5-2003 尺寸公差与配合注法.pdf"
# DEFAULT_PDF = PACKAGE_ROOT / "demo_markdown" / "fengchao.pdf"



# 输出根目录；具体任务目录为 output/<PDF 主文件名>/
DEFAULT_OUTPUT_BASE = PACKAGE_ROOT / "creat_md" / "output"
# 本次运行输出的版面检测原始结果（res_page_*.json + page_*.jpg 可视化）
LAYOUT_OUTPUT_SUBDIR = "layout"

# 页眉页脚等：mask 涂白，不参与 band
NOISE_LABELS = frozenset({
    "header", "footer", "number", "header_image", "footnote", "seal",
})

# 图/表本体：分界 + 裁剪 assets + mask
FIGURE_LABELS = frozenset({"image", "chart", "table"})

# 参与正文 band 的版面类型
TEXT_BAND_LABELS = frozenset({
    "text", "paragraph_title", "abstract", "reference", "content",
})

CAPTION_LABELS = frozenset({"figure_title", "table_title"})

# 横向页边留白比例（band 裁剪）
PAGE_X_MARGIN_RATIO = 0.04
BAND_Y_PAD_PX = 8
ASSET_CROP_PAD_PX = 4

NESTED_CONTAINMENT_MIN = 0.88


@dataclass
class Phase1Config:
    dpi: int = 150
    layout_model: str = "PP-DocLayout-L"
    vlm_timeout: int = 180
    context_max_chars: int = 800
    classify_workers: int = 4
    skip_page_classify: bool = False
    nested_containment_min: float = NESTED_CONTAINMENT_MIN
    target_page_indices: list[int] | None = None
    # 由 run.py 按 PDF 名解析 output_results/<stem>；不存在则在线 Layout
    layout_json_dir: str | None = None
    dry_run: bool = False  # 不调用 band VLM，用占位文本（调试版面/ band）
    save_layout_results: bool = True  # 将每页版面 JSON + 可视化写入 output/.../layout/


@dataclass
class SliceConfig:
    """按 paragraph_title 切片的流水线配置。"""
    dpi: int = 150
    layout_model: str = "PP-DocLayout-L"
    vlm_timeout: int = 120
    classify_workers: int = 4
    skip_page_classify: bool = False
    target_page_indices: list[int] | None = None
    layout_json_dir: str | None = None
    save_layout_results: bool = True
    ocr_use_cuda: bool = True
    title_vlm_fallback: bool = True  # 标题 OCR 低置信度时用 VLM 补一行
    mask_noise_in_slices: bool = True  # 切片图内涂白页眉/页脚/页码等


def resolve_default_pdf(explicit: str | Path | None = None) -> Path:
    """解析 PDF 路径：显式参数优先，否则 DEFAULT_PDF，再尝试备用路径。"""
    if explicit:
        return Path(explicit).expanduser().resolve()
    candidates = [
        DEFAULT_PDF,
        PACKAGE_ROOT / "demo_markdown" / "fengchao.pdf",
        PACKAGE_ROOT.parent / "data" / "zhixiang" / "fengchao.pdf",
    ]
    seen: set[Path] = set()
    for p in candidates:
        r = p.resolve()
        if r in seen:
            continue
        seen.add(r)
        if r.is_file():
            return r
    return DEFAULT_PDF.resolve()


def resolve_output_dir(
    pdf_path: str | Path,
    explicit: str | Path | None = None,
) -> Path:
    """输出目录：显式 --output 优先，否则 creat_md/output/<PDF 主文件名>/。"""
    if explicit:
        return Path(explicit).expanduser().resolve()
    stem = Path(pdf_path).stem
    return (DEFAULT_OUTPUT_BASE / stem).resolve()


def resolve_default_layout_json_dir(
    pdf_path: str | Path,
    explicit: str | Path | None = None,
) -> str | None:
    """版面 JSON 缓存目录：显式 --layout-json-dir 优先，否则 output_results/<PDF 主文件名>（存在才用）。"""
    if explicit is not None:
        s = str(explicit).strip()
        if not s:
            return None
        return str(Path(s).expanduser())
    stem = Path(pdf_path).stem
    candidate = (PACKAGE_ROOT / "output_results" / stem).resolve()
    return str(candidate) if candidate.is_dir() else None

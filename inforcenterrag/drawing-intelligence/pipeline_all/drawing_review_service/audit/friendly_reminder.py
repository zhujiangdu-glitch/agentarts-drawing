"""整图 VLM「友情提醒」旁路：先转位图再送模型；输出观察项，不参与 PASS/FAIL。"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from drawing_review_service.audit.clients import VlmClient
from drawing_review_service.models.parse_state import FriendlyReminderItem

logger = logging.getLogger(__name__)

# 仅这些后缀视为已是位图；PDF/DWG 等不得直接送模型
_BITMAP_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"})

FRIENDLY_REMINDER_SYSTEM = """# 角色
你是一位资深的机械制图审图工程师（QA/QC），负责友情提醒观察，不是正式合规判定。
当前输入是工程图纸的【位图截图】（已由系统从 PDF/DWG 等源文件光栅化），请基于图像内容审查。

# 任务
找出图纸上值得人工再看一眼的问题，重点包括两类：
A) 【无实际工程意义的孤立线条/图元残留】
B) 【疑似手滑/笔误】（数字错位、小数点异常、单位漏写、明显自相矛盾的尺寸等）
也可顺带指出其它明显疏漏（漏标、文字重叠、箭头不清等），但不要编造。

# 「无意义残留」判定标准（须同时满足）
1. 无几何关联：不与任何零件轮廓、特征、视图边界相连或对齐；
2. 无标注关联：没有被任何尺寸线、公差、表面粗糙度符号或引线引用；
3. 非标准图线：不属于国标/ISO 标准线型用途（不是隐藏边虚线、中心线、剖切线等）；
4. 无文本解释：技术要求/注释/图例中没有对该线条含义的说明；
5. 上下文断裂：出现在不该出现的位置（空白区、文字段之间、标题栏外等）。

# 分析步骤（必须执行）
1. 全局扫描：识别视图、文字块、标注和标准图线；
2. 逐一排查可疑线条/图元，用上述 5 条验证；
3. 交叉比对：其它视图有无对应投影；无则更可能是残留；
4. 区分「我不认识的标准符号」与「真正的孤立线条」：
   - 疑似标准符号但未识别 → category=observation，summary 写明「疑似标准符号但未识别」；
   - 明显孤立线段 → category=residual_line。

# 重要约束
- 禁止过度解读：无法证明有意义时判为绘制残留/无意义，不要编造工程含义；
- 只输出观察项，不要下「不合格/FAIL」结论；
- 没有把握就少写；
- 必须严格按 JSON 输出，不要 Markdown，不要多余解释。

# 输出 JSON schema
{"observations":[{"summary":"一句话说明（可含线条特征与判定依据要点）","location_hint":"位置如「技术要求第3条下方」","category":"residual_line|hand_slip|observation|other","line_feature":"可选，线条特征如「一段水平短虚线」","verdict":"可选，meaningful|residual"}]}
若无明显观察，返回 {"observations":[]}。
"""

FRIENDLY_REMINDER_USER = (
    "附图为工程图纸位图。请按系统提示做友情提醒观察，只返回 JSON："
    '{"observations":[{"summary":"...","location_hint":"...","category":"residual_line|hand_slip|observation|other",'
    '"line_feature":"...","verdict":"residual|meaningful"}]}'
)

_ALLOWED_CATEGORIES = frozenset({"residual_line", "hand_slip", "observation", "other"})
_FR_MAX_SIDE = 1600


def _normalize_items(raw: Any) -> List[FriendlyReminderItem]:
    if not isinstance(raw, dict):
        return []
    obs = raw.get("observations")
    if obs is None and isinstance(raw.get("items"), list):
        obs = raw.get("items")
    if not isinstance(obs, list):
        return []
    out: List[FriendlyReminderItem] = []
    for entry in obs:
        if not isinstance(entry, dict):
            continue
        summary = str(entry.get("summary") or entry.get("message") or "").strip()
        line_feat = str(entry.get("line_feature") or "").strip()
        verdict = str(entry.get("verdict") or "").strip().lower()
        if line_feat and line_feat not in summary:
            summary = f"{summary}（{line_feat}）" if summary else line_feat
        if not summary:
            continue
        # 明确判为有意义的线条不作为「问题观察」展示
        if verdict in ("meaningful", "有意义"):
            continue
        cat = str(entry.get("category") or "").strip().lower()
        if not cat:
            if verdict in ("residual", "无意义", "无意义残留", "残留"):
                cat = "residual_line"
            else:
                cat = "observation"
        if cat not in _ALLOWED_CATEGORIES:
            cat = "observation"
        out.append(
            FriendlyReminderItem(
                summary=summary[:500],
                location_hint=str(
                    entry.get("location_hint") or entry.get("location") or ""
                ).strip()[:200],
                category=cat,
            )
        )
    return out[:30]


def _open_as_rgb(path: Path):
    """打开文件为 RGB 位图；PDF 等多页取第一页。"""
    from PIL import Image

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            import fitz  # PyMuPDF
        except ImportError as e:
            raise ValueError(f"PDF 转图像需要 PyMuPDF，当前无法打开: {path}") from e
        doc = fitz.open(path)
        try:
            if doc.page_count < 1:
                raise ValueError(f"PDF 无页面: {path}")
            page = doc.load_page(0)
            # 约 150 DPI，兼顾清晰度与体积
            pix = page.get_pixmap(matrix=fitz.Matrix(150 / 72, 150 / 72), alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            return img
        finally:
            doc.close()

    if suffix not in _BITMAP_SUFFIXES:
        raise ValueError(
            f"友情提醒只接受位图或可光栅化的 PDF，当前为 {suffix or '(无后缀)'}，"
            f"请先将图纸转为 PNG/JPEG: {path}"
        )

    img = Image.open(path)
    if getattr(img, "n_frames", 1) > 1:
        img.seek(0)
    return img.convert("RGB")


def prepare_friendly_reminder_image(
    image_path: str, *, max_side: int = _FR_MAX_SIDE
) -> Tuple[str, bool]:
    """强制转为 RGB PNG 后再送 VLM。

    Returns:
        (png_path, is_temp) — is_temp=True 时调用方负责删除临时文件。
    """
    from PIL import Image

    src = Path(image_path)
    if not src.is_file():
        raise FileNotFoundError(f"友情提醒源文件不存在: {image_path}")

    img = _open_as_rgb(src)
    w, h = img.size
    side = max(w, h)
    if side > max_side:
        scale = max_side / float(side)
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        img = img.resize((nw, nh), Image.Resampling.LANCZOS)
        w2, h2 = nw, nh
    else:
        w2, h2 = w, h

    tmp = tempfile.NamedTemporaryFile(prefix="fr_vlm_", suffix=".png", delete=False)
    tmp_path = Path(tmp.name)
    tmp.close()
    img.save(tmp_path, format="PNG", optimize=True)
    logger.info(
        "友情提醒已转位图送 VLM src=%s (%s %dx%d) -> png=%s (%dx%d)",
        src,
        src.suffix.lower(),
        w,
        h,
        tmp_path,
        w2,
        h2,
    )
    return str(tmp_path), True


def friendly_reminder_error_message(exc: BaseException) -> str:
    """把底层 HTTP/超时异常收成报告页可读文案。"""
    text = str(exc) or exc.__class__.__name__
    low = text.lower()
    if "read timed out" in low or "read timeout" in low:
        return (
            "整图观察调用 VLM 超时。"
            "常见原因：整图过大、公网模型排队/限流。已不影响主审核结论；可稍后重跑任务。"
        )
    if ("connect timeout" in low) or ("connection" in low and "timed out" in low):
        return "无法连接 VLM 服务，请检查网络或模型网关后重试（不影响主审核结论）。"
    if "只接受位图" in text or "无法打开" in text:
        return text
    if len(text) > 280:
        return text[:280] + "…"
    return text


def run_friendly_reminder_vlm(
    vlm: VlmClient,
    image_path: str,
    *,
    max_side: int = _FR_MAX_SIDE,
) -> List[FriendlyReminderItem]:
    """源文件 → RGB PNG → VLM；返回观察项（失败抛异常由调用方落盘）。"""
    prepared: Optional[str] = None
    is_temp = False
    try:
        prepared, is_temp = prepare_friendly_reminder_image(image_path, max_side=max_side)
        data: Dict[str, Any] = vlm.audit_batch(
            FRIENDLY_REMINDER_SYSTEM,
            FRIENDLY_REMINDER_USER,
            [prepared],
        )
        items = _normalize_items(data)
        logger.info("友情提醒 VLM 完成 png=%s items=%d", prepared, len(items))
        return items
    finally:
        if is_temp and prepared:
            try:
                Path(prepared).unlink(missing_ok=True)
            except Exception:
                pass

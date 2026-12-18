from __future__ import annotations

from creat_md.vlm_client import get_vlm

BAND_MD_FAILURE = "[VLM 生成失败：本段正文未成功转换]"

BAND_TO_MD_PROMPT_TEMPLATE = """你是技术文档 OCR 与 Markdown 转换专家。

【任务】
根据图片中的【主块】内容，输出对应的 Markdown。图片中白色区域表示已移除的页眉、页脚、图、表，请忽略。

【上文上下文】（仅供判断标题层级与章节编号，不要抄写进输出）
{context}

【输出要求】
1. 只输出【主块】范围内的文字，不要把上文上下文写进结果。
2. 标题使用 Markdown 标题语法（# / ## / ### 等），层级必须与前文上下文连贯。
3. 数学公式使用 $...$ 或 $$...$$。
4. 不要描述或编造图、表内容；不要输出图片链接。
5. 不要输出代码块标记外的解释性废话；直接以 Markdown 正文开头。
"""


def build_band_prompt(prior_context: str) -> str:
    ctx = (prior_context or "").strip()
    if not ctx:
        ctx = "（无，本页第一块）"
    elif len(ctx) > 2000:
        ctx = "…" + ctx[-2000:]
    return BAND_TO_MD_PROMPT_TEMPLATE.format(context=ctx)


def vlm_band_to_markdown(
    band_image_path: str | Path,
    prior_context: str,
    *,
    timeout: int = 180,
) -> str:
    vlm = get_vlm()
    prompt = build_band_prompt(prior_context)
    raw = vlm.call_vlm_with_prompt(prompt, band_image_path, timeout=timeout)
    if raw == vlm.VLM_FAILURE_PLACEHOLDER:
        return BAND_MD_FAILURE
    return (raw or "").strip()

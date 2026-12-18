from __future__ import annotations

from creat_md.page_bands import FigureAsset, PagePlan


def figure_markdown_link(fig: FigureAsset) -> str:
    cap = fig.caption.replace("]", "\\]")
    return f"![{cap}]({fig.rel_path})"


def assemble_page_markdown(
    plan: PagePlan,
    band_markdown: dict[int, str],
) -> str:
    parts: list[str] = []
    for item in plan.stream:
        if item["kind"] == "band":
            bi = item["band_index"]
            md = (band_markdown.get(bi) or "").strip()
            if md:
                parts.append(md)
        elif item["kind"] == "figure":
            fig = next((f for f in plan.figures if f.asset_id == item["asset_id"]), None)
            if fig:
                parts.append(figure_markdown_link(fig))
    body = "\n\n".join(parts).strip()
    if not body:
        body = f"<!-- page {plan.page_index}: empty -->"
    return f"{body}\n\n<!-- page_index: {plan.page_index} -->\n"


def merge_document_markdown(page_markdowns: list[tuple[int, str]]) -> str:
    parts: list[str] = []
    for page_idx, text in page_markdowns:
        text = (text or "").strip()
        if not text:
            continue
        parts.append(text)
    return "\n\n---\n\n".join(parts) + "\n"


def tail_context(full_md: str, max_chars: int) -> str:
    text = (full_md or "").strip()
    if len(text) <= max_chars:
        return text
    return text[-max_chars:]

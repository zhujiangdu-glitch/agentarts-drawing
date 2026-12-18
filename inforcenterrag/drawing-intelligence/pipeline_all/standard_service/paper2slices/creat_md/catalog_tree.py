from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class TitleNode:
    title_id: str
    page_index: int
    bbox: list[int]
    order: int
    raw_text: str
    section_key: str | None
    section_depth: int
    title_only: str
    ocr_confidence: float
    recognize_source: str
    parse_method: str
    level_in_tree: int = 0
    parent_title_id: str | None = None
    title_path: list[str] = field(default_factory=list)
    children_ids: list[str] = field(default_factory=list)


def _compare_depth_for_stack(stack_top: TitleNode, current: TitleNode) -> bool:
    """
    是否应弹出栈顶：当前节点与栈顶同级或更浅。
    有 section_key 时用 section_depth；否则用 level_in_tree 近似。
    """
    if current.section_key and stack_top.section_key:
        return stack_top.section_depth >= current.section_depth
    return stack_top.level_in_tree >= current.level_in_tree


def build_title_tree(sorted_titles: list[TitleNode]) -> list[TitleNode]:
    """栈式建树，原地填充 parent / level / title_path / children_ids。"""
    stack: list[TitleNode] = []
    roots: list[TitleNode] = []

    for node in sorted_titles:
        while stack and _compare_depth_for_stack(stack[-1], node):
            stack.pop()

        if stack:
            parent = stack[-1]
            node.parent_title_id = parent.title_id
            node.level_in_tree = parent.level_in_tree + 1
            node.title_path = list(parent.title_path) + [node.raw_text or node.title_only]
            parent.children_ids.append(node.title_id)
        else:
            node.parent_title_id = None
            node.level_in_tree = 1
            node.title_path = [node.raw_text or node.title_only or node.title_id]
            roots.append(node)

        stack.append(node)

    return roots


def titles_to_flat_dict(nodes: list[TitleNode]) -> list[dict[str, Any]]:
    return [
        {
            "title_id": n.title_id,
            "page_index": n.page_index,
            "bbox": n.bbox,
            "order": n.order,
            "raw_text": n.raw_text,
            "section_key": n.section_key,
            "section_depth": n.section_depth,
            "title_only": n.title_only,
            "ocr_confidence": n.ocr_confidence,
            "recognize_source": n.recognize_source,
            "parse_method": n.parse_method,
            "level_in_tree": n.level_in_tree,
            "parent_title_id": n.parent_title_id,
            "title_path": n.title_path,
            "children_ids": n.children_ids,
        }
        for n in nodes
    ]


def roots_to_nested_dict(roots: list[TitleNode], by_id: dict[str, TitleNode]) -> list[dict[str, Any]]:
    def _node(n: TitleNode) -> dict[str, Any]:
        return {
            "title_id": n.title_id,
            "raw_text": n.raw_text,
            "section_key": n.section_key,
            "level_in_tree": n.level_in_tree,
            "title_path": n.title_path,
            "children": [_node(by_id[cid]) for cid in n.children_ids if cid in by_id],
        }

    return [_node(r) for r in roots]

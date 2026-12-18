"""兼容旧入口。单页识别现在走 LangGraph 智能体。"""

from __future__ import annotations

from typing import Any, Dict

from drawing_recognize.agent import get_agent


def run_recognize_page(
    file_path: str,
    page: int = 1,
    *,
    save_artifacts: bool = True,
    work_root: str | None = None,
) -> Dict[str, Any]:
    """执行单页识图。``save_artifacts`` 与 ``work_root`` 保留给调用方，产物目录由工具自行创建。"""
    del save_artifacts, work_root
    return get_agent().run("请识别这张工程图。", file_path=file_path, page=page)

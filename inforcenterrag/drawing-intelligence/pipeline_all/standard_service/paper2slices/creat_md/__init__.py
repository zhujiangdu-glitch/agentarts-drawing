"""PDF 第一阶段：版面分 band → VLM 生成 Markdown → 全书合并 + assets。"""

from creat_md.pipeline import run_phase1

__all__ = ["run_phase1"]

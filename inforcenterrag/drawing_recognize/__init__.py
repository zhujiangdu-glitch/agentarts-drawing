"""智能识图：LangChain 编排绘图区与文本四块，页面与 ShowmeAI 识图页一致。"""

from __future__ import annotations

from pathlib import Path

__version__ = "0.1.0"
RECOGNIZE_BUILD = "20261216-agentops2"


def _log(msg: str) -> None:
    """与识图流水线相同：立刻把一行写到标准输出。"""
    print(msg, flush=True)


# 观测探针必须在导入 LangChain/LangGraph 之前初始化；本地 .env 也需先于探针加载。
try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

from .otel_agentops import init_agentops

init_agentops()

_log(f"BUILD={RECOGNIZE_BUILD} 服务启动")

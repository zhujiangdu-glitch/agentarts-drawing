"""AgentArts LangChain/LangGraph 观测探针接入。

优先依赖 ``opentelemetry-instrument`` 自动加载探针（镜像 CMD 即此方式）。
仅在未自动加载时调用官方 ``auto_instrument()`` 兜底。
调用侧通过 OTel Baggage 传递 session_id / user_id。

参考：https://support.huaweicloud.com/ops-agentarts/agentarts_14_0159.html
"""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from typing import Iterator, Optional

_INITIALIZED = False

# opentelemetry-instrument / 探针已加载时会出现的模块名
_PROBE_LOADED_MARKERS = (
    "sitecustomize",
    "opentelemetry.instrumentation.auto_instrumentation",
    "opentelemetry.instrumentation.auto_instrumentation.sitecustomize",
    "opentelemetry.instrumentation.huawei_langchain",
    "opentelemetry.instrumentation.huawei_langchain.bootstrap",
)


def _probe_already_loaded() -> bool:
    return any(name in sys.modules for name in _PROBE_LOADED_MARKERS)


def _observability_enabled() -> bool:
    """Trace(APM) 或 Metric(AOM) 任一开启即认为需要观测。"""
    for key in (
        "agentarts_agentops_otel_agent_apm_enable",
        "agentarts_agentops_otel_agent_aom_enable",
    ):
        if (os.getenv(key) or "").strip().lower() in {"1", "true", "yes", "on"}:
            return True
    return False


def init_agentops() -> bool:
    """确保观测探针已就绪。

    - 已由 ``opentelemetry-instrument`` 加载时：直接跳过，避免重复插桩与错误日志。
    - 否则在开关开启时调用官方 ``auto_instrument()`` 兜底。
    - 未安装探针或未开开关时静默跳过，不阻断业务。
    """
    global _INITIALIZED
    if _INITIALIZED or _probe_already_loaded():
        _INITIALIZED = True
        return True

    if not _observability_enabled():
        return False

    try:
        # 官方独立入口（非文档旧写法 huawei_auto_instrumentation）
        from opentelemetry.instrumentation.huawei_langchain import auto_instrument

        auto_instrument()
        _INITIALIZED = True
        return True
    except ImportError:
        # 镜像未装探针、或本地未装 whl：跳过
        return False
    except Exception as exc:  # noqa: BLE001 — 观测失败不应阻断业务启动
        print(f"BUILD=agentops 探针兜底初始化失败: {type(exc).__name__}: {exc}", flush=True)
        return False


@contextmanager
def invocation_baggage(
    *,
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> Iterator[None]:
    """通过 OTel Baggage 传递 session_id / user_id，供探针关联会话与用户分析。"""
    sid = (session_id or "").strip()
    uid = (user_id or "").strip()
    if not sid and not uid:
        yield
        return

    try:
        from opentelemetry import context as ctx_api
        from opentelemetry.baggage import set_baggage
    except ImportError:
        yield
        return

    context = None
    if sid:
        context = set_baggage("session_id", sid)
    if uid:
        context = set_baggage("user_id", uid, context)
    token = ctx_api.attach(context)
    try:
        yield
    finally:
        ctx_api.detach(token)

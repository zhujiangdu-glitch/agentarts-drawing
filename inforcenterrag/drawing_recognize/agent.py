"""智能识图 LangGraph 智能体。

结构对齐智果（AgentArts）高代码示例：StateGraph 组织节点，ChatOpenAI 对接 MaaS，
识图能力以 LangChain Tool 进入图，而不是在图外直接调用函数。
"""

from __future__ import annotations

import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any, Dict, List, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, StateGraph
from langgraph.graph.message import add_messages

import drawing_recognize.config  # 加载 .env 并整理模型环境变量
from drawing_recognize.tools.dimension_extract import extract_drawing_dimensions
from drawing_recognize.tools.text_regions import extract_text_regions
from pipeline_shared.model_log import log_model_error
from pipeline_shared.openai_provider import authorization_headers, chat_api_base

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "你是工程图纸智能识图智能体。"
    "用户给出图纸路径时，识图工具已经抽出绘图区尺寸和标题栏、变更栏、明细表、技术要求。"
    "请只用工具结果做简短中文说明，不要编造图上没有的尺寸、图号或技术要求。"
    "用户只是问候或没有图纸时，说明需要提供图纸文件路径后再识别。"
)


class AgentState(TypedDict):
    """LangGraph 状态。messages 只追加，不覆盖历史。"""

    messages: Annotated[List[BaseMessage], add_messages]
    file_path: str
    page: int
    drawing: Dict[str, Any]
    text: Dict[str, Any]


def _proxy_http_client(headers: Dict[str, str]) -> Any:
    """模型代理的入站密钥不是 Bearer。发出前改成文档要求的请求头。"""
    import httpx

    name, value = next(iter(headers.items()))

    def _apply(request: Any) -> None:
        if name.lower() == "authorization":
            request.headers["Authorization"] = value
            return
        request.headers.pop("authorization", None)
        request.headers[name] = value

    return httpx.Client(event_hooks={"request": [_apply]})


def tool_payload(result: Any) -> Dict[str, Any]:
    """Tool.invoke 在不同 LangChain 版本里可能返回 dict 或 JSON 字符串。"""
    if isinstance(result, dict):
        return result
    if isinstance(result, str):
        try:
            parsed = json.loads(result)
        except json.JSONDecodeError:
            return {"response": result}
        if isinstance(parsed, dict):
            return parsed
    return {"response": str(result)}


def _brief(drawing: Dict[str, Any], text: Dict[str, Any]) -> str:
    rows = 0
    for page in drawing.get("pages") or []:
        rows += len(page.get("rows") or [])
    areas = text.get("text_areas") or {}
    counts: Dict[str, int] = {}
    if isinstance(areas, dict):
        for key, value in areas.items():
            if isinstance(value, dict):
                counts[key] = int(value.get("count") or len(value.get("items") or []))
            elif isinstance(value, list):
                counts[key] = len(value)
    return f"绘图区标注 {rows} 条。文本区条数 {json.dumps(counts, ensure_ascii=False)}。"


class DrawingRecognizeAgent:
    """识图智能体。有图纸时先跑两个工具，再由模型概括；没有图纸时只走模型节点。"""

    def __init__(self) -> None:
        self._llm = self._build_llm()
        self.graph = self._build_graph()

    def _build_llm(self) -> Any:
        api_key = os.getenv("MODEL_API_KEY", "").strip()
        if not api_key:
            return None
        access = os.getenv("MODEL_ACCESS", "direct")
        header_name = os.getenv("MODEL_API_KEY_HEADER", "Authorization")
        model = os.getenv("MODEL_NAME", "").strip()
        raw_url = os.getenv("MODEL_URL", "").strip()
        if not model or not raw_url:
            return None
        base_url = chat_api_base(raw_url, access)
        headers = authorization_headers(api_key, access, header_name)
        kwargs: Dict[str, Any] = {
            "model": model,
            "api_key": api_key,
            "base_url": base_url,
            "temperature": 0.2,
        }
        if access.strip().lower() == "proxy" and headers:
            kwargs["default_headers"] = headers
            kwargs["http_client"] = _proxy_http_client(headers)
        try:
            return ChatOpenAI(**kwargs)
        except TypeError:
            kwargs.pop("http_client", None)
            kwargs.pop("default_headers", None)
            kwargs.pop("api_key", None)
            kwargs.pop("base_url", None)
            return ChatOpenAI(
                model=model,
                openai_api_key=api_key,
                openai_api_base=base_url,
                temperature=0.2,
            )

    def _build_graph(self) -> Any:
        workflow = StateGraph(AgentState)
        workflow.add_node("dispatch", lambda state: {})
        workflow.add_node("recognize", self._recognize_node)
        workflow.add_node("agent", self._model_node)
        workflow.set_entry_point("dispatch")
        workflow.add_conditional_edges(
            "dispatch",
            self._route,
            {"recognize": "recognize", "agent": "agent"},
        )
        workflow.add_edge("recognize", "agent")
        workflow.add_edge("agent", END)
        return workflow.compile()

    @staticmethod
    def _route(state: AgentState) -> str:
        return "recognize" if str(state.get("file_path") or "").strip() else "agent"

    def _recognize_node(self, state: AgentState) -> Dict[str, Any]:
        file_path = str(state["file_path"])
        page = int(state.get("page") or 1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            drawing_future = pool.submit(
                extract_drawing_dimensions.invoke,
                {"file_path": file_path, "page": page},
            )
            text_future = pool.submit(
                extract_text_regions.invoke,
                {"file_path": file_path, "page": page},
            )
            drawing = tool_payload(drawing_future.result())
            text = tool_payload(text_future.result())
        preview = _brief(drawing, text)
        return {
            "drawing": drawing,
            "text": text,
            "messages": [
                ToolMessage(content=preview, tool_call_id="drawing_recognize"),
            ],
        }

    def _model_node(self, state: AgentState) -> Dict[str, Any]:
        if self._llm is None:
            return {"messages": [AIMessage(content=self._offline_reply(state))]}
        try:
            response = self._llm.invoke(state["messages"])
        except Exception as exc:
            log_model_error(
                logger,
                kind="chat",
                url=os.getenv("MODEL_URL", ""),
                model=os.getenv("MODEL_NAME", ""),
                detail=str(exc),
            )
            raise
        return {"messages": [response]}

    @staticmethod
    def _offline_reply(state: AgentState) -> str:
        if not str(state.get("file_path") or "").strip():
            return "请在请求里提供 file_path，或配置 MODEL_API_KEY 后再进行对话。"
        return "未配置 MODEL_API_KEY，已完成识图工具调用。" + _brief(
            state.get("drawing") or {},
            state.get("text") or {},
        )

    def run(self, message: str, *, file_path: str = "", page: int = 1) -> Dict[str, Any]:
        """执行图并返回 AgentArts ``/invocations`` 使用的 JSON。"""
        human = message.strip() or "请识别这张工程图。"
        if file_path:
            human = f"{human}\n图纸路径: {file_path}\n页码: {int(page)}"
        result = self.graph.invoke(
            {
                "messages": [
                    SystemMessage(content=SYSTEM_PROMPT),
                    HumanMessage(content=human),
                ],
                "file_path": file_path,
                "page": int(page or 1),
                "drawing": {},
                "text": {},
            }
        )
        reply = ""
        messages = result.get("messages") or []
        if messages:
            reply = str(getattr(messages[-1], "content", "") or "")
        status = "success"
        if not file_path and self._llm is None:
            status = "error"
        return {
            "response": reply,
            "status": status,
            "drawing": result.get("drawing") or {},
            "text": result.get("text") or {},
        }


_agent: DrawingRecognizeAgent | None = None


def get_agent() -> DrawingRecognizeAgent:
    global _agent
    if _agent is None:
        _agent = DrawingRecognizeAgent()
    return _agent

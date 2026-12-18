"""按智果模型提供商文档拼 OpenAI 对话地址和密钥头。

直接访问（公网）：``POST {base_url}/v1/chat/completions``，
请求头 ``Authorization: Bearer {api_key}``。

模型代理（私网必须走代理）：``POST {endpoint}/inference/v1/chat/completions``，
请求头 ``{API_Key_Name}: {api_key}``，值不加 Bearer。
"""

from __future__ import annotations


def chat_api_base(url: str, access: str) -> str:
    """返回后续拼接 ``/chat/completions`` 的根地址。"""
    base = (url or "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")].rstrip("/")
    mode = (access or "direct").strip().lower()
    if mode == "proxy":
        marker = "/inference/v1"
        if marker in base:
            return base[: base.find(marker) + len(marker)]
        if base.endswith("/inference"):
            return f"{base}/v1"
        return f"{base}/inference/v1"
    if base.endswith(("/v1", "/v2")):
        return base
    return f"{base}/v1"


def proxy_inference_url(endpoint: str, api_path: str) -> str:
    """模型代理地址加原始接口路径，得到 ``{端点}/inference{path}``。"""
    base = (endpoint or "").strip().rstrip("/")
    path = api_path if str(api_path).startswith("/") else f"/{api_path}"
    if base.endswith("/inference"):
        return f"{base}{path}"
    marker = "/inference/"
    if marker in base:
        return base[: base.find(marker)] + "/inference" + path
    return f"{base}/inference{path}"


def authorization_headers(token: str, access: str, header_name: str = "Authorization") -> dict[str, str]:
    """按访问方式生成密钥头。空密钥返回空字典。"""
    secret = (token or "").strip()
    if secret.lower().startswith("bearer "):
        secret = secret[7:].strip()
    if not secret:
        return {}
    if (access or "direct").strip().lower() == "proxy":
        name = (header_name or "Authorization").strip() or "Authorization"
        return {name: secret}
    return {"Authorization": f"Bearer {secret}"}

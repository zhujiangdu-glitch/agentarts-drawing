"""智果模型提供商的地址和密钥头。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "drawing-intelligence" / "pipeline_all"))

from pipeline_shared.openai_provider import authorization_headers, chat_api_base


def test_direct_access_matches_public_base_url() -> None:
    base = chat_api_base("https://api.ai.hoteamsoft.com.cn/v1", "direct")
    assert base == "https://api.ai.hoteamsoft.com.cn/v1"
    assert authorization_headers("sk-test", "direct", "Authorization") == {
        "Authorization": "Bearer sk-test"
    }


def test_vlm_base_keeps_v2() -> None:
    from drawing_review_service.config.openai_endpoint import normalize_openai_base_url

    assert normalize_openai_base_url("http://10.0.66.87:8119/v2") == "http://10.0.66.87:8119/v2"
    assert normalize_openai_base_url("http://10.0.66.87:8119") == "http://10.0.66.87:8119/v1"


def test_direct_access_keeps_v2() -> None:
    base = chat_api_base("http://10.0.66.87:8119/v2", "direct")
    assert base == "http://10.0.66.87:8119/v2"
    finished = chat_api_base("http://10.0.66.87:8119/v2/chat/completions", "direct")
    assert finished == "http://10.0.66.87:8119/v2"


def test_direct_access_adds_v1_once() -> None:
    base = chat_api_base("https://api.example.com", "direct")
    assert base == "https://api.example.com/v1"
    assert authorization_headers("Bearer sk-test", "direct", "Authorization") == {
        "Authorization": "Bearer sk-test"
    }


def test_proxy_access_uses_named_header_without_bearer() -> None:
    base = chat_api_base("https://gateway.example.com", "proxy")
    assert base == "https://gateway.example.com/inference/v1"
    assert authorization_headers("Bearer sk-test", "proxy", "X-Api-Key") == {
        "X-Api-Key": "sk-test"
    }


def test_proxy_access_keeps_existing_inference_prefix() -> None:
    base = chat_api_base("https://gateway.example.com/inference/v1/chat/completions", "proxy")
    assert base == "https://gateway.example.com/inference/v1"


def test_compute_proxy_keeps_detect_path() -> None:
    from pipeline_shared.openai_provider import proxy_inference_url

    url = proxy_inference_url(
        "https://gateway.example.com",
        "/v1/drawing/layout/detect",
    )
    assert url == "https://gateway.example.com/inference/v1/drawing/layout/detect"

# -*- coding: utf-8 -*-
"""规则预检/解析 LLM 思考模式配置。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from drawing_review_service.rules.nl_rule_parse.config import LlmConfig, load_llm_config
from drawing_review_service.rules.nl_rule_parse.llm_client import chat_json


def test_thinking_request_fields_off_by_default():
    cfg = LlmConfig(
        api_base_url="http://example/v1",
        api_tokens=["Bearer x"],
        model_name="test",
    )
    assert cfg.enable_thinking is False
    assert cfg.send_thinking_flags is False
    assert cfg.thinking_request_fields() == {
        "chat_template_kwargs": {"enable_thinking": False},
        "enable_thinking": False,
    }


def test_thinking_request_fields_internal_gateway():
    cfg = LlmConfig(
        api_base_url="http://example/v1",
        api_tokens=["Bearer x"],
        model_name="test",
        send_thinking_flags=True,
        enable_thinking=False,
    )
    assert cfg.thinking_request_fields() == {
        "chat_template_kwargs": {"enable_thinking": False},
        "enable_thinking": False,
    }


def test_load_llm_config_enable_thinking_does_not_fallback_to_send_thinking_flags(tmp_path: Path):
    cfg_path = tmp_path / "shared.local.yaml"
    cfg_path.write_text(
        """
llm:
  api_base_url: http://example/v1
  model_name: test-model
  api_tokens:
    - token: Bearer test
  openai_compat:
    send_thinking_flags: true
""",
        encoding="utf-8",
    )
    cfg = load_llm_config(cfg_path)
    assert cfg.send_thinking_flags is True
    assert cfg.enable_thinking is False
    assert cfg.thinking_request_fields()["enable_thinking"] is False


def test_chat_json_sends_explicit_false_for_public_cloud():
    cfg = LlmConfig(
        api_base_url="http://example/v1",
        api_tokens=["Bearer x"],
        model_name="test",
        enable_thinking=False,
        send_thinking_flags=False,
    )
    captured: dict = {}

    def fake_urlopen(req, timeout=0):
        captured["body"] = json.loads(req.data.decode("utf-8"))
        resp = MagicMock()
        resp.read.return_value = json.dumps(
            {"choices": [{"message": {"content": '{"ok": true}'}}]}
        ).encode("utf-8")
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    with patch("urllib.request.urlopen", fake_urlopen):
        out = chat_json("sys", "user", config=cfg, label="preflight")

    assert out == {"ok": True}
    body = captured["body"]
    assert body["enable_thinking"] is False
    assert body["chat_template_kwargs"] == {"enable_thinking": False}


def test_thinking_request_fields_true_requires_send_flags():
    cfg = LlmConfig(
        api_base_url="http://example/v1",
        api_tokens=["Bearer x"],
        model_name="test",
        enable_thinking=True,
        send_thinking_flags=False,
    )
    assert cfg.thinking_request_fields() == {}


def test_thinking_request_fields_true_when_allowed():
    cfg = LlmConfig(
        api_base_url="http://example/v1",
        api_tokens=["Bearer x"],
        model_name="test",
        enable_thinking=True,
        send_thinking_flags=True,
    )
    assert cfg.thinking_request_fields() == {
        "chat_template_kwargs": {"enable_thinking": True},
        "enable_thinking": True,
    }


def test_chat_json_sends_disabled_thinking_for_internal_gateway():
    cfg = LlmConfig(
        api_base_url="http://example/v1",
        api_tokens=["Bearer x"],
        model_name="test",
        enable_thinking=False,
        send_thinking_flags=True,
    )
    captured: dict = {}

    def fake_urlopen(req, timeout=0):
        captured["body"] = json.loads(req.data.decode("utf-8"))
        resp = MagicMock()
        resp.read.return_value = json.dumps(
            {"choices": [{"message": {"content": '{"ok": true}'}}]}
        ).encode("utf-8")
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    with patch("urllib.request.urlopen", fake_urlopen):
        chat_json("sys", "user", config=cfg, label="text_parse")

    body = captured["body"]
    assert body["enable_thinking"] is False
    assert body["chat_template_kwargs"] == {"enable_thinking": False}

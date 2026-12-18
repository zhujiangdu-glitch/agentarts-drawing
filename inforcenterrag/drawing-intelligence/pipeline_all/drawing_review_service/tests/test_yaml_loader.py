"""配置 _include 与深度合并。"""

from __future__ import annotations

from pathlib import Path

from drawing_review_service.config.yaml_loader import load_yaml_with_includes


def test_include_merges_shared_tokens() -> None:
    root = Path(__file__).resolve().parents[2] / "config"
    data = load_yaml_with_includes(root / "review-gateway.yaml")
    assert "llm" in data
    assert data["llm"]["api_tokens"]
    assert data["parse"]["text_extract_service"]["enabled"] is True
    assert data["parse"]["dimension_service"]["enabled"] is True
    assert data["template_config"]["config_schema_service"]["enabled"] is True
    assert data["standards"]["standard_service"]["enabled"] is True
    assert data["logging"]["file"] == "logs/review.log"
    # review-gateway.local.yaml 存在时本机 port 覆盖入库默认值
    assert int((data.get("server") or {}).get("port") or 0) in (8080, 9080)


def test_service_overlay() -> None:
    root = Path(__file__).resolve().parents[2] / "config"
    data = load_yaml_with_includes(root / "text-extract.yaml")
    assert data["server"]["port"] == 8070
    assert "exponential_backoff" in (data.get("vlm") or {}).get("retry", {})
    assert data["queue"]["enabled"] is True

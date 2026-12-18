"""字体 / 颜色库配置测试。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from drawing_review_service.config.loader import load_config
from config_schema_service.style_config.manager import StyleConfigManager, parse_color_input
from drawing_review_service.style_config.manager import StyleConfigManager as GatewayStyleManager


def _cfg(tmp_path: Path):
    return replace(
        load_config(),
        data_dir=tmp_path,
        rules_dir=tmp_path / "rules",
        jobs_dir=tmp_path / "jobs",
        uploads_dir=tmp_path / "uploads",
        standards_dir=tmp_path / "standards",
        template_config_dir=tmp_path / "template_config",
        style_config_dir=tmp_path / "style_config",
    )


def test_style_config_default_seed(tmp_path: Path):
    mgr = StyleConfigManager(_cfg(tmp_path))
    payload = mgr.api_payload()
    assert payload["fonts"]
    assert payload["colors"]
    assert payload["fonts"][0]["name"]
    assert payload["colors"][0]["hex"].startswith("#")
    assert (tmp_path / "style_config" / "config.json").is_file()


def test_style_config_font_crud(tmp_path: Path):
    mgr = StyleConfigManager(_cfg(tmp_path))
    payload = mgr.add_font(name="仿宋GB2312")
    font = next(f for f in payload["fonts"] if f["name"] == "仿宋GB2312")
    entry_id = font["id"]

    payload = mgr.update_font(entry_id, name="仿宋 GB2312")
    updated = next(f for f in payload["fonts"] if f["id"] == entry_id)
    assert updated["name"] == "仿宋 GB2312"

    payload = mgr.remove_font(entry_id)
    assert all(f["id"] != entry_id for f in payload["fonts"])


def test_style_config_color_crud(tmp_path: Path):
    mgr = StyleConfigManager(_cfg(tmp_path))
    payload = mgr.add_color(color="#ff0011")
    color = next(c for c in payload["colors"] if c["hex"] == "#ff0011")
    entry_id = color["id"]

    payload = mgr.add_color(color="r=0,g=0,b=254")
    blue = next(c for c in payload["colors"] if c["hex"] == "#0000fe")

    payload = mgr.update_color(blue["id"], color="#0000ee")
    updated = next(c for c in payload["colors"] if c["id"] == blue["id"])
    assert updated["hex"] == "#0000ee"

    payload = mgr.remove_color(entry_id)
    assert all(c["id"] != entry_id for c in payload["colors"])


def test_style_config_duplicate_font_rejected(tmp_path: Path):
    mgr = StyleConfigManager(_cfg(tmp_path))
    mgr.add_font(name="Blockfont")
    with pytest.raises(ValueError, match="已存在"):
        mgr.add_font(name="blockfont")


def test_parse_color_input_rgb_and_hex():
    assert parse_color_input("#FF0000") == "#ff0000"
    assert parse_color_input("r=255,g=0,b=0") == "#ff0000"


def test_legacy_config_migrated_on_load(tmp_path: Path):
    cfg = _cfg(tmp_path)
    cfg.style_config_dir.mkdir(parents=True, exist_ok=True)
    legacy = {
        "version": 1,
        "fonts": [{"id": "f1", "label_zh": "仿宋", "value": "fangsong"}],
        "colors": [{"id": "c1", "label_zh": "黑色", "value": "black", "hex": "#000000"}],
    }
    (cfg.style_config_dir / "config.json").write_text(
        __import__("json").dumps(legacy, ensure_ascii=False),
        encoding="utf-8",
    )
    mgr = GatewayStyleManager(cfg)
    payload = mgr.api_payload()
    assert payload["version"] == 2
    assert any(f["name"] == "仿宋" for f in payload["fonts"])
    assert any(c["hex"] == "#000000" for c in payload["colors"])

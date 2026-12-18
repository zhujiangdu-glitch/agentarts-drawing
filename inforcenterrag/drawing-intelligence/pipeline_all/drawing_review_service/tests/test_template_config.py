"""模板字段配置测试。"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from drawing_review_service.config.loader import load_config
from drawing_review_service.template_config.extractor import merge_field_lists, normalize_field_names, parse_fields_from_vlm_result
from drawing_review_service.template_config.manager import TemplateConfigManager
from drawing_review_service.template_config.models import TemplateConfig


def test_normalize_field_names_dedup():
    assert normalize_field_names(["图号", "图号", "  比例  ", ""]) == ["图号", "比例"]


def test_merge_field_lists_union():
    assert merge_field_lists(["A", "B"], ["B", "C"]) == ["A", "B", "C"]


def test_parse_fields_from_vlm_result():
    assert parse_fields_from_vlm_result("title_block", {"fields": ["图号"]}) == ["图号"]
    assert parse_fields_from_vlm_result("bom", {"columns": ["序号", "名称"]}) == ["序号", "名称"]


def test_template_config_manager_fields_update(tmp_path: Path):
    cfg = replace(
        load_config(),
        data_dir=tmp_path,
        rules_dir=tmp_path / "rules",
        jobs_dir=tmp_path / "jobs",
        uploads_dir=tmp_path / "uploads",
        standards_dir=tmp_path / "standards",
        template_config_dir=tmp_path / "template_config",
    )
    mgr = TemplateConfigManager(cfg)
    payload = mgr.update_fields("title_block", add_field="图号")
    assert payload["fields"]["title_block"] == ["图号"]
    payload = mgr.update_fields("title_block", add_field="比例")
    assert payload["fields"]["title_block"] == ["图号", "比例"]
    payload = mgr.update_fields("bom", clear=True)
    assert payload["fields"]["bom"] == []


def test_template_config_persist_roundtrip(tmp_path: Path):
    config_path = tmp_path / "template_config" / "config.json"
    config_path.parent.mkdir(parents=True)
    data = {
        "version": 1,
        "fields": {"title_block": ["A"], "bom": [], "revisions": []},
        "templates": [],
        "active_job": None,
    }
    config_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    loaded = TemplateConfig.from_dict(json.loads(config_path.read_text(encoding="utf-8")))
    assert loaded.fields["title_block"] == ["A"]

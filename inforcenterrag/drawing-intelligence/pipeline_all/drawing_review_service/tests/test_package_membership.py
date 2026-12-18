"""规则包多对多归属测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.models.rule_model import NaturalLanguageRule, rule_from_dict
from drawing_review_service.models.package_membership import (
    parse_package_ids_from_dict,
    peer_in_scope,
    rule_belongs_to_package,
)
from drawing_review_service.rules.registry import RuleRegistry


def test_parse_package_ids_from_legacy_dict():
    assert parse_package_ids_from_dict({"package_id": "pkg_a"}) == ["pkg_a"]


def test_parse_package_ids_from_array():
    data = {"package_ids": ["a", "b", "a"]}
    assert parse_package_ids_from_dict(data) == ["a", "b"]


def test_rule_to_dict_emits_package_ids():
    rule = rule_from_dict(
        {
            "rule_id": "r1",
            "name": "测试",
            "rule_type": "TEXT_AREA",
            "target_area_or_class": "title_block",
            "audit_prompt": "x",
            "package_ids": ["p1", "p2"],
        }
    )
    dumped = rule.to_dict()
    assert dumped["package_ids"] == ["p1", "p2"]
    assert dumped["package_id"] == "p1"


def test_peer_in_scope_union():
    assert peer_in_scope(["p1", "p2"], ["p2", "p3"]) is True
    assert peer_in_scope(["p1"], ["p2"]) is False


def test_registry_add_and_remove_packages(tmp_path: Path):
    reg = RuleRegistry(tmp_path)
    rule = reg.create_rule(
        name="R",
        rule_type=__import__(
            "drawing_review_service.models.schemas", fromlist=["RuleType"]
        ).RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="check",
        package_ids=["pkg_a"],
    )
    reg.add_rules_to_packages([rule.rule_id], package_ids=["pkg_b"], remove_from_packages=[])
    loaded = reg.get_rule(rule.rule_id)
    assert loaded is not None
    assert rule_belongs_to_package(loaded.package_ids, "pkg_a")
    assert rule_belongs_to_package(loaded.package_ids, "pkg_b")
    reg.remove_rules_from_package([rule.rule_id], package_id="pkg_a")
    loaded2 = reg.get_rule(rule.rule_id)
    assert loaded2 is not None
    assert not rule_belongs_to_package(loaded2.package_ids, "pkg_a")
    assert rule_belongs_to_package(loaded2.package_ids, "pkg_b")


def test_registry_resolve_package_rule_ids_dedup(tmp_path: Path):
    reg = RuleRegistry(tmp_path)
    rule = reg.create_rule(
        name="R",
        rule_type=__import__(
            "drawing_review_service.models.schemas", fromlist=["RuleType"]
        ).RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="check",
        package_ids=["pkg_a", "pkg_b"],
    )
    ids = reg.resolve_package_rule_ids(["pkg_a", "pkg_b"])
    assert ids == [rule.rule_id]


def test_fork_rule_from_payload(tmp_path: Path):
    reg = RuleRegistry(tmp_path)
    src = reg.create_rule(
        name="源规则",
        rule_type=__import__(
            "drawing_review_service.models.schemas", fromlist=["RuleType"]
        ).RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="check",
        package_ids=["pkg_a"],
    )
    payload = src.to_dict()
    payload["package_ids"] = ["pkg_a"]
    forked = reg.fork_rule_from_payload(src.rule_id, payload)
    assert forked.rule_id != src.rule_id
    assert forked.name == "源规则"
    assert rule_belongs_to_package(forked.package_ids, "pkg_a")
    assert not rule_belongs_to_package(forked.package_ids, "pkg_b")
    assert reg.get_rule(src.rule_id) is not None


def test_fork_rule_from_payload_uses_updated_name(tmp_path: Path):
    reg = RuleRegistry(tmp_path)
    src = reg.create_rule(
        name="源规则",
        rule_type=__import__(
            "drawing_review_service.models.schemas", fromlist=["RuleType"]
        ).RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="check",
        package_ids=["pkg_a", "pkg_b"],
    )
    payload = src.to_dict()
    payload["name"] = "修改后的名称"
    payload["package_ids"] = ["pkg_a"]
    forked = reg.fork_rule_from_payload(src.rule_id, payload)
    assert forked.name == "修改后的名称"
    assert rule_belongs_to_package(forked.package_ids, "pkg_a")
    assert not rule_belongs_to_package(forked.package_ids, "pkg_b")

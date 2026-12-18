from pathlib import Path

import pytest

from drawing_review_service.models.schemas import RuleDefinition, RuleType
from drawing_review_service.rules.packages import RulePackageStore
from drawing_review_service.rules.registry import RuleRegistry


def test_builtin_rule_packages():
    store = RulePackageStore(Path("/tmp/test_packages"))
    pkgs = store.list_packages()
    names = [p["name"] for p in pkgs]
    assert "全部规则" in names
    assert "消防安全组" in names
    assert "结构安全组" in names


def test_create_custom_package(tmp_path: Path):
    store = RulePackageStore(tmp_path / "rules")
    pkg = store.create_package("自定义组")
    assert pkg["name"] == "自定义组"
    assert pkg["package_id"] not in ("all_rules", "fire_safety", "structural_safety")
    assert any(p["name"] == "自定义组" for p in store.list_packages())


def test_create_duplicate_package_name(tmp_path: Path):
    store = RulePackageStore(tmp_path / "rules")
    store.create_package("测试包")
    with pytest.raises(ValueError):
        store.create_package("测试包")


def test_rename_custom_package(tmp_path: Path):
    store = RulePackageStore(tmp_path / "rules")
    pkg = store.create_package("旧名称")
    renamed = store.rename_package(pkg["package_id"], "新名称")
    assert renamed["name"] == "新名称"
    assert any(p["name"] == "新名称" for p in store.list_packages())


def test_rename_all_rules_rejected(tmp_path: Path):
    store = RulePackageStore(tmp_path / "rules")
    with pytest.raises(ValueError):
        store.rename_package("all_rules", "其它名称")


def test_rename_builtin_package_allowed(tmp_path: Path):
    store = RulePackageStore(tmp_path / "rules")
    renamed = store.rename_package("fire_safety", "消防规范组")
    assert renamed["name"] == "消防规范组"
    assert any(p["package_id"] == "fire_safety" and p["name"] == "消防规范组" for p in store.list_packages())


def test_delete_custom_package(tmp_path: Path):
    store = RulePackageStore(tmp_path / "rules")
    pkg = store.create_package("待删除")
    store.delete_package(pkg["package_id"])
    assert not any(p["package_id"] == pkg["package_id"] for p in store.list_packages())


def test_delete_builtin_package_allowed(tmp_path: Path):
    store = RulePackageStore(tmp_path / "rules")
    store.delete_package("fire_safety")
    ids = {p["package_id"] for p in store.list_packages()}
    assert "fire_safety" not in ids
    assert "all_rules" in ids


def test_delete_all_rules_rejected(tmp_path: Path):
    store = RulePackageStore(tmp_path / "rules")
    with pytest.raises(ValueError):
        store.delete_package("all_rules")


def test_rule_new_fields_roundtrip(tmp_path: Path):
    reg = RuleRegistry(tmp_path / "rules")
    rule = reg.create_rule(
        name="测试",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="检查图号",
        package_id="fire_safety",
        drawing_formats=["PDF"],
        modification_suggestion="请补充图号",
        severity="WARNING",
    )
    loaded = reg.get_rule(rule.rule_id)
    assert loaded is not None
    assert loaded.package_id == "fire_safety"
    assert loaded.drawing_formats == ["PDF"]
    assert loaded.modification_suggestion == "请补充图号"
    assert loaded.severity.value == "WARNING"

    data = loaded.to_dict()
    restored = RuleDefinition.from_dict(data)
    assert restored.package_id == "fire_safety"


def test_move_rules_to_package(tmp_path: Path):
    reg = RuleRegistry(tmp_path / "rules")
    r1 = reg.create_rule(
        name="规则1",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="x",
        package_id="all_rules",
    )
    r2 = reg.create_rule(
        name="规则2",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="bom",
        audit_prompt="y",
        package_id="all_rules",
    )
    moved = reg.move_rules_to_package([r1.rule_id, r2.rule_id], package_id="fire_safety")
    assert moved == 2
    assert reg.get_rule(r1.rule_id).package_id == "fire_safety"
    assert reg.get_rule(r2.rule_id).package_id == "fire_safety"


def test_rule_source_field(tmp_path: Path):
    reg = RuleRegistry(tmp_path / "rules")
    rule = reg.create_rule(
        name="测试",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="检查",
        rule_source="enterprise_standard",
        drawing_formats=["PDF", "DWG"],
    )
    loaded = reg.get_rule(rule.rule_id)
    assert loaded.rule_source == "enterprise_standard"
    assert loaded.drawing_formats == ["PDF", "DWG"]

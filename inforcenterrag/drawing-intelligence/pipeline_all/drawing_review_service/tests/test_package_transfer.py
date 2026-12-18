"""规则包 zip 导入 / 导出。"""

from __future__ import annotations

from pathlib import Path

import pytest

from drawing_review_service.models.schemas import RuleType
from drawing_review_service.rules.package_transfer import (
    PackageTransferError,
    build_package_export_zip,
    commit_package_import,
    preview_package_import,
)
from drawing_review_service.rules.packages import RulePackageStore
from drawing_review_service.rules.registry import RuleRegistry


def _setup(tmp_path: Path):
    rules_dir = tmp_path / "rules"
    reg = RuleRegistry(rules_dir)
    pkgs = RulePackageStore(rules_dir)
    return reg, pkgs


def test_export_import_roundtrip_after_delete_package(tmp_path: Path):
    reg, pkgs = _setup(tmp_path)
    pkg = pkgs.create_package("沃能-测试包")
    rule = reg.create_rule(
        name="图样代号须存在且非空",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="要求标题栏须存在「图样代号」字段，且取值非空；否则判错。",
        severity="ERROR",
        package_id=pkg["package_id"],
        modification_suggestion="建议重新制图",
    )

    zip_bytes, filename = build_package_export_zip(reg, pkgs, pkg["package_id"])
    assert filename.endswith(".rules.zip")
    assert zip_bytes[:2] == b"PK"

    # 删包（规则仍在，仅脱离包）
    reg.remove_rules_from_package([rule.rule_id], package_id=pkg["package_id"])
    pkgs.delete_package(pkg["package_id"])
    assert pkgs.get_package(pkg["package_id"]) is None
    assert reg.get_rule(rule.rule_id) is not None

    preview = preview_package_import(reg, pkgs, zip_bytes, on_rule_id_conflict="link")
    assert preview["package"]["final_name"] == "沃能-测试包"
    assert preview["summary"]["link"] == 1

    result = commit_package_import(reg, pkgs, zip_bytes, on_rule_id_conflict="link")
    new_pkg = result["package"]
    assert new_pkg["name"] == "沃能-测试包"
    assert new_pkg["package_id"] != pkg["package_id"]

    linked = reg.get_rule(rule.rule_id)
    assert linked is not None
    assert new_pkg["package_id"] in linked.package_ids


def test_import_renames_when_package_name_exists(tmp_path: Path):
    reg, pkgs = _setup(tmp_path)
    pkg = pkgs.create_package("同名包")
    reg.create_rule(
        name="r1",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="a",
        package_id=pkg["package_id"],
    )
    zip_bytes, _ = build_package_export_zip(reg, pkgs, pkg["package_id"])

    preview = preview_package_import(reg, pkgs, zip_bytes, on_rule_id_conflict="copy")
    assert preview["package"]["final_name"] == "同名包 (2)"
    assert preview["summary"]["copy"] == 1

    result = commit_package_import(reg, pkgs, zip_bytes, on_rule_id_conflict="copy")
    assert result["package"]["name"] == "同名包 (2)"
    # 复制出新规则
    assert result["rules"][0]["action"] == "copy"
    assert result["rules"][0]["rule_id"] != result["rules"][0]["source_rule_id"]


def test_cannot_export_all_rules(tmp_path: Path):
    reg, pkgs = _setup(tmp_path)
    with pytest.raises(PackageTransferError):
        build_package_export_zip(reg, pkgs, "all_rules")

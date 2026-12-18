from pathlib import Path

from drawing_review_service.models.schemas import FewShotExample, RuleType
from drawing_review_service.rules.registry import RuleRegistry


def test_rule_crud(tmp_path: Path):
    reg = RuleRegistry(tmp_path / "rules")
    rule = reg.create_rule(
        name="标题栏检查",
        rule_type=RuleType.TEXT_AREA,
        target_area_or_class="title_block",
        audit_prompt="必须有图号",
    )
    loaded = reg.get_rule(rule.rule_id)
    assert loaded is not None
    assert loaded.name == "标题栏检查"
    assert len(reg.list_rules()) == 1
    assert reg.delete_rule(rule.rule_id)
    assert reg.get_rule(rule.rule_id) is None


def test_store_example_returns_relative_path(tmp_path: Path):
    reg = RuleRegistry(tmp_path / "rules")
    rule = reg.create_rule(
        name="孔检查",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="hole",
        audit_prompt="检查孔标注",
    )
    rel = reg.store_example_image(rule.rule_id, kind="positive", filename="a.png", content=b"x")
    assert rel == f"_examples/{rule.rule_id}/positive/a.png"
    assert not Path(rel).is_absolute()
    assert (reg.rules_dir / rel).is_file()
    assert reg.resolve_example_path(rel)


def test_delete_example(tmp_path: Path):
    reg = RuleRegistry(tmp_path / "rules")
    rule = reg.create_rule(
        name="孔检查",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="hole",
        audit_prompt="检查孔标注",
    )
    img1 = reg.store_example_image(rule.rule_id, kind="positive", filename="a.png", content=b"x")
    img2 = reg.store_example_image(rule.rule_id, kind="positive", filename="b.png", content=b"y")
    rule.few_shot_examples["positive"] = [
        FewShotExample(img_path=img1, description="正例1"),
        FewShotExample(img_path=img2, description="正例2"),
    ]
    reg.save_rule(rule)

    updated = reg.delete_example(rule.rule_id, kind="positive", index=0)
    assert len(updated.few_shot_examples["positive"]) == 1
    assert updated.few_shot_examples["positive"][0].description == "正例2"
    assert reg.resolve_example_path(img1) is None
    assert reg.resolve_example_path(img2)


def test_update_example_description(tmp_path: Path):
    reg = RuleRegistry(tmp_path / "rules")
    rule = reg.create_rule(
        name="孔检查",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="hole",
        audit_prompt="检查孔标注",
    )
    img = reg.store_example_image(rule.rule_id, kind="positive", filename="a.png", content=b"x")
    rule.few_shot_examples["positive"] = [FewShotExample(img_path=img, description="旧描述")]
    reg.save_rule(rule)

    updated = reg.update_example_description(
        rule.rule_id,
        kind="positive",
        index=0,
        description="新描述",
    )
    assert updated.few_shot_examples["positive"][0].description == "新描述"
    reloaded = reg.get_rule(rule.rule_id)
    assert reloaded.few_shot_examples["positive"][0].description == "新描述"
    assert reloaded.few_shot_examples["positive"][0].img_path.startswith("_examples/")

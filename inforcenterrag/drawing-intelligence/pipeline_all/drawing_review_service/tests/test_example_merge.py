from pathlib import Path

from PIL import Image

from drawing_review_service.audit.example_merge import (
    ExampleMergeConfig,
    build_few_shot_pairs,
    merge_example_images,
)
from drawing_review_service.audit.vision_pipeline import _build_few_shot
from drawing_review_service.models.schemas import FewShotExample, RuleDefinition, RuleType


def _make_tile(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (80, 60)) -> None:
    Image.new("RGB", size, color).save(path)


def test_merge_15_positive_into_5_groups(tmp_path: Path):
    examples = []
    for i in range(15):
        p = tmp_path / f"pos_{i:02d}.png"
        _make_tile(p, (i * 10 % 200, 80, 120))
        examples.append(FewShotExample(img_path=str(p), description=f"写法{i + 1}"))

    cfg = ExampleMergeConfig(enabled=True, group_size=3, min_count_to_merge=2, max_total=20)
    merged = merge_example_images(
        examples,
        label_prefix="真值",
        rule_id="r_test",
        cache_dir=tmp_path / "cache",
        cfg=cfg,
    )

    assert len(merged) == 5
    for path, desc in merged:
        assert Path(path).is_file()
        assert "[正例拼图]" in desc
        assert "真值" in desc


def test_single_example_not_merged(tmp_path: Path):
    p = tmp_path / "only.png"
    _make_tile(p, (255, 0, 0))
    ex = FewShotExample(img_path=str(p), description="唯一正例")
    cfg = ExampleMergeConfig()

    out = merge_example_images(
        [ex],
        label_prefix="真值",
        rule_id="r1",
        cache_dir=tmp_path / "cache",
        cfg=cfg,
    )
    assert len(out) == 1
    assert out[0][0] == str(p.resolve())


def test_build_few_shot_pairs_respects_max_total(tmp_path: Path):
    pos = []
    for i in range(6):
        p = tmp_path / f"p{i}.png"
        _make_tile(p, (10, 20, 30))
        pos.append(FewShotExample(img_path=str(p), description=f"d{i}"))

    ref = tmp_path / "ref.png"
    _make_tile(ref, (200, 200, 200))
    few_shot = {
        "reference": [FewShotExample(img_path=str(ref), description="条文说明")],
        "positive": pos,
        "negative": [],
    }
    cfg = ExampleMergeConfig(group_size=3, max_total=3)
    pairs = build_few_shot_pairs("rule_x", few_shot, cache_root=tmp_path / "root", cfg=cfg)
    assert len(pairs) == 3
    assert pairs[0][1].startswith("[标准说明]")


def test_vision_build_few_shot_integration(tmp_path: Path):
    pos_paths = []
    for i in range(4):
        p = tmp_path / f"ex{i}.png"
        _make_tile(p, (50 + i * 40, 100, 150))
        pos_paths.append(str(p))

    rule = RuleDefinition(
        rule_id="merge_rule",
        name="测试",
        rule_type=RuleType.KNOWN_ANNOTATION,
        target_area_or_class="roughness",
        audit_prompt="检查",
        few_shot_examples={
            "positive": [FewShotExample(img_path=p, description=f"样例{i}") for i, p in enumerate(pos_paths)],
        },
    )
    cfg = ExampleMergeConfig(group_size=3, max_total=8)
    pairs = _build_few_shot(rule, merge_cfg=cfg, merge_cache_root=tmp_path / "cache")
    assert len(pairs) == 2
    assert all(Path(p).is_file() for p, _ in pairs)

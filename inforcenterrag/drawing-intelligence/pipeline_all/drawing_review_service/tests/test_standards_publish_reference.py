import json
import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.config.loader import load_config
from drawing_review_service.models.schemas import FewShotExample, RuleType
from drawing_review_service.rules.registry import RuleRegistry
from drawing_review_service.standards.models import DraftRule, ReferenceImage
from drawing_review_service.standards.publish import publish_draft_rules
from drawing_review_service.standards.models import StandardJob, StandardJobStatus


def test_publish_puts_slice_in_reference(tmp_path, monkeypatch):
    cfg = load_config()
    monkeypatch.setattr(cfg, "rules_dir", tmp_path / "rules")
    reg = RuleRegistry(cfg.rules_dir)
    slice_img = tmp_path / "slice.jpg"
    slice_img.write_bytes(b"fake-jpeg")

    job = StandardJob(
        standard_id="s1",
        name="测试标准",
        source_filename="a.pdf",
        source_pdf_path=str(tmp_path / "a.pdf"),
        status=StandardJobStatus.READY,
        draft_rules=[
            DraftRule(
                draft_id="d1",
                candidate_id="c1",
                name="规则1",
                rule_type="TEXT_AREA",
                target_area_or_class="title_block",
                audit_prompt="检查标题栏",
                positive_refs=[
                    ReferenceImage(path=str(slice_img), description="章节切片：3 基本要求", label="slice"),
                ],
                provenance={
                    "title_path": ["3 基本要求"],
                    "clause_ref": "3.2",
                    "section_key": "3",
                },
            ),
        ],
    )

    published, errors = publish_draft_rules(job, ["d1"], reg, package_id="all_rules")
    assert not errors
    assert len(published) == 1
    rule = reg.get_rule(published[0])
    assert rule is not None
    refs = rule.few_shot_examples.get("reference") or []
    assert len(refs) == 1
    assert Path(refs[0].img_path).is_file()
    assert "3 基本要求" in refs[0].description
    assert "3.2" in refs[0].description
    assert not rule.few_shot_examples.get("positive")
    assert rule.rule_source == "standard_management"
    assert (rule.package_id or "all_rules") == "all_rules"
    # P0/P1：发布产物须符合现行 NaturalLanguageRule
    dumped = json.loads((tmp_path / "rules" / f"{published[0]}.json").read_text(encoding="utf-8"))
    assert "batch_size" not in dumped
    assert dumped.get("rule_category") == "natural_language"
    assert dumped.get("target_area_or_class") == "title_block"
    assert dumped.get("text_audit_grain") == "area"
    assert dumped.get("rule_source") == "standard_management"

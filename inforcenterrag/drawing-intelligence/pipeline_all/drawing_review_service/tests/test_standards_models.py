import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.standards.models import DraftRule, ReferenceImage, StandardCandidate


def test_candidate_roundtrip():
    c = StandardCandidate(
        candidate_id="c1",
        slice_id="s1",
        section_key="4.1",
        title_path=["4 图线", "4.1"],
        clause_ref="4.1 表1",
        requirement_text="细实线线宽应符合表1",
        applicability="FEATURE_GEOMETRY",
        executable=False,
        executable_reason="图元特征暂不支持",
        mapping_status="archived",
        reference_images=[ReferenceImage(path="/tmp/t.png", description="表1", label="table")],
    )
    restored = StandardCandidate.from_dict(c.to_dict())
    assert restored.applicability == "FEATURE_GEOMETRY"
    assert restored.reference_images[0].label == "table"


def test_draft_rule_provenance():
    d = DraftRule(
        draft_id="d1",
        candidate_id="c1",
        name="测试规则",
        rule_type="KNOWN_ANNOTATION",
        target_area_or_class="surface_roughness",
        audit_prompt="检查粗糙度",
        positive_refs=[ReferenceImage(path="/tmp/a.png", description="正例")],
        provenance={"standard_name": "GBT 14665"},
    )
    data = d.to_dict()
    assert data["provenance"]["standard_name"] == "GBT 14665"
    assert len(data["positive_refs"]) == 1

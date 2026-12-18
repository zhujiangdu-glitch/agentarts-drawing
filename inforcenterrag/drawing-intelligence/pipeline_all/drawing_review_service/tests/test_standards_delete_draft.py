import json
import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.config.loader import load_config
from drawing_review_service.standards.manager import StandardManager
from drawing_review_service.standards.models import DraftRule, StandardJob, StandardJobStatus


def test_delete_draft(tmp_path, monkeypatch):
    cfg = load_config()
    monkeypatch.setattr(cfg, "standards_dir", tmp_path / "standards")
    mgr = StandardManager(cfg)
    job = StandardJob(
        standard_id="std1",
        name="测试",
        source_filename="a.pdf",
        source_pdf_path=str(tmp_path / "a.pdf"),
        status=StandardJobStatus.READY,
        work_dir=str(tmp_path / "std1"),
        draft_rules=[
            DraftRule(draft_id="d1", candidate_id="c1", name="R1", rule_type="DOCUMENT", target_area_or_class="x", audit_prompt="p1"),
            DraftRule(draft_id="d2", candidate_id="c2", name="R2", rule_type="DOCUMENT", target_area_or_class="y", audit_prompt="p2"),
        ],
    )
    (tmp_path / "std1").mkdir(parents=True)
    (tmp_path / "standards" / "std1").mkdir(parents=True)
    (tmp_path / "standards" / "std1" / "standard.json").write_text(
        json.dumps(job.to_dict(), ensure_ascii=False),
        encoding="utf-8",
    )

    assert mgr.delete_draft("std1", "d1") is True
    reloaded = mgr.get_standard("std1")
    assert reloaded is not None
    assert [d.draft_id for d in reloaded.draft_rules] == ["d2"]

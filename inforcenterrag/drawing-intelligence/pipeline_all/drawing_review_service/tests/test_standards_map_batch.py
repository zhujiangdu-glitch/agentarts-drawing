import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from standard_service.standards.map_rules import map_candidates_to_drafts
from standard_service.standards.models import StandardCandidate


def _cand(i: int) -> StandardCandidate:
    return StandardCandidate(
        candidate_id=f"c{i}",
        slice_id=f"s{i}",
        section_key=str(i),
        title_path=[str(i)],
        clause_ref=f"{i}",
        requirement_text=f"要求{i}",
        applicability="TEXT_AREA",
        executable=True,
        executable_reason="",
        mapping_status="deferred",
        reference_images=[],
        raw_extract={},
    )


def test_map_batches_parallel_and_ordered(monkeypatch):
    cands = [_cand(i) for i in range(1, 8)]  # 7 → batch_size=3 → 3 batches
    active = 0
    peak = 0
    lock = threading.Lock()
    call_sizes = []

    class _FakeLlm:
        def chat_json(self, system, user):
            nonlocal active, peak
            # 从 JSON 里数 candidate_id
            n = user.count('"candidate_id"')
            with lock:
                active += 1
                peak = max(peak, active)
                call_sizes.append(n)
            time.sleep(0.05)
            # 为本批每个候选产一条草稿
            import json
            import re

            m = re.search(r"【候选要求 JSON】\n(\[.*\])", user, re.S)
            payload = json.loads(m.group(1)) if m else []
            with lock:
                active -= 1
            return {
                "draft_rules": [
                    {
                        "candidate_id": p["candidate_id"],
                        "name": f"r-{p['candidate_id']}",
                        "rule_type": "TEXT_AREA",
                        "target_area_or_class": "technical_requirements",
                        "audit_prompt": f"检查{p['candidate_id']}",
                        "severity": "WARNING",
                    }
                    for p in payload
                ]
            }

    monkeypatch.setattr(
        "standard_service.standards.map_rules.fetch_template_fields",
        lambda *a, **k: [],
    )
    monkeypatch.setattr(
        "standard_service.standards.map_rules._catalog_lines_annotation",
        lambda: "- x: x",
    )

    out = map_candidates_to_drafts(
        cands,
        standard_name="STD",
        standard_id="sid",
        llm=_FakeLlm(),
        batch_size=3,
        max_workers=2,
    )
    assert [d.candidate_id for d in out] == [f"c{i}" for i in range(1, 8)]
    assert peak <= 2
    assert peak >= 2
    assert sorted(call_sizes) == [1, 3, 3]

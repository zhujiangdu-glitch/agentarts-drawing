"""解析/审核轨耗时字段序列化。"""

from drawing_review_service.models.parse_state import (
    AuditTrackState,
    ParseTrackState,
    iso_elapsed_sec,
)


def test_parse_track_timing_roundtrip() -> None:
    ps = ParseTrackState(
        text="done",
        annotations="done",
        text_elapsed_sec=418.2,
        annotations_elapsed_sec=96.1,
        text_cad_elapsed_sec=82.0,
        annotations_cad_elapsed_sec=82.0,
        text_started_at="2026-11-03T09:24:15+00:00",
    )
    loaded = ParseTrackState.from_dict(ps.to_dict())
    assert loaded.text_elapsed_sec == 418.2
    assert loaded.text_cad_elapsed_sec == 82.0
    assert loaded.annotations_elapsed_sec == 96.1


def test_legacy_parse_status_without_timing() -> None:
    loaded = ParseTrackState.from_dict({"text": "done", "annotations": "done"})
    assert loaded.text_elapsed_sec == 0.0
    assert loaded.text_cad_elapsed_sec == 0.0


def test_audit_timing_roundtrip() -> None:
    aus = AuditTrackState(text="done", annotations="skipped", text_elapsed_sec=35.4)
    loaded = AuditTrackState.from_dict(aus.to_dict())
    assert loaded.text_elapsed_sec == 35.4
    assert loaded.annotations_elapsed_sec == 0.0


def test_iso_elapsed_sec_empty() -> None:
    assert iso_elapsed_sec("") == 0.0
    assert iso_elapsed_sec("not-a-date") == 0.0

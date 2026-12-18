import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from drawing_review_service.standards.extract import _is_auth_error, extract_candidates_from_manifest


def test_is_auth_error_http():
    resp = MagicMock()
    resp.status_code = 401
    err = requests.HTTPError(response=resp)
    assert _is_auth_error(err) is True


def _make_slice_manifest(tmp_path, n: int = 1):
    slice_dir = tmp_path / "out"
    (slice_dir / "slices").mkdir(parents=True)
    slices = []
    for i in range(1, n + 1):
        rel = f"slices/s{i}.jpg"
        (slice_dir / rel).write_bytes(b"\xff\xd8\xff")
        slices.append(
            {
                "slice_id": f"s{i}",
                "section_key": str(2 + i),
                "title_path": [f"{2 + i} 要求"],
                "raw_title": str(2 + i),
                "image": rel,
                "content_empty": False,
            }
        )
    return {"slices": slices}, slice_dir


def test_extract_raises_on_auth_error(tmp_path):
    manifest, slice_dir = _make_slice_manifest(tmp_path, n=1)

    resp = MagicMock()
    resp.status_code = 401
    http_err = requests.HTTPError(response=resp)

    def _fake_vlm(**kwargs):
        raise http_err

    import standard_service.standards.extract as mod

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(mod, "vlm_chat_json", _fake_vlm)
    try:
        with pytest.raises(ValueError, match="鉴权失败"):
            extract_candidates_from_manifest(
                manifest,
                slice_dir,
                api_base_url="http://example/v1",
                model_name="m",
                api_token="Bearer bad",
            )
    finally:
        monkeypatch.undo()


def test_extract_parallel_preserves_order_and_limits_concurrency(tmp_path):
    manifest, slice_dir = _make_slice_manifest(tmp_path, n=4)
    active = 0
    peak = 0
    lock = threading.Lock()

    def _fake_vlm(**kwargs):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        user = ""
        for part in (kwargs.get("user_text") or "").split():
            if part.startswith("s"):
                user = part
                break
        # user_text 含 slice_id；按路径兜底
        paths = kwargs.get("image_paths") or []
        sid = Path(paths[0]).stem if paths else "s0"
        with lock:
            active -= 1
        return {
            "candidates": [
                {
                    "clause_ref": sid,
                    "requirement_text": f"req-{sid}",
                    "applicability": "DOCUMENT",
                    "executable": False,
                }
            ]
        }

    import standard_service.standards.extract as mod

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(mod, "vlm_chat_json", _fake_vlm)
    try:
        out = extract_candidates_from_manifest(
            manifest,
            slice_dir,
            api_base_url="http://example/v1",
            model_name="m",
            api_token="Bearer x",
            max_workers=2,
        )
    finally:
        monkeypatch.undo()

    assert [c.requirement_text for c in out] == [
        "req-s1",
        "req-s2",
        "req-s3",
        "req-s4",
    ]
    assert peak <= 2
    assert peak >= 2

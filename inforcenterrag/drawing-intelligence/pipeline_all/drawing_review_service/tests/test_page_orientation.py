"""gateway 方向校正 fail-open 单测。"""

from pathlib import Path
from unittest.mock import MagicMock

from drawing_review_service.parse.orientation_client import OrientationServiceError
from drawing_review_service.parse.page_orientation import normalize_page_orientation


class _Cfg:
    orientation_service_enabled = True
    orientation_service_base_url = "http://127.0.0.1:8069"
    orientation_service_timeout_sec = 60


def test_normalize_fail_open_uses_source(tmp_path):
    src = tmp_path / "page.png"
    src.write_bytes(b"png")
    client = MagicMock()
    client.correct_auto.side_effect = OrientationServiceError("service down")

    result = normalize_page_orientation(
        str(src),
        tmp_path / "orient",
        review_cfg=_Cfg(),
        client=client,
    )
    assert result.parse_image_path == str(src.resolve())
    assert result.artifacts.get("orientation_failed") == "true"
    orient_json = Path(result.artifacts["orientation_json"])
    assert orient_json.is_file()


def test_normalize_disabled_passthrough(tmp_path):
    src = tmp_path / "page.png"
    src.write_bytes(b"png")
    cfg = _Cfg()
    cfg.orientation_service_enabled = False

    result = normalize_page_orientation(str(src), tmp_path / "orient", review_cfg=cfg)
    assert result.parse_image_path == str(src.resolve())
    assert result.artifacts.get("orientation_enabled") == "false"


def test_normalize_success_uses_upright(tmp_path):
    src = tmp_path / "page.png"
    upright = tmp_path / "orient" / "page_upright.png"
    src.write_bytes(b"png")
    upright.parent.mkdir(parents=True, exist_ok=True)
    upright.write_bytes(b"upright")

    client = MagicMock()
    client.correct_auto.return_value = {
        "input_mode": "path",
        "upright_image_path": str(upright),
        "detected_rotation_deg": 90,
        "correction_rotation_deg": 90,
        "correction_applied": True,
        "fallback": None,
        "vote_counts": {"0": 1, "90": 4, "180": 0, "270": 0},
        "tie_break": False,
        "n_table_note": 5,
        "n_used": 5,
        "orientation_json": str(tmp_path / "orient" / "orientation.json"),
        "elapsed_sec": 1.2,
    }

    result = normalize_page_orientation(
        str(src),
        tmp_path / "orient",
        review_cfg=_Cfg(),
        client=client,
    )
    assert result.parse_image_path == str(upright.resolve())
    assert result.meta["detected_rotation_deg"] == 90


def test_normalize_upload_downloads_upright(tmp_path):
    src = tmp_path / "page.png"
    upright = tmp_path / "orient" / "page_upright.png"
    src.write_bytes(b"png")

    client = MagicMock()
    client.correct_auto.return_value = {
        "input_mode": "upload",
        "work_id": "abc123",
        "detected_rotation_deg": 90,
        "correction_applied": True,
        "artifact_urls": {"upright": "http://127.0.0.1:8069/v1/orientation/artifacts/abc123/upright"},
    }
    client.download_upright.return_value = str(upright.resolve())

    result = normalize_page_orientation(
        str(src),
        tmp_path / "orient",
        review_cfg=_Cfg(),
        client=client,
    )
    client.download_upright.assert_called_once()
    assert result.parse_image_path == str(upright.resolve())

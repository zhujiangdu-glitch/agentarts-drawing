# -*- coding: utf-8 -*-
"""OCR 权重 registry 与 dimension 配置解析（检测/识别对称 model_id）。"""

from __future__ import annotations

import sys
from pathlib import Path

_PIPELINE_ALL = Path(__file__).resolve().parents[2]
if str(_PIPELINE_ALL) not in sys.path:
    sys.path.insert(0, str(_PIPELINE_ALL))

from dimension_service.modules.ocr.config import build_ocr_engine_config


def test_resolve_dimension_ocr_rec_directory():
    from pipeline_shared.model_registry import default_registry_path, try_resolve_model_weights

    if not default_registry_path().is_file():
        return
    path = try_resolve_model_weights("dimension_ocr_rec")
    assert path is not None and path.is_dir()
    assert (path / "inference.pdiparams").is_file()


def test_build_ocr_config_finetuned_recognition():
    cfg = build_ocr_engine_config(
        {
            "ocr": {
                "text_recognition_model_id": "dimension_ocr_rec",
                "text_recognition_model_name": "PP-OCRv5_server_rec",
                "inference": "http",
            }
        }
    )
    assert cfg.text_recognition_model_dir == ""
    assert not cfg.text_detection_model_dir


def test_build_ocr_config_official_recognition_when_model_id_null():
    cfg = build_ocr_engine_config(
        {
            "ocr": {
                "text_recognition_model_id": None,
                "text_recognition_model_name": "PP-OCRv5_server_rec",
            }
        }
    )
    assert cfg.text_recognition_model_dir == ""


def test_build_ocr_config_official_detection_and_recognition():
    cfg = build_ocr_engine_config(
        {
            "ocr": {
                "text_detection_model_id": None,
                "text_recognition_model_id": None,
            }
        }
    )
    assert cfg.text_detection_model_dir == ""
    assert cfg.text_recognition_model_dir == ""


if __name__ == "__main__":
    test_resolve_dimension_ocr_rec_directory()
    test_build_ocr_config_finetuned_recognition()
    test_build_ocr_config_official_recognition_when_model_id_null()
    test_build_ocr_config_official_detection_and_recognition()
    print("all ok")

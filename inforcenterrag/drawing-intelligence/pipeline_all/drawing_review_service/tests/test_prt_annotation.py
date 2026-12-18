"""Gateway PRT 标注轨编排测试。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from drawing_review_service.parse.dimension_client import DimensionServiceClient, DimensionServiceConfig
from drawing_review_service.parse.prt_annotation import parse_prt_annotations


@pytest.fixture
def dimension_client():
    return DimensionServiceClient(DimensionServiceConfig(base_url="http://127.0.0.1:8068"))


def test_parse_prt_annotations_calls_prt_extract(tmp_path, dimension_client):
    prt = tmp_path / "170000135.prt"
    prt.write_bytes(b"prt")
    work = tmp_path / "parse"
    work.mkdir()

    cad_art = MagicMock()
    cad_art.parse_job_id = "job-1"
    cad_art.page_count = 1
    cad_art.pdf_path = tmp_path / "drawing.pdf"
    cad_art.dimensions_json_path = tmp_path / "dimensions.json"
    cad_art.text_json_path = tmp_path / "text.json"
    cad_art.source_format = "PRT"
    cad_art.pdf_path.write_bytes(b"pdf")
    cad_art.dimensions_json_path.write_text("[]", encoding="utf-8")
    page_png = tmp_path / "page.png"
    from PIL import Image

    Image.new("RGB", (20, 20), (255, 255, 255)).save(page_png)

    doc = {
        "elapsed_sec": 1.2,
        "pages": [
            {
                "page_index": 1,
                "image_path": str(page_png),
                "rows": [
                    {
                        "source": "CAD",
                        "content": "10",
                        "detection_box": "1,2,3,4",
                        "xyxy": [1, 2, 3, 4],
                        "dimension_attribute_ids": ["linear_dimension"],
                    }
                ],
            }
        ],
    }

    with patch.object(dimension_client, "extract_prt_by_path", return_value=doc) as mock_extract:
        anns, artifacts, img = parse_prt_annotations(
            prt_path=prt,
            work_dir=work,
            dimension_client=dimension_client,
            review_cfg=MagicMock(),
            cad_art=cad_art,
            job_id="j1",
            job_label="170000135",
        )

    mock_extract.assert_called_once()
    assert len(anns) == 1
    assert anns[0].content == "10"
    assert artifacts["dimension_source_type"] == "prt"
    assert img.endswith("page.png")

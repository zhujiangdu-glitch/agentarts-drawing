"""特殊符号检测可视化落盘（含 resident 实例路径）。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from dimension_service.modules.symbol_detection.detector import SymbolDetector


def test_run_saves_viz_when_paths_given_despite_resident_viz_flags(tmp_path):
    """常驻实例 viz.save_bbox=false 时，调用方传 path 仍应落盘。"""
    img_path = tmp_path / "masked.png"
    Image.new("RGB", (64, 64), color=(255, 255, 255)).save(img_path)
    bbox_path = tmp_path / "yolo_symbols.png"
    json_path = tmp_path / "yolo_dets.json"

    detector = SymbolDetector(
        {
            "weights": "dummy.pt",
            "visualization": {"save_bbox": False, "save_json": False, "line_width": 3},
        },
        model=MagicMock(names={0: "孔标注"}),
    )
    fake_dets = [
        {
            "xyxy": [1.0, 2.0, 10.0, 12.0],
            "class_name": "孔标注",
            "confidence": 0.9,
        }
    ]

    with patch.object(detector, "detect_on_image", return_value=fake_dets):
        with patch(
            "dimension_service.modules.symbol_detection.detector.plot_detection_boxes"
        ) as plot_mock:
            res = detector.run(
                img_path,
                Image.open(img_path),
                str(tmp_path / "crops"),
                save_bbox_path=str(bbox_path),
                save_json_path=str(json_path),
                visualization={"line_width": 5},
            )

    plot_mock.assert_called_once()
    assert plot_mock.call_args[0][3] == str(bbox_path)
    assert plot_mock.call_args[1]["line_width"] == 5
    assert res.viz_paths["bbox"] == str(bbox_path)
    assert res.viz_paths["json"] == str(json_path)
    assert Path(json_path).is_file()

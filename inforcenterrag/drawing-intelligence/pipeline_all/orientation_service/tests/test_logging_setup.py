"""logging_setup 单测。"""

from pathlib import Path

from orientation_service.config.loader import OrientationServiceConfig
from orientation_service.utils.logging_setup import setup_logging_from_config


def test_setup_logging_from_config(tmp_path):
    cfg = OrientationServiceConfig(
        config_path=tmp_path / "cfg.yaml",
        host="127.0.0.1",
        port=8069,
        public_base_url="http://test:8069",
        base_dir=tmp_path / "data",
        layout_base_url="http://127.0.0.1:8068",
        layout_mode="path",
        layout_conf=0.5,
        layout_timeout_sec=60,
        vote_top_k=5,
        vote_classes=("table", "note"),
        layout_box_pad=8,
        paddle_device=None,
        paddle_model_name="PP-LCNet_x1_0_doc_ori",
        paddle_inference="http",
        upright_filename="page_upright.png",
        raw={
            "logging": {
                "dir": str(tmp_path / "logs"),
                "file": "test_orientation.log",
                "level": "INFO",
                "console": False,
            }
        },
    )
    log_path = setup_logging_from_config(cfg, force=True)
    assert log_path == (tmp_path / "logs" / "test_orientation.log").resolve()
    assert log_path.is_file()

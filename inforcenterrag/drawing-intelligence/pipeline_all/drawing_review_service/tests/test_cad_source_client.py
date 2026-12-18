"""CAD 源图纸客户端：PRT 多文件上传约定。"""

from pathlib import Path

from drawing_review_service.parse.cad_source_client import (
    CadSourceServiceClient,
    format_cad_failure,
)


def test_prt_upload_paths_dedupe_and_order(tmp_path):
    main = tmp_path / "a-dwg1.prt"
    model = tmp_path / "model.prt"
    main.write_bytes(b"a")
    model.write_bytes(b"b")
    paths = CadSourceServiceClient._prt_upload_paths(main, [model, main])
    assert paths == [main, model]


def test_prt_upload_paths_single():
    main = Path("/tmp/x-dwg1.prt")
    assert CadSourceServiceClient._prt_upload_paths(main, []) == [main]


def test_format_cad_failure_keeps_message_short():
    text = format_cad_failure(
        {
            "jobId": "cad-1",
            "sourceFileName": "a.dwg",
            "message": "exe 返回失败",
            "exitCode": 3221225725,
            "error": "Progress: 1%\n" * 200,
        }
    )
    assert "CAD 源图纸解析失败" in text
    assert "a.dwg" in text
    assert "cad-1" in text
    assert "exe 返回失败" in text
    assert "栈溢出" in text
    assert "Progress" not in text

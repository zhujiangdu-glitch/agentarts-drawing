"""页面契约与编排链。不加载检测模型。"""

from __future__ import annotations

import asyncio
import base64
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from drawing_recognize.app import create_app
from drawing_recognize.schemas.page_result import build_parse_payload, wrap_text_areas


class ApiResponse:
    def __init__(self, status_code: int, text: str) -> None:
        self.status_code = status_code
        self.text = text

    def json(self) -> Any:
        return json.loads(self.text)


class ApiClient:
    """当前环境的同步 TestClient 与 httpx 0.28 不兼容，改为异步传输。"""

    def __init__(self, app: Any) -> None:
        self.app = app

    def request(self, method: str, url: str, **kwargs: Any) -> ApiResponse:
        async def _go() -> ApiResponse:
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
                response = await http.request(method, url, **kwargs)
                return ApiResponse(response.status_code, response.text)

        return asyncio.run(_go())

    def get(self, url: str, **kwargs: Any) -> ApiResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> ApiResponse:
        return self.request("POST", url, **kwargs)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> ApiClient:
    monkeypatch.setenv("DRAWING_RECOGNIZE_DATA", str(tmp_path))
    return ApiClient(create_app())


def test_wrap_text_areas_accepts_flat_and_nested() -> None:
    wrapped = wrap_text_areas(
        {
            "title_block": [{"label": "图号", "value": "A-1", "box_page_norm": [0, 0, 10, 10]}],
            "technical_requirements": {"items": ["未注公差按 GB/T 1804"]},
        }
    )
    assert wrapped["title_block"]["count"] == 1
    assert wrapped["title_block"]["items"][0]["label"] == "图号"
    assert wrapped["technical_requirements"]["items"] == ["未注公差按 GB/T 1804"]
    assert wrapped["bom"]["items"] == []


def test_parse_payload_keeps_page_box_fields() -> None:
    payload = build_parse_payload(
        page_1based=2,
        source_path="D:/drawings/a.pdf",
        source_filename="a.pdf",
        text_areas={"bom": [{"name": "螺栓", "box_page_norm": [1, 2, 3, 4]}]},
        page_size={"width": 2480, "height": 3508},
        text_area_regions={"bom": {"box_page_norm": [1, 2, 3, 4]}},
        pipeline_status="done",
    )
    assert payload["page_1based"] == 2
    assert payload["page_size"]["width"] == 2480
    assert payload["text_areas"]["bom"]["items"][0]["box_page_norm"] == [1, 2, 3, 4]
    assert payload["text_area_regions"]["bom"]["box_page_norm"][0] == 1


def test_page_and_health(client: ApiClient) -> None:
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["service"] == "drawing_recognize"
    page = client.get("/")
    assert page.status_code == 200
    assert "二维图纸识别" in page.text
    assert 'value="/api/dimension"' in page.text
    assert 'value="/api/text"' in page.text
    assert 'href="http://10.0.66.88:8870/"' in page.text
    assert client.get("/app.js").status_code == 200
    assert client.get("/style.css").status_code == 200
    assert client.get("/assets/pdfjs/pdf.worker.min.js").status_code == 200


def test_text_job_contract(client: ApiClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_extract(file_path: str, page: int = 1, work_root: Path | None = None) -> dict:
        return build_parse_payload(
            page_1based=page,
            source_path=file_path,
            source_filename=Path(file_path).name,
            text_areas={"title_block": [{"label": "名称", "value": "支架"}]},
            page_size={"width": 1000, "height": 800},
            pipeline_status="done",
        )

    class _FakeTextTool:
        def invoke(self, args: dict) -> dict:
            return fake_extract(args["file_path"], page=int(args.get("page") or 1))

    monkeypatch.setattr("drawing_recognize.jobs.extract_text_regions", _FakeTextTool())

    staged = client.post(
        "/api/text/api/upload/inspect-batch",
        files=[("files", ("demo.png", b"\x89PNG\r\n", "image/png"))],
    )
    assert staged.status_code == 200
    staged_path = staged.json()["files"][0]["staged_path"]
    assert staged_path.startswith("staged/")
    assert ":" not in staged_path

    created = client.post(
        "/api/text/api/jobs",
        json={"image_path": staged_path, "rule_ids": [], "parse_tracks": ["text"], "pages": "1"},
    )
    assert created.status_code == 200
    body = created.json()
    job_id = body["jobs"][0]["job_id"]

    status = "PARSING"
    for _ in range(50):
        current = client.get(f"/api/text/api/jobs/{job_id}")
        status = current.json()["status"]
        if status in {"DONE", "FAILED"}:
            break
        time.sleep(0.02)
    assert status == "DONE"

    parsed = client.get(f"/api/text/api/jobs/{job_id}/parse")
    assert parsed.status_code == 200
    assert parsed.json()["text_areas"]["title_block"]["items"][0]["value"] == "支架"
    assert parsed.json()["page_size"]["height"] == 800


def test_dimension_upload_uses_tool(client: ApiClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_extract(file_path: str, pages=None, *, save_artifacts: bool = True, work_root=None) -> dict:
        return {
            "source_path": file_path,
            "source_type": "image",
            "page_count": 1,
            "elapsed_sec": 0.2,
            "pages": [
                {
                    "page_index": 1,
                    "rows": [
                        {
                            "region": "drawing",
                            "content": "Φ12",
                            "detection_box": "10,20,30,40",
                        }
                    ],
                }
            ],
        }

    class _FakeDimensionTool:
        def invoke(self, args: dict) -> dict:
            return fake_extract(args["file_path"], pages=[args.get("page")])

    monkeypatch.setattr("drawing_recognize.routes.dimension.extract_drawing_dimensions", _FakeDimensionTool())
    response = client.post(
        "/api/dimension/v1/dimension/extract/upload",
        files={"file": ("part.png", b"\x89PNG\r\n", "image/png")},
        data={"save_artifacts": "true"},
    )
    assert response.status_code == 200
    row = response.json()["pages"][0]["rows"][0]
    assert row["content"] == "Φ12"
    assert row["detection_box"] == "10,20,30,40"


def test_langgraph_agent_calls_both_tools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DRAWING_RECOGNIZE_DATA", str(tmp_path))
    monkeypatch.setenv("MODEL_API_KEY", "")

    class _DrawingTool:
        def invoke(self, args: dict) -> dict:
            return {"pages": [{"page_index": args["page"], "rows": [{"content": "10"}]}]}

    class _TextTool:
        def invoke(self, args: dict) -> dict:
            return {"page_1based": args["page"], "text_areas": {"title_block": {"count": 0, "items": []}}}

    monkeypatch.setattr("drawing_recognize.agent.extract_drawing_dimensions", _DrawingTool())
    monkeypatch.setattr("drawing_recognize.agent.extract_text_regions", _TextTool())
    from drawing_recognize.agent import DrawingRecognizeAgent

    source = tmp_path / "a.png"
    source.write_bytes(b"png")
    result = DrawingRecognizeAgent().run("请识别", file_path=str(source), page=1)
    assert result["status"] == "success"
    assert result["drawing"]["pages"][0]["rows"][0]["content"] == "10"
    assert result["text"]["page_1based"] == 1
    assert "绘图区标注 1 条" in result["response"]


def test_invocations_and_ping(client: ApiClient, monkeypatch: pytest.MonkeyPatch) -> None:
    class _Agent:
        def run(self, message: str, *, file_path: str = "", page: int = 1) -> dict:
            return {
                "response": f"收到:{message}",
                "status": "success",
                "drawing": {},
                "text": {"page_1based": page, "file_path": file_path},
            }

    monkeypatch.setattr("drawing_recognize.app.get_agent", lambda: _Agent())
    ping = client.get("/ping")
    assert ping.status_code == 200
    assert ping.json()["status"] == "Healthy"
    called = client.post("/invocations", json={"prompt": "识别这张图", "file_path": "D:/a.png", "page": 2})
    assert called.status_code == 200
    body = called.json()
    assert body["status"] == "success"
    assert body["response"] == "收到:识别这张图"
    assert body["text"]["page_1based"] == 2


def test_upload_then_recognize_by_file_id(client: ApiClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    class _Agent:
        def run(self, message: str, *, file_path: str = "", page: int = 1) -> dict:
            seen["message"] = message
            seen["file_path"] = file_path
            seen["page"] = page
            return {"response": "识别完成", "status": "success", "drawing": {"pages": []}, "text": {}}

    monkeypatch.setattr("drawing_recognize.app.get_agent", lambda: _Agent())
    content = b"%PDF-1.4 demo"
    uploaded = client.post(
        "/invocations/files",
        json={"filename": "drawing.pdf", "file_base64": base64.b64encode(content).decode("ascii")},
    )
    assert uploaded.status_code == 200
    uploaded_body = uploaded.json()
    assert uploaded_body["status"] == "success"
    file_id = uploaded_body["file_id"]
    stored = tmp_path / "uploads" / file_id / "source.pdf"
    assert stored.read_bytes() == content

    recognized = client.post(
        "/invocations/recognize",
        json={"file_id": file_id, "message": "请识别标题栏", "page": 2},
    )
    assert recognized.status_code == 200
    result = recognized.json()
    assert result["status"] == "success"
    assert result["response"] == "识别完成"
    assert result["file_id"] == file_id
    assert result["drawing"] == {"pages": []}
    assert seen["message"] == "请识别标题栏"
    assert seen["page"] == 2
    assert seen["file_path"] == f"uploads/{file_id}/source.pdf"


def test_upload_rejects_unknown_type_and_missing_file(client: ApiClient) -> None:
    rejected = client.post(
        "/files",
        json={"filename": "note.txt", "file_base64": base64.b64encode(b"hello").decode("ascii")},
    )
    assert rejected.json()["status"] == "error"
    missing = client.post("/recognize", json={"message": "识别"})
    assert missing.json()["status"] == "error"
    absent = client.post("/invocations/recognize", json={"file_id": "a" * 32})
    assert absent.json()["response"].startswith("文件不存在")


def test_multipart_upload_returns_file_id(client: ApiClient, tmp_path: Path) -> None:
    uploaded = client.post("/invocations/files", files={"file": ("part.png", b"\x89PNG\r\n", "image/png")})
    body = uploaded.json()
    assert body["status"] == "success"
    assert (tmp_path / "uploads" / body["file_id"] / "source.png").is_file()

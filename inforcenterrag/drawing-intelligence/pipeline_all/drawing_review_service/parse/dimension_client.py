"""[GATEWAY-PROXY] 尺寸/标注识别远程服务 HTTP 客户端。

对接 ``pipeline_all/dimension_service``（默认 :8068）。
enabled=true 时由 review-gateway 经本 client 调用。
提取优先 ``POST /v1/jobs`` + 轮询（ARQ）；接口不可用时回退 ``/v1/dimension/extract/upload``。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = frozenset({429, 502, 503, 504})
_DEFAULT_MAX_RETRIES = 3
_DEFAULT_RETRY_BASE_SEC = 2.0


@dataclass(frozen=True)
class DimensionServiceConfig:
    base_url: str
    timeout_sec: int = 180
    save_artifacts: bool = True


class DimensionServiceError(RuntimeError):
    """尺寸识别服务调用失败。"""


class DimensionServiceClient:
    def __init__(self, cfg: DimensionServiceConfig) -> None:
        self.cfg = cfg
        self.base_url = (cfg.base_url or "").rstrip("/")

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _request_with_retry(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[Dict[str, Any]] = None,
        files: Optional[Dict[str, Any]] = None,
        data: Optional[Dict[str, Any]] = None,
    ) -> requests.Response:
        if not self.base_url:
            raise DimensionServiceError("未配置 dimension_service.base_url")

        url = self._url(path)
        last_err: Optional[Exception] = None
        for attempt in range(_DEFAULT_MAX_RETRIES + 1):
            try:
                resp = requests.request(
                    method,
                    url,
                    json=json_body,
                    files=files,
                    data=data,
                    timeout=self.cfg.timeout_sec,
                )
                if resp.status_code in _RETRYABLE_STATUS and attempt < _DEFAULT_MAX_RETRIES:
                    delay = _DEFAULT_RETRY_BASE_SEC * (2**attempt)
                    logger.warning(
                        "dimension 服务 %s %s -> %s，%.1fs 后重试 (%d/%d)",
                        method,
                        path,
                        resp.status_code,
                        delay,
                        attempt + 1,
                        _DEFAULT_MAX_RETRIES,
                    )
                    time.sleep(delay)
                    continue
                return resp
            except requests.RequestException as e:
                last_err = e
                if attempt >= _DEFAULT_MAX_RETRIES:
                    break
                delay = _DEFAULT_RETRY_BASE_SEC * (2**attempt)
                logger.warning(
                    "dimension 服务请求异常 %s %s: %s，%.1fs 后重试",
                    method,
                    path,
                    e,
                    delay,
                )
                time.sleep(delay)
        raise DimensionServiceError(f"dimension 服务请求失败: {last_err}") from last_err

    def health(self) -> bool:
        try:
            resp = self._request_with_retry("GET", "/health")
            if resp.status_code != 200:
                return False
            data = resp.json()
            return str(data.get("status") or "").lower() == "ok"
        except Exception:
            logger.exception("dimension 服务 health 检查失败")
            return False

    def fetch_attribute_types(self) -> Dict[str, Any]:
        resp = self._request_with_retry("GET", "/v1/dimension/attribute-types")
        if resp.status_code != 200:
            raise DimensionServiceError(
                f"获取属性池失败 HTTP {resp.status_code}: {(resp.text or '')[:300]}"
            )
        data = resp.json()
        if not isinstance(data, dict):
            raise DimensionServiceError("属性池响应格式无效")
        return data

    def extract_by_upload(
        self,
        image_path: str | Path,
        *,
        pages: Optional[str] = None,
        output_dir: Optional[str | Path] = None,
        job_id: str = "",
        job_label: str = "",
        poll_interval_sec: float = 2.0,
    ) -> Dict[str, Any]:
        """识别单页图：优先 ``POST /v1/jobs`` 排队轮询；失败则回退 multipart upload。

        Args:
            image_path: 待识别图像路径（PNG/JPEG）。
            pages: 可选页码参数，透传给 upload 接口。
            output_dir: 产物输出目录；走 jobs 时写入服务端共享盘路径。
            job_id: 任务 ID（可空）。
            job_label: 任务展示名（可空）。
            poll_interval_sec: 异步任务轮询间隔（秒）。

        Returns:
            尺寸服务返回的文档字典（含 pages / rows 等）。

        Raises:
            FileNotFoundError: 图像不存在。
            DimensionServiceError: 识别失败或响应无效。
        """
        path = Path(image_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"图像不存在: {path}")

        # 同机共享盘：走 ARQ jobs（与 text-extract 对齐）
        try:
            return self._extract_via_jobs(
                path,
                output_dir=output_dir,
                job_id=job_id,
                job_label=job_label,
                poll_interval_sec=poll_interval_sec,
            )
        except DimensionServiceError as e:
            msg = str(e)
            # 仅接口缺失 / 入队失败时回退同步 upload；识别失败与超时不回退
            fallbackable = any(
                tip in msg
                for tip in ("404", "不可达", "入队失败", "请求失败", "Connection")
            )
            if not fallbackable:
                raise
            logger.warning("dimension /v1/jobs 不可用，回退 upload: %s", e)
        except Exception as e:
            logger.warning("dimension /v1/jobs 异常，回退 upload: %s", e)

        mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        with path.open("rb") as fh:
            files = {"file": (path.name, fh, mime)}
            form: Dict[str, str] = {
                "save_artifacts": "true" if self.cfg.save_artifacts else "false",
            }
            if pages:
                form["pages"] = pages
            resp = self._request_with_retry(
                "POST",
                "/v1/dimension/extract/upload",
                files=files,
                data=form,
            )

        if resp.status_code != 200:
            raise DimensionServiceError(
                f"尺寸识别失败 HTTP {resp.status_code}: {(resp.text or '')[:500]}"
            )
        data = resp.json()
        if not isinstance(data, dict):
            raise DimensionServiceError("尺寸识别响应格式无效")
        return data

    def _extract_via_jobs(
        self,
        image_path: Path,
        *,
        output_dir: Optional[str | Path] = None,
        job_id: str = "",
        job_label: str = "",
        poll_interval_sec: float = 2.0,
    ) -> Dict[str, Any]:
        """POST /v1/jobs + 轮询直至 done/failed。

        Args:
            image_path: 已 resolve 的本地图像路径（同机共享盘）。
            output_dir: 产物输出目录。
            job_id: 任务 ID（可空）。
            job_label: 任务展示名（可空）。
            poll_interval_sec: 轮询间隔（秒）。

        Returns:
            任务 ``result`` 字典。

        Raises:
            DimensionServiceError: 入队失败、任务失败、超时或 result 无效。
        """
        out = Path(output_dir) if output_dir else image_path.parent / "dimension_out" / (job_id or image_path.stem)
        out = out.expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)
        payload = {
            "image_path": str(image_path),
            "output_dir": str(out),
            "job_id": job_id or "",
            "job_label": job_label or image_path.name,
            "save_artifacts": bool(self.cfg.save_artifacts),
        }
        resp = self._request_with_retry("POST", "/v1/jobs", json_body=payload)
        if resp.status_code == 404:
            raise DimensionServiceError("dimension /v1/jobs 不存在 (404)")
        if resp.status_code >= 400:
            raise DimensionServiceError(
                f"dimension /v1/jobs HTTP {resp.status_code}: {(resp.text or '')[:400]}"
            )
        data = resp.json()
        task_id = str(data.get("task_id") or "")
        status = str(data.get("status") or "")
        if status == "done" and isinstance(data.get("result"), dict) and data["result"]:
            return dict(data["result"])
        if not task_id:
            raise DimensionServiceError("dimension /v1/jobs 未返回 task_id")

        deadline = time.monotonic() + max(60, int(self.cfg.timeout_sec))
        last = data
        while time.monotonic() < deadline:
            if status in ("done", "failed"):
                break
            time.sleep(poll_interval_sec)
            gr = self._request_with_retry("GET", f"/v1/jobs/{task_id}")
            if gr.status_code != 200:
                raise DimensionServiceError(
                    f"轮询 dimension 任务失败 HTTP {gr.status_code}: {(gr.text or '')[:300]}"
                )
            last = gr.json()
            status = str(last.get("status") or "")
        if status == "failed":
            raise DimensionServiceError(str(last.get("error_message") or "dimension 任务失败"))
        if status != "done":
            raise DimensionServiceError(
                f"等待 dimension 任务超时（{self.cfg.timeout_sec}s）task={task_id} last={status}"
            )
        result = last.get("result")
        if not isinstance(result, dict):
            raise DimensionServiceError("dimension 任务完成但 result 无效")
        return dict(result)

    def extract_dwg_by_path(
        self,
        pdf_path: str | Path,
        json_path: str | Path,
        *,
        output_dir: Optional[str | Path] = None,
        pages: Optional[List[int]] = None,
        job_id: str = "",
        job_label: str = "",
    ) -> Dict[str, Any]:
        """DWG 源图纸标注消费：对齐 PDF + dimensions.json → export_rows。

        Args:
            pdf_path: CAD 对齐 PDF 路径。
            json_path: CAD 产出的 dimensions.json 路径。
            output_dir: 消费产物输出目录。
            pages: 要处理的页码列表（1-based）；None 表示服务端默认。
            job_id: 任务 ID（仅日志）。
            job_label: 任务展示名（仅日志）。

        Returns:
            dwg-drawing 消费响应字典（含 pages / rows 等）。

        Raises:
            FileNotFoundError: PDF 或 dimensions.json 不存在。
            DimensionServiceError: HTTP 失败或响应无效。
        """
        pdf = Path(pdf_path).expanduser().resolve()
        js = Path(json_path).expanduser().resolve()
        if not pdf.is_file():
            raise FileNotFoundError(f"对齐 PDF 不存在: {pdf}")
        if not js.is_file():
            raise FileNotFoundError(f"dimensions.json 不存在: {js}")

        out = Path(output_dir) if output_dir else pdf.parent / "output" / f"{pdf.stem}_dwg"
        out = out.expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)

        payload: Dict[str, Any] = {
            "pdf_path": str(pdf),
            "json_path": str(js),
            "output_dir": str(out),
        }
        if pages:
            payload["pages"] = pages

        logger.info(
            "提交 dwg-drawing 消费 pdf=%s json=%s out=%s pages=%s label=%s",
            pdf,
            js,
            out,
            pages,
            job_label or job_id or pdf.name,
        )
        resp = self._request_with_retry("POST", "/v1/dwg-drawing/extract", json_body=payload)
        if resp.status_code >= 400:
            raise DimensionServiceError(
                f"DWG 标注消费失败 HTTP {resp.status_code}: {(resp.text or '')[:500]}"
            )
        data = resp.json()
        if not isinstance(data, dict):
            raise DimensionServiceError("DWG 标注消费响应格式无效")
        return data

    def extract_prt_by_path(
        self,
        pdf_path: str | Path,
        json_path: str | Path,
        *,
        output_dir: Optional[str | Path] = None,
        pages: Optional[List[int]] = None,
        job_id: str = "",
        job_label: str = "",
    ) -> Dict[str, Any]:
        """PRT 源图纸标注消费：对齐 PDF + dimensions.json → export_rows。

        Args:
            pdf_path: CAD 对齐 PDF 路径。
            json_path: CAD 产出的 dimensions.json 路径。
            output_dir: 消费产物输出目录。
            pages: 要处理的页码列表（1-based）；None 表示服务端默认。
            job_id: 任务 ID（仅日志）。
            job_label: 任务展示名（仅日志）。

        Returns:
            prt-drawing 消费响应字典（含 pages / rows 等）。

        Raises:
            FileNotFoundError: PDF 或 dimensions.json 不存在。
            DimensionServiceError: HTTP 失败或响应无效。
        """
        pdf = Path(pdf_path).expanduser().resolve()
        js = Path(json_path).expanduser().resolve()
        if not pdf.is_file():
            raise FileNotFoundError(f"对齐 PDF 不存在: {pdf}")
        if not js.is_file():
            raise FileNotFoundError(f"dimensions.json 不存在: {js}")

        out = Path(output_dir) if output_dir else pdf.parent / "output" / f"{pdf.stem}_prt"
        out = out.expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)

        payload: Dict[str, Any] = {
            "pdf_path": str(pdf),
            "json_path": str(js),
            "output_dir": str(out),
        }
        if pages:
            payload["pages"] = pages

        logger.info(
            "提交 prt-drawing 消费 pdf=%s json=%s out=%s pages=%s label=%s",
            pdf,
            js,
            out,
            pages,
            job_label or job_id or pdf.name,
        )
        resp = self._request_with_retry("POST", "/v1/prt-drawing/extract", json_body=payload)
        if resp.status_code >= 400:
            raise DimensionServiceError(
                f"PRT 标注消费失败 HTTP {resp.status_code}: {(resp.text or '')[:500]}"
            )
        data = resp.json()
        if not isinstance(data, dict):
            raise DimensionServiceError("PRT 标注消费响应格式无效")
        return data

    def extract_page_rows(self, image_path: str | Path, *, page_index: int = 1) -> List[Dict[str, Any]]:
        """上传识别并返回指定页的 rows（单页 PNG 取 pages[0]）。

        Args:
            image_path: 待识别图像路径。
            page_index: 目标页码（1-based）；多页时按 page_index 匹配。

        Returns:
            该页的 row 字典列表；无页时返回空列表。
        """
        doc = self.extract_by_upload(image_path)
        pages = doc.get("pages") or []
        if not pages:
            return []
        if len(pages) == 1:
            page = pages[0]
        else:
            page = next((p for p in pages if int(p.get("page_index") or 0) == page_index), pages[0])
        rows = page.get("rows") or []
        return [dict(r) for r in rows if isinstance(r, dict)]

    @staticmethod
    def page_artifact_meta(doc: Dict[str, Any], *, page_index: int = 1) -> Dict[str, str]:
        pages = doc.get("pages") or []
        if not pages:
            return {}
        page = pages[0] if len(pages) == 1 else next(
            (p for p in pages if int(p.get("page_index") or 0) == page_index),
            pages[0],
        )
        art = page.get("artifact_paths") or {}
        out: Dict[str, str] = {}
        if page.get("output_dir"):
            out["annotation_output_dir"] = str(page["output_dir"])
        if page.get("image_path"):
            out["dimension_image_path"] = str(page["image_path"])
        for k, v in art.items():
            if v:
                out[str(k)] = str(v)
        if art.get("merged_json"):
            out["merged_json"] = str(art["merged_json"])
        if art.get("export_csv"):
            out["export_csv"] = str(art["export_csv"])
        return out


_default_client: Optional[DimensionServiceClient] = None


def get_dimension_client() -> Optional[DimensionServiceClient]:
    return _default_client


def configure_dimension_client(client: Optional[DimensionServiceClient]) -> None:
    global _default_client
    _default_client = client


def client_from_review_config(cfg: Any) -> Optional[DimensionServiceClient]:
    """从 ReviewServiceConfig 构建并注册全局 client。

    ``dimension_service.enabled=false`` 时不注册 client（标注轨应被跳过）。
    """
    if not getattr(cfg, "dimension_service_enabled", True):
        configure_dimension_client(None)
        return None
    client = DimensionServiceClient(
        DimensionServiceConfig(
            base_url=str(getattr(cfg, "dimension_service_base_url", "") or ""),
            timeout_sec=int(getattr(cfg, "dimension_service_timeout_sec", 900) or 900),
            save_artifacts=bool(getattr(cfg, "dimension_service_save_artifacts", True)),
        )
    )
    configure_dimension_client(client)
    return client

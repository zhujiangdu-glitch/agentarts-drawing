"""CAD 源图纸解析服务 HTTP 客户端（DWG / PRT）。

当前部署实例（:18761 DWG / :18762 PRT）使用 ``/api/v1/*`` 与 ``{code,message,data}`` 包装。
PRT 多文件：重复 ``file`` + form ``2dname``（2D 主图文件名）；DWG 仍单 ``file``。
设计文档 ``/v1/parse/jobs`` 可通过 ``api_style: legacy`` 切换（预留）。

产物约定（部署版）：
- ``drawing.pdf``
- ``dimension.json``（落盘时复制为 ``dimensions.json`` 供 dwg_drawing 消费）
- ``text.json``（可选）
"""

from __future__ import annotations

import logging
import time
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urljoin

import requests

logger = logging.getLogger(__name__)

_TERMINAL = frozenset({"succeeded", "failed", "done"})

# Windows NTSTATUS（无符号）→ 给界面看的短说明
_WIN_EXIT_HINTS = {
    0xC00000FD: "解析程序栈溢出崩溃",
    0xC0000005: "解析程序访问冲突崩溃",
    0xC0000409: "解析程序缓冲区溢出",
}


def format_cad_failure(poll: Dict[str, Any]) -> str:
    """把 CAD 任务失败压成一行，供任务日志/界面展示。

    不带上 exe 的进度长日志；完整 ``error`` 仍由调用方按需记日志。
    """
    job_id = str(poll.get("jobId") or poll.get("job_id") or "").strip()
    source = str(poll.get("sourceFileName") or "").strip()
    reason = str(poll.get("message") or "解析程序返回失败").strip() or "解析程序返回失败"
    exit_code = poll.get("exitCode")
    if exit_code not in (None, ""):
        reason = f"{reason}（exitCode={exit_code}）"
        try:
            hint = _WIN_EXIT_HINTS.get(int(exit_code) & 0xFFFFFFFF)
        except (TypeError, ValueError):
            hint = None
        if hint:
            reason = f"{reason}，{hint}"
    parts = ["CAD 源图纸解析失败（环节：CAD 解析服务，尚未进入审图）"]
    if source:
        parts.append(f"文件：{source}")
    if job_id:
        parts.append(f"任务：{job_id}")
    parts.append(f"原因：{reason}")
    return "；".join(parts)


@dataclass(frozen=True)
class CadSourceServiceConfig:
    base_url: str
    timeout_sec: int = 900
    poll_interval_sec: float = 2.0
    api_prefix: str = "/api/v1"
    api_style: str = "deployed"  # deployed | legacy
    source_format: str = ""  # PRT | DWG


class CadSourceServiceError(RuntimeError):
    """CAD 源图纸解析服务调用失败。"""


@dataclass
class CadParseArtifacts:
    """单次 CAD 解析落盘产物。"""

    parse_job_id: str
    work_dir: Path
    pdf_path: Path
    dimensions_json_path: Path
    text_json_path: Optional[Path]
    page_count: int
    source_format: str
    status: str
    elapsed_sec: float = 0.0


class CadSourceServiceClient:
    """CAD 源图纸解析服务 HTTP 客户端（DWG / PRT deployed 与 legacy API）。"""

    def __init__(self, cfg: CadSourceServiceConfig) -> None:
        """初始化客户端。

        Args:
            cfg: 服务地址、超时、api_prefix / api_style / source_format 等。
        """
        self.cfg = cfg
        self.base_url = (cfg.base_url or "").rstrip("/")
        self.api_prefix = (cfg.api_prefix or "/api/v1").rstrip("/")

    def _url(self, path: str) -> str:
        """拼接 ``base_url + api_prefix + path``。

        Args:
            path: API 相对路径（可带或不带前导 ``/``）。

        Returns:
            完整请求 URL。
        """
        p = path if path.startswith("/") else f"/{path}"
        return f"{self.base_url}{self.api_prefix}{p}"

    def _unwrap(self, resp: requests.Response) -> Any:
        """解析响应：HTTP 错误抛异常；``{code,data}`` 包装则取 data。

        Args:
            resp: requests 响应对象。

        Returns:
            解包后的业务体（dict / list 等），或无包装时的原始 JSON。

        Raises:
            CadSourceServiceError: HTTP 失败、非 JSON 或业务 code 非 0。
        """
        if resp.status_code >= 400:
            detail = resp.text[:500]
            try:
                detail = resp.json()
            except Exception:
                pass
            raise CadSourceServiceError(f"CAD 解析 HTTP {resp.status_code}: {detail}")

        try:
            body = resp.json()
        except Exception as e:
            raise CadSourceServiceError(f"CAD 解析响应非 JSON: {e}") from e

        if isinstance(body, dict) and "code" in body and "data" in body:
            code = body.get("code")
            if code not in (0, "0", None):
                raise CadSourceServiceError(
                    f"CAD 解析业务错误 code={code} message={body.get('message')}"
                )
            return body.get("data")

        return body

    def health(self) -> bool:
        """探测 CAD 解析服务是否可用。

        Returns:
            True 表示 health 返回 ok；异常或非 ok 返回 False。
        """
        if not self.base_url:
            return False
        try:
            if self.cfg.api_style == "legacy":
                resp = requests.get(f"{self.base_url}/health", timeout=min(15, self.cfg.timeout_sec))
                if resp.status_code != 200:
                    return False
                data = resp.json()
                return str(data.get("status") or "").lower() == "ok"

            resp = requests.get(self._url("/health"), timeout=min(15, self.cfg.timeout_sec))
            data = self._unwrap(resp)
            if isinstance(data, dict):
                return str(data.get("status") or "").lower() == "ok"
            return False
        except Exception:
            logger.exception("CAD 解析服务 health 检查失败")
            return False

    @staticmethod
    def _resolve_model_paths(
        model_path: Optional[str | Path] = None,
        model_paths: Optional[Sequence[str | Path]] = None,
    ) -> List[Path]:
        """合并 model_path / model_paths，去重并过滤不存在文件。

        Args:
            model_path: 单个附属模型路径（可空）。
            model_paths: 多个附属模型路径（可空）。

        Returns:
            已 resolve、存在且去重后的 Path 列表。
        """
        out: List[Path] = []
        seen: set[str] = set()
        for raw in list(model_paths or []) + ([model_path] if model_path else []):
            if raw is None:
                continue
            p = Path(raw).expanduser().resolve()
            key = str(p)
            if not p.is_file() or key in seen:
                continue
            seen.add(key)
            out.append(p)
        return out

    def parse_and_download(
        self,
        source_path: str | Path,
        output_dir: str | Path,
        *,
        model_path: Optional[str | Path] = None,
        model_paths: Optional[Sequence[str | Path]] = None,
        pages: Optional[str] = None,
        job_label: str = "",
    ) -> CadParseArtifacts:
        """提交 CAD 解析并下载产物到 ``output_dir``。

        Args:
            source_path: 2D 主图（DWG 或 PRT）路径。
            output_dir: 本地下载目录。
            model_path: 单个附属模型（PRT 用，可空）。
            model_paths: 多个附属模型（PRT 用，可空）。
            pages: legacy API 页码参数；deployed 忽略。
            job_label: 任务展示名（仅日志）。

        Returns:
            归一化后的 ``CadParseArtifacts``（pdf / dimensions / text 等）。

        Raises:
            FileNotFoundError: 源文件或模型不存在。
            CadSourceServiceError: 提交、轮询或下载失败。
        """
        models = self._resolve_model_paths(model_path, model_paths)
        if self.cfg.api_style == "legacy":
            return self._parse_legacy(
                source_path,
                output_dir,
                pages=pages,
                job_label=job_label,
                model_paths=models,
            )
        return self._parse_deployed(
            source_path,
            output_dir,
            job_label=job_label,
            model_paths=models,
        )

    def _parse_deployed(
        self,
        source_path: str | Path,
        output_dir: str | Path,
        *,
        job_label: str = "",
        model_paths: Optional[Sequence[Path]] = None,
    ) -> CadParseArtifacts:
        """deployed API：创建 job → 轮询 → 下载并归一化产物名。

        Args:
            source_path: 2D 主图路径。
            output_dir: 本地下载目录。
            job_label: 任务展示名（仅日志）。
            model_paths: PRT 附属模型列表（可空）。

        Returns:
            ``CadParseArtifacts``（drawing.pdf / dimensions.json / 可选 text.json）。

        Raises:
            FileNotFoundError: 源文件或模型不存在。
            CadSourceServiceError: 创建/轮询失败、缺关键产物或 status=failed。
        """
        src = Path(source_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"源图纸不存在: {src}")

        models = list(model_paths or [])
        for model in models:
            if not model.is_file():
                raise FileNotFoundError(f"PRT 模型文件不存在: {model}")

        out = Path(output_dir).expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)

        logger.info(
            "提交 CAD 解析（deployed API）file=%s models=%s out=%s",
            src,
            [m.name for m in models] if models else "-",
            out,
        )
        try:
            resp = self._post_deployed_job(src, models)
        except requests.RequestException as e:
            raise CadSourceServiceError(f"CAD 解析服务不可达: {e}") from e

        created = self._unwrap(resp)
        if not isinstance(created, dict):
            raise CadSourceServiceError("CAD 解析创建任务响应无效")

        parse_job_id = str(created.get("jobId") or created.get("job_id") or "")
        if not parse_job_id:
            raise CadSourceServiceError("CAD 解析服务未返回 jobId")

        poll = self._poll_deployed(parse_job_id)
        status = str(poll.get("status") or "")
        file_items = list(poll.get("files") or [])

        if status == "failed":
            msg = format_cad_failure(poll)
            detail = str(poll.get("error") or poll.get("stderr") or "").strip()
            if detail:
                logger.error("%s\nCAD 详情（截断）: %s", msg, detail[-800:])
            else:
                logger.error("%s", msg)
            raise CadSourceServiceError(msg)

        pdf_path = out / "drawing.pdf"
        dim_path = out / "dimensions.json"
        text_path: Optional[Path] = None

        downloaded = self._download_deployed_files(parse_job_id, file_items, out)
        if "drawing.pdf" not in downloaded:
            raise CadSourceServiceError("CAD 解析未产出 drawing.pdf")
        if "dimension.json" not in downloaded and "dimensions.json" not in downloaded:
            raise CadSourceServiceError("CAD 解析未产出 dimension(s).json")

        pdf_path = downloaded["drawing.pdf"]
        raw_dim = downloaded.get("dimensions.json") or downloaded.get("dimension.json")
        if raw_dim is None:
            raise CadSourceServiceError("CAD 解析 dimensions 产物缺失")
        if raw_dim != dim_path:
            dim_path.write_bytes(raw_dim.read_bytes())

        if "text.json" in downloaded:
            text_path = downloaded["text.json"]

        page_count = max(1, len((self._read_json(dim_path) or {}).get("pages") or []))
        meta = ((self._read_json(dim_path) or {}).get("meta") or {})
        source_format = str(meta.get("source_format") or "DWG").strip("\x00").upper() or "DWG"

        return CadParseArtifacts(
            parse_job_id=parse_job_id,
            work_dir=out,
            pdf_path=pdf_path,
            dimensions_json_path=dim_path,
            text_json_path=text_path,
            page_count=page_count,
            source_format=source_format,
            status=status,
        )

    @staticmethod
    def _prt_upload_paths(src: Path, models: Sequence[Path]) -> List[Path]:
        """PRT：2D 主图在前，附属模型在后（去重）。"""
        out: List[Path] = [src]
        seen = {str(src.resolve())}
        for model in models:
            key = str(model.resolve())
            if key in seen:
                continue
            seen.add(key)
            out.append(model)
        return out

    def _post_deployed_job(self, src: Path, models: Sequence[Path]) -> requests.Response:
        """提交 deployed CAD 任务。

        PRT（:18762）：
        - 重复 ``file`` 传 2D 主图 + 附属模型
        - 多文件时 form 字段 ``2dname`` = 2D 主图文件名

        DWG（:18761）：仅单个 ``file``。
        """
        fmt = str(self.cfg.source_format or "").upper()
        form: Dict[str, str] = {}
        with ExitStack() as stack:
            files: List[tuple[str, tuple[str, Any, str]]] = []
            if fmt == "PRT":
                upload_paths = self._prt_upload_paths(src, models)
                for path in upload_paths:
                    files.append(
                        (
                            "file",
                            (path.name, stack.enter_context(path.open("rb")), "application/octet-stream"),
                        )
                    )
                if len(upload_paths) > 1:
                    form["2dname"] = src.name
            else:
                if models:
                    logger.warning(
                        "DWG CAD 解析忽略附属模型（仅 PRT 支持多文件）models=%s",
                        [m.name for m in models],
                    )
                files.append(
                    ("file", (src.name, stack.enter_context(src.open("rb")), "application/octet-stream")),
                )
            return requests.post(
                self._url("/jobs"),
                files=files,
                data=form,
                timeout=min(120, self.cfg.timeout_sec),
            )

    def _poll_deployed(self, parse_job_id: str) -> Dict[str, Any]:
        deadline = time.monotonic() + max(60, int(self.cfg.timeout_sec))
        last: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            try:
                resp = requests.get(
                    self._url(f"/jobs/{parse_job_id}"),
                    timeout=min(60, self.cfg.timeout_sec),
                )
            except requests.RequestException as e:
                raise CadSourceServiceError(f"轮询 CAD 解析任务失败: {e}") from e

            data = self._unwrap(resp)
            if not isinstance(data, dict):
                raise CadSourceServiceError("CAD 解析轮询响应无效")
            last = data
            status = str(data.get("status") or "")
            if status in _TERMINAL:
                return last
            time.sleep(self.cfg.poll_interval_sec)

        raise CadSourceServiceError(
            f"等待 CAD 解析任务超时（{self.cfg.timeout_sec}s）job={parse_job_id} last={last.get('status')}"
        )

    def _download_deployed_files(
        self,
        parse_job_id: str,
        file_items: List[Any],
        out_dir: Path,
    ) -> Dict[str, Path]:
        saved: Dict[str, Path] = {}
        for item in file_items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            url = str(item.get("downloadUrl") or item.get("url") or "").strip()
            if not url:
                url = f"{self.api_prefix}/jobs/{parse_job_id}/files/{name}"
            dest = out_dir / name
            self._download_url(url, dest)
            saved[name] = dest
        return self._canonicalize_artifact_names(out_dir, saved)

    @staticmethod
    def _canonicalize_artifact_names(out_dir: Path, saved: Dict[str, Path]) -> Dict[str, Path]:
        """把 PRT/DWG 部署产物别名归一为 drawing.pdf / dimensions.json / text.json。

        PRT 当前常见：
        - ``{stem}.pdf`` → drawing.pdf
        - ``{stem}_annotation.json`` → dimensions.json
        - ``{stem}_table.json`` → text.json
        """
        out = dict(saved)

        def _copy_as(src: Path, canonical: str) -> None:
            dest = out_dir / canonical
            if src.resolve() != dest.resolve():
                dest.write_bytes(src.read_bytes())
            out[canonical] = dest

        # PDF
        if "drawing.pdf" not in out:
            for name, path in saved.items():
                if name.lower().endswith(".pdf"):
                    _copy_as(path, "drawing.pdf")
                    break

        # dimensions
        if "dimensions.json" not in out and "dimension.json" not in out:
            for name, path in saved.items():
                low = name.lower()
                if low.endswith("_annotation.json") or low in {"annotation.json", "dimensions.json", "dimension.json"}:
                    _copy_as(path, "dimensions.json")
                    break
        elif "dimensions.json" not in out and "dimension.json" in out:
            _copy_as(out["dimension.json"], "dimensions.json")

        # text
        if "text.json" not in out:
            for name, path in saved.items():
                low = name.lower()
                if low.endswith("_table.json") or low in {"table.json", "text.json"}:
                    _copy_as(path, "text.json")
                    break

        return out

    def _download_url(self, path_or_url: str, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        raw = (path_or_url or "").strip()
        if raw.startswith("http://") or raw.startswith("https://"):
            full = raw
        elif raw.startswith("/"):
            full = f"{self.base_url}{raw}"
        else:
            full = self._url(raw)
        resp = requests.get(full, timeout=self.cfg.timeout_sec)
        if resp.status_code >= 400:
            detail = ""
            try:
                body = resp.json()
                if isinstance(body, dict):
                    detail = str(body.get("message") or body.get("detail") or "").strip()
            except Exception:
                detail = (resp.text or "").strip()[:200]
            extra = f"：{detail}" if detail else ""
            raise CadSourceServiceError(
                f"下载 CAD 产物失败（环节：拉取解析结果）HTTP {resp.status_code}{extra}；url={full}"
            )
        dest.write_bytes(resp.content)

    @staticmethod
    def _read_json(path: Path) -> Optional[Dict[str, Any]]:
        try:
            import json

            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _parse_legacy(
        self,
        source_path: str | Path,
        output_dir: str | Path,
        *,
        pages: Optional[str] = None,
        job_label: str = "",
        model_paths: Optional[Sequence[Path]] = None,
    ) -> CadParseArtifacts:
        """设计文档形态：POST /v1/parse/jobs + artifacts_ready 轮询。"""
        src = Path(source_path).expanduser().resolve()
        models = [m for m in (model_paths or []) if m.is_file()]
        out = Path(output_dir).expanduser().resolve()
        out.mkdir(parents=True, exist_ok=True)

        form: Dict[str, str] = {}
        if pages:
            form["pages"] = pages
        with ExitStack() as stack:
            files: List[tuple[str, tuple[str, Any, str]]] = [
                ("file", (src.name, stack.enter_context(src.open("rb")), "application/octet-stream")),
            ]
            for model in models:
                files.append(
                    (
                        "model_file",
                        (model.name, stack.enter_context(model.open("rb")), "application/octet-stream"),
                    )
                )
            resp = requests.post(
                f"{self.base_url}/v1/parse/jobs",
                files=files,
                data=form,
                timeout=min(120, self.cfg.timeout_sec),
            )
        if resp.status_code >= 400:
            raise CadSourceServiceError(f"legacy 创建任务失败 HTTP {resp.status_code}")

        data = resp.json()
        parse_job_id = str(data.get("job_id") or "")
        if not parse_job_id:
            raise CadSourceServiceError("legacy 未返回 job_id")

        deadline = time.monotonic() + max(60, int(self.cfg.timeout_sec))
        last: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            gr = requests.get(f"{self.base_url}/v1/parse/jobs/{parse_job_id}", timeout=60)
            last = gr.json()
            status = str(last.get("status") or "")
            ready = last.get("artifacts_ready") or {}
            if status in _TERMINAL or (ready.get("pdf") and ready.get("dimensions_json")):
                break
            time.sleep(self.cfg.poll_interval_sec)

        ready = last.get("artifacts_ready") or {}
        if not ready.get("pdf") or not ready.get("dimensions_json"):
            raise CadSourceServiceError(str(last.get("error") or "legacy 产物未就绪"))

        artifacts = last.get("artifacts") or {}
        pdf_path = out / "drawing.pdf"
        dim_path = out / "dimensions.json"
        self._download_url(
            artifacts.get("pdf_url") or f"/v1/parse/jobs/{parse_job_id}/artifacts/drawing.pdf",
            pdf_path,
        )
        self._download_url(
            artifacts.get("dimensions_json_url")
            or f"/v1/parse/jobs/{parse_job_id}/artifacts/dimensions.json",
            dim_path,
        )

        text_path: Optional[Path] = None
        if ready.get("text_json"):
            text_path = out / "text.json"
            try:
                self._download_url(
                    artifacts.get("text_json_url")
                    or f"/v1/parse/jobs/{parse_job_id}/artifacts/text.json",
                    text_path,
                )
            except CadSourceServiceError:
                text_path = None

        page_count = int(last.get("page_count") or 1)
        source_format = str(last.get("source_format") or "DWG").upper()
        status = str(last.get("status") or "succeeded")

        return CadParseArtifacts(
            parse_job_id=parse_job_id,
            work_dir=out,
            pdf_path=pdf_path,
            dimensions_json_path=dim_path,
            text_json_path=text_path,
            page_count=max(1, page_count),
            source_format=source_format,
            status=status,
        )


def client_from_review_config(
    cfg: Any,
    *,
    source_format: str = "",
) -> Optional[CadSourceServiceClient]:
    if not getattr(cfg, "cad_parse_service_enabled", True):
        return None
    fmt = str(source_format or "").strip().upper()
    prt_base = str(getattr(cfg, "cad_parse_service_prt_base_url", "") or "").strip()
    dwg_base = str(getattr(cfg, "cad_parse_service_base_url", "") or "").strip()
    if fmt == "PRT" and prt_base:
        base = prt_base
    else:
        base = dwg_base
    if not base:
        return None
    return CadSourceServiceClient(
        CadSourceServiceConfig(
            base_url=base.rstrip("/"),
            timeout_sec=int(getattr(cfg, "cad_parse_service_timeout_sec", 900) or 900),
            poll_interval_sec=float(getattr(cfg, "cad_parse_service_poll_interval_sec", 2.0) or 2.0),
            api_prefix=str(getattr(cfg, "cad_parse_service_api_prefix", "/api/v1") or "/api/v1"),
            api_style=str(getattr(cfg, "cad_parse_service_api_style", "deployed") or "deployed"),
            source_format=fmt,
        )
    )

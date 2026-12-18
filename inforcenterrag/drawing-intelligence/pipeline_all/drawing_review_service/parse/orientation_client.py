"""orientation-service HTTP 客户端（review-gateway 调用）。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Literal, Optional

import requests

logger = logging.getLogger(__name__)

CallMode = Literal["path", "upload", "auto"]


@dataclass(frozen=True)
class OrientationServiceConfig:
    base_url: str
    timeout_sec: int = 180
    enabled: bool = True
    call_mode: CallMode = "path"


class OrientationServiceError(RuntimeError):
    pass


class OrientationServiceClient:
    def __init__(self, cfg: OrientationServiceConfig) -> None:
        self.cfg = cfg
        self.base_url = (cfg.base_url or "").rstrip("/")

    def health(self) -> bool:
        if not self.base_url:
            return False
        try:
            resp = requests.get(f"{self.base_url}/health", timeout=min(10, self.cfg.timeout_sec))
            return resp.status_code == 200
        except requests.RequestException:
            return False

    def correct(self, image_path: str, output_dir: Path) -> Dict[str, Any]:
        """共享盘模式：JSON 传服务器绝对路径。"""
        if not self.base_url:
            raise OrientationServiceError("未配置 orientation_service.base_url")
        payload = {
            "image_path": str(Path(image_path).expanduser().resolve()),
            "output_dir": str(Path(output_dir).expanduser().resolve()),
        }
        return self._post_json("/v1/orientation/correct", payload)

    def correct_upload(self, local_image_path: str) -> Dict[str, Any]:
        """独立模式：multipart 上传本地文件（gateway 与 orientation 无共享盘时使用）。"""
        path = Path(local_image_path).expanduser().resolve()
        if not path.is_file():
            raise OrientationServiceError(f"本地图像不存在: {path}")
        if not self.base_url:
            raise OrientationServiceError("未配置 orientation_service.base_url")
        url = f"{self.base_url}/v1/orientation/correct/upload"
        try:
            with path.open("rb") as fh:
                resp = requests.post(
                    url,
                    files={"file": (path.name, fh, "application/octet-stream")},
                    timeout=self.cfg.timeout_sec,
                )
        except requests.RequestException as e:
            raise OrientationServiceError(f"orientation upload 不可达: {e}") from e
        return self._parse_response(resp)

    def download_upright(self, upload_response: Dict[str, Any], dest_path: Path) -> str:
        """从 upload 响应的 artifact_urls 下载校正图到本地。"""
        urls = upload_response.get("artifact_urls") or {}
        url = str(urls.get("upright") or "").strip()
        if not url:
            raise OrientationServiceError("upload 响应缺少 artifact_urls.upright")
        dest = Path(dest_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            resp = requests.get(url, timeout=self.cfg.timeout_sec)
        except requests.RequestException as e:
            raise OrientationServiceError(f"下载校正图失败: {e}") from e
        if resp.status_code >= 400:
            raise OrientationServiceError(f"下载校正图 HTTP {resp.status_code}")
        dest.write_bytes(resp.content)
        return str(dest)

    def correct_auto(self, image_path: str, output_dir: Path) -> Dict[str, Any]:
        mode = self.cfg.call_mode
        if mode == "upload":
            return self.correct_upload(image_path)
        if mode == "path":
            return self.correct(image_path, output_dir)
        # auto：output_dir 在 orientation 机器上通常意味着共享盘 → path
        return self.correct(image_path, output_dir)

    def _post_json(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            resp = requests.post(url, json=payload, timeout=self.cfg.timeout_sec)
        except requests.RequestException as e:
            raise OrientationServiceError(f"orientation 服务不可达: {e}") from e
        return self._parse_response(resp)

    def _parse_response(self, resp: requests.Response) -> Dict[str, Any]:
        if resp.status_code >= 400:
            detail = resp.text[:500]
            try:
                detail = resp.json().get("detail", detail)
            except Exception:
                pass
            raise OrientationServiceError(f"orientation HTTP {resp.status_code}: {detail}")
        data = resp.json()
        if not isinstance(data, dict):
            raise OrientationServiceError("orientation 响应格式无效")
        return data


def client_from_review_config(cfg: Any) -> OrientationServiceClient:
    raw = getattr(cfg, "raw", None) or {}
    parse_cfg = dict((raw.get("parse") or {}))
    orient_svc = dict(parse_cfg.get("orientation_service") or {})
    call_mode_raw = str(orient_svc.get("call_mode") or "path").strip().lower()
    call_mode: CallMode = call_mode_raw if call_mode_raw in ("path", "upload", "auto") else "path"
    return OrientationServiceClient(
        OrientationServiceConfig(
            base_url=getattr(cfg, "orientation_service_base_url", ""),
            timeout_sec=int(getattr(cfg, "orientation_service_timeout_sec", 180) or 180),
            enabled=bool(getattr(cfg, "orientation_service_enabled", False)),
            call_mode=call_mode,
        )
    )

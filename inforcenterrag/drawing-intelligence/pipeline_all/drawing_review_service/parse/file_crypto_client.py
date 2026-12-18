"""旁路文件解密服务 HTTP 客户端（review-gateway → file-crypto-service）。"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FileCryptoServiceConfig:
    base_url: str
    timeout_sec: int = 120
    enabled: bool = False
    keep_ciphertext: bool = True
    plaintext_subdir: str = "plain"
    extensions: Optional[tuple] = None  # None=全部已识别后缀；否则仅这些


class FileCryptoServiceError(RuntimeError):
    pass


class FileCryptoServiceClient:
    def __init__(self, cfg: FileCryptoServiceConfig) -> None:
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

    def ready(self) -> bool:
        if not self.base_url:
            return False
        try:
            resp = requests.get(f"{self.base_url}/v1/ready", timeout=min(15, self.cfg.timeout_sec))
            return resp.status_code == 200
        except requests.RequestException:
            return False

    def inspect_path(self, path: str | Path) -> Dict[str, Any]:
        p = str(Path(path).expanduser().resolve())
        t0 = time.perf_counter()
        data = self._post_form("/v1/inspect", {"path": p})
        ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "file_crypto inspect path=%s encrypted=%s kind=%s elapsed_ms=%s (client=%s svc=%s)",
            p,
            data.get("encrypted"),
            data.get("kind"),
            data.get("elapsed_ms", ms),
            ms,
            data.get("elapsed_ms"),
        )
        return data

    def decrypt_path(self, path: str | Path, output_path: str | Path) -> Dict[str, Any]:
        src = str(Path(path).expanduser().resolve())
        out = str(Path(output_path).expanduser().resolve())
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        t0 = time.perf_counter()
        data = self._post_json("/v1/decrypt", {"path": src, "output_path": out})
        ms = int((time.perf_counter() - t0) * 1000)
        logger.info(
            "file_crypto decrypt source=%s output=%s encrypted=%s decrypted=%s elapsed_ms=%s (client=%s svc=%s)",
            src,
            data.get("output_path") or out,
            data.get("encrypted"),
            data.get("decrypted"),
            data.get("elapsed_ms", ms),
            ms,
            data.get("elapsed_ms"),
        )
        return data

    def _post_form(self, path: str, data: Dict[str, str]) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            resp = requests.post(url, data=data, timeout=self.cfg.timeout_sec)
        except requests.RequestException as e:
            raise FileCryptoServiceError(f"file-crypto 不可达: {e}") from e
        return self._parse(resp)

    def _post_json(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            resp = requests.post(url, json=payload, timeout=self.cfg.timeout_sec)
        except requests.RequestException as e:
            raise FileCryptoServiceError(f"file-crypto 不可达: {e}") from e
        return self._parse(resp)

    def _parse(self, resp: requests.Response) -> Dict[str, Any]:
        if resp.status_code >= 400:
            detail = resp.text[:500]
            try:
                body = resp.json()
                detail = body.get("message") or body.get("detail") or detail
            except Exception:
                pass
            raise FileCryptoServiceError(f"file-crypto HTTP {resp.status_code}: {detail}")
        data = resp.json()
        if not isinstance(data, dict):
            raise FileCryptoServiceError("file-crypto 响应格式无效")
        return data


def client_from_review_config(cfg: Any) -> Optional[FileCryptoServiceClient]:
    if not bool(getattr(cfg, "file_crypto_enabled", False)):
        return None
    base = str(getattr(cfg, "file_crypto_base_url", "") or "").rstrip("/")
    if not base:
        return None
    exts_raw = getattr(cfg, "file_crypto_extensions", None)
    exts: Optional[tuple] = None
    if isinstance(exts_raw, (list, tuple)) and exts_raw:
        exts = tuple(str(x).lower() if str(x).startswith(".") else f".{str(x).lower()}" for x in exts_raw)
    return FileCryptoServiceClient(
        FileCryptoServiceConfig(
            base_url=base,
            timeout_sec=int(getattr(cfg, "file_crypto_timeout_sec", 120) or 120),
            enabled=True,
            keep_ciphertext=bool(getattr(cfg, "file_crypto_keep_ciphertext", True)),
            plaintext_subdir=str(getattr(cfg, "file_crypto_plaintext_subdir", "plain") or "plain"),
            extensions=exts,
        )
    )


def maybe_decrypt_staged_file(cfg: Any, dest_path: Path) -> Dict[str, Any]:
    """
    staging 落盘后可选解密。
    返回写入 meta 的字段；始终保留密文原件（默认），明文写到同批目录下 plain/。
    """
    client = client_from_review_config(cfg)
    empty = {
        "file_crypto": False,
        "encrypted": False,
        "ciphertext_path": str(dest_path),
        "staged_path": str(dest_path),
        "decrypt_ms": 0,
    }
    if client is None:
        return empty

    suf = dest_path.suffix.lower()
    if client.cfg.extensions is not None and suf not in client.cfg.extensions:
        out = dict(empty)
        out["file_crypto"] = True
        out["file_crypto_skipped"] = "extension"
        return out

    t0 = time.perf_counter()
    try:
        insp = client.inspect_path(dest_path)
    except FileCryptoServiceError as e:
        logger.warning("file_crypto inspect 失败，继续使用原文件: %s", e)
        out = dict(empty)
        out["file_crypto"] = True
        out["file_crypto_error"] = str(e)
        return out

    if not insp.get("encrypted"):
        ms = int((time.perf_counter() - t0) * 1000)
        return {
            "file_crypto": True,
            "encrypted": False,
            "kind": insp.get("kind") or "plain",
            "ciphertext_path": str(dest_path),
            "staged_path": str(dest_path),
            "decrypt_ms": int(insp.get("elapsed_ms") or ms),
        }

    plain_dir = dest_path.parent / (client.cfg.plaintext_subdir or "plain")
    plain_dir.mkdir(parents=True, exist_ok=True)
    plain_path = plain_dir / dest_path.name
    try:
        dec = client.decrypt_path(dest_path, plain_path)
    except FileCryptoServiceError as e:
        logger.error("file_crypto decrypt 失败: %s", e)
        raise

    # 后续 inspect_media 在业务容器内执行：必须用本进程可见路径。
    # 宿主机 file-crypto 常把 output_path resolve 成 /data/...，容器内没有该前缀。
    out_path = plain_path
    if not out_path.is_file():
        alt = Path(str(dec.get("output_path") or ""))
        if alt.is_file():
            logger.warning(
                "file_crypto 本地 plain 不存在，回退服务端 output_path=%s",
                alt,
            )
            out_path = alt
        else:
            raise FileCryptoServiceError(f"解密后明文不存在: {plain_path}")
    ms = int((time.perf_counter() - t0) * 1000)
    logger.info(
        "file_crypto staging ok cipher=%s plain=%s decrypt_ms=%s",
        dest_path,
        out_path,
        dec.get("elapsed_ms", ms),
    )
    return {
        "file_crypto": True,
        "encrypted": True,
        "decrypted": bool(dec.get("decrypted")),
        "kind": dec.get("kind") or insp.get("kind") or "encrypted",
        "ciphertext_path": str(dest_path),
        "staged_path": str(out_path),
        "decrypt_ms": int(dec.get("elapsed_ms") or ms),
        "message": dec.get("message") or "",
    }

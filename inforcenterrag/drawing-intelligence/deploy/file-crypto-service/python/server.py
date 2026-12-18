#!/usr/bin/env python3
"""旁路解密 HTTP 服务（stdlib）：mock 或调用厂商 filelock900_test，兼容原 Java 接口。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


def _env(name: str, *alts: str, default: str = "") -> str:
    for key in (name, *alts):
        val = os.environ.get(key)
        if val is not None and str(val).strip() != "":
            return str(val).strip()
    return default


class Backend:
    def mode(self) -> str:
        raise NotImplementedError

    def ready(self) -> bool:
        raise NotImplementedError

    def ready_message(self) -> str:
        raise NotImplementedError

    def init_keys(self) -> None:
        raise NotImplementedError

    def inspect(self, path: Path) -> Dict[str, Any]:
        raise NotImplementedError

    def decrypt_to(self, source: Path, output: Path) -> Dict[str, Any]:
        raise NotImplementedError


class MockBackend(Backend):
    def mode(self) -> str:
        return "mock"

    def ready(self) -> bool:
        return True

    def ready_message(self) -> str:
        return "mock backend ready（未调用真实 EST CLI）"

    def init_keys(self) -> None:
        return

    def inspect(self, path: Path) -> Dict[str, Any]:
        name = path.name.lower()
        enc = name.endswith(".cdgenc") or name.endswith(".encrypted") or ".enc." in name
        return {
            "encrypted": enc,
            "kind": "mock-encrypted" if enc else "plain",
            "path": str(path.resolve()),
            "size_bytes": path.stat().st_size if path.is_file() else 0,
        }

    def decrypt_to(self, source: Path, output: Path) -> Dict[str, Any]:
        output.parent.mkdir(parents=True, exist_ok=True)
        insp = self.inspect(source)
        shutil.copy2(source, output)
        return {
            "encrypted": bool(insp["encrypted"]),
            "decrypted": bool(insp["encrypted"]),
            "kind": insp["kind"],
            "source_path": str(source.resolve()),
            "output_path": str(output.resolve()),
            "message": "mock 已复制" + ("（模拟解密）" if insp["encrypted"] else "（明文）"),
        }


class CliBackend(Backend):
    """通过厂商 filelock900_test 调用同一套 SO 能力（无需 Java）。"""

    def __init__(self) -> None:
        self._ready = False
        self._ready_msg = "not initialized"
        self._lock = threading.Lock()
        self.cli = Path(
            _env("FILE_CRYPTO_CLI", "FENGCHAO_DECRYPT_CLI", default="/usr/local/bin/filelock900_test")
        )
        self.sec_url = _env("FILE_CRYPTO_SEC_URL", "FENGCHAO_DECRYPT_SEC_URL")
        self.client_ip = _env("FILE_CRYPTO_CLIENT_IP", "FENGCHAO_DECRYPT_CLIENT_IP")
        lib_dir = _env("FILE_CRYPTO_LIB_DIR", "FENGCHAO_DECRYPT_LIB_DIR")
        if not lib_dir and self.cli.parent.is_dir():
            lib_dir = str(self.cli.parent)
        self.lib_dir = lib_dir
        self.timeout_sec = int(_env("FILE_CRYPTO_CLI_TIMEOUT", default="120") or "120")

    def mode(self) -> str:
        return "cli"

    def ready(self) -> bool:
        return self._ready

    def ready_message(self) -> str:
        return self._ready_msg

    def _env_for_cli(self) -> Dict[str, str]:
        env = os.environ.copy()
        if self.lib_dir:
            prev = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = self.lib_dir if not prev else f"{self.lib_dir}:{prev}"
        return env

    def _run(self, args: list[str]) -> Tuple[int, str]:
        if not self.cli.is_file():
            raise RuntimeError(f"filelock900_test 不存在: {self.cli}")
        if not os.access(self.cli, os.X_OK):
            raise RuntimeError(f"filelock900_test 不可执行，请 chmod +x: {self.cli}")
        cmd = [str(self.cli), *args]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.timeout_sec,
            env=self._env_for_cli(),
        )
        out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        return proc.returncode, out

    def init_keys(self) -> None:
        if not self.sec_url:
            raise RuntimeError("FILE_CRYPTO_SEC_URL / fengchao.decrypt.sec-server-url 未配置")
        if not self.client_ip:
            raise RuntimeError("FILE_CRYPTO_CLIENT_IP / fengchao.decrypt.client-ip 未配置")
        with self._lock:
            rc, out = self._run(["-i", "--url", self.sec_url, "--ip", self.client_ip])
            ok = (
                rc == 0
                or "ReqServerKey Success" in out
                or "prase Key success" in out
                or "parse Key success" in out
            )
            if not ok:
                self._ready = False
                self._ready_msg = f"init failed rc={rc}: {out[-500:]}"
                raise RuntimeError(self._ready_msg)
            self._ready = True
            self._ready_msg = "cli keys initialized"
            return

    def _ensure_ready(self) -> None:
        if not self._ready:
            raise RuntimeError(f"cli backend not ready: {self._ready_msg}")

    @staticmethod
    def _parse_encrypted(out: str, rc: int) -> bool:
        text = out.lower()
        # 明确非密文
        neg = ("非密文", "not encrypt", "notencrypted", "is not encrypt", "plain file", "未加密")
        if any(x in text or x in out for x in neg):
            return False
        pos = ("是密文", "is encrypt", "encrypted", "encrypt file", "密文文件")
        if any(x in text or x in out for x in pos):
            return True
        # 部分版本用返回码：1=密文（与 EstIsEncryptLockFile 一致）
        if rc == 1:
            return True
        if rc == 0:
            # 无明确文案时保守：再看是否含 encrypt 且无 not
            if "encrypt" in text and "not" not in text:
                return True
            return False
        return False

    def inspect(self, path: Path) -> Dict[str, Any]:
        self._ensure_ready()
        abs_path = str(path.resolve())
        with self._lock:
            rc, out = self._run(["-f", abs_path])
        enc = self._parse_encrypted(out, rc)
        return {
            "encrypted": enc,
            "kind": "encrypted" if enc else "plain",
            "path": abs_path,
            "size_bytes": path.stat().st_size,
            "cli_rc": rc,
            "cli_tail": out[-300:],
        }

    def decrypt_to(self, source: Path, output: Path) -> Dict[str, Any]:
        self._ensure_ready()
        output.parent.mkdir(parents=True, exist_ok=True)
        insp = self.inspect(source)
        shutil.copy2(source, output)
        src_abs = str(source.resolve())
        out_abs = str(output.resolve())
        if not insp["encrypted"]:
            return {
                "encrypted": False,
                "decrypted": False,
                "kind": insp["kind"],
                "source_path": src_abs,
                "output_path": out_abs,
                "message": "非密文，已原样复制",
            }
        with self._lock:
            rc, out = self._run(["-d", out_abs])
        ok = rc == 0 or "success" in out.lower() or "解密成功" in out or "Decrypt" in out
        # 若 CLI 原地解密失败，勿留下半成品迷惑调用方
        if not ok:
            raise RuntimeError(f"filelock900_test -d failed rc={rc}: {out[-500:]}")
        return {
            "encrypted": True,
            "decrypted": True,
            "kind": insp.get("kind") or "encrypted",
            "source_path": src_abs,
            "output_path": out_abs,
            "message": "解密成功(cli)",
        }


def build_backend() -> Backend:
    mode = _env("FILE_CRYPTO_MODE", "FENGCHAO_DECRYPT_MODE", default="mock").lower()
    if mode in ("mock",):
        return MockBackend()
    if mode in ("cli", "native", "filelock", "test"):
        # native 在新方案中默认走 CLI（不再要求 Java/JNA）
        return CliBackend()
    raise RuntimeError(f"未知 FILE_CRYPTO_MODE={mode}（支持 mock|cli|native）")


class AppState:
    def __init__(self) -> None:
        self.backend = build_backend()
        self.upload_dir = Path(
            _env("FILE_CRYPTO_UPLOAD", "FENGCHAO_DECRYPT_UPLOAD", default="/var/tmp/file-crypto/upload")
        )
        self.output_dir = Path(
            _env("FILE_CRYPTO_OUT", "FENGCHAO_DECRYPT_OUT", default="/var/tmp/file-crypto/out")
        )
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        auto = _env("FILE_CRYPTO_AUTO_INIT", "FENGCHAO_DECRYPT_AUTO_INIT", default="true").lower()
        if auto in ("1", "true", "yes") and self.backend.mode() != "mock":
            try:
                self.backend.init_keys()
            except Exception as e:  # noqa: BLE001 — 启动不因 init 失败直接崩，ready 会反映
                print(f"[file-crypto] auto-init failed: {e}", flush=True)


STATE = AppState()


def _json_response(handler: BaseHTTPRequestHandler, code: int, body: Dict[str, Any]) -> None:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


def _read_body(handler: BaseHTTPRequestHandler) -> bytes:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return b""
    return handler.rfile.read(length)


def _parse_form(body: bytes) -> Dict[str, str]:
    return {k: v[0] if isinstance(v, list) else v for k, v in urllib.parse.parse_qs(body.decode("utf-8")).items()}


def _parse_json(body: bytes) -> Dict[str, Any]:
    if not body:
        return {}
    data = json.loads(body.decode("utf-8"))
    return data if isinstance(data, dict) else {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[file-crypto] {self.address_string()} {fmt % args}", flush=True)

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        b = STATE.backend
        if path == "/health":
            _json_response(
                self,
                200,
                {"status": "UP", "mode": b.mode(), "ready": b.ready()},
            )
            return
        if path == "/v1/ready":
            code = 200 if b.ready() else 503
            _json_response(
                self,
                code,
                {"mode": b.mode(), "ready": b.ready(), "message": b.ready_message()},
            )
            return
        _json_response(self, 404, {"message": f"not found: {path}"})

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        ctype = (self.headers.get("Content-Type") or "").lower()
        body = _read_body(self)
        try:
            if path == "/v1/init":
                t0 = time.perf_counter()
                STATE.backend.init_keys()
                ms = int((time.perf_counter() - t0) * 1000)
                _json_response(
                    self,
                    200,
                    {
                        "ok": True,
                        "mode": STATE.backend.mode(),
                        "message": STATE.backend.ready_message(),
                        "elapsed_ms": ms,
                    },
                )
                return

            if path == "/v1/inspect":
                params = _parse_form(body) if "json" not in ctype else {
                    k: str(v) for k, v in _parse_json(body).items() if v is not None
                }
                # multipart 简化：仅支持 form path=（网关主路径）
                if "multipart" in ctype:
                    # 极简：不解析 multipart 文件；要求 path
                    params = _parse_form(body) if b"=" in body else {}
                file_path = params.get("path")
                if not file_path:
                    raise RuntimeError("path 必填（本 Python 服务以 path 模式为主）")
                t0 = time.perf_counter()
                r = STATE.backend.inspect(Path(file_path))
                ms = int((time.perf_counter() - t0) * 1000)
                r = {k: v for k, v in r.items() if k not in ("cli_rc", "cli_tail")}
                r["elapsed_ms"] = ms
                # 回传调用方给出的 path（勿 resolve 成宿主机真实路径，容器侧会找不到）
                if r.get("path") and str(r["path"]) != str(file_path):
                    r["resolved_path"] = r["path"]
                r["path"] = file_path
                _json_response(self, 200, r)
                return

            if path == "/v1/decrypt":
                if "json" in ctype:
                    params = {k: str(v) for k, v in _parse_json(body).items() if v is not None}
                else:
                    params = _parse_form(body)
                src = params.get("path")
                out = params.get("output_path")
                if not src:
                    raise RuntimeError("path 必填")
                if not out:
                    out = str(STATE.output_dir / Path(src).name)
                t0 = time.perf_counter()
                r = STATE.backend.decrypt_to(Path(src), Path(out))
                ms = int((time.perf_counter() - t0) * 1000)
                r["elapsed_ms"] = ms
                if r.get("source_path") and str(r["source_path"]) != str(src):
                    r["resolved_source_path"] = r["source_path"]
                if r.get("output_path") and str(r["output_path"]) != str(out):
                    r["resolved_output_path"] = r["output_path"]
                r["source_path"] = src
                r["output_path"] = out
                _json_response(self, 200, r)
                return

            _json_response(self, 404, {"message": f"not found: {path}"})
        except Exception as e:  # noqa: BLE001
            _json_response(self, 500, {"message": str(e)})


def main() -> None:
    port = int(_env("FILE_CRYPTO_PORT", "FENGCHAO_DECRYPT_PORT", default="18074") or "18074")
    host = _env("FILE_CRYPTO_HOST", default="0.0.0.0")
    print(
        f"[file-crypto] mode={STATE.backend.mode()} ready={STATE.backend.ready()} "
        f"listen={host}:{port} msg={STATE.backend.ready_message()}",
        flush=True,
    )
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.serve_forever()


if __name__ == "__main__":
    main()

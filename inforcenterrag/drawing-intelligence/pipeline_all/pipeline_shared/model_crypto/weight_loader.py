"""Load plaintext or AES-GCM encrypted model weights.

Encrypted ``.enc`` weights require htlicense + Model License Server.
Plaintext files are returned as-is for rollback / local experiments.

Ultralytics checkpoints still go through ``load_ultralytics_model`` (full model
object). Paddle ``.pdparams`` / Torch ``state_dict`` checkpoints use
``load_weight`` then framework-specific ``set_dict`` / ``load_state_dict``.
"""

from __future__ import annotations

import io
import os
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal, Optional, Union

from .crypto import decrypt_bytes, parse_envelope
from .license_client import LicenseClient

PathLike = Union[str, Path]
ModelKind = Literal["rtdetr", "yolo"]


@dataclass
class LoadedWeight:
    """Plain file or in-memory decrypted bytes. Caller must ``close()`` after deserialize."""

    source_path: Path
    model_id: Optional[str] = None
    key_id: Optional[str] = None
    plaintext_size: Optional[int] = None
    _plain: Optional[bytearray] = None
    _stream: Optional[BinaryIO] = None

    @property
    def encrypted(self) -> bool:
        return self._plain is not None

    def open(self) -> BinaryIO:
        if self._stream is not None:
            raise RuntimeError("weight source is already open")
        if self.encrypted:
            assert self._plain is not None
            self._stream = io.BytesIO(self._plain)
        else:
            self._stream = self.source_path.open("rb")
        return self._stream

    def close(self) -> None:
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        if self._plain is not None:
            self._plain[:] = b"\x00" * len(self._plain)
            self._plain = None

    def __enter__(self) -> "LoadedWeight":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def load_weight(
    weight_path: PathLike,
    *,
    audit: dict | None = None,
    skip_htlicense: bool = False,
) -> LoadedWeight:
    """Return a readable weight source. ``.enc`` is decrypted in memory, never written to disk."""
    path = Path(weight_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"权重文件不存在: {path}")
    if not path.name.endswith(".enc"):
        return LoadedWeight(source_path=path, plaintext_size=path.stat().st_size)

    if not skip_htlicense:
        from pipeline_shared.license_guard import ensure_license

        ensure_license()

    encrypted = path.read_bytes()
    header, _, _ = parse_envelope(encrypted)
    dek = _license_client().get_dek(
        model_id=header.model_id,
        expected_key_id=header.key_id,
        audit=audit,
    )
    plain = bytearray(decrypt_bytes(encrypted, key=dek))
    return LoadedWeight(
        source_path=path,
        model_id=header.model_id,
        key_id=header.key_id,
        plaintext_size=header.plaintext_size,
        _plain=plain,
    )


def load_ultralytics_model(
    weight_path: PathLike,
    *,
    model_kind: ModelKind,
    audit: dict | None = None,
    skip_htlicense: bool = False,
):
    """Load Ultralytics model; encrypted weights require htlicense + Model License Server."""
    path = Path(weight_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"权重文件不存在: {path}")

    if path.name.endswith(".enc"):
        source = load_weight(path, audit=audit, skip_htlicense=skip_htlicense)
        try:
            checkpoint = _torch_load_stream(source.open())
        finally:
            source.close()
        return _wrap_ultralytics_checkpoint(checkpoint, path=path, model_kind=model_kind)

    if model_kind == "rtdetr":
        from ultralytics import RTDETR

        return RTDETR(str(path))
    from ultralytics import YOLO

    return YOLO(str(path))


def _wrap_ultralytics_checkpoint(checkpoint, *, path: Path, model_kind: ModelKind):
    if not isinstance(checkpoint, dict) or checkpoint.get("model") is None:
        raise TypeError("checkpoint does not contain a complete model object")

    import torch
    from ultralytics import RTDETR, YOLO
    from ultralytics.utils import callbacks

    module = checkpoint["model"]
    module.eval()
    wrapper_cls = RTDETR if model_kind == "rtdetr" else YOLO
    wrapper = wrapper_cls.__new__(wrapper_cls)
    torch.nn.Module.__init__(wrapper)
    wrapper.callbacks = callbacks.get_default_callbacks()
    wrapper.predictor = None
    wrapper.trainer = None
    wrapper.ckpt = checkpoint
    wrapper.cfg = None
    wrapper.ckpt_path = str(path)
    wrapper.overrides = dict(getattr(module, "args", {}) or {})
    wrapper.task = getattr(module, "task", None) or "detect"
    wrapper.overrides["task"] = wrapper.task
    wrapper.metrics = None
    wrapper.model_name = path.name
    wrapper.model = module
    return wrapper


def _torch_load_stream(buffer: BinaryIO):
    import torch

    return torch.load(buffer, map_location="cpu", weights_only=False)


def _license_client() -> LicenseClient:
    cfg = _model_license_config()
    # 环境变量优先于 yaml，便于 Docker 用 MODEL_LICENSE_SERVER 覆盖本机 127.0.0.1
    required = {
        "server": os.environ.get("MODEL_LICENSE_SERVER") or cfg.get("server"),
        "username": os.environ.get("MODEL_LICENSE_USERNAME") or cfg.get("username"),
        "password": os.environ.get("MODEL_LICENSE_PASSWORD") or cfg.get("password"),
        "public_key": os.environ.get("MODEL_LICENSE_PUBLIC_KEY") or cfg.get("public_key"),
    }
    missing = [k for k, v in required.items() if not v]
    if missing:
        raise RuntimeError(
            "加密模型需要 model_license 配置或环境变量: "
            + ", ".join(missing)
        )
    public_key = Path(str(required["public_key"])).expanduser()
    if not public_key.is_absolute():
        public_key = (Path(__file__).resolve().parents[2] / public_key).resolve()
    if not public_key.is_file():
        raise FileNotFoundError(f"Model License 公钥不存在: {public_key}")
    return LicenseClient(
        base_url=str(required["server"]),
        username=str(required["username"]),
        password=str(required["password"]),
        server_public_key_path=public_key.resolve(),
    )


def _model_license_config() -> dict:
    try:
        import yaml

        root = Path(__file__).resolve().parents[2]
        for name in ("config/model_license.yaml", "model_license.yaml"):
            p = root / name
            if p.is_file():
                with open(p, encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                return data.get("model_license") or data
    except Exception:
        pass
    return {}

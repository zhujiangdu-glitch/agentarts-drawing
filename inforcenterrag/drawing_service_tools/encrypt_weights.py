#!/usr/bin/env python3
"""加密自研 Ultralytics 权重，更新 registry 与 license_store。"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from model_crypto import encrypt_file, parse_master_key, sha256_file, wrap_dek


def _load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _resolve(root: Path, rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else (root / p).resolve()


def _default_account_password() -> str:
    return "demo-customer-pass"


def _ensure_license_store(store_path: Path, *, master_key: bytes, model_keys: dict, models_meta: dict) -> None:
    if store_path.is_file():
        data = json.loads(store_path.read_text(encoding="utf-8"))
    else:
        from argon2 import PasswordHasher

        ph = PasswordHasher()
        data = {
            "accounts": [
                {
                    "username": "demo-customer",
                    "password_hash": ph.hash(_default_account_password()),
                    "enabled": True,
                    "expires_at": (datetime.now(timezone.utc) + timedelta(days=365)).isoformat(),
                    "models": list(models_meta.keys()),
                }
            ],
            "model_keys": {},
        }

    data.setdefault("model_keys", {})
    for model_id, meta in models_meta.items():
        data["model_keys"][model_id] = {
            "key_id": meta["key_id"],
            "dek_wrapped": wrap_dek(meta["dek"], master_key),
        }
    store_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _update_registry(registry_path: Path, encrypted: dict[str, dict]) -> None:
    with open(registry_path, encoding="utf-8") as f:
        reg = yaml.safe_load(f) or {}
    models = reg.setdefault("models", {})
    for model_id, meta in encrypted.items():
        entry = models.setdefault(model_id, {})
        versions = entry.setdefault("versions", {})
        ver = versions.setdefault(meta["version"], {})
        ver["path"] = meta["enc_rel"]
        ver["encrypted"] = True
        ver["key_id"] = meta["key_id"]
        ver["plaintext_sha256"] = meta["plaintext_sha256"]
        ver["sha256"] = meta["enc_sha256"]
        if "classes" not in ver and meta.get("classes"):
            ver["classes"] = meta["classes"]
    with open(registry_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(reg, f, allow_unicode=True, sort_keys=False)


def main() -> int:
    parser = argparse.ArgumentParser(description="加密审图自研模型权重")
    parser.add_argument("--config", default=str(ROOT / "config.yaml"))
    args = parser.parse_args()

    cfg = _load_config(Path(args.config))
    master_key = parse_master_key(str(cfg["master_key"]))
    ams_root = _resolve(ROOT, str(cfg.get("ai_model_service_root") or cfg["drawing_intelligence_root"]))
    di_root = _resolve(ROOT, str(cfg.get("drawing_intelligence_root") or "../drawing-intelligence"))
    ls_root = _resolve(ROOT, str(cfg["license_server_root"]))
    registry_path = ams_root / "model_weights" / "registry.yaml"
    store_path = _resolve(ls_root, str(cfg["license_store"]["path"]))

    encrypted_meta: dict[str, dict] = {}
    for model_id, spec in (cfg.get("models") or {}).items():
        src = _resolve(ams_root, str(spec["source"]))
        dst = _resolve(ams_root, str(spec["destination"]))
        if not src.is_file():
            print(f"[ERROR] 明文权重不存在: {src}", file=sys.stderr)
            return 1
        dek, plaintext_sha = encrypt_file(
            src,
            dst,
            model_id=model_id,
            model_version=str(spec["version"]),
            key_id=str(spec["key_id"]),
        )
        enc_sha = sha256_file(dst)
        dest_parts = Path(spec["destination"]).parts
        if "model_weights" in dest_parts:
            idx = dest_parts.index("model_weights") + 1
            enc_rel = "/".join(dest_parts[idx:])
        else:
            enc_rel = Path(spec["destination"]).name
        encrypted_meta[model_id] = {
            "version": str(spec["version"]),
            "key_id": str(spec["key_id"]),
            "dek": dek,
            "enc_rel": enc_rel,
            "plaintext_sha256": plaintext_sha,
            "enc_sha256": enc_sha,
            "classes": (yaml.safe_load(registry_path.read_text()) or {})
            .get("models", {})
            .get(model_id, {})
            .get("versions", {})
            .get(str(spec["version"]), {})
            .get("classes"),
        }
        print(f"[OK] {model_id} -> {dst} ({enc_sha[:16]}...)")

    _ensure_license_store(store_path, master_key=master_key, model_keys=encrypted_meta, models_meta=encrypted_meta)
    _update_registry(registry_path, encrypted_meta)
    print(f"[OK] license_store -> {store_path}")
    print(f"[OK] registry -> {registry_path}")

    pub_src = ls_root / "keys" / "signing_public.pem"
    pub_dst = di_root / "pipeline_all" / "keys" / "signing_public.pem"
    if pub_src.is_file():
        pub_dst.parent.mkdir(parents=True, exist_ok=True)
        pub_dst.write_bytes(pub_src.read_bytes())
        print(f"[OK] signing_public.pem -> {pub_dst}")

    if cfg.get("remove_plaintext"):
        for model_id, spec in (cfg.get("models") or {}).items():
            src = _resolve(ams_root, str(spec["source"]))
            if src.is_file():
                src.unlink()
                print(f"[OK] 已删除明文: {src} ({model_id})")

    print("\n开发账号: demo-customer / demo-customer-pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

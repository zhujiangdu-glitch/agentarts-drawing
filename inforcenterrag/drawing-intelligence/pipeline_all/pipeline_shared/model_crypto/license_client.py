from __future__ import annotations

import base64
import hashlib
import json
import secrets
from datetime import datetime, timezone
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

from .key_store import generate_ephemeral_private_key, public_key_pem


class LicenseError(RuntimeError):
    pass


def _canonical_json(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


class LicenseClient:
    def __init__(
        self,
        *,
        base_url: str,
        username: str,
        password: str,
        server_public_key_path: Path,
        http_client=None,
    ):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        key = serialization.load_pem_public_key(server_public_key_path.read_bytes())
        if not isinstance(key, ed25519.Ed25519PublicKey):
            raise TypeError("server signing key is not Ed25519")
        self.server_public_key = key
        self.http_client = http_client

    def get_dek(
        self,
        *,
        model_id: str,
        expected_key_id: str,
        request_id: str | None = None,
        audit: dict | None = None,
    ) -> bytes:
        private_key = generate_ephemeral_private_key()
        return self._fetch(
            model_id,
            expected_key_id,
            request_id or secrets.token_urlsafe(24),
            private_key,
            audit or {},
        )

    def _verify_and_unwrap(
        self,
        response: dict,
        model_id: str,
        key_id: str,
        request_id: str,
        private_key: rsa.RSAPrivateKey,
    ) -> bytes:
        lease = response["lease"]
        signature = base64.b64decode(response["signature"], validate=True)
        self.server_public_key.verify(signature, _canonical_json(lease))
        expires = datetime.fromisoformat(lease["expires_at"].replace("Z", "+00:00"))
        if expires <= datetime.now(timezone.utc):
            raise LicenseError("license has expired")
        if lease["model_id"] != model_id or lease["key_id"] != key_id:
            raise LicenseError("license does not match encrypted model")
        if lease["request_id"] != request_id:
            raise LicenseError("license does not match this task")
        expected_hash = hashlib.sha256(public_key_pem(private_key).encode("ascii")).hexdigest()
        if lease["client_public_key_sha256"] != expected_hash:
            raise LicenseError("license is not bound to this task key")
        wrapped = base64.b64decode(lease["wrapped_dek"], validate=True)
        dek = private_key.decrypt(
            wrapped,
            padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None),
        )
        if len(dek) != 32:
            raise LicenseError("license contains an invalid model key")
        return dek

    def _fetch(
        self,
        model_id: str,
        key_id: str,
        request_id: str,
        private_key: rsa.RSAPrivateKey,
        audit: dict,
    ) -> bytes:
        try:
            owned = self.http_client is None
            client = self.http_client or httpx.Client(base_url=self.base_url, timeout=10.0)
            try:
                auth = client.post("/v1/token", json={"username": self.username, "password": self.password})
                auth.raise_for_status()
                token = auth.json()["access_token"]
                response = client.post(
                    "/v1/licenses/lease",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "model_id": model_id,
                        "request_id": request_id,
                        "client_public_key_pem": public_key_pem(private_key),
                        **audit,
                    },
                )
                response.raise_for_status()
                payload = response.json()
            finally:
                if owned:
                    client.close()
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise LicenseError(f"online license request failed: {exc}") from exc
        return self._verify_and_unwrap(payload, model_id, key_id, request_id, private_key)

"""Utilidades de seguridad: hash de contraseñas (PBKDF2) y cookies firmadas sin estado."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

PBKDF2_ITERATIONS = 260_000


def hash_password(password: str, salt: str | None = None) -> str:
    """Genera un hash PBKDF2-HMAC-SHA256 con sal aleatoria."""
    actual_salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        actual_salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${actual_salt}${dk.hex()}"


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verifica una contraseña contra su hash almacenado en tiempo constante."""
    try:
        scheme, iter_str, salt, expected_hex = encoded_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            iterations,
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except (ValueError, TypeError):
        return False


def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64_decode(token: str) -> bytes:
    padding = "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(token + padding)


def sign_payload(payload: dict[str, Any], secret_key: str, max_age_seconds: int = 86400 * 7) -> str:
    """Firma un diccionario JSON con HMAC-SHA256 y expiración embebida."""
    envelope = {
        "d": payload,
        "exp": int(time.time()) + max_age_seconds,
    }
    raw = json.dumps(envelope, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    body = _b64_encode(raw)
    sig = hmac.new(secret_key.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64_encode(sig)}"


def verify_payload(token: str | None, secret_key: str) -> dict[str, Any] | None:
    """Valida firma y expiración de una cookie firmada; devuelve el payload o None."""
    if not token or "." not in token:
        return None
    try:
        body, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(
            secret_key.encode("utf-8"), body.encode("ascii"), hashlib.sha256
        ).digest()
        provided_sig = _b64_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        envelope = json.loads(_b64_decode(body).decode("utf-8"))
        if int(envelope.get("exp", 0)) < int(time.time()):
            return None
        data = envelope.get("d")
        return data if isinstance(data, dict) else None
    except Exception:
        return None

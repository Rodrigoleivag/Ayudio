"""Password hashing, JWT and at-rest encryption of channel credentials."""

import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt
from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(claims: dict[str, Any]) -> str:
    s = get_settings()
    now = datetime.now(UTC)
    payload = {**claims, "iat": now, "exp": now + timedelta(minutes=s.jwt_ttl_minutes)}
    return jwt.encode(payload, s.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])


def _fernet() -> Fernet:
    key = get_settings().secrets_encryption_key
    if not key:
        raise RuntimeError("SECRETS_ENCRYPTION_KEY is not configured; channel credentials cannot be stored.")
    return Fernet(key.encode())


def encrypt_secrets(data: dict[str, Any]) -> str:
    return _fernet().encrypt(json.dumps(data).encode()).decode()


def decrypt_secrets(token: str | None) -> dict[str, Any]:
    if not token:
        return {}
    try:
        return json.loads(_fernet().decrypt(token.encode()))
    except InvalidToken as exc:  # pragma: no cover - key rotation / corruption
        raise RuntimeError("Could not decrypt channel credentials (wrong SECRETS_ENCRYPTION_KEY?)") from exc


def random_token(nbytes: int = 24) -> str:
    return secrets.token_urlsafe(nbytes)


_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I to avoid confusion when dictated


def booking_code() -> str:
    """Human friendly, non-guessable booking code (~1e12 combinations)."""
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(8))

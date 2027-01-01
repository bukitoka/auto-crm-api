import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash

from app.core.config import settings

_password_hash = PasswordHash.recommended()  # Argon2


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, hashed_password: str) -> bool:
    return _password_hash.verify(password, hashed_password)


def create_access_token(
    user_id: uuid.UUID, hashed_password: str, *, signed_in_at: datetime | None = None
) -> str:
    """A login token. It carries the password fingerprint, so changing or resetting
    the password signs every other session out."""
    now = datetime.now(UTC)
    signed_in_at = signed_in_at or now
    # Renewing a token extends it, but never past the session's absolute end.
    expires_at = min(
        now + timedelta(minutes=settings.access_token_expire_minutes),
        signed_in_at + timedelta(days=settings.session_max_days),
    )
    payload = {
        "sub": str(user_id),
        "pwd": _password_fingerprint(hashed_password),
        "iat": now,
        "auth_time": int(signed_in_at.timestamp()),
        "exp": expires_at,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> tuple[uuid.UUID, str] | None:
    """Return (user id, password fingerprint), or None if the token is invalid/expired."""
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
        if "purpose" in payload:  # e.g. a workspace-sync state token is not a login token
            return None
        return uuid.UUID(payload["sub"]), payload["pwd"]
    except jwt.PyJWTError, KeyError, ValueError:
        return None


def token_signed_in_at(token: str) -> datetime:
    """When the person behind an already verified token last signed in."""
    payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    return datetime.fromtimestamp(payload.get("auth_time", payload["exp"]), UTC)


def _password_fingerprint(hashed_password: str) -> str:
    """Short hash of the current password hash. Changing the password changes it,
    which signs old sessions out without storing tokens in the database."""
    return hashlib.sha256(hashed_password.encode()).hexdigest()[:16]


def password_matches_fingerprint(hashed_password: str, fingerprint: str) -> bool:
    return secrets.compare_digest(_password_fingerprint(hashed_password), fingerprint)


def is_valid_api_key(api_key: str) -> bool:
    expected = settings.automation_api_key
    return bool(expected) and secrets.compare_digest(api_key, expected)


def generate_secret() -> str:
    return secrets.token_urlsafe(32)

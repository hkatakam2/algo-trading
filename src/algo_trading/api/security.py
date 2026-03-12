"""Authentication and MFA helpers for the API layer."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Lock

import jwt
import pyotp

from algo_trading.config import Settings


class TokenValidationError(ValueError):
    """Raised when a JWT fails validation."""


class MFAUnavailableError(RuntimeError):
    """Raised when MFA is not configured."""


@dataclass(frozen=True)
class TokenClaims:
    subject: str
    token_type: str
    issued_at: datetime
    expires_at: datetime
    jti: str


class TokenService:
    """Creates and validates JWT access/refresh tokens."""

    def __init__(self, settings: Settings) -> None:
        self._issuer = settings.api.jwt_issuer
        self._secret = settings.api.get_jwt_secret()
        self._access_ttl = timedelta(minutes=settings.api.access_token_minutes)
        self._refresh_ttl = timedelta(minutes=settings.api.refresh_token_minutes)

    def create_access_token(self, subject: str) -> tuple[str, datetime]:
        return self._encode(subject, token_type="access", ttl=self._access_ttl)  # noqa: S106

    def create_refresh_token(self, subject: str) -> tuple[str, datetime]:
        return self._encode(subject, token_type="refresh", ttl=self._refresh_ttl)  # noqa: S106

    def decode(self, token: str, *, expected_type: str) -> TokenClaims:
        try:
            payload = jwt.decode(
                token,
                self._secret,
                algorithms=["HS256"],
                issuer=self._issuer,
                options={"require": ["exp", "iat", "sub", "iss"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise TokenValidationError("token_expired") from exc
        except jwt.InvalidTokenError as exc:
            raise TokenValidationError("token_invalid") from exc

        token_type = str(payload.get("type", ""))
        if token_type != expected_type:
            raise TokenValidationError("token_type_mismatch")

        if "iat" not in payload or "exp" not in payload:
            raise TokenValidationError("token_missing_claims")
        issued_at = _to_datetime(payload.get("iat"))
        expires_at = _to_datetime(payload.get("exp"))
        subject = str(payload.get("sub", ""))
        jti = str(payload.get("jti", ""))
        if not subject or not jti:
            raise TokenValidationError("token_missing_claims")

        return TokenClaims(
            subject=subject,
            token_type=token_type,
            issued_at=issued_at,
            expires_at=expires_at,
            jti=jti,
        )

    def _encode(self, subject: str, *, token_type: str, ttl: timedelta) -> tuple[str, datetime]:
        now = datetime.now(tz=UTC)
        exp = now + ttl
        payload = {
            "sub": subject,
            "iss": self._issuer,
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
            "type": token_type,
            "jti": secrets.token_hex(16),
        }
        token = jwt.encode(payload, self._secret, algorithm="HS256")
        return token, exp


class MFAService:
    """TOTP verification with anti-replay protection."""

    def __init__(self, settings: Settings) -> None:
        secret = settings.api.get_totp_secret()
        if not secret:
            raise MFAUnavailableError("mfa_totp_secret_missing")
        self._totp = pyotp.TOTP(secret, issuer=settings.api.mfa_totp_issuer)
        self._window = settings.api.mfa_totp_valid_window
        self._lock = Lock()
        self._used: dict[str, float] = {}

    def verify(self, code: str, *, consume: bool = True) -> bool:
        if not self._totp.verify(code, valid_window=self._window):
            return False
        if not consume:
            return True

        now = time.time()
        step = int(now // self._totp.interval)
        key = f"{code}:{step}"
        with self._lock:
            self._prune(now)
            if key in self._used:
                return False
            self._used[key] = now
        return True

    def _prune(self, now: float) -> None:
        ttl = self._totp.interval * (self._window + 2)
        expired = [key for key, ts in self._used.items() if (now - ts) > ttl]
        for key in expired:
            self._used.pop(key, None)


def _to_datetime(value: object) -> datetime:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(float(value), tz=UTC)
    if isinstance(value, datetime):
        return value
    return datetime.fromtimestamp(0, tz=UTC)

"""Unit tests for JWT auth flow and expiry handling."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from algo_trading.api.security import TokenService, TokenValidationError
from algo_trading.config import load_config


@pytest.fixture()
def settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ALGO_API_JWT_SECRET", "jwt-test-secret")
    return load_config()


def test_access_token_round_trip(settings) -> None:
    service = TokenService(settings)
    token, exp = service.create_access_token("admin")

    claims = service.decode(token, expected_type="access")

    assert claims.subject == "admin"
    assert claims.token_type == "access"  # noqa: S105
    assert int(claims.expires_at.timestamp()) == int(exp.timestamp())
    assert claims.jti


def test_refresh_token_round_trip(settings) -> None:
    service = TokenService(settings)
    token, exp = service.create_refresh_token("admin")

    claims = service.decode(token, expected_type="refresh")

    assert claims.subject == "admin"
    assert claims.token_type == "refresh"  # noqa: S105
    assert int(claims.expires_at.timestamp()) == int(exp.timestamp())


def test_refresh_token_type_mismatch(settings) -> None:
    service = TokenService(settings)
    token, _ = service.create_refresh_token("admin")

    with pytest.raises(TokenValidationError) as exc:
        service.decode(token, expected_type="access")

    assert str(exc.value) == "token_type_mismatch"


def test_expired_token_rejected(settings) -> None:
    service = TokenService(settings)
    secret = settings.api.get_jwt_secret()
    now = datetime.now(tz=UTC)
    payload = {
        "sub": "admin",
        "iss": settings.api.jwt_issuer,
        "iat": int((now - timedelta(minutes=10)).timestamp()),
        "exp": int((now - timedelta(minutes=5)).timestamp()),
        "type": "access",
        "jti": "expired-token",
    }
    token = jwt.encode(payload, secret, algorithm="HS256")

    with pytest.raises(TokenValidationError) as exc:
        service.decode(token, expected_type="access")

    assert str(exc.value) == "token_expired"

"""Secrets provider abstraction for the algo-trading system.

Supports pluggable backends:
    - ``local``  — reads from environment variables / ``.env`` file
    - ``aws``    — reads from AWS Secrets Manager (stubbed until AWS deployment)

Provider selection is controlled by ``secrets.provider`` in config YAML.
"""

from __future__ import annotations

import logging
import os
from abc import ABC, abstractmethod
from enum import StrEnum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class SecretsProviderType(StrEnum):
    """Supported secrets backend types."""

    LOCAL = "local"
    AWS = "aws"


# ---------------------------------------------------------------------------
# API key scopes
# ---------------------------------------------------------------------------


class APIKeyScope(StrEnum):
    """Named scopes for API key access control.

    Each scope maps to a distinct set of credentials with different
    permissions on the broker / system:
        - TRADING_ENGINE: full read + write + trade (used by the core engine)
        - MOBILE_APP: read positions + close positions only
        - WATCHDOG: read positions + emergency close all
    """

    TRADING_ENGINE = "trading_engine"
    MOBILE_APP = "mobile_app"
    WATCHDOG = "watchdog"


# Default env-var names per scope
DEFAULT_SCOPE_ENV_KEYS: dict[APIKeyScope, dict[str, str]] = {
    APIKeyScope.TRADING_ENGINE: {
        "api_key": "ALPACA_API_KEY",
        "api_secret": "ALPACA_API_SECRET",
    },
    APIKeyScope.MOBILE_APP: {
        "api_key": "ALPACA_MOBILE_API_KEY",
        "api_secret": "ALPACA_MOBILE_API_SECRET",
    },
    APIKeyScope.WATCHDOG: {
        "api_key": "ALPACA_WATCHDOG_API_KEY",
        "api_secret": "ALPACA_WATCHDOG_API_SECRET",
    },
}


# ---------------------------------------------------------------------------
# Abstract base class
# ---------------------------------------------------------------------------


class SecretsProvider(ABC):
    """Abstract interface for retrieving secret values."""

    @abstractmethod
    def get_secret(self, key: str) -> str:
        """Return the secret value for *key*.

        Raises:
            KeyError: If the secret is not found.
        """

    def get_secret_or_default(self, key: str, default: str = "") -> str:
        """Return the secret value for *key*, or *default* if missing."""
        try:
            return self.get_secret(key)
        except KeyError:
            return default

    def get_scoped_credentials(self, scope: APIKeyScope) -> tuple[str, str]:
        """Return ``(api_key, api_secret)`` for the given scope.

        Raises:
            KeyError: If either credential is missing.
        """
        env_keys = DEFAULT_SCOPE_ENV_KEYS[scope]
        api_key = self.get_secret(env_keys["api_key"])
        api_secret = self.get_secret(env_keys["api_secret"])
        return api_key, api_secret


# ---------------------------------------------------------------------------
# Local provider — env vars + optional .env file
# ---------------------------------------------------------------------------


class LocalSecretsProvider(SecretsProvider):
    """Reads secrets from environment variables, optionally loading a ``.env`` file first.

    Loading order (later wins):
        1. Existing environment variables
        2. Values parsed from the ``.env`` file (if present)
        3. Environment variables set *after* provider construction

    The ``.env`` file is **not** loaded into ``os.environ`` to avoid side-effects
    for other processes; values are kept in an internal dict and merged at
    lookup time.
    """

    def __init__(self, env_file: str | Path | None = None) -> None:
        self._overrides: dict[str, str] = {}
        if env_file is not None:
            self._load_env_file(Path(env_file))
        else:
            # Auto-detect .env in the project root
            candidate = Path.cwd() / ".env"
            if candidate.is_file():
                self._load_env_file(candidate)

    def get_secret(self, key: str) -> str:
        """Look up *key* in env vars first, then .env overrides.

        Raises:
            KeyError: If the key is not found in either source.
        """
        # Environment variables take precedence over .env file values
        value = os.environ.get(key)
        if value is not None and value != "":
            return value

        if key in self._overrides:
            return self._overrides[key]

        raise KeyError(key)

    # ------------------------------------------------------------------

    def _load_env_file(self, path: Path) -> None:
        """Parse a simple KEY=VALUE .env file (ignores comments and blanks)."""
        if not path.is_file():
            logger.debug("env_file_not_found: %s", path)
            return

        logger.info("loading_env_file: %s", path)
        with open(path) as fh:
            for lineno, raw_line in enumerate(fh, start=1):
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    logger.warning("env_file_skip_line: %s:%d — no '='", path, lineno)
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip()
                # Strip surrounding quotes
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                    value = value[1:-1]
                self._overrides[key] = value


# ---------------------------------------------------------------------------
# AWS Secrets Manager provider (stubbed)
# ---------------------------------------------------------------------------


class AWSSecretsProvider(SecretsProvider):
    """Reads secrets from AWS Secrets Manager.

    This implementation is **code-complete but untested** until AWS
    infrastructure is provisioned.  It lazily imports ``boto3`` so that
    local development does not require AWS SDK dependencies.
    """

    def __init__(
        self,
        *,
        secret_name: str = "algo-trading/secrets",  # noqa: S107
        region: str = "us-east-1",
        cache_ttl_seconds: int = 300,
    ) -> None:
        self._secret_name = secret_name
        self._region = region
        self._cache_ttl = cache_ttl_seconds
        self._cache: dict[str, str] | None = None
        self._cache_loaded_at: float = 0.0

    def get_secret(self, key: str) -> str:
        """Fetch *key* from the cached secret bundle.

        Raises:
            KeyError: If the key is not present in the secret JSON.
            RuntimeError: If AWS Secrets Manager is unreachable.
        """
        secrets = self._get_secrets_bundle()
        if key not in secrets:
            raise KeyError(key)
        return secrets[key]

    # ------------------------------------------------------------------

    def _get_secrets_bundle(self) -> dict[str, str]:
        """Return the full secret dict, refreshing cache if stale."""
        import time as _time

        now = _time.monotonic()
        if self._cache is not None and (now - self._cache_loaded_at) < self._cache_ttl:
            return self._cache

        self._cache = self._fetch_from_aws()
        self._cache_loaded_at = now
        return self._cache

    def _fetch_from_aws(self) -> dict[str, str]:
        """Call AWS Secrets Manager and parse the JSON response."""
        import json

        try:
            import boto3  # type: ignore[import-not-found]
        except ImportError:
            msg = "boto3 is required for AWSSecretsProvider. " "Install it with: pip install boto3"
            raise RuntimeError(msg) from None

        try:
            client = boto3.client("secretsmanager", region_name=self._region)
            response = client.get_secret_value(SecretId=self._secret_name)
            secret_string: str = response["SecretString"]
            data: Any = json.loads(secret_string)
            if not isinstance(data, dict):
                actual_type = type(data).__name__
                msg = f"Expected JSON object in secret '{self._secret_name}', got {actual_type}"
                raise RuntimeError(msg)
            return {str(k): str(v) for k, v in data.items()}
        except ImportError:
            raise
        except Exception as exc:
            msg = f"Failed to fetch secret '{self._secret_name}' from AWS: {exc}"
            raise RuntimeError(msg) from exc


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


def create_secrets_provider(
    provider_type: SecretsProviderType | str = SecretsProviderType.LOCAL,
    *,
    env_file: str | Path | None = None,
    aws_secret_name: str = "algo-trading/secrets",  # noqa: S107
    aws_region: str = "us-east-1",
    aws_cache_ttl_seconds: int = 300,
) -> SecretsProvider:
    """Create and return a SecretsProvider based on config.

    Args:
        provider_type: ``"local"`` or ``"aws"``.
        env_file: Path to .env file (local provider only).
        aws_secret_name: AWS Secrets Manager secret name.
        aws_region: AWS region.
        aws_cache_ttl_seconds: Cache TTL for AWS secrets.

    Returns:
        A configured ``SecretsProvider`` instance.
    """
    provider_type = SecretsProviderType(provider_type)

    if provider_type == SecretsProviderType.LOCAL:
        return LocalSecretsProvider(env_file=env_file)

    if provider_type == SecretsProviderType.AWS:
        return AWSSecretsProvider(
            secret_name=aws_secret_name,
            region=aws_region,
            cache_ttl_seconds=aws_cache_ttl_seconds,
        )

    msg = f"Unknown secrets provider type: {provider_type}"
    raise ValueError(msg)

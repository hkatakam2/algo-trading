"""Unit tests for the secrets provider abstraction (Epic 5.2)."""

from __future__ import annotations

import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from algo_trading.config.secrets import (
    APIKeyScope,
    AWSSecretsProvider,
    LocalSecretsProvider,
    SecretsProviderType,
    create_secrets_provider,
)

# ---------------------------------------------------------------------------
# LocalSecretsProvider
# ---------------------------------------------------------------------------


class TestLocalSecretsProvider:
    def test_reads_from_env_var(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("MY_SECRET", "hunter2")
        provider = LocalSecretsProvider(env_file=None)
        assert provider.get_secret("MY_SECRET") == "hunter2"

    def test_missing_key_raises_key_error(self) -> None:
        provider = LocalSecretsProvider(env_file=None)
        with pytest.raises(KeyError):
            provider.get_secret("DEFINITELY_DOES_NOT_EXIST_XYZ_987")

    def test_get_secret_or_default(self) -> None:
        provider = LocalSecretsProvider(env_file=None)
        assert provider.get_secret_or_default("NOPE_XYZ", "fallback") == "fallback"

    def test_reads_from_env_file(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text("FOO_KEY=bar_value\nBAZ_KEY='quoted_val'\n")
        provider = LocalSecretsProvider(env_file=env_file)
        assert provider.get_secret("FOO_KEY") == "bar_value"
        assert provider.get_secret("BAZ_KEY") == "quoted_val"

    def test_env_var_takes_precedence_over_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text("MY_KEY=from_file\n")
        monkeypatch.setenv("MY_KEY", "from_env")
        provider = LocalSecretsProvider(env_file=env_file)
        assert provider.get_secret("MY_KEY") == "from_env"

    def test_ignores_comments_and_blanks(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            textwrap.dedent(
                """\
                # This is a comment
                REAL_KEY=real_value

                # Another comment
                ANOTHER=123
            """
            )
        )
        provider = LocalSecretsProvider(env_file=env_file)
        assert provider.get_secret("REAL_KEY") == "real_value"
        assert provider.get_secret("ANOTHER") == "123"

    def test_double_quoted_values(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text('QUOTED="hello world"\n')
        provider = LocalSecretsProvider(env_file=env_file)
        assert provider.get_secret("QUOTED") == "hello world"

    def test_missing_env_file_does_not_crash(self, tmp_path: Path) -> None:
        provider = LocalSecretsProvider(env_file=tmp_path / "nonexistent.env")
        with pytest.raises(KeyError):
            provider.get_secret("ANYTHING")

    def test_auto_detect_env_file(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text("AUTO_KEY=auto_val\n")
        monkeypatch.chdir(tmp_path)
        provider = LocalSecretsProvider()
        assert provider.get_secret("AUTO_KEY") == "auto_val"


# ---------------------------------------------------------------------------
# AWSSecretsProvider
# ---------------------------------------------------------------------------


class TestAWSSecretsProvider:
    def test_raises_runtime_error_without_boto3(self) -> None:
        provider = AWSSecretsProvider(secret_name="test", region="us-east-1")  # noqa: S106
        with patch.dict("sys.modules", {"boto3": None}):
            with pytest.raises(RuntimeError, match="boto3"):
                provider.get_secret("ANY_KEY")

    def test_caches_secrets(self) -> None:
        mock_boto3 = MagicMock()
        mock_client = MagicMock()
        mock_boto3.client.return_value = mock_client
        mock_client.get_secret_value.return_value = {"SecretString": '{"DB_PASS": "secret123"}'}

        with patch.dict("sys.modules", {"boto3": mock_boto3}):
            provider = AWSSecretsProvider(
                secret_name="test",  # noqa: S106
                region="us-east-1",
                cache_ttl_seconds=60,
            )
            assert provider.get_secret("DB_PASS") == "secret123"
            # Second call should use cache
            assert provider.get_secret("DB_PASS") == "secret123"
            assert mock_client.get_secret_value.call_count == 1

    def test_missing_key_raises_key_error(self) -> None:
        mock_boto3 = MagicMock()
        mock_client = MagicMock()
        mock_boto3.client.return_value = mock_client
        mock_client.get_secret_value.return_value = {"SecretString": '{"ONLY_THIS": "exists"}'}

        with patch.dict("sys.modules", {"boto3": mock_boto3}):
            provider = AWSSecretsProvider(secret_name="test", region="us-east-1")  # noqa: S106
            with pytest.raises(KeyError):
                provider.get_secret("NOT_HERE")


# ---------------------------------------------------------------------------
# Scoped credentials
# ---------------------------------------------------------------------------


class TestScopedCredentials:
    def test_get_scoped_credentials(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ALPACA_API_KEY", "key123")
        monkeypatch.setenv("ALPACA_API_SECRET", "secret456")
        provider = LocalSecretsProvider(env_file=None)
        key, secret = provider.get_scoped_credentials(APIKeyScope.TRADING_ENGINE)
        assert key == "key123"
        assert secret == "secret456"  # noqa: S105

    def test_missing_scope_credential_raises(self) -> None:
        provider = LocalSecretsProvider(env_file=None)
        with pytest.raises(KeyError):
            provider.get_scoped_credentials(APIKeyScope.WATCHDOG)


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------


class TestCreateSecretsProvider:
    def test_creates_local_provider(self) -> None:
        provider = create_secrets_provider("local")
        assert isinstance(provider, LocalSecretsProvider)

    def test_creates_aws_provider(self) -> None:
        provider = create_secrets_provider("aws")
        assert isinstance(provider, AWSSecretsProvider)

    def test_enum_value_accepted(self) -> None:
        provider = create_secrets_provider(SecretsProviderType.LOCAL)
        assert isinstance(provider, LocalSecretsProvider)

    def test_invalid_provider_raises(self) -> None:
        with pytest.raises(ValueError):
            create_secrets_provider("gcp")


# ---------------------------------------------------------------------------
# SecretsConfig in Settings
# ---------------------------------------------------------------------------


class TestSecretsConfig:
    def test_default_config(self) -> None:
        from algo_trading.config.models import SecretsConfig

        cfg = SecretsConfig()
        assert cfg.provider == "local"
        assert cfg.env_file == ".env"
        assert "trading_engine" in cfg.scopes
        assert "mobile_app" in cfg.scopes
        assert "watchdog" in cfg.scopes

    def test_invalid_provider_rejected(self) -> None:
        from algo_trading.config.models import SecretsConfig

        with pytest.raises(ValueError):
            SecretsConfig(provider="gcp")

    def test_settings_includes_secrets(self) -> None:
        from algo_trading.config.models import Settings

        settings = Settings(symbols={"watchlist": ["AAPL"]})
        assert settings.secrets.provider == "local"

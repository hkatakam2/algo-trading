"""Unit tests for the cross-region watchdog Lambda handler.

Tests the handler at infra/modules/watchdog_cross_region/lambda_src/handler.py
which is deployed as an AWS Lambda in us-west-2 to monitor the trading
engine ALB in us-east-1.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Add the Lambda source to the path so we can import it
_lambda_src = (
    Path(__file__).resolve().parents[2]
    / "infra"
    / "modules"
    / "watchdog_cross_region"
    / "lambda_src"
)
sys.path.insert(0, str(_lambda_src))

import handler  # noqa: E402

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_handler_state():
    """Reset module-level caches between tests."""
    handler._cached_secret = None
    handler._secret_cache_time = 0
    handler._secrets_client = None
    handler._sns_client = None
    handler._ssm_client = None
    yield


@pytest.fixture()
def env_vars(monkeypatch):
    """Set required environment variables."""
    monkeypatch.setenv("HEALTH_CHECK_URL", "https://alb.example.com/health/ready")
    monkeypatch.setenv("AWS_SECRET_NAME", "algo-trading/watchdog")
    monkeypatch.setenv("SNS_TOPIC_ARN", "arn:aws:sns:us-west-2:123456789012:alerts")
    monkeypatch.setenv("FAILURE_THRESHOLD", "3")
    monkeypatch.setenv("EMERGENCY_CLOSE_ENABLED", "false")
    monkeypatch.setenv("ALPACA_PAPER", "true")
    monkeypatch.setenv("STATE_PARAMETER_NAME", "/algo-trading/watchdog/consecutive-failures")


# ---------------------------------------------------------------------------
# Health check function
# ---------------------------------------------------------------------------


def test_check_health_returns_healthy():
    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({"status": "ready"}).encode()

    with patch("handler.HTTPSConnection") as mock_conn_cls:
        mock_conn = MagicMock()
        mock_conn.getresponse.return_value = mock_resp
        mock_conn_cls.return_value = mock_conn

        result = handler._check_health("https://alb.example.com/health/ready")

    assert result["healthy"] is True
    assert result["status_code"] == 200
    assert result["error"] is None


def test_check_health_returns_unhealthy_on_degraded():
    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({"status": "degraded"}).encode()

    with patch("handler.HTTPSConnection") as mock_conn_cls:
        mock_conn = MagicMock()
        mock_conn.getresponse.return_value = mock_resp
        mock_conn_cls.return_value = mock_conn

        result = handler._check_health("https://alb.example.com/health/ready")

    assert result["healthy"] is False
    assert "Unhealthy status" in result["error"]


def test_check_health_returns_unhealthy_on_503():
    mock_resp = MagicMock()
    mock_resp.status = 503
    mock_resp.read.return_value = json.dumps({"status": "error"}).encode()

    with patch("handler.HTTPSConnection") as mock_conn_cls:
        mock_conn = MagicMock()
        mock_conn.getresponse.return_value = mock_resp
        mock_conn_cls.return_value = mock_conn

        result = handler._check_health("https://alb.example.com/health/ready")

    assert result["healthy"] is False
    assert result["status_code"] == 503


def test_check_health_handles_connection_error():
    with patch("handler.HTTPSConnection") as mock_conn_cls:
        mock_conn_cls.side_effect = ConnectionError("refused")
        result = handler._check_health("https://alb.example.com/health/ready")

    assert result["healthy"] is False
    assert result["status_code"] is None
    assert "refused" in result["error"]


def test_check_health_handles_timeout():
    with patch("handler.HTTPSConnection") as mock_conn_cls:
        mock_conn = MagicMock()
        mock_conn.request.side_effect = TimeoutError("timed out")
        mock_conn_cls.return_value = mock_conn

        result = handler._check_health("https://alb.example.com/health/ready")

    assert result["healthy"] is False
    assert "timed out" in result["error"]


def test_check_health_ok_status():
    """The 'ok' status (liveness probe) should be treated as healthy."""
    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.read.return_value = json.dumps({"status": "ok"}).encode()

    with patch("handler.HTTPSConnection") as mock_conn_cls:
        mock_conn = MagicMock()
        mock_conn.getresponse.return_value = mock_resp
        mock_conn_cls.return_value = mock_conn

        result = handler._check_health("https://alb.example.com/health/ready")

    assert result["healthy"] is True


# ---------------------------------------------------------------------------
# Lambda handler — healthy path
# ---------------------------------------------------------------------------


def test_handler_healthy_resets_failures(env_vars):
    mock_ssm = MagicMock()
    mock_ssm.get_parameter.return_value = {"Parameter": {"Value": "2"}}

    with (
        patch(
            "handler._check_health",
            return_value={
                "healthy": True,
                "status_code": 200,
                "body": {"status": "ready"},
                "error": None,
            },
        ),
        patch("handler._get_ssm_client", return_value=mock_ssm),
    ):
        result = handler.lambda_handler({}, None)

    assert result["statusCode"] == 200
    body = json.loads(result["body"])
    assert body["healthy"] is True
    assert body["consecutive_failures"] == 0

    # Should have written 0 to SSM
    mock_ssm.put_parameter.assert_called_once()
    call_kwargs = mock_ssm.put_parameter.call_args
    assert call_kwargs[1]["Value"] == "0"


# ---------------------------------------------------------------------------
# Lambda handler — failure counting
# ---------------------------------------------------------------------------


def test_handler_increments_failure_count(env_vars):
    mock_ssm = MagicMock()
    mock_ssm.get_parameter.return_value = {"Parameter": {"Value": "1"}}

    with (
        patch(
            "handler._check_health",
            return_value={"healthy": False, "status_code": 503, "body": None, "error": "down"},
        ),
        patch("handler._get_ssm_client", return_value=mock_ssm),
    ):
        result = handler.lambda_handler({}, None)

    assert result["statusCode"] == 503
    body = json.loads(result["body"])
    assert body["consecutive_failures"] == 2
    assert body["threshold_breached"] is False


# ---------------------------------------------------------------------------
# Lambda handler — threshold breach
# ---------------------------------------------------------------------------


def test_handler_triggers_alert_at_threshold(env_vars):
    mock_ssm = MagicMock()
    mock_ssm.get_parameter.return_value = {"Parameter": {"Value": "2"}}

    mock_sns = MagicMock()

    with (
        patch(
            "handler._check_health",
            return_value={
                "healthy": False,
                "status_code": None,
                "body": None,
                "error": "connection refused",
            },
        ),
        patch("handler._get_ssm_client", return_value=mock_ssm),
        patch("handler._get_sns_client", return_value=mock_sns),
    ):
        result = handler.lambda_handler({}, None)

    assert result["statusCode"] == 503
    body = json.loads(result["body"])
    assert body["threshold_breached"] is True
    assert body["consecutive_failures"] == 3

    # SNS alert should have been sent
    mock_sns.publish.assert_called_once()
    sns_call = mock_sns.publish.call_args
    assert "UNRESPONSIVE" in sns_call[1]["Subject"]


def test_handler_triggers_emergency_close_when_enabled(env_vars, monkeypatch):
    monkeypatch.setenv("EMERGENCY_CLOSE_ENABLED", "true")
    mock_ssm = MagicMock()
    mock_ssm.get_parameter.return_value = {"Parameter": {"Value": "2"}}

    mock_sns = MagicMock()
    mock_secrets = MagicMock()
    mock_secrets.get_secret_value.return_value = {
        "SecretString": json.dumps(
            {
                "ALPACA_WATCHDOG_API_KEY": "test-key",
                "ALPACA_WATCHDOG_API_SECRET": "test-secret",
            }
        )
    }

    emergency_results = {"orders_cancelled": 2, "positions_closed": 1}

    with (
        patch(
            "handler._check_health",
            return_value={"healthy": False, "status_code": None, "body": None, "error": "timeout"},
        ),
        patch("handler._get_ssm_client", return_value=mock_ssm),
        patch("handler._get_sns_client", return_value=mock_sns),
        patch("handler._get_secrets_client", return_value=mock_secrets),
        patch("handler._emergency_close", return_value=emergency_results),
    ):
        result = handler.lambda_handler({}, None)

    body = json.loads(result["body"])
    assert body["threshold_breached"] is True
    assert body["emergency_close"]["orders_cancelled"] == 2
    assert body["emergency_close"]["positions_closed"] == 1


# ---------------------------------------------------------------------------
# Lambda handler — recovery notification
# ---------------------------------------------------------------------------


def test_handler_sends_recovery_notification(env_vars):
    """When recovering from a threshold-breached incident, send recovery SNS."""
    mock_ssm = MagicMock()
    mock_ssm.get_parameter.return_value = {"Parameter": {"Value": "5"}}  # Was above threshold

    mock_sns = MagicMock()

    with (
        patch(
            "handler._check_health",
            return_value={
                "healthy": True,
                "status_code": 200,
                "body": {"status": "ready"},
                "error": None,
            },
        ),
        patch("handler._get_ssm_client", return_value=mock_ssm),
        patch("handler._get_sns_client", return_value=mock_sns),
    ):
        result = handler.lambda_handler({}, None)

    assert result["statusCode"] == 200
    mock_sns.publish.assert_called_once()
    assert "RECOVERED" in mock_sns.publish.call_args[1]["Subject"]


# ---------------------------------------------------------------------------
# Lambda handler — missing config
# ---------------------------------------------------------------------------


def test_handler_fails_without_health_url(monkeypatch):
    monkeypatch.setenv("HEALTH_CHECK_URL", "")
    monkeypatch.setenv("STATE_PARAMETER_NAME", "/test/param")

    result = handler.lambda_handler({}, None)
    assert result["statusCode"] == 500


def test_handler_fails_without_state_param(monkeypatch):
    monkeypatch.setenv("HEALTH_CHECK_URL", "https://example.com/health")
    monkeypatch.setenv("STATE_PARAMETER_NAME", "")

    result = handler.lambda_handler({}, None)
    assert result["statusCode"] == 500


# ---------------------------------------------------------------------------
# Emergency close
# ---------------------------------------------------------------------------


def test_emergency_close_missing_credentials():
    result = handler._emergency_close({}, paper=True)
    assert "error" in result
    assert "Missing" in result["error"]


def test_emergency_close_calls_alpaca_api():
    secret = {
        "ALPACA_WATCHDOG_API_KEY": "test-key",
        "ALPACA_WATCHDOG_API_SECRET": "test-secret",
    }

    cancel_resp = MagicMock()
    cancel_resp.status = 200
    cancel_resp.read.return_value = json.dumps([]).encode()

    close_resp = MagicMock()
    close_resp.status = 200
    close_resp.read.return_value = json.dumps([]).encode()

    with patch("handler.HTTPSConnection") as mock_conn_cls:
        mock_conn = MagicMock()
        mock_conn.getresponse.side_effect = [cancel_resp, close_resp]
        mock_conn_cls.return_value = mock_conn

        result = handler._emergency_close(secret, paper=True)

    assert result["cancel_orders_status"] == 200
    assert result["close_positions_status"] == 200
    assert result["orders_cancelled"] == 0
    assert result["positions_closed"] == 0

    # Verify it used paper trading endpoint
    mock_conn_cls.assert_called_with(
        "paper-api.alpaca.markets",
        443,
        timeout=15,
        context=pytest.approx(mock_conn_cls.call_args_list[0][1]["context"], abs=1),
    )


def test_emergency_close_uses_live_api_when_not_paper():
    secret = {
        "ALPACA_WATCHDOG_API_KEY": "test-key",
        "ALPACA_WATCHDOG_API_SECRET": "test-secret",
    }

    resp = MagicMock()
    resp.status = 200
    resp.read.return_value = json.dumps([]).encode()

    with patch("handler.HTTPSConnection") as mock_conn_cls:
        mock_conn = MagicMock()
        mock_conn.getresponse.return_value = resp
        mock_conn_cls.return_value = mock_conn

        handler._emergency_close(secret, paper=False)

    # First call should use live API
    assert mock_conn_cls.call_args_list[0][0][0] == "api.alpaca.markets"


# ---------------------------------------------------------------------------
# SSM state persistence
# ---------------------------------------------------------------------------


def test_get_failure_count_returns_zero_on_not_found():
    mock_ssm = MagicMock()
    mock_ssm.exceptions.ParameterNotFound = type("ParameterNotFound", (Exception,), {})
    mock_ssm.get_parameter.side_effect = mock_ssm.exceptions.ParameterNotFound()

    with patch("handler._get_ssm_client", return_value=mock_ssm):
        count = handler._get_failure_count("/test/param")

    assert count == 0


def test_set_failure_count_writes_to_ssm():
    mock_ssm = MagicMock()

    with patch("handler._get_ssm_client", return_value=mock_ssm):
        handler._set_failure_count("/test/param", 5)

    mock_ssm.put_parameter.assert_called_once_with(
        Name="/test/param",
        Value="5",
        Type="String",
        Overwrite=True,
    )


# ---------------------------------------------------------------------------
# Secrets caching
# ---------------------------------------------------------------------------


def test_secret_caching():
    mock_secrets = MagicMock()
    mock_secrets.get_secret_value.return_value = {
        "SecretString": json.dumps({"ALPACA_WATCHDOG_API_KEY": "key1"})
    }

    with patch("handler._get_secrets_client", return_value=mock_secrets):
        s1 = handler._get_secret("test-secret")
        s2 = handler._get_secret("test-secret")

    assert s1 == s2
    # Only called once due to caching
    mock_secrets.get_secret_value.assert_called_once()

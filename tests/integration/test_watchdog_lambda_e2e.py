"""Integration test: simulate engine failure detection via Lambda handler.

Runs the cross-region watchdog Lambda handler against a local HTTPS-like
server that simulates the trading engine health endpoint. Verifies the
full cycle: healthy -> failure detection -> alert -> emergency close -> recovery.

This test exercises the Lambda handler function directly (not via AWS),
using mock AWS services (SSM, SNS, Secrets Manager).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Add the Lambda source to the path
_lambda_src = (
    Path(__file__).resolve().parents[2]
    / "infra"
    / "modules"
    / "watchdog_cross_region"
    / "lambda_src"
)
sys.path.insert(0, str(_lambda_src))

import handler  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_state():
    handler._cached_secret = None
    handler._secret_cache_time = 0
    handler._secrets_client = None
    handler._sns_client = None
    handler._ssm_client = None
    yield


@pytest.fixture()
def aws_env(monkeypatch):
    """Configure environment for Lambda handler."""
    monkeypatch.setenv("HEALTH_CHECK_URL", "https://alb.example.com/health/ready")
    monkeypatch.setenv("AWS_SECRET_NAME", "algo-trading/watchdog")
    monkeypatch.setenv("SNS_TOPIC_ARN", "arn:aws:sns:us-west-2:123456789012:watchdog-alerts")
    monkeypatch.setenv("FAILURE_THRESHOLD", "3")
    monkeypatch.setenv("EMERGENCY_CLOSE_ENABLED", "true")
    monkeypatch.setenv("ALPACA_PAPER", "true")
    monkeypatch.setenv("STATE_PARAMETER_NAME", "/algo-trading/watchdog/consecutive-failures")


class MockSSM:
    """Simulates SSM Parameter Store with in-memory state."""

    def __init__(self):
        self.params: dict[str, str] = {}
        self.exceptions = type(
            "Exc",
            (),
            {
                "ParameterNotFound": type("ParameterNotFound", (Exception,), {}),
            },
        )()

    def get_parameter(self, Name: str = "", **kwargs):  # noqa: N803
        if Name not in self.params:
            raise self.exceptions.ParameterNotFound()
        return {"Parameter": {"Value": self.params[Name]}}

    def put_parameter(self, Name: str = "", Value: str = "", **kwargs):  # noqa: N803
        self.params[Name] = Value


class MockSNS:
    """Records SNS publish calls."""

    def __init__(self):
        self.messages: list[dict] = []

    def publish(self, **kwargs):
        self.messages.append(kwargs)


@pytest.mark.integration()
def test_full_failure_detection_cycle(aws_env):
    """Simulate: healthy -> 3 failures -> alert + emergency close -> recovery.

    This mimics 5 separate Lambda invocations (1-minute intervals) against
    a trading engine that goes down after the first check.
    """
    ssm = MockSSM()
    sns = MockSNS()

    # Health check results for 5 invocations
    health_results = [
        {"healthy": True, "status_code": 200, "body": {"status": "ready"}, "error": None},
        {"healthy": False, "status_code": None, "body": None, "error": "connection refused"},
        {"healthy": False, "status_code": None, "body": None, "error": "connection refused"},
        {"healthy": False, "status_code": None, "body": None, "error": "connection refused"},
        {"healthy": True, "status_code": 200, "body": {"status": "ready"}, "error": None},
    ]

    emergency_close_called = []

    def mock_emergency_close(secret, paper=True):
        emergency_close_called.append(True)
        return {"orders_cancelled": 2, "positions_closed": 1}

    mock_secrets = MagicMock()
    mock_secrets.get_secret_value.return_value = {
        "SecretString": json.dumps(
            {
                "ALPACA_WATCHDOG_API_KEY": "test-key",
                "ALPACA_WATCHDOG_API_SECRET": "test-secret",
            }
        )
    }

    responses = []
    for health_result in health_results:
        with (
            patch("handler._check_health", return_value=health_result),
            patch("handler._get_ssm_client", return_value=ssm),
            patch("handler._get_sns_client", return_value=sns),
            patch("handler._get_secrets_client", return_value=mock_secrets),
            patch("handler._emergency_close", side_effect=mock_emergency_close),
        ):
            # Reset secret cache each invocation to simulate cold/warm starts
            handler._cached_secret = None
            handler._secret_cache_time = 0

            result = handler.lambda_handler({}, None)
            responses.append(json.loads(result["body"]))

    # Invocation 1: Healthy
    assert responses[0]["healthy"] is True
    assert responses[0]["consecutive_failures"] == 0

    # Invocation 2: First failure
    assert responses[1]["healthy"] is False
    assert responses[1]["consecutive_failures"] == 1
    assert responses[1]["threshold_breached"] is False

    # Invocation 3: Second failure
    assert responses[2]["healthy"] is False
    assert responses[2]["consecutive_failures"] == 2
    assert responses[2]["threshold_breached"] is False

    # Invocation 4: Third failure = THRESHOLD BREACHED
    assert responses[3]["healthy"] is False
    assert responses[3]["consecutive_failures"] == 3
    assert responses[3]["threshold_breached"] is True
    assert responses[3]["emergency_close"]["orders_cancelled"] == 2
    assert responses[3]["emergency_close"]["positions_closed"] == 1

    # Invocation 5: Recovery
    assert responses[4]["healthy"] is True
    assert responses[4]["consecutive_failures"] == 0

    # Verify SNS alerts
    assert len(sns.messages) == 2  # Alert + recovery
    assert "UNRESPONSIVE" in sns.messages[0]["Subject"]
    assert "RECOVERED" in sns.messages[1]["Subject"]

    # Verify emergency close was called exactly once
    assert len(emergency_close_called) == 1

    # Verify SSM state progression
    assert ssm.params["/algo-trading/watchdog/consecutive-failures"] == "0"


@pytest.mark.integration()
def test_alert_fires_only_at_threshold_not_above(aws_env):
    """Alert should fire exactly at the threshold, not on subsequent failures."""
    ssm = MockSSM()
    sns = MockSNS()

    unhealthy = {"healthy": False, "status_code": None, "body": None, "error": "down"}

    for _ in range(6):
        with (
            patch("handler._check_health", return_value=unhealthy),
            patch("handler._get_ssm_client", return_value=ssm),
            patch("handler._get_sns_client", return_value=sns),
            patch("handler._emergency_close", return_value={}),
            patch(
                "handler._get_secrets_client",
                return_value=MagicMock(
                    get_secret_value=MagicMock(
                        return_value={
                            "SecretString": json.dumps(
                                {"ALPACA_WATCHDOG_API_KEY": "k", "ALPACA_WATCHDOG_API_SECRET": "s"}
                            )
                        }
                    )
                ),
            ),
        ):
            handler._cached_secret = None
            handler._secret_cache_time = 0
            handler.lambda_handler({}, None)

    # Alert fires only at threshold (invocation 3), not on 4, 5, 6
    assert len(sns.messages) == 1
    assert "UNRESPONSIVE" in sns.messages[0]["Subject"]


@pytest.mark.integration()
def test_intermittent_failures_reset_counter(aws_env):
    """Intermittent failures (healthy in between) should not trigger alert."""
    ssm = MockSSM()
    sns = MockSNS()

    healthy = {"healthy": True, "status_code": 200, "body": {"status": "ready"}, "error": None}
    unhealthy = {"healthy": False, "status_code": 503, "body": None, "error": "timeout"}

    # Pattern: fail, fail, healthy, fail, fail — never reaches 3 consecutive
    sequence = [unhealthy, unhealthy, healthy, unhealthy, unhealthy]

    for health_result in sequence:
        with (
            patch("handler._check_health", return_value=health_result),
            patch("handler._get_ssm_client", return_value=ssm),
            patch("handler._get_sns_client", return_value=sns),
        ):
            handler.lambda_handler({}, None)

    # No alerts should have been sent
    assert len(sns.messages) == 0


@pytest.mark.integration()
def test_degraded_status_triggers_alert(aws_env):
    """Engine returning 'degraded' should count as unhealthy."""
    ssm = MockSSM()
    sns = MockSNS()

    degraded = {
        "healthy": False,
        "status_code": 200,
        "body": {"status": "degraded"},
        "error": "Unhealthy status: degraded",
    }

    for _ in range(3):
        with (
            patch("handler._check_health", return_value=degraded),
            patch("handler._get_ssm_client", return_value=ssm),
            patch("handler._get_sns_client", return_value=sns),
            patch("handler._emergency_close", return_value={}),
            patch(
                "handler._get_secrets_client",
                return_value=MagicMock(
                    get_secret_value=MagicMock(
                        return_value={
                            "SecretString": json.dumps(
                                {"ALPACA_WATCHDOG_API_KEY": "k", "ALPACA_WATCHDOG_API_SECRET": "s"}
                            )
                        }
                    )
                ),
            ),
        ):
            handler._cached_secret = None
            handler._secret_cache_time = 0
            handler.lambda_handler({}, None)

    assert len(sns.messages) == 1
    assert ssm.params["/algo-trading/watchdog/consecutive-failures"] == "3"

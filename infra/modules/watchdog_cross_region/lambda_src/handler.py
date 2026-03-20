"""Watchdog Lambda handler — cross-region health monitor for the trading engine.

Deployed in us-west-2, independently monitors the trading engine ALB
health endpoint in us-east-1 over HTTPS. On failure threshold breach,
triggers emergency actions: SNS alert + optional Alpaca emergency close.

Environment variables:
    HEALTH_CHECK_URL: HTTPS URL of the trading engine health endpoint
    AWS_SECRET_NAME: Secrets Manager secret name for Alpaca watchdog credentials
    SNS_TOPIC_ARN: SNS topic ARN for watchdog alerts
    FAILURE_THRESHOLD: Consecutive failures before triggering emergency actions (default: 3)
    EMERGENCY_CLOSE_ENABLED: "true" to enable Alpaca emergency close (default: "false")
    ALPACA_PAPER: "true" for paper trading (default: "true")
    STATE_PARAMETER_NAME: SSM parameter for persisting failure state across invocations
"""

from __future__ import annotations

import json
import logging
import os
import ssl
import time
from http.client import HTTPSConnection
from typing import Any
from urllib.parse import urlparse

import boto3

logger = logging.getLogger("watchdog")
logger.setLevel(logging.INFO)

# Module-level clients (reused across warm Lambda invocations)
_secrets_client = None
_sns_client = None
_ssm_client = None
_cached_secret: dict[str, str] | None = None
_secret_cache_time: float = 0
_SECRET_CACHE_TTL = 300  # 5 minutes


def _get_secrets_client():  # noqa: ANN202
    global _secrets_client
    if _secrets_client is None:
        _secrets_client = boto3.client("secretsmanager")
    return _secrets_client


def _get_sns_client():  # noqa: ANN202
    global _sns_client
    if _sns_client is None:
        _sns_client = boto3.client("sns")
    return _sns_client


def _get_ssm_client():  # noqa: ANN202
    global _ssm_client
    if _ssm_client is None:
        _ssm_client = boto3.client("ssm")
    return _ssm_client


def _get_secret(secret_name: str) -> dict[str, str]:
    """Retrieve watchdog credentials from Secrets Manager with caching."""
    global _cached_secret, _secret_cache_time

    now = time.time()
    if _cached_secret is not None and (now - _secret_cache_time) < _SECRET_CACHE_TTL:
        return _cached_secret

    client = _get_secrets_client()
    response = client.get_secret_value(SecretId=secret_name)
    _cached_secret = json.loads(response["SecretString"])
    _secret_cache_time = now
    return _cached_secret


def _get_failure_count(parameter_name: str) -> int:
    """Read consecutive failure count from SSM Parameter Store."""
    try:
        client = _get_ssm_client()
        response = client.get_parameter(Name=parameter_name)
        return int(response["Parameter"]["Value"])
    except client.exceptions.ParameterNotFound:
        return 0
    except Exception as exc:
        logger.warning("Failed to read failure count from SSM: %s", exc)
        return 0


def _set_failure_count(parameter_name: str, count: int) -> None:
    """Persist consecutive failure count to SSM Parameter Store."""
    try:
        client = _get_ssm_client()
        client.put_parameter(
            Name=parameter_name,
            Value=str(count),
            Type="String",
            Overwrite=True,
        )
    except Exception as exc:
        logger.error("Failed to write failure count to SSM: %s", exc)


def _check_health(url: str, timeout: int = 10) -> dict[str, Any]:
    """Perform HTTPS health check against the trading engine ALB.

    Returns a dict with keys: healthy (bool), status_code (int|None),
    body (dict|None), error (str|None).
    """
    parsed = urlparse(url)
    host = parsed.hostname
    port = parsed.port or 443
    path = parsed.path or "/health/ready"

    try:
        ctx = ssl.create_default_context()
        conn = HTTPSConnection(host, port, timeout=timeout, context=ctx)
        conn.request("GET", path, headers={"User-Agent": "algo-trading-watchdog/1.0"})
        resp = conn.getresponse()
        status_code = resp.status
        body_raw = resp.read().decode()
        conn.close()

        try:
            body = json.loads(body_raw)
        except json.JSONDecodeError:
            return {
                "healthy": False,
                "status_code": status_code,
                "body": None,
                "error": f"Invalid JSON response: {body_raw[:200]}",
            }

        if status_code != 200:
            return {
                "healthy": False,
                "status_code": status_code,
                "body": body,
                "error": f"Non-200 status: {status_code}",
            }

        status = body.get("status", "")
        if status in ("ready", "ok"):
            return {
                "healthy": True,
                "status_code": 200,
                "body": body,
                "error": None,
            }

        return {
            "healthy": False,
            "status_code": 200,
            "body": body,
            "error": f"Unhealthy status: {status}",
        }

    except Exception as exc:
        return {
            "healthy": False,
            "status_code": None,
            "body": None,
            "error": str(exc),
        }


def _send_alert(
    sns_topic_arn: str,
    *,
    subject: str,
    message: str,
) -> None:
    """Publish an emergency alert to SNS."""
    try:
        client = _get_sns_client()
        client.publish(
            TopicArn=sns_topic_arn,
            Subject=subject[:100],  # SNS subject limit
            Message=message,
        )
        logger.info("Alert published to SNS: %s", subject)
    except Exception as exc:
        logger.error("Failed to publish SNS alert: %s", exc)


def _emergency_close(secret: dict[str, str], paper: bool = True) -> dict[str, Any]:
    """Cancel all orders and close all positions via Alpaca API.

    Uses HTTPS requests to Alpaca API directly (no SDK dependency).
    """
    api_key = secret.get("ALPACA_WATCHDOG_API_KEY", "")
    api_secret = secret.get("ALPACA_WATCHDOG_API_SECRET", "")

    if not api_key or not api_secret:
        return {"error": "Missing Alpaca watchdog credentials"}

    base_host = "paper-api.alpaca.markets" if paper else "api.alpaca.markets"
    headers = {
        "APCA-API-KEY-ID": api_key,
        "APCA-API-SECRET-KEY": api_secret,
        "Content-Type": "application/json",
        "User-Agent": "algo-trading-watchdog/1.0",
    }

    results: dict[str, Any] = {}
    ctx = ssl.create_default_context()

    # Cancel all orders
    try:
        conn = HTTPSConnection(base_host, 443, timeout=15, context=ctx)
        conn.request("DELETE", "/v2/orders", headers=headers)
        resp = conn.getresponse()
        body = resp.read().decode()
        conn.close()
        results["cancel_orders_status"] = resp.status
        if resp.status in (200, 207):
            cancelled = json.loads(body) if body else []
            results["orders_cancelled"] = len(cancelled) if isinstance(cancelled, list) else 0
        else:
            results["cancel_orders_error"] = body[:500]
    except Exception as exc:
        results["cancel_orders_error"] = str(exc)

    # Close all positions
    try:
        conn = HTTPSConnection(base_host, 443, timeout=15, context=ctx)
        conn.request("DELETE", "/v2/positions?cancel_orders=true", headers=headers)
        resp = conn.getresponse()
        body = resp.read().decode()
        conn.close()
        results["close_positions_status"] = resp.status
        if resp.status in (200, 207):
            closed = json.loads(body) if body else []
            results["positions_closed"] = len(closed) if isinstance(closed, list) else 0
        else:
            results["close_positions_error"] = body[:500]
    except Exception as exc:
        results["close_positions_error"] = str(exc)

    return results


def lambda_handler(event: dict, context: object) -> dict:
    """AWS Lambda entry point — invoked by CloudWatch Events on schedule.

    Performs a single health check against the trading engine ALB endpoint.
    Tracks consecutive failures in SSM Parameter Store (persists across
    invocations). Triggers alerts and emergency close when threshold is
    breached.
    """
    # Read configuration from environment
    health_check_url = os.environ.get("HEALTH_CHECK_URL", "")
    secret_name = os.environ.get("AWS_SECRET_NAME", "algo-trading/watchdog")
    sns_topic_arn = os.environ.get("SNS_TOPIC_ARN", "")
    failure_threshold = int(os.environ.get("FAILURE_THRESHOLD", "3"))
    emergency_close_enabled = os.environ.get("EMERGENCY_CLOSE_ENABLED", "false").lower() == "true"
    paper = os.environ.get("ALPACA_PAPER", "true").lower() == "true"
    state_param = os.environ.get("STATE_PARAMETER_NAME", "")

    if not health_check_url:
        logger.error("HEALTH_CHECK_URL not configured")
        return {"statusCode": 500, "body": json.dumps({"error": "HEALTH_CHECK_URL not set"})}

    if not state_param:
        logger.error("STATE_PARAMETER_NAME not configured")
        return {"statusCode": 500, "body": json.dumps({"error": "STATE_PARAMETER_NAME not set"})}

    # Perform health check
    check_result = _check_health(health_check_url)
    logger.info(
        "Health check result: healthy=%s, status=%s, error=%s",
        check_result["healthy"],
        check_result["status_code"],
        check_result["error"],
    )

    # Read current failure count from SSM
    consecutive_failures = _get_failure_count(state_param)

    if check_result["healthy"]:
        if consecutive_failures > 0:
            logger.info(
                "Engine recovered after %d consecutive failures",
                consecutive_failures,
            )
            # Send recovery notification
            if sns_topic_arn and consecutive_failures >= failure_threshold:
                _send_alert(
                    sns_topic_arn,
                    subject="TRADING ENGINE RECOVERED",
                    message=(
                        f"Trading engine health check recovered after "
                        f"{consecutive_failures} consecutive failures.\n\n"
                        f"Health endpoint: {health_check_url}\n"
                        f"Status: {json.dumps(check_result['body'], indent=2)}"
                    ),
                )
        _set_failure_count(state_param, 0)
        return {
            "statusCode": 200,
            "body": json.dumps(
                {
                    "healthy": True,
                    "consecutive_failures": 0,
                    "detail": check_result["body"],
                }
            ),
        }

    # Unhealthy — increment failure counter
    consecutive_failures += 1
    _set_failure_count(state_param, consecutive_failures)

    logger.warning(
        "Health check failed: %d/%d consecutive failures",
        consecutive_failures,
        failure_threshold,
    )

    # Check if threshold breached
    if consecutive_failures == failure_threshold:
        logger.critical(
            "THRESHOLD BREACHED: %d consecutive failures — triggering emergency actions",
            consecutive_failures,
        )

        emergency_results: dict[str, Any] = {}

        # Send alert via SNS
        if sns_topic_arn:
            alert_message = (
                f"CRITICAL: Trading engine health check failed "
                f"{consecutive_failures} consecutive times.\n\n"
                f"Health endpoint: {health_check_url}\n"
                f"Last error: {check_result['error']}\n"
                f"Last response: {json.dumps(check_result.get('body'), indent=2)}\n\n"
            )

            if emergency_close_enabled:
                alert_message += (
                    "Emergency close ENABLED — cancelling orders and closing positions.\n"
                )
            else:
                alert_message += "Emergency close DISABLED — manual intervention required.\n"

            _send_alert(
                sns_topic_arn,
                subject="TRADING ENGINE UNRESPONSIVE",
                message=alert_message,
            )

        # Execute emergency close if enabled
        if emergency_close_enabled:
            try:
                secret = _get_secret(secret_name)
                emergency_results = _emergency_close(secret, paper=paper)
                logger.critical("Emergency close results: %s", json.dumps(emergency_results))
            except Exception as exc:
                logger.error("Emergency close failed: %s", exc)
                emergency_results = {"error": str(exc)}

        return {
            "statusCode": 503,
            "body": json.dumps(
                {
                    "healthy": False,
                    "consecutive_failures": consecutive_failures,
                    "threshold_breached": True,
                    "emergency_close": emergency_results,
                    "detail": check_result,
                }
            ),
        }

    return {
        "statusCode": 503,
        "body": json.dumps(
            {
                "healthy": False,
                "consecutive_failures": consecutive_failures,
                "threshold_breached": False,
                "detail": check_result,
            }
        ),
    }

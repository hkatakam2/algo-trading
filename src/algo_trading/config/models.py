"""Pydantic models for configuration validation.

All monetary values use Decimal to avoid floating-point errors.
Environment variable references (fields ending in _env) are resolved
at runtime by the config loader, not stored as secrets.
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class Environment(StrEnum):
    """Deployment environment."""

    DEV = "dev"
    PAPER = "paper"
    LIVE = "live"


class OrderType(StrEnum):
    """Allowed order types."""

    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"
    STOP_LIMIT = "STOP_LIMIT"


class LogFormat(StrEnum):
    """Log output format."""

    JSON = "json"
    CONSOLE = "console"


class PositionSizingMethod(StrEnum):
    """Position sizing strategy."""

    FIXED_FRACTIONAL = "fixed_fractional"
    FIXED_QUANTITY = "fixed_quantity"


# ---------------------------------------------------------------------------
# Sub-models
# ---------------------------------------------------------------------------


class SymbolsConfig(BaseModel):
    """Watchlist and forbidden symbols."""

    watchlist: list[str] = Field(default_factory=list, min_length=1)
    forbidden: list[str] = Field(default_factory=list)

    @field_validator("watchlist", "forbidden")
    @classmethod
    def uppercase_symbols(cls, v: list[str]) -> list[str]:
        """Normalize symbols to uppercase."""
        return [s.upper().strip() for s in v]

    @model_validator(mode="after")
    def no_overlap(self) -> SymbolsConfig:
        """Watchlist and forbidden must not overlap."""
        overlap = set(self.watchlist) & set(self.forbidden)
        if overlap:
            msg = f"Symbols in both watchlist and forbidden: {overlap}"
            raise ValueError(msg)
        return self


class StrategyConfig(BaseModel):
    """Strategy engine settings."""

    default_timeframe: str = "1Min"
    max_concurrent_strategies: int = Field(default=5, ge=1, le=50)
    plugins: dict[str, dict[str, Any]] = Field(default_factory=dict)


class RiskConfig(BaseModel):
    """Risk envelope — hard limits that prevent catastrophe."""

    max_position_size_per_symbol: int = Field(default=100, ge=1)
    max_portfolio_exposure: Decimal = Field(
        default=Decimal("0.8"), ge=Decimal("0.01"), le=Decimal("1.0")
    )
    max_loss_per_trade: Decimal = Field(default=Decimal("500"), gt=Decimal("0"))
    max_daily_loss: Decimal = Field(default=Decimal("1000"), gt=Decimal("0"))
    max_trades_per_day: int = Field(default=20, ge=1)
    max_open_positions: int = Field(default=10, ge=1)
    max_order_value: Decimal = Field(default=Decimal("25000"), gt=Decimal("0"))
    max_limit_price_deviation_pct: Decimal = Field(
        default=Decimal("0.05"), gt=Decimal("0"), le=Decimal("1.0")
    )
    trading_hours_only: bool = True
    allowed_order_types: list[OrderType] = Field(
        default_factory=lambda: [
            OrderType.MARKET,
            OrderType.LIMIT,
            OrderType.STOP,
            OrderType.STOP_LIMIT,
        ]
    )
    duplicate_order_window_seconds: int = Field(default=5, ge=1, le=300)
    kill_switch_daily_loss_pct: Decimal = Field(
        default=Decimal("0.05"), gt=Decimal("0"), le=Decimal("1.0")
    )


class PositionSizingConfig(BaseModel):
    """Position sizing parameters."""

    method: PositionSizingMethod = PositionSizingMethod.FIXED_FRACTIONAL
    risk_per_trade_pct: Decimal = Field(default=Decimal("0.01"), gt=Decimal("0"), le=Decimal("0.1"))
    fixed_quantity: int = Field(default=10, ge=1)


class AlpacaConfig(BaseModel):
    """Alpaca broker connection settings."""

    api_key_env: str = "ALPACA_API_KEY"
    api_secret_env: str = "ALPACA_API_SECRET"  # noqa: S105
    base_url: str = "https://paper-api.alpaca.markets"
    data_feed: str = Field(default="iex", pattern=r"^(iex|sip)$")
    max_orders_per_minute: int = Field(default=200, ge=1)


class IBKRConfig(BaseModel):
    """Interactive Brokers connection settings."""

    host: str = "127.0.0.1"
    port: int = Field(default=7497, ge=1, le=65535)
    client_id: int = Field(default=1, ge=0)


class BrokerConfig(BaseModel):
    """Broker selection and credentials."""

    primary: str = Field(default="alpaca", pattern=r"^(alpaca|ibkr)$")
    alpaca: AlpacaConfig = Field(default_factory=AlpacaConfig)
    ibkr: IBKRConfig = Field(default_factory=IBKRConfig)


class DatabaseConfig(BaseModel):
    """PostgreSQL connection settings."""

    host_env: str = "POSTGRES_HOST"
    port: int = Field(default=5432, ge=1, le=65535)
    name: str = "algo_trading"
    user_env: str = "POSTGRES_USER"
    password_env: str = "POSTGRES_PASSWORD"  # noqa: S105
    min_pool_size: int = Field(default=2, ge=1)
    max_pool_size: int = Field(default=10, ge=1)
    statement_cache_size: int = Field(default=100, ge=0)

    @model_validator(mode="after")
    def pool_size_order(self) -> DatabaseConfig:
        """min_pool_size must be <= max_pool_size."""
        if self.min_pool_size > self.max_pool_size:
            msg = f"min_pool_size ({self.min_pool_size}) > max_pool_size ({self.max_pool_size})"
            raise ValueError(msg)
        return self

    def get_dsn(self) -> str:
        """Build PostgreSQL DSN, resolving env vars at call time."""
        import os

        host = os.environ.get(self.host_env, "localhost")
        user = os.environ.get(self.user_env, "algo_trading")
        password = os.environ.get(self.password_env, "")
        return f"postgresql://{user}:{password}@{host}:{self.port}/{self.name}"


class RedisConfig(BaseModel):
    """Redis connection settings."""

    host_env: str = "REDIS_HOST"
    port: int = Field(default=6379, ge=1, le=65535)
    db: int = Field(default=0, ge=0, le=15)
    max_stream_length: int = Field(default=100000, ge=1000)
    consumer_group: str = "trading-engine"

    def get_url(self) -> str:
        """Build Redis URL, resolving env vars at call time."""
        import os

        host = os.environ.get(self.host_env, "localhost")
        return f"redis://{host}:{self.port}/{self.db}"


class LogRotationConfig(BaseModel):
    """Log file rotation settings."""

    max_bytes: int = Field(default=104857600, ge=1048576)  # min 1 MB
    backup_count: int = Field(default=5, ge=1)


class LoggingConfig(BaseModel):
    """Structured logging settings."""

    level: str = Field(default="INFO", pattern=r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$")
    format: LogFormat = LogFormat.JSON
    categories: dict[str, str] = Field(
        default_factory=lambda: {
            "DATA": "INFO",
            "STRATEGY": "INFO",
            "ORDER": "INFO",
            "RISK": "INFO",
            "SYSTEM": "INFO",
        }
    )
    rotation: LogRotationConfig = Field(default_factory=LogRotationConfig)

    @field_validator("categories")
    @classmethod
    def validate_category_levels(cls, v: dict[str, str]) -> dict[str, str]:
        """Ensure all category levels are valid."""
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        for cat, level in v.items():
            if level not in valid_levels:
                msg = f"Invalid log level '{level}' for category '{cat}'"
                raise ValueError(msg)
        return v


class TradingConfig(BaseModel):
    """Trading schedule and behavior."""

    enabled: bool = False
    timezone: str = "US/Eastern"
    market_open: str = Field(default="09:30", pattern=r"^\d{2}:\d{2}$")
    market_close: str = Field(default="16:00", pattern=r"^\d{2}:\d{2}$")
    pre_market_boot_minutes: int = Field(default=15, ge=0)
    post_market_shutdown_minutes: int = Field(default=15, ge=0)
    warmup_bars: int = Field(default=50, ge=0)


class ReconciliationConfig(BaseModel):
    """Position reconciliation policy and scheduling."""

    enabled: bool = True
    periodic_minutes: int = Field(default=60, ge=5, le=720)
    eod_grace_minutes: int = Field(default=10, ge=0, le=120)
    alert_on_discrepancy: bool = True
    trigger_kill_switch_on_discrepancy: bool = False
    kill_switch_reason: str = "position_reconciliation_discrepancy"


class APIConfig(BaseModel):
    """API server settings."""

    host: str = "0.0.0.0"  # noqa: S104
    port: int = Field(default=8000, ge=1, le=65535)
    jwt_secret_env: str = "ALGO_API_JWT_SECRET"  # noqa: S105
    jwt_issuer: str = "algo-trading"
    access_token_minutes: int = Field(default=15, ge=1, le=1440)
    refresh_token_minutes: int = Field(default=10080, ge=5, le=43200)  # up to 30 days
    admin_username_env: str = "ALGO_API_ADMIN_USERNAME"
    admin_password_env: str = "ALGO_API_ADMIN_PASSWORD"  # noqa: S105
    mfa_totp_secret_env: str = "ALGO_API_MFA_TOTP_SECRET"  # noqa: S105
    mfa_totp_issuer: str = "AlgoTrading"
    mfa_totp_valid_window: int = Field(default=1, ge=0, le=5)
    rate_limit_per_minute: int = Field(default=120, ge=1, le=10000)
    rate_limit_burst: int = Field(default=30, ge=0, le=10000)

    def get_jwt_secret(self) -> str:
        """Resolve the JWT secret from environment variables."""
        import os

        secret = os.environ.get(self.jwt_secret_env, "")
        if not secret:
            msg = f"JWT secret not set (env: {self.jwt_secret_env})"
            raise RuntimeError(msg)
        return secret

    def get_admin_credentials(self) -> tuple[str, str]:
        """Resolve admin credentials from environment variables."""
        import os

        username = os.environ.get(self.admin_username_env, "")
        password = os.environ.get(self.admin_password_env, "")
        if not username or not password:
            msg = (
                "Admin credentials not set "
                f"(env: {self.admin_username_env}, {self.admin_password_env})"
            )
            raise RuntimeError(msg)
        return username, password

    def get_totp_secret(self) -> str | None:
        """Resolve the TOTP secret from environment variables (if configured)."""
        import os

        secret = os.environ.get(self.mfa_totp_secret_env, "")
        return secret or None


class FCMConfig(BaseModel):
    """Firebase Cloud Messaging settings."""

    enabled: bool = False
    credentials_env: str = "FCM_CREDENTIALS"


class EmailConfig(BaseModel):
    """SendGrid email notification settings."""

    enabled: bool = False
    api_key_env: str = "SENDGRID_API_KEY"
    from_address: str = ""
    to_address: str = ""


class SMSConfig(BaseModel):
    """Twilio SMS notification settings."""

    enabled: bool = False
    account_sid_env: str = "TWILIO_ACCOUNT_SID"
    auth_token_env: str = "TWILIO_AUTH_TOKEN"  # noqa: S105
    from_number: str = ""
    to_number: str = ""


class SecretsConfig(BaseModel):
    """Secrets provider configuration."""

    provider: str = Field(default="local", pattern=r"^(local|aws)$")
    env_file: str = ".env"
    aws_secret_name: str = "algo-trading/secrets"  # noqa: S105
    aws_region: str = "us-east-1"
    aws_cache_ttl_seconds: int = Field(default=300, ge=0)
    scopes: dict[str, dict[str, str]] = Field(
        default_factory=lambda: {
            "trading_engine": {
                "api_key": "ALPACA_API_KEY",
                "api_secret": "ALPACA_API_SECRET",
            },
            "mobile_app": {
                "api_key": "ALPACA_MOBILE_API_KEY",
                "api_secret": "ALPACA_MOBILE_API_SECRET",
            },
            "watchdog": {
                "api_key": "ALPACA_WATCHDOG_API_KEY",
                "api_secret": "ALPACA_WATCHDOG_API_SECRET",
            },
        }
    )


class WatchdogConfig(BaseModel):
    """Watchdog service settings."""

    enabled: bool = False
    # URL of the trading engine health endpoint
    health_check_url: str = "http://trading-engine:8000/health/ready"
    # Health check interval in seconds (during market hours)
    check_interval_seconds: int = Field(default=60, ge=10, le=600)
    # Number of consecutive failures before triggering emergency actions
    failure_threshold: int = Field(default=3, ge=1, le=10)
    # Request timeout for health checks (seconds)
    request_timeout_seconds: int = Field(default=10, ge=1, le=30)
    # Emergency close: call Alpaca API directly to cancel orders and close positions
    emergency_close_enabled: bool = False
    # Container restart: trigger Docker restart or EC2 auto-restart
    container_restart_enabled: bool = False
    # Docker container name to restart (if container_restart_enabled)
    docker_container_name: str = "algo-trading-engine"
    # Also check outside market hours (useful for testing)
    check_outside_market_hours: bool = False


class EODReportConfig(BaseModel):
    """End-of-day report settings."""

    enabled: bool = False
    schedule: str = Field(default="16:15", pattern=r"^\d{2}:\d{2}$")


class NotificationsConfig(BaseModel):
    """Notification service settings."""

    enabled: bool = False
    fcm: FCMConfig = Field(default_factory=FCMConfig)
    email: EmailConfig = Field(default_factory=EmailConfig)
    sms: SMSConfig = Field(default_factory=SMSConfig)


# ---------------------------------------------------------------------------
# Root Settings
# ---------------------------------------------------------------------------


class Settings(BaseModel):
    """Root configuration model for the algo-trading system.

    Loaded from base.yaml + environment overlay + env var overrides.
    All fields are validated by Pydantic on construction.
    """

    env: Environment = Environment.DEV
    symbols: SymbolsConfig = Field(default_factory=lambda: SymbolsConfig(watchlist=["AAPL"]))
    strategy: StrategyConfig = Field(default_factory=StrategyConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    position_sizing: PositionSizingConfig = Field(default_factory=PositionSizingConfig)
    broker: BrokerConfig = Field(default_factory=BrokerConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    trading: TradingConfig = Field(default_factory=TradingConfig)
    reconciliation: ReconciliationConfig = Field(default_factory=ReconciliationConfig)
    api: APIConfig = Field(default_factory=APIConfig)
    notifications: NotificationsConfig = Field(default_factory=NotificationsConfig)
    secrets: SecretsConfig = Field(default_factory=SecretsConfig)
    eod_report: EODReportConfig = Field(default_factory=EODReportConfig)
    watchdog: WatchdogConfig = Field(default_factory=WatchdogConfig)

    @model_validator(mode="after")
    def live_safety_checks(self) -> Settings:
        """Enforce stricter validation for live environment."""
        if self.env == Environment.LIVE:
            if not self.trading.enabled:
                msg = "trading.enabled must be true in live environment"
                raise ValueError(msg)
            if not self.risk.trading_hours_only:
                msg = "risk.trading_hours_only must be true in live environment"
                raise ValueError(msg)
            if "paper" in self.broker.alpaca.base_url:
                msg = "Live environment must not use paper trading URL"
                raise ValueError(msg)
        return self

"""Unit tests for configuration Pydantic models."""

from __future__ import annotations

from decimal import Decimal

import pytest

from algo_trading.config.models import (
    AlpacaConfig,
    DatabaseConfig,
    Environment,
    LoggingConfig,
    OrderType,
    PositionSizingConfig,
    PositionSizingMethod,
    ReconciliationConfig,
    RiskConfig,
    Settings,
    SymbolsConfig,
    TradingConfig,
)


class TestSymbolsConfig:
    def test_uppercase_normalization(self):
        cfg = SymbolsConfig(watchlist=["aapl", "msft"])
        assert cfg.watchlist == ["AAPL", "MSFT"]

    def test_forbidden_uppercase(self):
        cfg = SymbolsConfig(watchlist=["AAPL"], forbidden=["penny"])
        assert cfg.forbidden == ["PENNY"]

    def test_overlap_raises(self):
        with pytest.raises(ValueError, match="both watchlist and forbidden"):
            SymbolsConfig(watchlist=["AAPL", "MSFT"], forbidden=["AAPL"])

    def test_empty_watchlist_raises(self):
        with pytest.raises(ValueError):
            SymbolsConfig(watchlist=[])


class TestRiskConfig:
    def test_defaults(self):
        cfg = RiskConfig()
        assert cfg.max_daily_loss == Decimal("1000")
        assert cfg.max_trades_per_day == 20
        assert cfg.max_limit_price_deviation_pct == Decimal("0.05")
        assert cfg.trading_hours_only is True
        assert OrderType.MARKET in cfg.allowed_order_types

    def test_invalid_exposure_too_high(self):
        with pytest.raises(ValueError):
            RiskConfig(max_portfolio_exposure=Decimal("1.5"))

    def test_invalid_negative_loss(self):
        with pytest.raises(ValueError):
            RiskConfig(max_daily_loss=Decimal("-100"))

    def test_kill_switch_pct_bounds(self):
        with pytest.raises(ValueError):
            RiskConfig(kill_switch_daily_loss_pct=Decimal("0"))
        with pytest.raises(ValueError):
            RiskConfig(kill_switch_daily_loss_pct=Decimal("1.5"))


class TestPositionSizingConfig:
    def test_defaults(self):
        cfg = PositionSizingConfig()
        assert cfg.method == PositionSizingMethod.FIXED_FRACTIONAL
        assert cfg.risk_per_trade_pct == Decimal("0.01")

    def test_risk_pct_too_high(self):
        with pytest.raises(ValueError):
            PositionSizingConfig(risk_per_trade_pct=Decimal("0.5"))


class TestReconciliationConfig:
    def test_defaults(self):
        cfg = ReconciliationConfig()
        assert cfg.enabled is True
        assert cfg.periodic_minutes == 60
        assert cfg.trigger_kill_switch_on_discrepancy is False

    def test_invalid_interval(self):
        with pytest.raises(ValueError):
            ReconciliationConfig(periodic_minutes=1)


class TestDatabaseConfig:
    def test_pool_size_validation(self):
        with pytest.raises(ValueError, match="min_pool_size"):
            DatabaseConfig(min_pool_size=20, max_pool_size=5)

    def test_dsn_construction(self, monkeypatch):
        monkeypatch.setenv("POSTGRES_HOST", "dbhost")
        monkeypatch.setenv("POSTGRES_USER", "user1")
        monkeypatch.setenv("POSTGRES_PASSWORD", "secret")
        cfg = DatabaseConfig(port=5433, name="testdb")
        assert cfg.get_dsn() == "postgresql://user1:secret@dbhost:5433/testdb"


class TestLoggingConfig:
    def test_invalid_category_level(self):
        with pytest.raises(ValueError, match="Invalid log level"):
            LoggingConfig(categories={"DATA": "VERBOSE"})

    def test_valid_categories(self):
        cfg = LoggingConfig(categories={"DATA": "DEBUG", "RISK": "ERROR"})
        assert cfg.categories["DATA"] == "DEBUG"


class TestAlpacaConfig:
    def test_invalid_data_feed(self):
        with pytest.raises(ValueError):
            AlpacaConfig(data_feed="free")

    def test_valid_feeds(self):
        assert AlpacaConfig(data_feed="iex").data_feed == "iex"
        assert AlpacaConfig(data_feed="sip").data_feed == "sip"


class TestSettings:
    def test_default_construction(self):
        settings = Settings()
        assert settings.env == Environment.DEV
        assert settings.trading.enabled is False

    def test_live_requires_trading_enabled(self):
        with pytest.raises(ValueError, match=r"trading\.enabled must be true"):
            Settings(
                env=Environment.LIVE,
                trading=TradingConfig(enabled=False),
                broker={"alpaca": {"base_url": "https://api.alpaca.markets"}},
            )

    def test_live_requires_trading_hours_only(self):
        with pytest.raises(ValueError, match="trading_hours_only must be true"):
            Settings(
                env=Environment.LIVE,
                trading=TradingConfig(enabled=True),
                risk=RiskConfig(trading_hours_only=False),
                broker={"alpaca": {"base_url": "https://api.alpaca.markets"}},
            )

    def test_live_rejects_paper_url(self):
        with pytest.raises(ValueError, match="paper trading URL"):
            Settings(
                env=Environment.LIVE,
                trading=TradingConfig(enabled=True),
                risk=RiskConfig(trading_hours_only=True),
                broker={"alpaca": {"base_url": "https://paper-api.alpaca.markets"}},
            )

    def test_valid_live_settings(self):
        settings = Settings(
            env=Environment.LIVE,
            trading=TradingConfig(enabled=True),
            risk=RiskConfig(trading_hours_only=True),
            broker={"alpaca": {"base_url": "https://api.alpaca.markets"}},
        )
        assert settings.env == Environment.LIVE

    def test_paper_settings(self):
        settings = Settings(
            env=Environment.PAPER,
            trading=TradingConfig(enabled=True),
        )
        assert settings.env == Environment.PAPER

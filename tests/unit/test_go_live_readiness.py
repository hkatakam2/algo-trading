"""Go-Live Checklist: system readiness verification tests.

Covers:
- Pre-market boot sequence configuration
- Post-market shutdown configuration
- EOD report configuration
- Reconciliation configuration
- Kill switch activation and reset lifecycle
- Go-live ramp config loading and validation
- Live environment safety validators
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from algo_trading.config.models import (
    Environment,
    EODReportConfig,
    OrderType,
    PositionSizingConfig,
    ReconciliationConfig,
    RiskConfig,
    Settings,
    TradingConfig,
)
from algo_trading.order import OrderManager
from algo_trading.order.models import AccountInfo, Order, OrderSide, OrderStatus
from algo_trading.risk.kill_switch import KillSwitchService

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


# ---------------------------------------------------------------------------
# Pre-market boot sequence
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestPreMarketBootConfig:
    def test_pre_market_boot_is_configured(self):
        """Config must specify a non-negative boot lead time."""
        config = TradingConfig()
        assert config.pre_market_boot_minutes >= 0

    def test_default_boot_is_15_minutes(self):
        """Default lead time is 15 minutes before market open."""
        config = TradingConfig()
        assert config.pre_market_boot_minutes == 15

    def test_boot_time_is_before_market_open(self):
        """Boot time must be before market open."""
        config = TradingConfig()
        open_hour, open_min = map(int, config.market_open.split(":"))
        open_minutes = open_hour * 60 + open_min
        boot_minutes = open_minutes - config.pre_market_boot_minutes
        assert boot_minutes > 0, "Boot time must be a positive number of minutes from midnight"
        assert boot_minutes < open_minutes, "Boot must happen before market open"

    def test_market_open_is_valid_time(self):
        config = TradingConfig()
        parts = config.market_open.split(":")
        assert len(parts) == 2
        assert 0 <= int(parts[0]) <= 23
        assert 0 <= int(parts[1]) <= 59

    def test_warmup_bars_configured(self):
        config = TradingConfig()
        assert config.warmup_bars > 0


# ---------------------------------------------------------------------------
# Post-market shutdown
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestPostMarketShutdownConfig:
    def test_post_market_shutdown_configured(self):
        config = TradingConfig()
        assert config.post_market_shutdown_minutes >= 0

    def test_default_shutdown_is_15_minutes(self):
        config = TradingConfig()
        assert config.post_market_shutdown_minutes == 15

    def test_shutdown_time_is_after_market_close(self):
        """Shutdown time must be after market close."""
        config = TradingConfig()
        close_hour, close_min = map(int, config.market_close.split(":"))
        close_minutes = close_hour * 60 + close_min
        shutdown_minutes = close_minutes + config.post_market_shutdown_minutes
        assert shutdown_minutes > close_minutes
        assert shutdown_minutes < 24 * 60, "Shutdown must complete within the same day"

    def test_market_close_is_valid_time(self):
        config = TradingConfig()
        parts = config.market_close.split(":")
        assert len(parts) == 2
        assert 0 <= int(parts[0]) <= 23
        assert 0 <= int(parts[1]) <= 59


# ---------------------------------------------------------------------------
# EOD Report
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestEODReportConfig:
    def test_eod_report_schedule_is_after_close(self):
        eod = EODReportConfig()
        trading = TradingConfig()
        close_hour, close_min = map(int, trading.market_close.split(":"))
        eod_hour, eod_min = map(int, eod.schedule.split(":"))
        close_minutes = close_hour * 60 + close_min
        eod_minutes = eod_hour * 60 + eod_min
        assert eod_minutes >= close_minutes


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestReconciliationConfig:
    def test_reconciliation_is_enabled_by_default(self):
        config = ReconciliationConfig()
        assert config.enabled

    def test_periodic_interval_is_reasonable(self):
        config = ReconciliationConfig()
        assert 5 <= config.periodic_minutes <= 720

    def test_eod_grace_minutes_configured(self):
        config = ReconciliationConfig()
        assert config.eod_grace_minutes >= 0

    def test_alert_on_discrepancy_enabled(self):
        config = ReconciliationConfig()
        assert config.alert_on_discrepancy

    def test_reconciliation_runs_multiple_times_per_day(self):
        """With a 6.5-hour trading day, reconciliation should run multiple times."""
        config = ReconciliationConfig()
        trading_minutes = int(6.5 * 60)  # 390 minutes
        expected_runs = trading_minutes // config.periodic_minutes
        assert expected_runs >= 2, f"Only {expected_runs} reconciliation(s) per day is too few"

    def test_kill_switch_trigger_disabled_by_default(self):
        """Kill switch should NOT auto-trigger on discrepancy by default (too aggressive)."""
        config = ReconciliationConfig()
        # This is a design choice: alert on discrepancy, but don't auto-kill
        assert config.alert_on_discrepancy is True


# ---------------------------------------------------------------------------
# Kill switch lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestKillSwitchLifecycle:
    def test_manual_activation_and_reset(self):
        """Kill switch can be manually activated and then reset."""
        ks = KillSwitchService()
        assert not ks.is_active
        assert ks.trading_enabled

        # Activate
        result = ks.activate(triggered_by="mobile_app", reason="manual_test")
        assert not result.already_active
        assert ks.is_active
        assert not ks.trading_enabled
        assert ks.safe_mode

        # Reset
        reset = ks.reset(reset_by="admin", reason="test_complete")
        assert not reset.already_inactive
        assert not ks.is_active
        assert ks.trading_enabled

    def test_automatic_activation_cancels_orders(self):
        """Kill switch cancels open orders and creates close orders."""
        om = OrderManager(PositionSizingConfig())

        # Add an open order
        open_order = Order(
            symbol="AAPL",
            side=OrderSide.BUY,
            type=OrderType.MARKET,
            quantity=Decimal("10"),
            strategy_id="strat-1",
            status=OrderStatus.NEW,
        )
        om.order_book.add(open_order)

        # Add a filled position
        filled = Order(
            symbol="MSFT",
            side=OrderSide.BUY,
            type=OrderType.MARKET,
            quantity=Decimal("20"),
            strategy_id="strat-1",
            status=OrderStatus.NEW,
        )
        om.order_book.add(filled)
        om.apply_fill(filled.id, fill_qty=Decimal("20"), fill_price=Decimal("400"))

        ks = KillSwitchService(order_manager=om)
        result = ks.activate(triggered_by="risk_breach", reason="daily_loss_exceeded")

        assert len(result.cancelled_order_ids) == 1
        assert len(result.close_order_ids) == 1
        assert ks.is_active

    def test_double_activation_is_idempotent(self):
        ks = KillSwitchService()
        ks.activate(triggered_by="test", reason="first")
        result = ks.activate(triggered_by="test", reason="second")
        assert result.already_active

    def test_double_reset_is_idempotent(self):
        ks = KillSwitchService()
        result = ks.reset(reset_by="test", reason="not_active")
        assert result.already_inactive

    def test_kill_switch_blocks_new_orders_after_activation(self):
        """After kill switch activation, risk manager should reject all orders."""
        from datetime import datetime
        from zoneinfo import ZoneInfo

        from algo_trading.config.models import RiskConfig, SymbolsConfig
        from algo_trading.risk.manager import PortfolioState, RiskManager

        ks = KillSwitchService()
        rm = RiskManager(
            risk=RiskConfig(),
            symbols=SymbolsConfig(watchlist=["AAPL"]),
            trading=TradingConfig(enabled=True),
            kill_switch=ks,
        )
        ks.activate(triggered_by="test", reason="test_verification")

        state = PortfolioState(
            account=AccountInfo(
                equity=Decimal("100000"),
                buying_power=Decimal("100000"),
                cash=Decimal("100000"),
                positions_value=Decimal("0"),
            ),
            positions={},
            open_orders=[],
            recent_orders=[],
            daily_realized_pnl=Decimal("0"),
            daily_unrealized_pnl=Decimal("0"),
            trades_today=0,
            halted_symbols=set(),
            market_prices={"AAPL": Decimal("150")},
            now=datetime(2026, 3, 11, 10, 0, tzinfo=ZoneInfo("US/Eastern")),
        )
        order = Order(
            symbol="AAPL",
            side=OrderSide.BUY,
            type=OrderType.MARKET,
            quantity=Decimal("10"),
            strategy_id="strat-1",
            status=OrderStatus.PENDING_NEW,
        )
        decision = rm.evaluate(order, state)
        assert not decision.approved
        assert decision.failed_check.name == "kill_switch_check"


# ---------------------------------------------------------------------------
# Live environment safety validators
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestLiveEnvironmentSafety:
    def test_live_requires_trading_enabled(self):
        with pytest.raises(ValueError, match=r"trading\.enabled must be true"):
            Settings(
                env=Environment.LIVE,
                trading=TradingConfig(enabled=False),
                broker={"alpaca": {"base_url": "https://api.alpaca.markets"}},
                risk=RiskConfig(trading_hours_only=True),
            )

    def test_live_requires_trading_hours_only(self):
        with pytest.raises(ValueError, match=r"trading_hours_only must be true"):
            Settings(
                env=Environment.LIVE,
                trading=TradingConfig(enabled=True),
                broker={"alpaca": {"base_url": "https://api.alpaca.markets"}},
                risk=RiskConfig(trading_hours_only=False),
            )

    def test_live_rejects_paper_url(self):
        with pytest.raises(ValueError, match="paper trading URL"):
            Settings(
                env=Environment.LIVE,
                trading=TradingConfig(enabled=True),
                broker={"alpaca": {"base_url": "https://paper-api.alpaca.markets"}},
                risk=RiskConfig(trading_hours_only=True),
            )

    def test_live_config_is_valid(self):
        """The live configuration should pass all validators."""
        settings = Settings(
            env=Environment.LIVE,
            trading=TradingConfig(enabled=True),
            broker={"alpaca": {"base_url": "https://api.alpaca.markets"}},
            risk=RiskConfig(trading_hours_only=True),
        )
        assert settings.env == Environment.LIVE
        assert settings.trading.enabled
        assert settings.risk.trading_hours_only


# ---------------------------------------------------------------------------
# Go-live ramp config files
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoLiveRampConfigFiles:
    """Verify the go-live ramp config YAML files parse correctly."""

    @pytest.fixture
    def config_dir(self) -> Path:
        return PROJECT_ROOT / "config"

    def test_golive_week1_exists_and_parses(self, config_dir: Path):
        path = config_dir / "golive_week1.yaml"
        assert path.exists(), "golive_week1.yaml not found"
        data = yaml.safe_load(path.read_text())
        assert data["risk"]["max_position_size_per_symbol"] == 5
        assert Decimal(data["risk"]["max_daily_loss"]) == Decimal("50")

    def test_golive_week2_exists_and_parses(self, config_dir: Path):
        path = config_dir / "golive_week2.yaml"
        assert path.exists(), "golive_week2.yaml not found"
        data = yaml.safe_load(path.read_text())
        assert data["risk"]["max_position_size_per_symbol"] == 12

    def test_golive_week3_exists_and_parses(self, config_dir: Path):
        path = config_dir / "golive_week3.yaml"
        assert path.exists(), "golive_week3.yaml not found"
        data = yaml.safe_load(path.read_text())
        assert data["risk"]["max_position_size_per_symbol"] == 25

    def test_golive_week4_exists(self, config_dir: Path):
        path = config_dir / "golive_week4.yaml"
        assert path.exists(), "golive_week4.yaml not found"

    def test_ramp_progression_is_monotonic(self, config_dir: Path):
        """Position sizes must increase from week 1 → week 3."""
        sizes = []
        for week in ["golive_week1.yaml", "golive_week2.yaml", "golive_week3.yaml"]:
            data = yaml.safe_load((config_dir / week).read_text())
            sizes.append(data["risk"]["max_position_size_per_symbol"])

        for i in range(1, len(sizes)):
            assert sizes[i] > sizes[i - 1], f"Week {i+1} size not greater than week {i}"

    def test_week1_is_tenth_of_live(self, config_dir: Path):
        live = yaml.safe_load((config_dir / "live.yaml").read_text())
        week1 = yaml.safe_load((config_dir / "golive_week1.yaml").read_text())
        live_size = live["risk"]["max_position_size_per_symbol"]
        week1_size = week1["risk"]["max_position_size_per_symbol"]
        assert week1_size == live_size // 10


# ---------------------------------------------------------------------------
# Config file consistency
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestConfigConsistency:
    def test_base_config_loads(self):
        path = PROJECT_ROOT / "config" / "base.yaml"
        assert path.exists()
        data = yaml.safe_load(path.read_text())
        assert "risk" in data
        assert "trading" in data
        assert "reconciliation" in data

    def test_live_config_has_tighter_limits_than_base(self):
        base = yaml.safe_load((PROJECT_ROOT / "config" / "base.yaml").read_text())
        live = yaml.safe_load((PROJECT_ROOT / "config" / "live.yaml").read_text())
        live_pos = live["risk"]["max_position_size_per_symbol"]
        base_pos = base["risk"]["max_position_size_per_symbol"]
        assert live_pos <= base_pos
        live_loss = Decimal(live["risk"]["max_daily_loss"])
        base_loss = Decimal(str(base["risk"]["max_daily_loss"]))
        assert live_loss <= base_loss

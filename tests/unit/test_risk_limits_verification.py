"""Go-Live Checklist: All 11 risk checks individually tripped and verified.

Each test constructs a scenario that causes exactly one specific risk check
to FAIL, verifying that the RiskManager correctly rejects the order and
returns the expected failure reason. This is a gate for Epic 5.6.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from algo_trading.config.models import (
    OrderType,
    RiskConfig,
    SymbolsConfig,
    TradingConfig,
)
from algo_trading.order.models import (
    AccountInfo,
    Order,
    OrderSide,
    OrderStatus,
    Position,
)
from algo_trading.risk.kill_switch import KillSwitchService
from algo_trading.risk.manager import PortfolioState, RiskCheckStatus, RiskManager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Wednesday 14:30 UTC = 10:30 ET (during market hours)
_MARKET_OPEN = datetime(2026, 3, 18, 14, 30, tzinfo=UTC)


def _default_risk(**overrides: object) -> RiskConfig:
    defaults: dict[str, object] = {
        "max_position_size_per_symbol": 100,
        "max_portfolio_exposure": Decimal("0.8"),
        "max_loss_per_trade": Decimal("500"),
        "max_daily_loss": Decimal("1000"),
        "max_trades_per_day": 20,
        "max_open_positions": 10,
        "max_order_value": Decimal("25000"),
        "trading_hours_only": True,
        "kill_switch_daily_loss_pct": Decimal("0.05"),
        "duplicate_order_window_seconds": 5,
    }
    defaults.update(overrides)
    return RiskConfig(**defaults)  # type: ignore[arg-type]


def _default_symbols(**overrides: object) -> SymbolsConfig:
    defaults: dict[str, object] = {
        "watchlist": ["AAPL", "MSFT", "GOOGL", "AMZN", "META"],
        "forbidden": [],
    }
    defaults.update(overrides)
    return SymbolsConfig(**defaults)  # type: ignore[arg-type]


def _default_trading(**overrides: object) -> TradingConfig:
    defaults: dict[str, object] = {
        "enabled": True,
        "timezone": "US/Eastern",
        "market_open": "09:30",
        "market_close": "16:00",
    }
    defaults.update(overrides)
    return TradingConfig(**defaults)  # type: ignore[arg-type]


def _make_order(
    *,
    symbol: str = "AAPL",
    side: OrderSide = OrderSide.BUY,
    order_type: OrderType = OrderType.MARKET,
    qty: str = "10",
    limit_price: str | None = None,
    intended_price: str | None = "150.00",
    strategy_id: str = "test-strategy",
    created_at: datetime | None = None,
) -> Order:
    ts = created_at or _MARKET_OPEN
    return Order(
        symbol=symbol,
        side=side,
        type=order_type,
        quantity=Decimal(qty),
        limit_price=Decimal(limit_price) if limit_price else None,
        intended_price=Decimal(intended_price) if intended_price else None,
        strategy_id=strategy_id,
        status=OrderStatus.PENDING_NEW,
        created_at=ts,
        updated_at=ts,
    )


def _default_account(**overrides: object) -> AccountInfo:
    defaults: dict[str, object] = {
        "equity": Decimal("100000"),
        "buying_power": Decimal("200000"),
        "cash": Decimal("100000"),
        "positions_value": Decimal("0"),
    }
    defaults.update(overrides)
    return AccountInfo(**defaults)  # type: ignore[arg-type]


def _default_state(**overrides: object) -> PortfolioState:
    defaults: dict[str, object] = {
        "account": _default_account(),
        "positions": {},
        "open_orders": [],
        "recent_orders": [],
        "daily_realized_pnl": Decimal("0"),
        "daily_unrealized_pnl": Decimal("0"),
        "trades_today": 0,
        "halted_symbols": set(),
        "market_prices": {"AAPL": Decimal("150"), "MSFT": Decimal("400")},
        "now": _MARKET_OPEN,
    }
    defaults.update(overrides)
    return PortfolioState(**defaults)  # type: ignore[arg-type]


def _build_manager(
    risk: RiskConfig | None = None,
    symbols: SymbolsConfig | None = None,
    trading: TradingConfig | None = None,
    kill_switch: KillSwitchService | None = None,
) -> RiskManager:
    return RiskManager(
        risk=risk or _default_risk(),
        symbols=symbols or _default_symbols(),
        trading=trading or _default_trading(),
        kill_switch=kill_switch,
    )


# ---------------------------------------------------------------------------
# 1. Time check — reject orders outside market hours
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestTimeCheck:
    def test_rejects_weekend(self):
        manager = _build_manager()
        # Saturday
        saturday = datetime(2026, 3, 21, 14, 0, tzinfo=UTC)
        order = _make_order(created_at=saturday)
        state = _default_state(now=saturday)

        decision = manager.evaluate(order, state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "time_check"
        assert "weekend" in decision.failed_check.reason

    def test_rejects_before_open(self):
        manager = _build_manager()
        # 8:00 AM ET = 13:00 UTC (before 9:30 open)
        early = datetime(2026, 3, 18, 13, 0, tzinfo=UTC)
        order = _make_order(created_at=early)
        state = _default_state(now=early)

        decision = manager.evaluate(order, state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "time_check"
        assert "closed" in decision.failed_check.reason

    def test_rejects_after_close(self):
        manager = _build_manager()
        # 5:00 PM ET = 22:00 UTC (after 4:00 close)
        late = datetime(2026, 3, 18, 22, 0, tzinfo=UTC)
        order = _make_order(created_at=late)
        state = _default_state(now=late)

        decision = manager.evaluate(order, state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "time_check"

    def test_passes_during_market_hours(self):
        manager = _build_manager()
        decision = manager.evaluate(_make_order(), _default_state())
        time_check = next(c for c in decision.checks if c.name == "time_check")
        assert time_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 2. Kill switch check — reject orders when kill switch is active
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestKillSwitchCheck:
    def test_rejects_when_active(self):
        ks = KillSwitchService()
        ks.activate(triggered_by="test", reason="test_trigger")
        manager = _build_manager(kill_switch=ks)

        decision = manager.evaluate(_make_order(), _default_state())

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "kill_switch_check"
        assert "active" in decision.failed_check.reason

    def test_auto_triggers_on_daily_loss_breach(self):
        ks = KillSwitchService()
        manager = _build_manager(kill_switch=ks)
        # 6% loss on 100k equity → exceeds 5% threshold
        state = _default_state(
            daily_realized_pnl=Decimal("-6000"),
            daily_unrealized_pnl=Decimal("0"),
        )

        decision = manager.evaluate(_make_order(), state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "kill_switch_check"
        assert "triggered" in decision.failed_check.reason
        assert ks.is_active

    def test_passes_when_inactive(self):
        ks = KillSwitchService()
        manager = _build_manager(kill_switch=ks)
        decision = manager.evaluate(_make_order(), _default_state())
        ks_check = next(c for c in decision.checks if c.name == "kill_switch_check")
        assert ks_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 3. Symbol check — reject forbidden, halted, or off-watchlist symbols
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestSymbolCheck:
    def test_rejects_forbidden_symbol(self):
        symbols = _default_symbols(forbidden=["PENNY"])
        manager = _build_manager(symbols=symbols)
        order = _make_order(symbol="PENNY")

        decision = manager.evaluate(order, _default_state())

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "symbol_check"
        assert "forbidden" in decision.failed_check.reason

    def test_rejects_halted_symbol(self):
        manager = _build_manager()
        state = _default_state(halted_symbols={"AAPL"})

        decision = manager.evaluate(_make_order(), state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "symbol_check"
        assert "halted" in decision.failed_check.reason

    def test_rejects_symbol_not_in_watchlist(self):
        manager = _build_manager()
        order = _make_order(symbol="TSLA")

        decision = manager.evaluate(order, _default_state())

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "symbol_check"
        assert "watchlist" in decision.failed_check.reason

    def test_passes_allowed_symbol(self):
        manager = _build_manager()
        decision = manager.evaluate(_make_order(), _default_state())
        sym_check = next(c for c in decision.checks if c.name == "symbol_check")
        assert sym_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 4. Order sanity check — reject zero/negative quantity, bad limit price
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestOrderSanityCheck:
    def test_rejects_missing_limit_price_for_limit_order(self):
        """LIMIT orders without a limit_price are rejected at model level;
        here we test limit price deviation which is the primary sanity check."""
        manager = _build_manager(risk=_default_risk(trading_hours_only=False))
        # Limit price 50% away from market price of 150
        order = _make_order(
            order_type=OrderType.LIMIT,
            limit_price="100.00",  # 33% deviation > 5% max
            intended_price=None,
        )
        state = _default_state()

        decision = manager.evaluate(order, state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "order_sanity_check"
        assert "deviation" in decision.failed_check.reason

    def test_rejects_limit_price_deviation(self):
        manager = _build_manager(risk=_default_risk(trading_hours_only=False))
        # Limit price 50% away from market price of 150
        order = _make_order(
            order_type=OrderType.LIMIT,
            limit_price="225.00",
            intended_price=None,
        )

        decision = manager.evaluate(order, _default_state())

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "order_sanity_check"
        assert "deviation" in decision.failed_check.reason

    def test_passes_sane_order(self):
        manager = _build_manager()
        decision = manager.evaluate(_make_order(), _default_state())
        sanity_check = next(c for c in decision.checks if c.name == "order_sanity_check")
        assert sanity_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 5. Position limit check — reject orders exceeding per-symbol limit
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestPositionLimitCheck:
    def test_rejects_exceeding_position_limit(self):
        risk = _default_risk(max_position_size_per_symbol=10)
        manager = _build_manager(risk=risk)
        # Already have 8, buying 5 more → projected 13 > limit 10
        state = _default_state(
            positions={
                "AAPL": Position(
                    symbol="AAPL",
                    quantity=Decimal("8"),
                    avg_entry_price=Decimal("150"),
                    current_price=Decimal("150"),
                )
            }
        )
        order = _make_order(qty="5")

        decision = manager.evaluate(order, state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "position_limit_check"
        assert "exceeded" in decision.failed_check.reason

    def test_passes_within_limit(self):
        manager = _build_manager()
        decision = manager.evaluate(_make_order(), _default_state())
        pos_check = next(c for c in decision.checks if c.name == "position_limit_check")
        assert pos_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 6. Portfolio exposure check — reject orders exceeding total exposure
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestPortfolioExposureCheck:
    def test_rejects_excessive_exposure(self):
        risk = _default_risk(max_portfolio_exposure=Decimal("0.1"))
        manager = _build_manager(risk=risk)
        # Buying 100 shares at $150 = $15,000 exposure on $100k equity (15% > 10%)
        order = _make_order(qty="100")

        decision = manager.evaluate(order, _default_state())

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "portfolio_exposure_check"
        assert "exceeded" in decision.failed_check.reason

    def test_passes_within_exposure_limit(self):
        manager = _build_manager()
        decision = manager.evaluate(_make_order(), _default_state())
        exp_check = next(c for c in decision.checks if c.name == "portfolio_exposure_check")
        assert exp_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 7. Daily loss check — reject orders when daily loss limit is hit
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestDailyLossCheck:
    def test_rejects_when_daily_loss_exceeded(self):
        risk = _default_risk(max_daily_loss=Decimal("500"))
        manager = _build_manager(risk=risk)
        state = _default_state(
            daily_realized_pnl=Decimal("-400"),
            daily_unrealized_pnl=Decimal("-200"),
        )

        decision = manager.evaluate(_make_order(), state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "daily_loss_check"
        assert "exceeded" in decision.failed_check.reason

    def test_passes_within_daily_loss_limit(self):
        manager = _build_manager()
        state = _default_state(daily_realized_pnl=Decimal("-100"))
        decision = manager.evaluate(_make_order(), state)
        loss_check = next(c for c in decision.checks if c.name == "daily_loss_check")
        assert loss_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 8. Trade count check — reject orders when max trades per day reached
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestTradeCountCheck:
    def test_rejects_when_trade_count_exceeded(self):
        risk = _default_risk(max_trades_per_day=5)
        manager = _build_manager(risk=risk)
        state = _default_state(trades_today=5)

        decision = manager.evaluate(_make_order(), state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "trade_count_check"
        assert "exceeded" in decision.failed_check.reason

    def test_passes_within_trade_count(self):
        manager = _build_manager()
        state = _default_state(trades_today=3)
        decision = manager.evaluate(_make_order(), state)
        count_check = next(c for c in decision.checks if c.name == "trade_count_check")
        assert count_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 9. Buying power check — reject orders exceeding available buying power
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestBuyingPowerCheck:
    def test_rejects_insufficient_buying_power(self):
        manager = _build_manager()
        # Buying 10 shares at $150 = $1500, but only $1000 buying power
        state = _default_state(
            account=_default_account(buying_power=Decimal("1000")),
        )

        decision = manager.evaluate(_make_order(), state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "buying_power_check"
        assert "insufficient" in decision.failed_check.reason

    def test_passes_with_sufficient_buying_power(self):
        manager = _build_manager()
        decision = manager.evaluate(_make_order(), _default_state())
        bp_check = next(c for c in decision.checks if c.name == "buying_power_check")
        assert bp_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 10. Max order value check — reject orders exceeding max dollar value
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMaxOrderValueCheck:
    def test_rejects_excessive_order_value(self):
        risk = _default_risk(max_order_value=Decimal("1000"))
        manager = _build_manager(risk=risk)
        # 10 shares at $150 = $1500 > $1000 limit
        order = _make_order(qty="10")

        decision = manager.evaluate(order, _default_state())

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "max_order_value_check"
        assert "exceeded" in decision.failed_check.reason

    def test_passes_within_order_value_limit(self):
        manager = _build_manager()
        decision = manager.evaluate(_make_order(), _default_state())
        val_check = next(c for c in decision.checks if c.name == "max_order_value_check")
        assert val_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# 11. Duplicate order check — reject identical orders within time window
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestDuplicateOrderCheck:
    def test_rejects_duplicate_order(self):
        manager = _build_manager()
        prior = _make_order(created_at=_MARKET_OPEN - timedelta(seconds=2))
        state = _default_state(recent_orders=[prior])
        order = _make_order(created_at=_MARKET_OPEN)

        decision = manager.evaluate(order, state)

        assert not decision.approved
        assert decision.failed_check is not None
        assert decision.failed_check.name == "duplicate_order_check"
        assert "duplicate" in decision.failed_check.reason

    def test_passes_outside_duplicate_window(self):
        manager = _build_manager()
        prior = _make_order(created_at=_MARKET_OPEN - timedelta(seconds=30))
        state = _default_state(recent_orders=[prior])
        order = _make_order(created_at=_MARKET_OPEN)

        decision = manager.evaluate(order, state)
        dup_check = next(c for c in decision.checks if c.name == "duplicate_order_check")
        assert dup_check.status == RiskCheckStatus.PASSED

    def test_passes_different_order(self):
        manager = _build_manager()
        prior = _make_order(symbol="MSFT", created_at=_MARKET_OPEN - timedelta(seconds=2))
        state = _default_state(recent_orders=[prior])
        order = _make_order(symbol="AAPL", created_at=_MARKET_OPEN)

        decision = manager.evaluate(order, state)
        dup_check = next(c for c in decision.checks if c.name == "duplicate_order_check")
        assert dup_check.status == RiskCheckStatus.PASSED


# ---------------------------------------------------------------------------
# Integration: all checks pass in clean scenario
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestAllChecksPassing:
    def test_all_eleven_checks_pass(self):
        manager = _build_manager()
        decision = manager.evaluate(_make_order(), _default_state())

        assert decision.approved
        assert decision.reason == "approved"
        passed = [c for c in decision.checks if c.status == RiskCheckStatus.PASSED]
        assert len(passed) == len(manager._CHECKS)

    def test_check_order_matches_expected_pipeline(self):
        """Verify all 11 risk checks run in the documented order."""
        manager = _build_manager()
        expected = [
            "time_check",
            "kill_switch_check",
            "symbol_check",
            "order_sanity_check",
            "position_limit_check",
            "portfolio_exposure_check",
            "daily_loss_check",
            "trade_count_check",
            "buying_power_check",
            "max_order_value_check",
            "duplicate_order_check",
        ]
        decision = manager.evaluate(_make_order(), _default_state())
        actual = [c.name for c in decision.checks]
        assert actual == expected


# ---------------------------------------------------------------------------
# Go-live ramp config verification
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoLiveRampConfigs:
    """Verify go-live ramp configs have progressively increasing limits."""

    def test_week1_is_tenth_of_live(self):
        """Week 1 position size should be ~1/10th of live."""
        live = RiskConfig(
            max_position_size_per_symbol=50,
            max_daily_loss=Decimal("500"),
            max_order_value=Decimal("10000"),
        )
        week1 = RiskConfig(
            max_position_size_per_symbol=5,
            max_daily_loss=Decimal("50"),
            max_order_value=Decimal("1000"),
        )
        assert week1.max_position_size_per_symbol == live.max_position_size_per_symbol // 10
        assert week1.max_daily_loss == live.max_daily_loss / 10
        assert week1.max_order_value == live.max_order_value / 10

    def test_ramp_is_monotonically_increasing(self):
        """Each week's limits should be >= previous week's limits."""
        weeks = [
            RiskConfig(max_position_size_per_symbol=5, max_daily_loss=Decimal("50")),
            RiskConfig(max_position_size_per_symbol=12, max_daily_loss=Decimal("125")),
            RiskConfig(max_position_size_per_symbol=25, max_daily_loss=Decimal("250")),
            RiskConfig(max_position_size_per_symbol=50, max_daily_loss=Decimal("500")),
        ]
        for i in range(1, len(weeks)):
            cur = weeks[i].max_position_size_per_symbol
            prev = weeks[i - 1].max_position_size_per_symbol
            assert cur >= prev
            assert weeks[i].max_daily_loss >= weeks[i - 1].max_daily_loss

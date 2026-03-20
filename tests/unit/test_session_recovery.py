"""Unit tests for TradingEngine session state recovery after restarts.

Verifies that _recover_session_state correctly rebuilds:
- trades_today counter from fill events
- realized_pnl_offset for accurate daily P&L
- kill switch state from activation/reset events
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from algo_trading.config.models import PositionSizingConfig
from algo_trading.order.models import Position
from algo_trading.shared.models import Event, EventType
from algo_trading.system.engine import TradingEngine

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_fill_event(
    *,
    symbol: str = "AAPL",
    fill_price: str = "150.00",
    fill_quantity: int = 10,
    side: str = "buy",
    event_type: EventType = EventType.ORDER_FILLED,
    ts: datetime | None = None,
) -> Event:
    return Event(
        event_type=event_type,
        source="execution_gateway",
        symbol=symbol,
        timestamp=ts or datetime.now(tz=UTC),
        payload={
            "order_id": "ord-1",
            "fill_price": fill_price,
            "fill_quantity": fill_quantity,
            "side": side,
            "avg_fill_price": fill_price,
            "status": "filled",
        },
    )


def _make_kill_switch_event(
    *,
    activated: bool = True,
    triggered_by: str = "daily_loss",
    reason: str = "loss limit hit",
    ts: datetime | None = None,
) -> Event:
    event_type = EventType.KILL_SWITCH_ACTIVATED if activated else EventType.KILL_SWITCH_RESET
    return Event(
        event_type=event_type,
        source="risk_manager",
        timestamp=ts or datetime.now(tz=UTC),
        payload={
            "triggered_by": triggered_by,
            "reason": reason,
        },
    )


def _build_engine() -> TradingEngine:
    """Build a TradingEngine with mocked broker and infrastructure."""
    settings = MagicMock()
    settings.trading.enabled = True
    settings.trading.timezone = "US/Eastern"
    settings.trading.market_open = "09:30"
    settings.trading.market_close = "16:00"
    settings.trading.pre_market_boot_minutes = 15
    settings.trading.post_market_shutdown_minutes = 15
    settings.trading.warmup_bars = 50
    settings.position_sizing = PositionSizingConfig()
    settings.redis = MagicMock()
    settings.redis.consumer_group = "test"
    settings.database = MagicMock()
    settings.strategy.plugins = []
    settings.strategy.max_concurrent_strategies = 5
    settings.broker.primary = "alpaca"
    settings.risk = MagicMock()
    settings.symbols = MagicMock()
    settings.reconciliation = MagicMock()

    with patch.object(TradingEngine, "_build_broker", return_value=MagicMock()):
        engine = TradingEngine(settings)
    return engine


# ---------------------------------------------------------------------------
# Tests: _replay_fill_events
# ---------------------------------------------------------------------------


class TestReplayFillEvents:
    def test_counts_trades_from_fill_events(self):
        engine = _build_engine()
        events = [
            _make_fill_event(symbol="AAPL", fill_price="150.00", fill_quantity=10, side="buy"),
            _make_fill_event(symbol="MSFT", fill_price="300.00", fill_quantity=5, side="buy"),
            _make_fill_event(symbol="AAPL", fill_price="155.00", fill_quantity=10, side="sell"),
        ]

        trade_count, _ = engine._replay_fill_events(events)

        assert trade_count == 3
        assert engine._trades_today == 3

    def test_computes_daily_realized_pnl_for_round_trip(self):
        engine = _build_engine()
        # Buy 10 AAPL at 150, sell 10 at 155 = $50 profit
        events = [
            _make_fill_event(symbol="AAPL", fill_price="150.00", fill_quantity=10, side="buy"),
            _make_fill_event(symbol="AAPL", fill_price="155.00", fill_quantity=10, side="sell"),
        ]

        _, daily_realized = engine._replay_fill_events(events)

        assert daily_realized == Decimal("50.00")

    def test_computes_realized_pnl_for_short_round_trip(self):
        engine = _build_engine()
        # Short 10 at 200, cover at 195 = $50 profit
        events = [
            _make_fill_event(symbol="TSLA", fill_price="200.00", fill_quantity=10, side="sell"),
            _make_fill_event(symbol="TSLA", fill_price="195.00", fill_quantity=10, side="buy"),
        ]

        _, daily_realized = engine._replay_fill_events(events)

        assert daily_realized == Decimal("50.00")

    def test_no_realized_pnl_for_open_position(self):
        engine = _build_engine()
        events = [
            _make_fill_event(symbol="AAPL", fill_price="150.00", fill_quantity=10, side="buy"),
        ]

        _, daily_realized = engine._replay_fill_events(events)

        assert daily_realized == Decimal("0")

    def test_partial_close_realized_pnl(self):
        engine = _build_engine()
        # Buy 10 at 100, sell 5 at 110 = $50 profit
        events = [
            _make_fill_event(symbol="AAPL", fill_price="100.00", fill_quantity=10, side="buy"),
            _make_fill_event(symbol="AAPL", fill_price="110.00", fill_quantity=5, side="sell"),
        ]

        _, daily_realized = engine._replay_fill_events(events)

        assert daily_realized == Decimal("50.00")

    def test_handles_empty_events(self):
        engine = _build_engine()

        trade_count, daily_realized = engine._replay_fill_events([])

        assert trade_count == 0
        assert daily_realized == Decimal("0")
        assert engine._trades_today == 0

    def test_sets_realized_pnl_offset_correctly(self):
        engine = _build_engine()
        # Simulate broker-seeded position with total realized = $200
        engine._order_manager.position_tracker.sync_positions(
            [
                Position(
                    symbol="AAPL",
                    quantity=Decimal("0"),
                    avg_entry_price=Decimal("0"),
                    current_price=Decimal("150"),
                    unrealized_pnl=Decimal("0"),
                    realized_pnl=Decimal("200"),
                ),
            ]
        )

        # Today's fills: bought 10 at 150, sold at 155 = $50 daily realized
        events = [
            _make_fill_event(symbol="AAPL", fill_price="150.00", fill_quantity=10, side="buy"),
            _make_fill_event(symbol="AAPL", fill_price="155.00", fill_quantity=10, side="sell"),
        ]

        engine._replay_fill_events(events)

        # offset should be total - daily = 200 - 50 = 150
        assert engine._realized_pnl_offset == Decimal("150.00")

    def test_multiple_symbols(self):
        engine = _build_engine()
        events = [
            _make_fill_event(symbol="AAPL", fill_price="150.00", fill_quantity=10, side="buy"),
            _make_fill_event(symbol="MSFT", fill_price="300.00", fill_quantity=5, side="buy"),
            _make_fill_event(symbol="AAPL", fill_price="160.00", fill_quantity=10, side="sell"),
            _make_fill_event(symbol="MSFT", fill_price="310.00", fill_quantity=5, side="sell"),
        ]

        _, daily_realized = engine._replay_fill_events(events)

        # AAPL: (160-150)*10 = $100, MSFT: (310-300)*5 = $50
        assert daily_realized == Decimal("150.00")

    def test_losing_trade_pnl(self):
        engine = _build_engine()
        # Buy 10 at 150, sell at 140 = -$100 loss
        events = [
            _make_fill_event(symbol="AAPL", fill_price="150.00", fill_quantity=10, side="buy"),
            _make_fill_event(symbol="AAPL", fill_price="140.00", fill_quantity=10, side="sell"),
        ]

        _, daily_realized = engine._replay_fill_events(events)

        assert daily_realized == Decimal("-100.00")


# ---------------------------------------------------------------------------
# Tests: _replay_kill_switch_events
# ---------------------------------------------------------------------------


class TestReplayKillSwitchEvents:
    def test_no_kill_switch_events(self):
        engine = _build_engine()
        events = [_make_fill_event()]

        result = engine._replay_kill_switch_events(events)

        assert result is False
        assert not engine._kill_switch.is_active

    def test_activation_without_reset(self):
        engine = _build_engine()
        events = [
            _make_kill_switch_event(activated=True, triggered_by="daily_loss"),
        ]

        result = engine._replay_kill_switch_events(events)

        assert result is True
        assert engine._kill_switch.is_active

    def test_activation_followed_by_reset(self):
        engine = _build_engine()
        t1 = datetime.now(tz=UTC)
        t2 = t1 + timedelta(minutes=5)
        events = [
            _make_kill_switch_event(activated=True, ts=t1),
            _make_kill_switch_event(activated=False, ts=t2),
        ]

        result = engine._replay_kill_switch_events(events)

        assert result is False
        assert not engine._kill_switch.is_active

    def test_multiple_activations_last_wins(self):
        engine = _build_engine()
        t1 = datetime.now(tz=UTC)
        t2 = t1 + timedelta(minutes=5)
        t3 = t2 + timedelta(minutes=5)
        events = [
            _make_kill_switch_event(activated=True, ts=t1),
            _make_kill_switch_event(activated=False, ts=t2),
            _make_kill_switch_event(activated=True, triggered_by="manual", ts=t3),
        ]

        result = engine._replay_kill_switch_events(events)

        assert result is True
        assert engine._kill_switch.is_active

    def test_preserves_triggered_by_from_event(self):
        engine = _build_engine()
        events = [
            _make_kill_switch_event(
                activated=True,
                triggered_by="portfolio_exposure",
                reason="exposure exceeded 80%",
            ),
        ]

        engine._replay_kill_switch_events(events)

        status = engine._kill_switch.status()
        assert status.active is True
        assert status.triggered_by == "portfolio_exposure"


# ---------------------------------------------------------------------------
# Tests: _recover_session_state (integration of the above)
# ---------------------------------------------------------------------------


class TestRecoverSessionState:
    @pytest.mark.asyncio()
    async def test_recovery_skipped_when_event_store_disconnected(self):
        engine = _build_engine()
        engine._event_store = MagicMock()
        engine._event_store.is_connected = False

        await engine._recover_session_state()

        assert engine._trades_today == 0

    @pytest.mark.asyncio()
    async def test_recovery_handles_query_failure_gracefully(self):
        engine = _build_engine()
        engine._event_store = MagicMock()
        engine._event_store.is_connected = True
        engine._event_store.replay_multi = AsyncMock(side_effect=Exception("DB error"))

        await engine._recover_session_state()

        # Should not crash, trades stay at 0
        assert engine._trades_today == 0

    @pytest.mark.asyncio()
    async def test_full_recovery_flow(self):
        engine = _build_engine()
        engine._event_store = MagicMock()
        engine._event_store.is_connected = True

        fill_events = [
            _make_fill_event(symbol="AAPL", fill_price="150.00", fill_quantity=10, side="buy"),
            _make_fill_event(symbol="AAPL", fill_price="155.00", fill_quantity=10, side="sell"),
        ]
        ks_event = _make_kill_switch_event(activated=True, triggered_by="daily_loss")
        engine._event_store.replay_multi = AsyncMock(return_value=[*fill_events, ks_event])

        await engine._recover_session_state()

        assert engine._trades_today == 2
        assert engine._kill_switch.is_active

    @pytest.mark.asyncio()
    async def test_recovery_with_no_events(self):
        engine = _build_engine()
        engine._event_store = MagicMock()
        engine._event_store.is_connected = True
        engine._event_store.replay_multi = AsyncMock(return_value=[])

        await engine._recover_session_state()

        assert engine._trades_today == 0
        assert not engine._kill_switch.is_active

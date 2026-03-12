"""Integration tests for API kill switch and close-position flows."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from algo_trading.api.routes import register_api
from algo_trading.api.security import TokenService
from algo_trading.config import load_config
from algo_trading.config.models import OrderType, PositionSizingConfig
from algo_trading.order import OrderManager
from algo_trading.order.models import Order, OrderSide, OrderStatus, Position, TimeInForce
from algo_trading.risk.kill_switch import KillSwitchService

pytestmark = pytest.mark.integration


class DummyMFA:
    def __init__(self, *, allow: bool = True) -> None:
        self.allow = allow

    def verify(self, code: str, *, consume: bool = True) -> bool:
        return self.allow


class DummyEventStore:
    def __init__(self, *, connected: bool = True) -> None:
        self.is_connected = connected


@dataclass
class TestEngine:
    order_manager: OrderManager
    kill_switch: KillSwitchService
    event_store: DummyEventStore
    running: bool = True

    @property
    def is_running(self) -> bool:
        return self.running

    def get_positions(self, *, open_only: bool = True) -> list[Position]:
        positions = list(self.order_manager.position_tracker.all_positions().values())
        if not open_only:
            return positions
        return [pos for pos in positions if pos.quantity != 0]

    def get_open_orders(self) -> list[Order]:
        return list(self.order_manager.order_book.open_orders())

    def get_order(self, order_id: str) -> Order | None:
        try:
            return self.order_manager.order_book.get(order_id)
        except KeyError:
            return None

    async def close_position(self, symbol: str, *, requested_by: str, reason: str) -> Order:
        position = self.order_manager.position_tracker.get(symbol)
        if position is None or position.quantity == 0:
            msg = f"No open position for {symbol}"
            raise ValueError(msg)

        side = OrderSide.SELL if position.quantity > 0 else OrderSide.BUY
        qty = abs(position.quantity)
        order = Order(
            symbol=symbol,
            side=side,
            type=OrderType.MARKET,
            quantity=qty,
            time_in_force=TimeInForce.DAY,
            strategy_id="manual",
            status=OrderStatus.PENDING_NEW,
            tags={
                "action": "close_position",
                "requested_by": requested_by,
                "reason": reason,
            },
        )
        self.order_manager.order_book.add(order)
        self.order_manager.acknowledge_order(order.id)
        self.order_manager.apply_fill(
            order.id,
            fill_qty=qty,
            fill_price=position.current_price or Decimal("100"),
        )
        return order


@pytest.fixture()
def settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ALGO_API_JWT_SECRET", "integration-secret")
    monkeypatch.setenv("ALGO_API_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ALGO_API_ADMIN_PASSWORD", "password")
    return load_config()


def _make_app(
    settings, *, engine: TestEngine, token_service: TokenService, mfa: DummyMFA
) -> FastAPI:
    app = FastAPI()
    register_api(app, settings)
    app.state.engine = engine
    app.state.token_service = token_service
    app.state.mfa_service = mfa
    app.state.kill_switch = engine.kill_switch
    return app


def _auth_headers(token_service: TokenService) -> dict[str, str]:
    token, _ = token_service.create_access_token("admin")
    return {"Authorization": f"Bearer {token}"}


def test_api_kill_switch_triggers_safe_mode(settings) -> None:
    order_manager = OrderManager(PositionSizingConfig())
    kill_switch = KillSwitchService(order_manager=order_manager)
    engine = TestEngine(
        order_manager=order_manager,
        kill_switch=kill_switch,
        event_store=DummyEventStore(),
        running=True,
    )

    open_order = Order(
        symbol="AAPL",
        side=OrderSide.BUY,
        type=OrderType.MARKET,
        quantity=Decimal("5"),
        time_in_force=TimeInForce.DAY,
        status=OrderStatus.NEW,
        strategy_id="unit",
    )
    order_manager.order_book.add(open_order)

    position = Position(
        symbol="AAPL",
        quantity=Decimal("5"),
        avg_entry_price=Decimal("100"),
        current_price=Decimal("100"),
        unrealized_pnl=Decimal("0"),
        realized_pnl=Decimal("0"),
        strategy_id="unit",
    )
    order_manager.position_tracker.sync_positions([position])

    token_service = TokenService(settings)
    app = _make_app(settings, engine=engine, token_service=token_service, mfa=DummyMFA())
    client = TestClient(app)

    response = client.post(
        "/kill-switch/activate",
        json={"reason": "manual", "operator": "mobile", "mfa_code": "123456"},
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["cancelled_orders"] == 1
    assert payload["close_orders"] == 1
    assert payload["status"]["active"] is True
    assert payload["status"]["safe_mode"] is True

    status_response = client.get("/system/status", headers=_auth_headers(token_service))
    assert status_response.status_code == 200
    status_payload = status_response.json()
    assert status_payload["details"]["kill_switch_safe_mode"] is True


def test_api_close_position_closes_position(settings) -> None:
    order_manager = OrderManager(PositionSizingConfig())
    kill_switch = KillSwitchService(order_manager=order_manager)
    engine = TestEngine(
        order_manager=order_manager,
        kill_switch=kill_switch,
        event_store=DummyEventStore(),
        running=True,
    )

    position = Position(
        symbol="AAPL",
        quantity=Decimal("5"),
        avg_entry_price=Decimal("100"),
        current_price=Decimal("101"),
        unrealized_pnl=Decimal("5"),
        realized_pnl=Decimal("0"),
        strategy_id="unit",
    )
    order_manager.position_tracker.sync_positions([position])

    token_service = TokenService(settings)
    app = _make_app(settings, engine=engine, token_service=token_service, mfa=DummyMFA())
    client = TestClient(app)

    response = client.post(
        "/positions/aapl/close",
        json={"reason": "mobile_close"},
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["symbol"] == "AAPL"
    assert payload["status"] == OrderStatus.FILLED.value

    remaining = engine.get_positions(open_only=True)
    assert remaining == []

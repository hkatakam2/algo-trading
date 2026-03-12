"""Unit tests for API endpoint logic."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from algo_trading.api.routes import register_api
from algo_trading.api.security import TokenService
from algo_trading.config import load_config
from algo_trading.config.models import OrderType
from algo_trading.order.models import (
    AccountInfo,
    Order,
    OrderSide,
    OrderStatus,
    Position,
    TimeInForce,
)
from algo_trading.reports.eod import EODReportData, TradeRecord
from algo_trading.risk.kill_switch import KillSwitchService
from algo_trading.system.engine import AccountSnapshot


class DummyEventStore:
    def __init__(self, *, connected: bool = True) -> None:
        self.is_connected = connected


class DummyMFA:
    def __init__(self, *, allow: bool = True) -> None:
        self.allow = allow
        self.calls: list[tuple[str, bool]] = []

    def verify(self, code: str, *, consume: bool = True) -> bool:
        self.calls.append((code, consume))
        return self.allow


@dataclass
class DummyEngine:
    account_snapshot: AccountSnapshot | None = None
    positions: list[Position] | None = None
    orders: list[Order] | None = None
    cancel_error: Exception | None = None
    close_error: Exception | None = None
    close_order: Order | None = None
    kill_switch: KillSwitchService | None = None
    event_store: DummyEventStore | None = None
    running: bool = True

    def __post_init__(self) -> None:
        if self.positions is None:
            self.positions = []
        if self.orders is None:
            self.orders = []
        if self.kill_switch is None:
            self.kill_switch = KillSwitchService()
        if self.event_store is None:
            self.event_store = DummyEventStore()
        self._order_map = {order.id: order for order in self.orders}

    @property
    def is_running(self) -> bool:
        return self.running

    async def get_account_snapshot(self) -> AccountSnapshot | None:
        return self.account_snapshot

    def get_positions(self, *, open_only: bool = True) -> list[Position]:
        return list(self.positions or [])

    def get_open_orders(self) -> list[Order]:
        return list(self.orders or [])

    def get_order(self, order_id: str) -> Order | None:
        return self._order_map.get(order_id)

    async def cancel_order(self, order_id: str, *, reason: str) -> Order:
        if self.cancel_error is not None:
            raise self.cancel_error
        order = self._order_map[order_id]
        order.status = OrderStatus.CANCELLED
        return order

    async def close_position(self, symbol: str, *, requested_by: str, reason: str) -> Order:
        if self.close_error is not None:
            raise self.close_error
        if self.close_order is None:
            msg = f"No close order configured for {symbol}"
            raise ValueError(msg)
        return self.close_order


@pytest.fixture()
def settings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ALGO_API_JWT_SECRET", "unit-test-secret")
    monkeypatch.setenv("ALGO_API_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ALGO_API_ADMIN_PASSWORD", "password")
    return load_config()


@pytest.fixture()
def token_service(settings) -> TokenService:
    return TokenService(settings)


def _make_app(
    settings,
    *,
    engine: DummyEngine,
    token_service: TokenService,
    mfa_service: DummyMFA | None = None,
    kill_switch: KillSwitchService | None = None,
) -> FastAPI:
    app = FastAPI()
    register_api(app, settings)
    app.state.engine = engine
    app.state.token_service = token_service
    app.state.mfa_service = mfa_service
    app.state.kill_switch = kill_switch or engine.kill_switch
    return app


def _auth_headers(token_service: TokenService) -> dict[str, str]:
    token, _ = token_service.create_access_token("admin")
    return {"Authorization": f"Bearer {token}"}


def _sample_order(*, status: OrderStatus = OrderStatus.NEW) -> Order:
    return Order(
        symbol="AAPL",
        side=OrderSide.BUY,
        type=OrderType.MARKET,
        quantity=Decimal("10"),
        time_in_force=TimeInForce.DAY,
        status=status,
        strategy_id="unit",
    )


def _sample_position() -> Position:
    return Position(
        symbol="AAPL",
        quantity=Decimal("10"),
        avg_entry_price=Decimal("100"),
        current_price=Decimal("101"),
        unrealized_pnl=Decimal("10"),
        realized_pnl=Decimal("0"),
        strategy_id="unit",
    )


def test_auth_login_success(settings, token_service):
    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.post(
        "/auth/login",
        json={"username": "admin", "password": "password"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["token_type"] == "bearer"  # noqa: S105
    assert payload["access_token"]
    assert payload["refresh_token"]


def test_auth_login_invalid_credentials(settings, token_service):
    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.post(
        "/auth/login",
        json={"username": "admin", "password": "wrong"},
    )

    assert response.status_code == 401
    assert response.json()["error"]["message"] == "invalid_credentials"


def test_auth_refresh_success(settings, token_service):
    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    refresh_token, _ = token_service.create_refresh_token("admin")
    response = client.post("/auth/refresh", json={"refresh_token": refresh_token})

    assert response.status_code == 200
    payload = response.json()
    assert payload["access_token"]
    assert payload["refresh_token"]


def test_auth_refresh_rejects_access_token(settings, token_service):
    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    access_token, _ = token_service.create_access_token("admin")
    response = client.post("/auth/refresh", json={"refresh_token": access_token})

    assert response.status_code == 401
    assert response.json()["error"]["message"] == "token_type_mismatch"


def test_account_requires_auth(settings, token_service):
    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/account")

    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Missing Authorization header"


def test_get_account_success(settings, token_service):
    account = AccountInfo(
        equity=Decimal("100000"),
        buying_power=Decimal("200000"),
        cash=Decimal("50000"),
        positions_value=Decimal("50000"),
    )
    snapshot = AccountSnapshot(
        account=account,
        daily_realized_pnl=Decimal("100"),
        daily_unrealized_pnl=Decimal("25"),
        daily_pnl=Decimal("125"),
        as_of=datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
    )
    engine = DummyEngine(account_snapshot=snapshot)
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/account", headers=_auth_headers(token_service))

    assert response.status_code == 200
    payload = response.json()
    assert payload["account_value"] == "100000"
    assert payload["daily_pnl"] == "125"


def test_get_account_unavailable(settings, token_service):
    engine = DummyEngine(account_snapshot=None)
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/account", headers=_auth_headers(token_service))

    assert response.status_code == 503
    assert response.json()["error"]["message"] == "account_unavailable"


def test_get_positions(settings, token_service):
    engine = DummyEngine(positions=[_sample_position()])
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/positions", headers=_auth_headers(token_service))

    assert response.status_code == 200
    payload = response.json()
    assert payload[0]["symbol"] == "AAPL"
    assert payload[0]["quantity"] == "10"


def test_close_position_success(settings, token_service):
    order = _sample_order(status=OrderStatus.FILLED)
    engine = DummyEngine(close_order=order)
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.post(
        "/positions/aapl/close",
        json={"reason": "manual"},
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["symbol"] == "AAPL"
    assert payload["order_id"] == order.id
    assert payload["status"] == OrderStatus.FILLED.value


def test_close_position_not_found(settings, token_service):
    engine = DummyEngine(close_error=ValueError("No open position for TSLA"))
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.post(
        "/positions/tsla/close",
        json={"reason": "manual"},
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 404
    assert response.json()["error"]["message"] == "No open position for TSLA"


def test_get_orders(settings, token_service):
    order = _sample_order(status=OrderStatus.NEW)
    engine = DummyEngine(orders=[order])
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/orders", headers=_auth_headers(token_service))

    assert response.status_code == 200
    payload = response.json()
    assert payload[0]["id"] == order.id
    assert payload[0]["status"] == OrderStatus.NEW.value


def test_cancel_order_not_found(settings, token_service):
    engine = DummyEngine(orders=[])
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.post(
        "/orders/missing/cancel",
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 404
    assert response.json()["error"]["message"] == "order_not_found"


def test_cancel_order_failure(settings, token_service):
    order = _sample_order(status=OrderStatus.NEW)
    engine = DummyEngine(orders=[order], cancel_error=RuntimeError("boom"))
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.post(
        f"/orders/{order.id}/cancel",
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 502
    assert response.json()["error"]["message"].startswith("cancel_failed:")


def test_cancel_order_success(settings, token_service):
    order = _sample_order(status=OrderStatus.NEW)
    engine = DummyEngine(orders=[order])
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.post(
        f"/orders/{order.id}/cancel",
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["order_id"] == order.id
    assert payload["status"] == OrderStatus.CANCELLED.value


def test_get_trades_event_store_unavailable(settings, token_service):
    engine = DummyEngine(event_store=DummyEventStore(connected=False))
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/trades", headers=_auth_headers(token_service))

    assert response.status_code == 503
    assert response.json()["error"]["message"] == "event_store_unavailable"


def test_get_trades_success(settings, token_service, monkeypatch: pytest.MonkeyPatch):
    trade = TradeRecord(
        symbol="AAPL",
        side="BUY",
        quantity=Decimal("10"),
        entry_time=datetime(2026, 3, 11, 14, 0, tzinfo=UTC),
        exit_time=datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
        entry_price=Decimal("100"),
        exit_price=Decimal("101"),
        pnl=Decimal("10"),
        slippage=Decimal("0.1"),
        fees=Decimal("1.0"),
        strategy_id="unit",
    )
    report = EODReportData(report_date=date(2026, 3, 11), trades=[trade])

    async def fake_generate(self, report_date: date | None = None) -> EODReportData:
        return report

    monkeypatch.setattr("algo_trading.api.trades.EODReportGenerator.generate", fake_generate)

    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/trades", headers=_auth_headers(token_service))

    assert response.status_code == 200
    payload = response.json()
    assert payload[0]["symbol"] == "AAPL"
    assert payload[0]["pnl"] == "10"


def test_get_trades_failure(settings, token_service, monkeypatch: pytest.MonkeyPatch):
    async def fake_generate(self, report_date: date | None = None) -> Any:
        raise RuntimeError("db_down")

    monkeypatch.setattr("algo_trading.api.trades.EODReportGenerator.generate", fake_generate)

    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/trades", headers=_auth_headers(token_service))

    assert response.status_code == 503
    assert response.json()["error"]["message"].startswith("trades_unavailable:")


def test_mfa_verify(settings, token_service):
    mfa = DummyMFA(allow=True)
    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service, mfa_service=mfa)
    client = TestClient(app)

    response = client.post(
        "/mfa/verify",
        json={"code": "123456"},
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["verified"] is True
    assert "timestamp" in payload


def test_kill_switch_status(settings, token_service):
    kill_switch = KillSwitchService()
    engine = DummyEngine(kill_switch=kill_switch)
    app = _make_app(settings, engine=engine, token_service=token_service, kill_switch=kill_switch)
    client = TestClient(app)

    response = client.get("/kill-switch", headers=_auth_headers(token_service))

    assert response.status_code == 200
    payload = response.json()
    assert payload["active"] is False
    assert payload["safe_mode"] is False


def test_kill_switch_activation_requires_mfa(settings, token_service):
    kill_switch = KillSwitchService()
    engine = DummyEngine(kill_switch=kill_switch)
    mfa = DummyMFA(allow=False)
    app = _make_app(
        settings,
        engine=engine,
        token_service=token_service,
        mfa_service=mfa,
        kill_switch=kill_switch,
    )
    client = TestClient(app)

    response = client.post(
        "/kill-switch",
        json={"reason": "manual", "operator": "tester", "mfa_code": "000000"},
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 403
    assert response.json()["error"]["message"] == "mfa_required"


def test_kill_switch_activation_and_alias(settings, token_service):
    kill_switch = KillSwitchService()
    engine = DummyEngine(kill_switch=kill_switch)
    mfa = DummyMFA(allow=True)
    app = _make_app(
        settings,
        engine=engine,
        token_service=token_service,
        mfa_service=mfa,
        kill_switch=kill_switch,
    )
    client = TestClient(app)

    response = client.post(
        "/kill-switch",
        json={"reason": "manual", "operator": "tester", "mfa_code": "123456"},
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"]["active"] is True
    assert payload["status"]["safe_mode"] is True

    response = client.post(
        "/kill-switch/activate",
        json={"reason": "manual", "operator": "tester", "mfa_code": "123456"},
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["already_active"] is True


def test_kill_switch_reset(settings, token_service):
    kill_switch = KillSwitchService()
    kill_switch.activate(triggered_by="test", reason="setup")
    engine = DummyEngine(kill_switch=kill_switch)
    mfa = DummyMFA(allow=True)
    app = _make_app(
        settings,
        engine=engine,
        token_service=token_service,
        mfa_service=mfa,
        kill_switch=kill_switch,
    )
    client = TestClient(app)

    response = client.post(
        "/kill-switch/reset",
        json={"reason": "manual", "operator": "tester", "mfa_code": "123456"},
        headers=_auth_headers(token_service),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"]["active"] is False
    assert payload["already_inactive"] is False


def test_system_status_red(settings, token_service):
    kill_switch = KillSwitchService()
    kill_switch.activate(triggered_by="test", reason="active")
    engine = DummyEngine(kill_switch=kill_switch, running=True)
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/system/status", headers=_auth_headers(token_service))

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "RED"
    assert payload["details"]["kill_switch_active"] is True


def test_system_status_yellow_when_event_store_down(settings, token_service):
    kill_switch = KillSwitchService()
    engine = DummyEngine(
        kill_switch=kill_switch,
        event_store=DummyEventStore(connected=False),
        running=True,
    )
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    response = client.get("/system/status", headers=_auth_headers(token_service))

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "YELLOW"
    assert payload["details"]["event_store_connected"] is False


def test_ws_missing_token(settings, token_service):
    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    with client.websocket_connect("/ws/positions") as ws:
        # Server accepts then closes with 4401 for missing token
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401


def test_ws_invalid_token(settings, token_service):
    engine = DummyEngine()
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)

    with client.websocket_connect("/ws/positions?token=bad") as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 4401


def test_ws_missing_engine(settings, token_service):
    app = FastAPI()
    register_api(app, settings)
    app.state.token_service = token_service
    client = TestClient(app)
    token, _ = token_service.create_access_token("admin")

    with client.websocket_connect(f"/ws/positions?token={token}") as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
        assert exc.value.code == 1011


def test_ws_positions_stream(settings, token_service, monkeypatch: pytest.MonkeyPatch):
    from algo_trading.api import ws as ws_module

    class WSStubEngine:
        def __init__(self, snapshot: AccountSnapshot, positions: list[Position]) -> None:
            self._snapshot = snapshot
            self._positions = positions
            self.kill_switch = KillSwitchService()

        async def get_account_snapshot(self) -> AccountSnapshot | None:
            return self._snapshot

        def get_positions(self, *, open_only: bool = True) -> list[Position]:
            return list(self._positions)

    monkeypatch.setattr(ws_module, "TradingEngine", WSStubEngine)

    account = AccountInfo(
        equity=Decimal("100000"),
        buying_power=Decimal("150000"),
        cash=Decimal("20000"),
        positions_value=Decimal("80000"),
    )
    snapshot = AccountSnapshot(
        account=account,
        daily_realized_pnl=Decimal("0"),
        daily_unrealized_pnl=Decimal("0"),
        daily_pnl=Decimal("0"),
        as_of=datetime(2026, 3, 11, 15, 0, tzinfo=UTC),
    )

    engine = WSStubEngine(snapshot, [_sample_position()])
    app = _make_app(settings, engine=engine, token_service=token_service)
    client = TestClient(app)
    token, _ = token_service.create_access_token("admin")

    with client.websocket_connect(f"/ws/positions?token={token}") as websocket:
        payload = websocket.receive_json()
        assert payload["account"]["account_value"] == "100000"
        assert payload["positions"][0]["symbol"] == "AAPL"
        websocket.close()

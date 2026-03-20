"""Trade visualization API — candlestick charts with signal/execution overlays.

Serves chart data from the PostgreSQL event store and a self-contained
HTML page using TradingView Lightweight Charts for rendering.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from algo_trading.event_store.base import EventStore
from algo_trading.logging import get_logger
from algo_trading.shared.models import EventType

from .dependencies import require_access_token
from .models import (
    CandlestickPoint,
    ChartDataResponse,
    ExecutionMarker,
    PriceLine,
    SignalMarker,
    StrategyListResponse,
    SymbolListResponse,
    TradeLifecycle,
    TradeLifecycleEvent,
)

logger = get_logger("API")
router = APIRouter(tags=["chart"])

# Event types needed for chart data
_CHART_EVENT_TYPES = [
    EventType.BAR_ARRIVED,
    EventType.SIGNAL_GENERATED,
    EventType.ORDER_SUBMITTED,
    EventType.ORDER_FILLED,
    EventType.ORDER_PARTIALLY_FILLED,
    EventType.ORDER_REJECTED,
    EventType.ORDER_CANCELLED,
    EventType.RISK_CHECK_PASSED,
    EventType.RISK_CHECK_FAILED,
    EventType.POSITION_OPENED,
    EventType.POSITION_CLOSED,
]

# Signal type → marker appearance
_SIGNAL_STYLES: dict[str, dict[str, str]] = {
    "EntryLong": {"position": "belowBar", "color": "#26a69a", "shape": "arrowUp", "text": "LONG"},
    "EntryShort": {
        "position": "aboveBar",
        "color": "#ef5350",
        "shape": "arrowDown",
        "text": "SHORT",
    },
    "Exit": {"position": "aboveBar", "color": "#ffa726", "shape": "circle", "text": "EXIT"},
    "ScaleIn": {"position": "belowBar", "color": "#42a5f5", "shape": "arrowUp", "text": "SCALE+"},
    "ScaleOut": {
        "position": "aboveBar",
        "color": "#42a5f5",
        "shape": "arrowDown",
        "text": "SCALE-",
    },
}

_STATIC_DIR = Path(__file__).parent / "static"


def _get_event_store(request: Request) -> EventStore:
    store = cast(EventStore | None, getattr(request.app.state, "event_store", None))
    if store is None:
        raise HTTPException(status_code=503, detail="Event store not available")
    return store


def _parse_date(value: str) -> datetime:
    """Parse a date string (YYYY-MM-DD) into a UTC datetime."""
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid date format: {value}") from exc


def _safe_float(value: object) -> float | None:
    """Convert a payload value to float, returning None if not numeric."""
    if value is None:
        return None
    try:
        return float(str(value))
    except (ValueError, TypeError):
        return None


def _to_unix(ts: datetime) -> int:
    """Convert datetime to Unix timestamp in seconds."""
    return int(ts.timestamp())


# ------------------------------------------------------------------
# Chart data construction from events
# ------------------------------------------------------------------


def _build_candles(events: list[Any]) -> list[CandlestickPoint]:
    """Extract BAR_ARRIVED events into candlestick points."""
    candles: list[CandlestickPoint] = []
    for event in events:
        if event.event_type != EventType.BAR_ARRIVED:
            continue
        p = event.payload
        o = _safe_float(p.get("open"))
        h = _safe_float(p.get("high"))
        lo = _safe_float(p.get("low"))
        c = _safe_float(p.get("close"))
        v = p.get("volume", 0)
        if o is None or h is None or lo is None or c is None:
            continue
        candles.append(
            CandlestickPoint(
                time=_to_unix(event.timestamp),
                open=o,
                high=h,
                low=lo,
                close=c,
                volume=int(v) if v else 0,
            )
        )
    return candles


def _build_signal_markers(events: list[Any], strategy_id: str | None) -> list[SignalMarker]:
    """Extract SIGNAL_GENERATED events into chart markers."""
    markers: list[SignalMarker] = []
    for event in events:
        if event.event_type != EventType.SIGNAL_GENERATED:
            continue
        if strategy_id and event.strategy_id != strategy_id:
            continue
        p = event.payload
        sig_type = str(p.get("signal_type", ""))
        style = _SIGNAL_STYLES.get(
            sig_type,
            {
                "position": "aboveBar",
                "color": "#9e9e9e",
                "shape": "circle",
                "text": sig_type,
            },
        )
        markers.append(
            SignalMarker(
                time=_to_unix(event.timestamp),
                position=style["position"],
                color=style["color"],
                shape=style["shape"],
                text=style["text"],
                signal_type=sig_type,
                signal_id=str(p.get("signal_id", event.id)),
                reason=str(p.get("reason", "")),
                metadata=p.get("metadata") if isinstance(p.get("metadata"), dict) else {},
                stop_loss=_safe_float(p.get("stop_loss")),
                take_profit=_safe_float(p.get("take_profit")),
            )
        )
    return markers


def _build_execution_markers(events: list[Any], strategy_id: str | None) -> list[ExecutionMarker]:
    """Extract ORDER_FILLED events into execution markers."""
    markers: list[ExecutionMarker] = []
    for event in events:
        if event.event_type not in (EventType.ORDER_FILLED, EventType.ORDER_PARTIALLY_FILLED):
            continue
        if strategy_id and event.strategy_id != strategy_id:
            continue
        p = event.payload
        fill_price = _safe_float(p.get("fill_price") or p.get("avg_fill_price"))
        if fill_price is None:
            continue
        intended = _safe_float(p.get("intended_price"))
        slippage = None
        if intended is not None and intended > 0:
            slippage = round(fill_price - intended, 4)
        markers.append(
            ExecutionMarker(
                time=_to_unix(event.timestamp),
                price=fill_price,
                intended_price=intended,
                slippage=slippage,
                side=str(p.get("side", "")),
                quantity=float(p.get("fill_quantity", p.get("filled_qty", 0))),
                signal_id=str(p.get("signal_id", "")) or None,
                order_id=str(p.get("order_id", "")),
            )
        )
    return markers


def _build_price_lines(
    signals: list[SignalMarker], candles: list[CandlestickPoint]
) -> list[PriceLine]:
    """Build stop-loss and take-profit price lines from signal markers."""
    lines: list[PriceLine] = []
    max_time = candles[-1].time if candles else None
    for sig in signals:
        if sig.stop_loss is not None:
            lines.append(
                PriceLine(
                    price=sig.stop_loss,
                    start_time=sig.time,
                    end_time=max_time,
                    line_type="stop_loss",
                    signal_id=sig.signal_id,
                )
            )
        if sig.take_profit is not None:
            lines.append(
                PriceLine(
                    price=sig.take_profit,
                    start_time=sig.time,
                    end_time=max_time,
                    line_type="take_profit",
                    signal_id=sig.signal_id,
                )
            )
    return lines


def _build_trade_lifecycles(
    events: list[Any],
    strategy_id: str | None,
) -> list[TradeLifecycle]:
    """Group events by signal_id to construct per-trade lifecycle records."""
    # Index events by signal_id
    by_signal: dict[str, list[Any]] = defaultdict(list)
    for event in events:
        if strategy_id and event.strategy_id != strategy_id:
            continue
        sig_id = event.payload.get("signal_id")
        if sig_id:
            by_signal[str(sig_id)].append(event)

    lifecycles: list[TradeLifecycle] = []

    for sig_id, sig_events in by_signal.items():
        sig_events.sort(key=lambda e: e.timestamp)

        symbol = ""
        strat_id = ""
        direction = ""
        entry_time = None
        entry_price = None
        exit_time = None
        exit_price = None
        quantity = None
        stop_loss = None
        take_profit = None
        signal_reason = ""
        risk_approved = None
        risk_reason = ""
        slippage_entry = None
        timeline: list[TradeLifecycleEvent] = []

        for event in sig_events:
            p = event.payload
            ts = _to_unix(event.timestamp)

            if event.event_type == EventType.SIGNAL_GENERATED:
                symbol = str(p.get("symbol", event.symbol or ""))
                strat_id = str(p.get("strategy_id", event.strategy_id or ""))
                sig_type = str(p.get("signal_type", ""))
                direction = (
                    "LONG" if "Long" in sig_type else "SHORT" if "Short" in sig_type else sig_type
                )
                quantity = _safe_float(p.get("quantity"))
                stop_loss = _safe_float(p.get("stop_loss"))
                take_profit = _safe_float(p.get("take_profit"))
                signal_reason = str(p.get("reason", ""))
                timeline.append(
                    TradeLifecycleEvent(
                        timestamp=ts,
                        event_type="SIGNAL",
                        details={
                            "signal_type": sig_type,
                            "reason": signal_reason,
                            "metadata": p.get("metadata", {}),
                        },
                    )
                )

            elif event.event_type in (EventType.RISK_CHECK_PASSED, EventType.RISK_CHECK_FAILED):
                risk_approved = event.event_type == EventType.RISK_CHECK_PASSED
                risk_reason = str(p.get("reason", ""))
                timeline.append(
                    TradeLifecycleEvent(
                        timestamp=ts,
                        event_type="RISK_CHECK",
                        details={"approved": risk_approved, "reason": risk_reason},
                    )
                )

            elif event.event_type == EventType.ORDER_SUBMITTED:
                timeline.append(
                    TradeLifecycleEvent(
                        timestamp=ts,
                        event_type="ORDER_SUBMITTED",
                        details={
                            "order_id": str(p.get("order_id", "")),
                            "side": str(p.get("side", "")),
                            "order_type": str(p.get("order_type", "")),
                            "quantity": str(p.get("quantity", "")),
                        },
                    )
                )

            elif event.event_type in (EventType.ORDER_FILLED, EventType.ORDER_PARTIALLY_FILLED):
                fill_price = _safe_float(p.get("fill_price") or p.get("avg_fill_price"))
                fill_qty = _safe_float(p.get("fill_quantity", p.get("filled_qty")))
                side = str(p.get("side", ""))

                # Determine if this is an entry or exit fill
                if entry_price is None:
                    entry_price = fill_price
                    entry_time = ts
                    intended = _safe_float(p.get("intended_price"))
                    if intended and fill_price:
                        slippage_entry = round(fill_price - intended, 4)
                else:
                    exit_price = fill_price
                    exit_time = ts

                timeline.append(
                    TradeLifecycleEvent(
                        timestamp=ts,
                        event_type="FILL",
                        details={
                            "price": fill_price,
                            "quantity": fill_qty,
                            "side": side,
                        },
                    )
                )

            elif event.event_type in (EventType.ORDER_REJECTED, EventType.ORDER_CANCELLED):
                timeline.append(
                    TradeLifecycleEvent(
                        timestamp=ts,
                        event_type=event.event_type.value,
                        details={"reason": str(p.get("reason", ""))},
                    )
                )

        # Compute P&L if we have both entry and exit
        pnl = None
        if entry_price is not None and exit_price is not None and quantity:
            if direction == "LONG":
                pnl = round((exit_price - entry_price) * quantity, 2)
            elif direction == "SHORT":
                pnl = round((entry_price - exit_price) * quantity, 2)

        lifecycles.append(
            TradeLifecycle(
                trade_id=sig_id,
                symbol=symbol,
                strategy_id=strat_id,
                direction=direction,
                entry_time=entry_time,
                entry_price=entry_price,
                exit_time=exit_time,
                exit_price=exit_price,
                quantity=quantity,
                pnl=pnl,
                slippage_entry=slippage_entry,
                stop_loss=stop_loss,
                take_profit=take_profit,
                signal_reason=signal_reason,
                risk_approved=risk_approved,
                risk_reason=risk_reason,
                events=timeline,
            )
        )

    lifecycles.sort(key=lambda t: t.entry_time or 0)
    return lifecycles


# ------------------------------------------------------------------
# API Endpoints
# ------------------------------------------------------------------


@router.get("/chart/page", response_class=HTMLResponse, include_in_schema=False)
async def chart_page() -> HTMLResponse:
    """Serve the trade visualization HTML page."""
    html_path = _STATIC_DIR / "chart.html"
    if not html_path.exists():
        raise HTTPException(status_code=500, detail="Chart page not found")
    return HTMLResponse(content=html_path.read_text(encoding="utf-8"))


@router.post("/chart/auto-token", include_in_schema=False)
async def chart_auto_token(request: Request) -> dict[str, str]:
    """Issue a short-lived token for the chart page (dev/paper only).

    This avoids the manual login step for local development.
    Only works when the environment is 'dev' or 'paper'.
    """
    from algo_trading.config import get_settings

    from .security import TokenService

    settings = get_settings()
    if settings.env.value not in ("dev", "paper"):
        raise HTTPException(status_code=403, detail="Auto-token only available in dev/paper")

    token_service = cast(TokenService | None, getattr(request.app.state, "token_service", None))
    if token_service is None:
        token_service = TokenService(settings)

    token, expires = token_service.create_access_token(subject="chart-viewer")
    return {"access_token": token, "expires_at": expires.isoformat()}


@router.get("/chart/symbols", response_model=SymbolListResponse)
async def chart_symbols(
    request: Request,
    _claims: Annotated[object, Depends(require_access_token)],
    start: str = Query(default="", description="Start date YYYY-MM-DD"),
    end: str = Query(default="", description="End date YYYY-MM-DD"),
) -> SymbolListResponse:
    """Return distinct symbols with BAR_ARRIVED events in the date range."""
    store = _get_event_store(request)
    start_dt = _parse_date(start) if start else datetime.now(tz=UTC) - timedelta(days=7)
    end_dt = _parse_date(end) if end else datetime.now(tz=UTC) + timedelta(days=1)

    events = await store.replay(
        start=start_dt,
        end=end_dt,
        event_type=EventType.BAR_ARRIVED,
        limit=100000,
    )
    symbols = sorted({e.symbol for e in events if e.symbol})
    return SymbolListResponse(symbols=symbols)


@router.get("/chart/strategies", response_model=StrategyListResponse)
async def chart_strategies(
    request: Request,
    _claims: Annotated[object, Depends(require_access_token)],
) -> StrategyListResponse:
    """Return distinct strategy IDs from signal events."""
    store = _get_event_store(request)
    events = await store.replay(
        event_type=EventType.SIGNAL_GENERATED,
        limit=100000,
    )
    strategies = sorted({e.strategy_id for e in events if e.strategy_id})
    return StrategyListResponse(strategies=strategies)


@router.get("/chart/data", response_model=ChartDataResponse)
async def chart_data(
    request: Request,
    _claims: Annotated[object, Depends(require_access_token)],
    symbol: str = Query(..., description="Symbol to chart"),
    start: str = Query(..., description="Start date YYYY-MM-DD"),
    end: str = Query(..., description="End date YYYY-MM-DD"),
    strategy_id: str = Query(default="", description="Filter by strategy ID"),
) -> ChartDataResponse:
    """Return candlestick, signal, execution, and price-line data for the chart."""
    store = _get_event_store(request)
    start_dt = _parse_date(start)
    end_dt = _parse_date(end) + timedelta(days=1)  # inclusive end date
    strat = strategy_id or None

    events = await store.replay_multi(
        start=start_dt,
        end=end_dt,
        event_types=_CHART_EVENT_TYPES,
        symbol=symbol.upper(),
        strategy_id=strat,
        limit=100000,
    )

    # For candles, we don't filter by strategy — bars are symbol-wide
    # Re-query bars without strategy filter if a strategy filter was applied
    if strat:
        bar_events = await store.replay(
            start=start_dt,
            end=end_dt,
            event_type=EventType.BAR_ARRIVED,
            symbol=symbol.upper(),
            limit=100000,
        )
    else:
        bar_events = events

    candles = _build_candles(bar_events)
    signals = _build_signal_markers(events, strat)
    executions = _build_execution_markers(events, strat)
    price_lines = _build_price_lines(signals, candles)

    return ChartDataResponse(
        candles=candles,
        signals=signals,
        executions=executions,
        price_lines=price_lines,
    )


@router.get("/chart/lifecycle", response_model=list[TradeLifecycle])
async def chart_lifecycle(
    request: Request,
    _claims: Annotated[object, Depends(require_access_token)],
    symbol: str = Query(..., description="Symbol"),
    start: str = Query(..., description="Start date YYYY-MM-DD"),
    end: str = Query(..., description="End date YYYY-MM-DD"),
    strategy_id: str = Query(default="", description="Filter by strategy ID"),
) -> list[TradeLifecycle]:
    """Return trade lifecycle records for the trade log table."""
    store = _get_event_store(request)
    start_dt = _parse_date(start)
    end_dt = _parse_date(end) + timedelta(days=1)
    strat = strategy_id or None

    events = await store.replay_multi(
        start=start_dt,
        end=end_dt,
        event_types=_CHART_EVENT_TYPES,
        symbol=symbol.upper(),
        strategy_id=strat,
        limit=100000,
    )
    return _build_trade_lifecycles(events, strat)

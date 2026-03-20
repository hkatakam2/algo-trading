"""Market Data Handler — WebSocket connection to Alpaca for live market data.

Responsibilities:
- Maintains a WebSocket connection to Alpaca's data stream
- Normalizes raw messages into internal Bar/Quote/Trade models
- Validates all data before publishing to the event bus
- Tracks heartbeats per symbol and detects stale data
- Detects and propagates trading halts/resumes
- Reconnects with exponential backoff on disconnect
- Fills gaps via REST API after reconnect
- Verifies system clock against broker server time on startup
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta

from alpaca.data.enums import DataFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.live import StockDataStream
from alpaca.data.models.bars import Bar as AlpacaBar
from alpaca.data.models.quotes import Quote as AlpacaQuote
from alpaca.data.models.trades import Trade as AlpacaTrade
from alpaca.data.models.trades import TradingStatus as AlpacaTradingStatus
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from alpaca.trading.client import TradingClient

from algo_trading.config.models import AlpacaConfig, Settings
from algo_trading.event_bus.base import EventBus
from algo_trading.logging import get_logger
from algo_trading.market_data.normalizer import (
    classify_trading_status,
    normalize_bar,
    normalize_quote,
    normalize_trade,
)
from algo_trading.shared.models import Bar, Event, EventType, Quote, Timeframe, Trade

logger = get_logger("DATA")

# Stream name for market data events on the event bus.
MARKET_DATA_STREAM = "market_data"

# Default stale-data threshold in seconds.
_DEFAULT_STALE_THRESHOLD_SECONDS = 30

# Maximum acceptable clock drift between local clock and broker (seconds).
_MAX_CLOCK_DRIFT_SECONDS = 5

# Exponential backoff for reconnection.
_RECONNECT_BASE_DELAY = 1.0
_RECONNECT_MAX_DELAY = 60.0

# Gap detection: how far back to query for missed bars.
_GAP_LOOKBACK_MINUTES = 5


class MarketDataHandler:
    """Manages the WebSocket connection to Alpaca and publishes market data events.

    Parameters
    ----------
    settings:
        Application settings (contains broker config, symbols, etc.).
    event_bus:
        The event bus to publish normalized market data events to.
    stale_threshold_seconds:
        Seconds of silence per symbol before a DataStale event is emitted.
    """

    def __init__(
        self,
        settings: Settings,
        event_bus: EventBus,
        *,
        stale_threshold_seconds: int = _DEFAULT_STALE_THRESHOLD_SECONDS,
    ) -> None:
        self._settings = settings
        self._event_bus = event_bus
        self._alpaca_config: AlpacaConfig = settings.broker.alpaca
        self._symbols: list[str] = [s.upper() for s in settings.symbols.watchlist]
        self._stale_threshold = stale_threshold_seconds

        # Alpaca clients (created on start)
        self._stream: StockDataStream | None = None
        self._hist_client: StockHistoricalDataClient | None = None
        self._trading_client: TradingClient | None = None

        # State
        self._running = False
        self._connected = False
        self._heartbeats: dict[str, datetime] = {}
        self._halted_symbols: set[str] = set()
        self._stale_task: asyncio.Task[None] | None = None
        self._stream_task: asyncio.Task[None] | None = None
        self._disconnect_time: datetime | None = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start the market data handler.

        1. Verify system clock against broker server time.
        2. Create Alpaca clients.
        3. Connect WebSocket and subscribe to configured symbols.
        4. Start stale-data monitor.
        """
        if self._running:
            logger.warning("market_data_handler_already_running")
            return

        api_key, api_secret = self._resolve_credentials()

        # Verify clock sync
        await self._verify_clock_sync(api_key, api_secret)

        # Create historical data client for gap detection
        self._hist_client = StockHistoricalDataClient(
            api_key=api_key,
            secret_key=api_secret,
        )

        # Create and configure stream
        data_feed = DataFeed.SIP if self._alpaca_config.data_feed == "sip" else DataFeed.IEX
        self._stream = StockDataStream(
            api_key=api_key,
            secret_key=api_secret,
            feed=data_feed,
        )

        self._running = True

        # Register handlers with the Alpaca stream
        self._stream.subscribe_bars(self._on_alpaca_bar, *self._symbols)
        self._stream.subscribe_quotes(self._on_alpaca_quote, *self._symbols)
        self._stream.subscribe_trades(self._on_alpaca_trade, *self._symbols)
        self._stream.subscribe_trading_statuses(self._on_trading_status, *self._symbols)

        # Start the WebSocket in a background task with reconnection logic
        self._stream_task = asyncio.create_task(self._run_stream_loop())

        # Start the stale data monitor
        self._stale_task = asyncio.create_task(self._stale_data_monitor())

        logger.info(
            "market_data_handler_started",
            symbols=self._symbols,
            data_feed=self._alpaca_config.data_feed,
            stale_threshold_seconds=self._stale_threshold,
        )

    async def stop(self) -> None:
        """Stop the market data handler gracefully."""
        if not self._running:
            return

        self._running = False

        # Cancel stale monitor
        if self._stale_task and not self._stale_task.done():
            self._stale_task.cancel()
            try:
                await self._stale_task
            except asyncio.CancelledError:
                pass

        # Stop the WebSocket stream
        if self._stream:
            try:
                self._stream.stop()
            except Exception:
                logger.debug("stream_stop_exception", exc_info=True)

        # Cancel stream task
        if self._stream_task and not self._stream_task.done():
            self._stream_task.cancel()
            try:
                await self._stream_task
            except asyncio.CancelledError:
                pass

        self._connected = False
        self._stream = None
        self._hist_client = None
        self._trading_client = None

        logger.info("market_data_handler_stopped")

    # ------------------------------------------------------------------
    # Subscription management
    # ------------------------------------------------------------------

    async def subscribe(self, symbols: list[str]) -> None:
        """Subscribe to additional symbols on the live stream.

        Parameters
        ----------
        symbols:
            List of ticker symbols to add to the subscription.
        """
        if not self._stream or not self._running:
            logger.warning("cannot_subscribe_stream_not_running")
            return

        new_symbols = [s.upper() for s in symbols if s.upper() not in self._symbols]
        if not new_symbols:
            return

        self._stream.subscribe_bars(self._on_alpaca_bar, *new_symbols)
        self._stream.subscribe_quotes(self._on_alpaca_quote, *new_symbols)
        self._stream.subscribe_trades(self._on_alpaca_trade, *new_symbols)
        self._stream.subscribe_trading_statuses(self._on_trading_status, *new_symbols)

        self._symbols.extend(new_symbols)
        logger.info("symbols_subscribed", symbols=new_symbols)

    async def unsubscribe(self, symbols: list[str]) -> None:
        """Unsubscribe from symbols on the live stream.

        Parameters
        ----------
        symbols:
            List of ticker symbols to remove from the subscription.
        """
        if not self._stream or not self._running:
            logger.warning("cannot_unsubscribe_stream_not_running")
            return

        remove = [s.upper() for s in symbols if s.upper() in self._symbols]
        if not remove:
            return

        self._stream.unsubscribe_bars(*remove)
        self._stream.unsubscribe_quotes(*remove)
        self._stream.unsubscribe_trades(*remove)
        self._stream.unsubscribe_trading_statuses(*remove)

        for sym in remove:
            self._symbols.remove(sym)
            self._heartbeats.pop(sym, None)
            self._halted_symbols.discard(sym)

        logger.info("symbols_unsubscribed", symbols=remove)

    # ------------------------------------------------------------------
    # Alpaca WebSocket callbacks
    # ------------------------------------------------------------------

    async def _on_alpaca_bar(self, alpaca_bar: AlpacaBar) -> None:
        """Handle incoming bar from Alpaca WebSocket."""
        bar = normalize_bar(alpaca_bar, timeframe=Timeframe.MIN_1)
        if bar is None:
            return

        self._update_heartbeat(bar.symbol)
        await self._publish_bar(bar)

    async def _on_alpaca_quote(self, alpaca_quote: AlpacaQuote) -> None:
        """Handle incoming quote from Alpaca WebSocket."""
        quote = normalize_quote(alpaca_quote)
        if quote is None:
            return

        self._update_heartbeat(quote.symbol)
        await self._publish_quote(quote)

    async def _on_alpaca_trade(self, alpaca_trade: AlpacaTrade) -> None:
        """Handle incoming trade from Alpaca WebSocket."""
        trade = normalize_trade(alpaca_trade)
        if trade is None:
            return

        self._update_heartbeat(trade.symbol)
        await self._publish_trade(trade)

    async def _on_trading_status(self, status: AlpacaTradingStatus) -> None:
        """Handle trading status changes (halts/resumes) from Alpaca."""
        event_type = classify_trading_status(status)
        if event_type is None:
            return

        symbol = status.symbol.upper()

        if event_type == EventType.TRADING_HALT:
            self._halted_symbols.add(symbol)
            logger.warning(
                "trading_halt_detected",
                symbol=symbol,
                status_code=status.status_code,
                reason=getattr(status, "reason_message", ""),
            )
        elif event_type == EventType.TRADING_RESUME:
            self._halted_symbols.discard(symbol)
            logger.info(
                "trading_resume_detected",
                symbol=symbol,
                status_code=status.status_code,
            )

        event = Event(
            event_type=event_type,
            source="market_data_handler",
            symbol=symbol,
            payload={
                "status_code": status.status_code,
                "status_message": getattr(status, "status_message", ""),
                "reason_code": getattr(status, "reason_code", ""),
                "reason_message": getattr(status, "reason_message", ""),
            },
        )
        await self._event_bus.publish(MARKET_DATA_STREAM, event)

    # ------------------------------------------------------------------
    # Event publishing
    # ------------------------------------------------------------------

    async def _publish_bar(self, bar: Bar) -> None:
        """Wrap a Bar in an Event and publish to the event bus."""
        event = Event(
            event_type=EventType.BAR_ARRIVED,
            source="market_data_handler",
            symbol=bar.symbol,
            payload={
                "symbol": bar.symbol,
                "timestamp": bar.timestamp.isoformat(),
                "open": str(bar.open),
                "high": str(bar.high),
                "low": str(bar.low),
                "close": str(bar.close),
                "volume": bar.volume,
                "timeframe": bar.timeframe.value,
            },
        )
        await self._event_bus.publish(MARKET_DATA_STREAM, event)

    async def _publish_quote(self, quote: Quote) -> None:
        """Wrap a Quote in an Event and publish to the event bus."""
        event = Event(
            event_type=EventType.QUOTE_UPDATED,
            source="market_data_handler",
            symbol=quote.symbol,
            payload={
                "symbol": quote.symbol,
                "timestamp": quote.timestamp.isoformat(),
                "bid": str(quote.bid),
                "ask": str(quote.ask),
                "bid_size": quote.bid_size,
                "ask_size": quote.ask_size,
            },
        )
        await self._event_bus.publish(MARKET_DATA_STREAM, event)

    async def _publish_trade(self, trade: Trade) -> None:
        """Wrap a Trade in an Event and publish to the event bus."""
        event = Event(
            event_type=EventType.TRADE_ARRIVED,
            source="market_data_handler",
            symbol=trade.symbol,
            payload={
                "symbol": trade.symbol,
                "timestamp": trade.timestamp.isoformat(),
                "price": str(trade.price),
                "size": trade.size,
                "exchange": trade.exchange,
            },
        )
        await self._event_bus.publish(MARKET_DATA_STREAM, event)

    # ------------------------------------------------------------------
    # Heartbeat tracking & stale data detection
    # ------------------------------------------------------------------

    def _update_heartbeat(self, symbol: str) -> None:
        """Record the time of the last data received for a symbol."""
        self._heartbeats[symbol] = datetime.now(tz=UTC)

    async def _stale_data_monitor(self) -> None:
        """Periodically check for stale symbols and emit DataStale events.

        Runs every second. If a subscribed symbol hasn't received data
        in ``stale_threshold`` seconds, emits a DataStale event (once
        per stale transition — won't spam).
        """
        stale_emitted: set[str] = set()

        try:
            while self._running:
                await asyncio.sleep(1)
                now = datetime.now(tz=UTC)

                for symbol in self._symbols:
                    last_seen = self._heartbeats.get(symbol)
                    if last_seen is None:
                        continue

                    elapsed = (now - last_seen).total_seconds()
                    if elapsed > self._stale_threshold and symbol not in stale_emitted:
                        stale_emitted.add(symbol)
                        logger.warning(
                            "data_stale",
                            symbol=symbol,
                            seconds_since_last=round(elapsed, 1),
                        )
                        event = Event(
                            event_type=EventType.DATA_STALE,
                            source="market_data_handler",
                            symbol=symbol,
                            payload={"seconds_since_last": round(elapsed, 1)},
                        )
                        await self._event_bus.publish(MARKET_DATA_STREAM, event)
                    elif elapsed <= self._stale_threshold and symbol in stale_emitted:
                        # Symbol is no longer stale — reset so we can detect again
                        stale_emitted.discard(symbol)

        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------------
    # WebSocket stream loop with reconnection
    # ------------------------------------------------------------------

    async def _run_stream_loop(self) -> None:
        """Run the Alpaca WebSocket with exponential backoff reconnection."""
        delay = _RECONNECT_BASE_DELAY

        while self._running:
            try:
                self._connected = True
                self._disconnect_time = None
                delay = _RECONNECT_BASE_DELAY  # Reset on successful connect

                logger.info("websocket_connecting")

                # StockDataStream.run() is blocking — run in executor
                loop = asyncio.get_running_loop()
                await loop.run_in_executor(None, self._stream.run)  # type: ignore[union-attr]

            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._connected = False
                self._disconnect_time = datetime.now(tz=UTC)

                logger.error(
                    "websocket_disconnected",
                    error=str(exc),
                    retry_in_seconds=delay,
                )

                # Publish disconnect event
                event = Event(
                    event_type=EventType.DATA_DISCONNECTED,
                    source="market_data_handler",
                    payload={"error": str(exc), "retry_in_seconds": delay},
                )
                try:
                    await self._event_bus.publish(MARKET_DATA_STREAM, event)
                except Exception:
                    logger.debug("failed_to_publish_disconnect_event", exc_info=True)

                if not self._running:
                    break

                await asyncio.sleep(delay)
                delay = min(delay * 2, _RECONNECT_MAX_DELAY)

                # Recreate stream client for reconnection
                api_key, api_secret = self._resolve_credentials()
                data_feed = DataFeed.SIP if self._alpaca_config.data_feed == "sip" else DataFeed.IEX
                self._stream = StockDataStream(
                    api_key=api_key,
                    secret_key=api_secret,
                    feed=data_feed,
                )
                self._stream.subscribe_bars(self._on_alpaca_bar, *self._symbols)
                self._stream.subscribe_quotes(self._on_alpaca_quote, *self._symbols)
                self._stream.subscribe_trades(self._on_alpaca_trade, *self._symbols)
                self._stream.subscribe_trading_statuses(self._on_trading_status, *self._symbols)

                # Fill gaps after reconnection
                await self._fill_gaps()

                # Publish reconnect event
                reconnect_event = Event(
                    event_type=EventType.DATA_RECONNECTED,
                    source="market_data_handler",
                    payload={},
                )
                try:
                    await self._event_bus.publish(MARKET_DATA_STREAM, reconnect_event)
                except Exception:
                    logger.debug("failed_to_publish_reconnect_event", exc_info=True)

    # ------------------------------------------------------------------
    # Gap detection: query REST API for missed bars after reconnect
    # ------------------------------------------------------------------

    async def _fill_gaps(self) -> None:
        """Query Alpaca REST API for bars that may have been missed during disconnect."""
        if not self._hist_client or not self._disconnect_time:
            return

        start_time = self._disconnect_time - timedelta(minutes=1)
        end_time = datetime.now(tz=UTC)
        elapsed = (end_time - start_time).total_seconds()

        if elapsed > _GAP_LOOKBACK_MINUTES * 60:
            start_time = end_time - timedelta(minutes=_GAP_LOOKBACK_MINUTES)

        logger.info(
            "filling_data_gaps",
            start=start_time.isoformat(),
            end=end_time.isoformat(),
            symbols=self._symbols,
        )

        try:
            loop = asyncio.get_running_loop()
            request = StockBarsRequest(
                symbol_or_symbols=self._symbols,
                timeframe=TimeFrame(1, TimeFrameUnit.Minute),
                start=start_time,
                end=end_time,
            )
            bar_set = await loop.run_in_executor(None, self._hist_client.get_stock_bars, request)

            count = 0
            # bar_set is a BarSet (dict-like: symbol -> list[Bar])
            if bar_set and hasattr(bar_set, "data"):
                for _symbol, bars in bar_set.data.items():
                    for alpaca_bar in bars:
                        bar = normalize_bar(alpaca_bar, timeframe=Timeframe.MIN_1)
                        if bar is not None:
                            await self._publish_bar(bar)
                            count += 1
            elif bar_set:
                # Handle dict response format
                for _symbol, bars in bar_set.items():
                    for alpaca_bar in bars:
                        bar = normalize_bar(alpaca_bar, timeframe=Timeframe.MIN_1)
                        if bar is not None:
                            await self._publish_bar(bar)
                            count += 1

            logger.info("gap_fill_complete", bars_recovered=count)

        except Exception as exc:
            logger.error("gap_fill_failed", error=str(exc))

    # ------------------------------------------------------------------
    # Warmup: fetch historical bars for strategy initialization
    # ------------------------------------------------------------------

    async def fetch_warmup_bars(self, num_bars: int) -> dict[str, list[Bar]]:
        """Fetch recent historical bars from Alpaca REST API for strategy warmup.

        Parameters
        ----------
        num_bars:
            Number of 1-minute bars to fetch per symbol.

        Returns
        -------
        dict[str, list[Bar]]
            Symbol → list of Bar objects, sorted oldest-first.
        """
        if not self._hist_client:
            api_key, api_secret = self._resolve_credentials()
            self._hist_client = StockHistoricalDataClient(
                api_key=api_key,
                secret_key=api_secret,
            )

        if num_bars <= 0 or not self._symbols:
            return {}

        # Request extra bars to account for gaps, then trim
        lookback_minutes = int(num_bars * 1.5) + 10
        end_time = datetime.now(tz=UTC)
        start_time = end_time - timedelta(minutes=lookback_minutes)

        logger.info(
            "fetching_warmup_bars",
            num_bars=num_bars,
            symbols=self._symbols,
            start=start_time.isoformat(),
            end=end_time.isoformat(),
        )

        result: dict[str, list[Bar]] = {}
        data_feed = DataFeed.SIP if self._alpaca_config.data_feed == "sip" else DataFeed.IEX
        loop = asyncio.get_running_loop()

        # Try fetching; on failure, retry with an end-time offset to avoid
        # hitting Alpaca's "recent SIP data" restriction for free-tier accounts.
        for attempt, end_offset_minutes in enumerate([0, 16]):
            try:
                adj_end = end_time - timedelta(minutes=end_offset_minutes)
                adj_start = adj_end - timedelta(minutes=lookback_minutes)
                request = StockBarsRequest(
                    symbol_or_symbols=self._symbols,
                    timeframe=TimeFrame(1, TimeFrameUnit.Minute),
                    start=adj_start,
                    end=adj_end,
                    feed=data_feed,
                )
                bar_set = await loop.run_in_executor(
                    None, self._hist_client.get_stock_bars, request
                )

                data_dict: dict[str, list[AlpacaBar]] | None = None
                if bar_set and hasattr(bar_set, "data"):
                    data_dict = bar_set.data
                elif bar_set and isinstance(bar_set, dict):
                    data_dict = bar_set

                if data_dict:
                    for symbol, bars in data_dict.items():
                        symbol_str = str(symbol)
                        normalized: list[Bar] = []
                        for alpaca_bar in bars:
                            bar = normalize_bar(alpaca_bar, timeframe=Timeframe.MIN_1)
                            if bar is not None:
                                normalized.append(bar)
                        # Keep only the last num_bars, oldest first
                        result[symbol_str] = normalized[-num_bars:]

                total = sum(len(v) for v in result.values())
                logger.info(
                    "warmup_bars_fetched",
                    total_bars=total,
                    per_symbol={s: len(b) for s, b in result.items()},
                    attempt=attempt,
                    end_offset_minutes=end_offset_minutes,
                )
                break

            except Exception:
                if attempt == 0:
                    logger.warning(
                        "warmup_bars_fetch_retry",
                        end_offset_minutes=16,
                        exc_info=True,
                    )
                else:
                    logger.exception("warmup_bars_fetch_failed")

        return result

    # ------------------------------------------------------------------
    # Clock sync verification
    # ------------------------------------------------------------------

    async def _verify_clock_sync(self, api_key: str, api_secret: str) -> None:
        """Compare local system clock with Alpaca's server clock.

        Logs a warning if drift exceeds the threshold. Does not block
        startup — clock issues should be investigated but not fatal.
        """
        try:
            self._trading_client = TradingClient(
                api_key=api_key,
                secret_key=api_secret,
                paper=("paper" in self._alpaca_config.base_url),
            )

            loop = asyncio.get_running_loop()
            clock = await loop.run_in_executor(None, self._trading_client.get_clock)

            local_time = datetime.now(tz=UTC)
            broker_time = clock.timestamp
            if broker_time.tzinfo is None:
                broker_time = broker_time.replace(tzinfo=UTC)
            else:
                broker_time = broker_time.astimezone(UTC)

            drift = abs((local_time - broker_time).total_seconds())

            if drift > _MAX_CLOCK_DRIFT_SECONDS:
                logger.warning(
                    "clock_drift_detected",
                    drift_seconds=round(drift, 2),
                    local_time=local_time.isoformat(),
                    broker_time=broker_time.isoformat(),
                    threshold_seconds=_MAX_CLOCK_DRIFT_SECONDS,
                )
            else:
                logger.info(
                    "clock_sync_ok",
                    drift_seconds=round(drift, 2),
                    market_is_open=clock.is_open,
                )

        except Exception as exc:
            logger.error("clock_sync_check_failed", error=str(exc))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _resolve_credentials(self) -> tuple[str, str]:
        """Read Alpaca API key and secret from environment variables."""
        api_key = os.environ.get(self._alpaca_config.api_key_env, "")
        api_secret = os.environ.get(self._alpaca_config.api_secret_env, "")

        if not api_key or not api_secret:
            logger.warning(
                "alpaca_credentials_missing",
                key_env=self._alpaca_config.api_key_env,
                secret_env=self._alpaca_config.api_secret_env,
            )

        return api_key, api_secret

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        """Whether the handler is actively running."""
        return self._running

    @property
    def is_connected(self) -> bool:
        """Whether the WebSocket is currently connected."""
        return self._connected

    @property
    def subscribed_symbols(self) -> list[str]:
        """Currently subscribed symbols."""
        return list(self._symbols)

    @property
    def halted_symbols(self) -> set[str]:
        """Symbols currently in a trading halt."""
        return set(self._halted_symbols)

    @property
    def heartbeats(self) -> dict[str, datetime]:
        """Last data received timestamp per symbol."""
        return dict(self._heartbeats)

# Building a Production-Grade Algorithmic Trading System

## A Complete Architecture, Implementation, and Operations Guide for Private Use in US Markets

---

## Table of Contents

1. [The Mental Model: How to Think About This Problem](#1-the-mental-model)
2. [Real-World Trading Workflow (Before Automation)](#2-real-world-workflow)
3. [User Stories and Requirements](#3-user-stories)
4. [System Architecture Overview](#4-architecture-overview)
5. [Core Abstractions and Domain Model](#5-core-abstractions)
6. [Technology Stack Decision](#6-technology-stack)
7. [Component Deep Dives](#7-component-deep-dives)
8. [Risk Management: The Non-Negotiable Layer](#8-risk-management)
9. [Infrastructure and Cloud Deployment](#9-infrastructure)
10. [Mobile App and Manual Override System](#10-mobile-app)
11. [Notifications, Reporting, and Audit Trail](#11-notifications-and-reporting)
12. [Security Hardening](#12-security)
13. [Regulatory and Compliance Considerations](#13-regulatory)
14. [MVP Implementation Roadmap](#14-mvp-roadmap)
15. [Post-MVP Feature Phases](#15-post-mvp)
16. [Edge Cases and Failure Scenarios](#16-edge-cases)
17. [Testing Strategy](#17-testing)
18. [Operational Runbook](#18-operational-runbook)
19. [Cost Estimation](#19-cost-estimation)
20. [Final Checklist Before Going Live](#20-final-checklist)

---

## 1. The Mental Model: How to Think About This Problem {#1-the-mental-model}

Before writing a single line of code, you need to internalize what this system actually is. An algorithmic trading system is not a web app. It is not a CRUD application. It is a **real-time, mission-critical system that operates on your money in an environment you do not control** (the market). This has profound implications for how you design, build, test, and operate it.

### 1.1 The Three Laws of Trading System Development

**Law 1: The market is hostile.** It will gap, halt, send malformed data, go illiquid at the worst possible moment, and exhibit behavior your backtest never imagined. Your system must degrade gracefully, never catastrophically.

**Law 2: Bugs cost real money instantly.** In a web app, a bug might show the wrong image. In a trading system, a bug can drain your account in seconds. The Knight Capital incident in 2012 is the canonical example — a flawed code deployment caused 4 million unintended orders in 45 minutes, resulting in $460 million in losses. Your testing and deployment rigor must reflect this reality.

**Law 3: You are the weakest link.** The system must protect you from yourself. When the market crashes and your instinct screams "do something," the system's guardrails must hold. Conversely, when the system malfunctions, *you* must be able to intervene instantly and decisively.

### 1.2 Thinking in Event Streams, Not Request-Response

Web developers think in terms of HTTP requests and database queries. Trading system developers think in terms of **continuous event streams**. The market is constantly emitting events: price ticks, trade prints, order book updates. Your system listens to this stream, evaluates conditions, and emits its own events: orders, cancellations, position updates. Everything that happens should be modeled as an event. This is not a stylistic choice — it is a fundamental architectural decision that enables logging, replay, debugging, backtesting, and auditing.

### 1.3 The Separation of Concerns That Actually Matters

The real separation in a trading system is not Model-View-Controller. It is:

- **Data Ingestion** — getting market data into the system, normalized and validated.
- **Signal Generation** — your strategy logic that decides *what* to do.
- **Order Management** — the machinery that decides *how* to do it and tracks every order through its lifecycle.
- **Risk Management** — the layer that can veto or modify anything the signal generator wants to do.
- **Execution** — the actual communication with the broker.
- **Observation** — monitoring, reporting, alerting, and audit.

Each of these is a distinct concern with its own failure modes, its own data, and its own lifecycle. Your architecture must respect these boundaries.

---

## 2. Real-World Trading Workflow (Before Automation) {#2-real-world-workflow}

To automate something, you must first understand what you are automating in painful detail. Here is what a discretionary trader does every trading day, mapped to what the system must do:

### 2.1 Pre-Market (6:00 AM – 9:30 AM ET)

**Human Workflow:**
- Wake up, check overnight news, global markets, futures.
- Review positions from yesterday. Are there any that carried overnight?
- Check if the strategy conditions have changed (earnings releases, fed announcements, sector rotation).
- Decide which instruments to watch today. Set price alerts.
- Confirm broker account is active, buying power is correct, no margin calls.

**System Equivalent:**
- Boot sequence: authenticate with broker, verify connectivity, check account state (cash balance, buying power, existing positions, pending orders).
- Pull pre-market data: futures prices, overnight gaps on watched instruments, economic calendar for the day.
- Run pre-trade checks: is today a half-day? Are any watched instruments halted or have earnings after close? Are there ex-dividend dates to account for?
- Reconcile: does the system's internal state of positions match the broker's reported positions? This reconciliation step is **critical** — if they diverge, something is wrong and the system must alert you before trading begins.
- Log all of the above. Report readiness status.

### 2.2 Market Open and Continuous Trading (9:30 AM – 4:00 PM ET)

**Human Workflow:**
- Watch price action. Wait for specific patterns, levels, or indicator readings.
- When conditions are met, decide on position size, entry price, stop-loss, and profit target.
- Place the order. Watch for fill confirmation.
- Manage the open position: adjust stop-loss, take partial profits, watch for invalidation.
- Monitor overall portfolio: how much am I exposed? How much have I made/lost today?

**System Equivalent:**
- Subscribe to real-time market data streams for all instruments the strategy cares about.
- On each new data point (tick, bar close, etc.), run strategy evaluation: do entry conditions exist? Do exit conditions exist for open positions?
- If an entry signal fires: calculate position size (respecting risk limits), construct the order (type, price, time-in-force), pass it through the risk management layer, and if approved, send it to the broker.
- Track order state through its lifecycle: submitted → acknowledged → partially filled → filled (or rejected/cancelled).
- Continuously evaluate exit conditions for all open positions.
- Continuously evaluate portfolio-level risk: total exposure, correlation between positions, daily P&L limits.

### 2.3 Market Close and Post-Market (4:00 PM – 6:00 PM ET)

**Human Workflow:**
- Ensure all intended positions are flat (if day-trading) or properly hedged (if swing trading).
- Review the day's trades. What worked? What didn't?
- Update trading journal. Calculate P&L.
- Plan for tomorrow.

**System Equivalent:**
- End-of-day routine: square off positions if the strategy requires it. Handle any fills that arrived in the final seconds.
- Generate end-of-day report: trades executed, P&L (realized and unrealized), slippage analysis (what you intended vs. what you got), fees paid.
- Final reconciliation against the broker's end-of-day statement.
- Archive all logs, events, and state snapshots.
- Send summary notification (email, push notification, SMS).

### 2.4 The Uncomfortable Parts Nobody Talks About

**What happens when your internet goes down at 10:15 AM and you have three open positions?** The human calls their broker from their phone. The system must have redundancy: a secondary watchdog process, a cloud-based health check, and your mobile app as the last-resort override.

**What happens when the broker API returns an error you've never seen?** The human panics and calls support. The system must have a defined error handling policy for every API call, a circuit breaker pattern to stop sending orders if errors exceed a threshold, and an alert mechanism.

**What happens on a day with extreme volatility (circuit breakers, trading halts)?** The human steps away and waits. The system must detect halted securities, pause strategy evaluation for those instruments, handle the gap when trading resumes, and not send orders into the void during a halt.

---

## 3. User Stories and Requirements {#3-user-stories}

### 3.1 Core User Stories (MVP)

| ID | Story | Acceptance Criteria |
|---|---|---|
| US-01 | As a trader, I want the system to auto-start before market open and authenticate with my broker, so I don't need to manually log in every day. | System starts via scheduler at 9:00 AM ET, authenticates, and reports readiness by 9:15 AM. Failure triggers SMS alert. |
| US-02 | As a trader, I want to define my strategy as a configuration (not hard-coded), so I can adjust parameters without deploying new code. | Strategy parameters (symbols, indicators, thresholds, position sizes) are in a config file or database. Changes take effect on next restart or hot-reload. |
| US-03 | As a trader, I want the system to consume real-time market data and evaluate my strategy on every relevant data event. | System subscribes to live data for configured symbols. Strategy evaluation fires within 100ms of a new bar close or tick (depending on strategy frequency). |
| US-04 | As a trader, I want the system to place, modify, and cancel orders on my behalf based on strategy signals. | Orders are placed correctly (type, size, price, TIF). Order lifecycle is tracked. Fill/reject confirmations are logged and acted upon. |
| US-05 | As a trader, I want the system to enforce maximum position sizes, daily loss limits, and maximum number of trades, so a runaway strategy cannot destroy my account. | Risk limits are checked before every order. Breaches halt new orders and alert me. System-level kill switch exists. |
| US-06 | As a trader, I want to receive push notifications on my phone for every trade, significant P&L events, and system errors. | Notifications delivered within 30 seconds of the triggering event. Supports entry/exit fills, daily P&L threshold breaches, and system health alerts. |
| US-07 | As a trader, I want a mobile app where I can see live positions, P&L, and manually close any or all positions in an emergency. | App shows real-time data. "Close Position" and "Close All" buttons work within 2 seconds. Requires authentication (biometric or PIN). |
| US-08 | As a trader, I want end-of-day reports emailed to me with a summary of all activity. | Report includes: trades, P&L, slippage, fees, open positions, risk metrics. Delivered by 5:00 PM ET. |

### 3.2 Non-Functional Requirements

| Requirement | Target | Rationale |
|---|---|---|
| Availability | 99.9% during market hours (9:30–16:00 ET, weekdays) | Missed trades due to downtime are unrecoverable. |
| Latency (data to decision) | < 200ms for strategy evaluation | You are not doing HFT. This is generous. But it must be consistent. |
| Latency (decision to order) | < 500ms from signal to broker API call | Includes risk checks and order construction. |
| Recoverability | Resume within 5 minutes after any single-component failure | Stateless services with externalized state. |
| Data Integrity | Zero lost events; every order and fill logged | Event sourcing with write-ahead logging. |
| Auditability | Full replay of any trading day from logs | Every decision, data point, and order must be reproducible. |
| Security | Broker API keys encrypted at rest and in transit; MFA on all human access | You are protecting direct access to your brokerage account. |

---

## 4. System Architecture Overview {#4-architecture-overview}

### 4.1 High-Level Architecture

```
┌────────────────────────────────────────────────────────────────────────────┐
│                              CLOUD (AWS / GCP)                             │
│                                                                            │
│  ┌──────────────┐    ┌──────────────┐    ┌──────────────┐                  │
│  │  Market Data  │───▶│   Strategy   │───▶│    Order     │                  │
│  │   Handler     │    │   Engine     │    │   Manager    │                  │
│  └──────┬───────┘    └──────────────┘    └──────┬───────┘                  │
│         │                                       │                          │
│         │            ┌──────────────┐            │                          │
│         │            │     Risk     │◀───────────┤                          │
│         │            │   Manager    │            │                          │
│         │            └──────────────┘            │                          │
│         │                                       ▼                          │
│         │                               ┌──────────────┐                   │
│         │                               │   Execution   │                  │
│         │                               │    Gateway    │                  │
│         │                               └──────┬───────┘                  │
│         │                                      │                           │
│  ┌──────▼──────────────────────────────────────▼───────┐                   │
│  │                    Event Bus (Redis Streams)         │                   │
│  └──────┬──────────────────────────────────────┬───────┘                   │
│         │                                      │                           │
│  ┌──────▼───────┐    ┌──────────────┐   ┌──────▼───────┐                   │
│  │   Event       │    │  Scheduler   │   │  Notification │                  │
│  │   Store (DB)  │    │  (Pre/Post)  │   │  Service      │                  │
│  └──────────────┘    └──────────────┘   └──────┬───────┘                   │
│                                                │                           │
│  ┌──────────────┐    ┌──────────────┐          │                           │
│  │   Watchdog    │    │  Report Gen  │          │                           │
│  │   Process     │    │  Service     │          │                           │
│  └──────────────┘    └──────────────┘          │                           │
│                                                │                           │
│  ┌──────────────┐                              │                           │
│  │   API Server  │◀─────────────────────────────                           │
│  │  (for Mobile) │                                                         │
│  └──────────────┘                                                          │
└────────────────────────────────────────────────────────────────────────────┘
         │                        │                        │
         ▼                        ▼                        ▼
   ┌───────────┐           ┌───────────┐           ┌───────────┐
   │  Broker   │           │  Mobile   │           │   Email   │
   │   API     │           │   App     │           │   / SMS   │
   │ (Alpaca)  │           │ (Flutter) │           │           │
   └───────────┘           └───────────┘           └───────────┘
```

### 4.2 Architectural Pattern: Event-Driven with Event Sourcing

The system follows an event-driven architecture where every meaningful action — a market tick arriving, a strategy signal being generated, an order being sent, a fill being received — produces an event that is published to a central event bus. Components subscribe to the events they care about.

**Why Event-Driven?**

- **Auditability.** Every event is persisted. You can replay an entire trading day to understand exactly what happened and why.
- **Decoupling.** The strategy engine doesn't know or care how notifications work. The risk manager doesn't know or care how orders are sent. Each component listens to the events it needs and publishes the events it produces.
- **Debugging.** When something goes wrong (and it will), you can examine the exact sequence of events. "At 10:15:03.456, a tick arrived with price $152.37. At 10:15:03.478, the strategy evaluated and produced a BUY signal. At 10:15:03.501, the risk manager approved it. At 10:15:03.512, the order was sent. At 10:15:03.789, the broker rejected it with reason: 'insufficient buying power.'" This trace is invaluable.
- **Backtesting alignment.** Your backtesting engine can replay historical events through the exact same strategy code. The closer your backtest environment is to production, the more trustworthy your results.

### 4.3 Communication Patterns

Within the system, components communicate in two ways:

**Asynchronous Events (via Redis Streams or similar):** Used for the primary data flow. Market data events, trade signals, order events, fill events. This is fire-and-forget, decoupled, and logged.

**Synchronous Calls (direct function calls or gRPC):** Used only when a response is immediately required. The critical path is: Strategy produces signal → calls Risk Manager synchronously ("Can I do this?") → if approved, calls Order Manager synchronously ("Place this order"). You cannot afford to wait for an async response when the market is moving.

The key insight is: **the hot path (data → signal → risk check → order) is synchronous and fast. Everything else (logging, notifications, reporting) is asynchronous and can tolerate latency.**

---

## 5. Core Abstractions and Domain Model {#5-core-abstractions}

Getting the abstractions right at the beginning will save you months of refactoring later. Here are the fundamental domain objects:

### 5.1 Market Data Abstractions

```
Bar
  - symbol: string
  - timestamp: datetime (UTC)
  - open: Decimal
  - high: Decimal
  - low: Decimal
  - close: Decimal
  - volume: int
  - timeframe: enum (1m, 5m, 15m, 1h, 1d)

Tick (Quote)
  - symbol: string
  - timestamp: datetime (UTC)
  - bid: Decimal
  - ask: Decimal
  - bid_size: int
  - ask_size: int

Trade
  - symbol: string
  - timestamp: datetime (UTC)
  - price: Decimal
  - size: int
  - exchange: string
```

**Critical:** Use `Decimal` for all prices and monetary values. Floating-point arithmetic will introduce rounding errors that accumulate. `Decimal` with explicit precision (e.g., 4 decimal places for prices, 2 for dollar amounts) is mandatory.

### 5.2 Order Abstractions

```
Order
  - id: UUID (internal)
  - broker_id: string (assigned by broker on submission)
  - symbol: string
  - side: enum (BUY, SELL)
  - type: enum (MARKET, LIMIT, STOP, STOP_LIMIT, TRAILING_STOP)
  - quantity: Decimal
  - limit_price: Decimal? (required for LIMIT, STOP_LIMIT)
  - stop_price: Decimal? (required for STOP, STOP_LIMIT)
  - time_in_force: enum (DAY, GTC, IOC, FOK)
  - status: enum (PENDING_NEW, NEW, PARTIALLY_FILLED, FILLED, 
                   PENDING_CANCEL, CANCELLED, REJECTED, EXPIRED)
  - filled_quantity: Decimal
  - average_fill_price: Decimal
  - created_at: datetime
  - updated_at: datetime
  - strategy_id: string (which strategy generated this order)
  - parent_order_id: UUID? (for bracket/OCO orders)
  - tags: map<string, string> (for custom metadata)
```

### 5.3 Position Abstraction

```
Position
  - symbol: string
  - quantity: Decimal (positive = long, negative = short)
  - average_entry_price: Decimal
  - current_price: Decimal
  - unrealized_pnl: Decimal
  - realized_pnl: Decimal
  - opened_at: datetime
  - strategy_id: string
  - associated_orders: list<Order>
```

### 5.4 Strategy Abstraction

This is the **plugin interface** — the contract your strategy code must fulfill. Everything above and below this interface is infrastructure. The strategy is the only part you should need to change frequently.

```
interface Strategy:
  name: string
  config: StrategyConfig
  
  on_bar(symbol, bar) → list<Signal>
  on_tick(symbol, tick) → list<Signal>
  on_fill(order, fill) → list<Signal>
  on_start(context) → void
  on_stop(context) → void

Signal
  - type: enum (ENTRY_LONG, ENTRY_SHORT, EXIT, SCALE_IN, SCALE_OUT)
  - symbol: string
  - suggested_quantity: Decimal
  - suggested_price: Decimal?
  - stop_loss: Decimal?
  - take_profit: Decimal?
  - reason: string (human-readable explanation)
  - urgency: enum (NORMAL, HIGH)
  - metadata: map<string, any>
```

**Why this abstraction matters:** Your strategy should be a pure function of market data and current state. It should not know about brokers, APIs, databases, or notifications. It receives data, returns signals. That's it. This makes it trivially testable, backtestable, and replaceable.

### 5.5 Risk Envelope

```
RiskEnvelope
  - max_position_size_per_symbol: Decimal
  - max_portfolio_exposure: Decimal (as % of account)
  - max_loss_per_trade: Decimal
  - max_daily_loss: Decimal
  - max_trades_per_day: int
  - max_open_positions: int
  - forbidden_symbols: list<string>
  - allowed_order_types: list<OrderType>
  - max_order_value: Decimal
  - trading_hours_only: bool
```

The risk envelope is the set of hard constraints that the risk manager enforces. **These are not parameters you tune for profit. They are circuit breakers that prevent catastrophe.** They should be conservative, rarely changed, and changed only with deliberate thought.

---

## 6. Technology Stack Decision {#6-technology-stack}

### 6.1 The Guiding Principle

You are a single developer building for private use. Your stack must optimize for: **reliability**, **simplicity**, **debuggability**, and **ecosystem maturity**. You are not optimizing for microsecond latency, horizontal scale, or team collaboration. Every technology choice should make your life simpler, not more impressive on a resume.

### 6.2 Recommended Stack

| Layer | Technology | Rationale |
|---|---|---|
| **Primary Language** | **Python 3.12+** | Dominant in quant finance. Every broker SDK, data library, and backtesting framework has first-class Python support. Asyncio handles concurrent I/O elegantly. You can prototype and iterate faster than in any compiled language. The performance ceiling is far above what you need for non-HFT trading. |
| **Broker API** | **Alpaca Markets** (primary) | API-first design, commission-free stock/ETF trading, excellent Python SDK, free paper trading environment identical to live, WebSocket streaming for both data and order updates, REST for order submission. FINRA/SIPC regulated. Ideal for the developer building their own system. |
| **Broker API** | **Interactive Brokers** (secondary/fallback) | If you need options, futures, global markets, or simply want a backup broker. More complex API (TWS or Client Portal), more asset classes, more established but steeper learning curve. |
| **Market Data** | **Alpaca Data API** (included free with account for real-time) | Real-time and historical bars, quotes, trades via WebSocket and REST. If you need deeper historical data or more advanced data: **Polygon.io** ($199/month for real-time) or **Twelve Data** (good free tier for development). |
| **Event Bus** | **Redis Streams** | In-memory, fast, persistent, supports consumer groups. Perfect for inter-process event communication. Much simpler than Kafka for a single-user system. Redis also gives you caching and pub/sub for free. |
| **Primary Database** | **PostgreSQL** | For persisting events, orders, fills, positions, daily snapshots, configuration. Rock-solid, great with time-series queries (with TimescaleDB extension for market data if needed). |
| **Time-Series Data** | **TimescaleDB** (PostgreSQL extension) or **QuestDB** | For storing and querying historical market data (bars, ticks). If your data volume is moderate (daily bars, 1-min bars for a few hundred symbols), PostgreSQL alone is fine. If you start storing tick data, a dedicated time-series solution helps. |
| **Task Scheduler** | **APScheduler** (in-process) or **systemd timers** | For pre-market boot, post-market shutdown, scheduled reconciliation. Keep it simple. No need for Airflow or Celery for a single-user system. |
| **Web Framework (API for Mobile)** | **FastAPI** | High-performance async Python web framework. Automatic OpenAPI docs. WebSocket support for real-time data to the mobile app. Type-safe with Pydantic. |
| **Mobile App** | **Flutter** (cross-platform) or **React Native** | One codebase for iOS and Android. Connects to your FastAPI backend. Receives push notifications via Firebase Cloud Messaging (FCM). |
| **Push Notifications** | **Firebase Cloud Messaging (FCM)** | Industry standard. Free tier is more than sufficient. Works on iOS and Android. |
| **Email / SMS Alerts** | **SendGrid** (email) + **Twilio** (SMS) | Reliable, cheap, well-documented. SMS is the last-resort notification when everything else fails. |
| **Infrastructure** | **AWS** (EC2 + RDS + ElastiCache) or **GCP** (Compute Engine + Cloud SQL) | A single small VM (e.g., AWS t3.medium or c5.large) is sufficient for the core trading engine. Managed PostgreSQL (RDS) and managed Redis (ElastiCache) reduce operational burden. |
| **Containerization** | **Docker + Docker Compose** | Containerize each service. Docker Compose for local development and single-server deployment. Kubernetes is overkill for a private system — don't go there unless you have a specific reason. |
| **Monitoring** | **Prometheus + Grafana** | Prometheus for metrics collection (latency, order counts, error rates, P&L). Grafana for dashboards. Both are free, mature, and containerized trivially. |
| **Logging** | **Structured JSON logging → file + Loki** | Log every event as structured JSON. Ship to Grafana Loki for querying. Or simply log to files and use `jq` to query — this works surprisingly well for a single-server system. |
| **Secrets Management** | **AWS Secrets Manager** or **HashiCorp Vault** | Never put API keys in config files or environment variables on disk. Use a proper secrets manager. For the MVP, AWS Secrets Manager is simpler and fully managed. |
| **Version Control** | **Git (private repo on GitHub)** | Obviously. But also: tag every deployment. You must be able to identify exactly which code version was running when a trade was made. |
| **Backtesting** | **Custom (reusing production code)** or **Backtrader / Zipline** | The gold standard is reusing your actual strategy code with a simulated execution engine. If you want something faster to start, Backtrader is the most popular Python backtesting framework. But be aware that "backtest in one framework, trade in another" introduces dangerous discrepancies. |

### 6.3 What I Deliberately Excluded and Why

**Kafka:** Massively over-engineered for a single-user system. Redis Streams gives you persistent, ordered event streams with consumer groups, which is everything you need. Kafka introduces operational complexity (Zookeeper, broker management, partition management) that provides zero benefit at your scale.

**Kubernetes:** Same reasoning. Docker Compose on a single well-provisioned VM is the right abstraction. If your single VM dies, you have bigger problems than container orchestration — you need your watchdog and mobile app to flatten positions.

**Rust / C++ / Java:** Unless your strategy requires sub-millisecond execution (HFT), Python's performance is fine. Network latency to Alpaca's servers (~5-20ms) will dominate your total latency budget. Optimizing code execution time from 10ms to 0.1ms when your network hop is 15ms is a waste of your development time.

**NoSQL databases (MongoDB, DynamoDB):** Your data is highly relational (orders have fills, fills affect positions, positions belong to strategies). PostgreSQL handles this naturally. NoSQL adds complexity for this domain with no benefit.

---

## 7. Component Deep Dives {#7-component-deep-dives}

### 7.1 Market Data Handler

**Responsibility:** Connect to data sources, normalize incoming data, validate it, and publish it to the event bus.

**Design Decisions:**

The handler connects to Alpaca's WebSocket stream for real-time data. It maintains a subscription to all symbols the strategy engine needs. When a bar closes or a quote updates, it normalizes the data into your internal `Bar` or `Tick` format and publishes it as an event.

**Failure Modes to Handle:**

- **WebSocket disconnection.** Implement exponential backoff reconnection. After reconnecting, check if you missed any bars by querying the REST API for the gap period. Publish synthetic "gap" events so the strategy engine knows data continuity was broken.
- **Stale data.** If you haven't received data for a symbol in N seconds during market hours, something is wrong. Publish a `DataStale` event. The strategy engine should halt evaluation for that symbol.
- **Malformed data.** Validate every incoming message. Reject and log anything with missing fields, negative prices, or timestamps in the future.
- **Exchange halts.** When a symbol is halted, Alpaca sends a halt notification. Your handler must propagate this so the strategy engine stops trying to trade that symbol.

**Key Implementation Details:**

```python
# Pseudocode for the data handler's main loop
async def run(self):
    while self.running:
        try:
            async with self.create_websocket_connection() as ws:
                await self.subscribe(ws, self.symbols)
                async for message in ws:
                    event = self.normalize(message)
                    if self.validate(event):
                        await self.event_bus.publish(event)
                        self.update_heartbeat(event.symbol)
                    else:
                        self.logger.warning(f"Invalid data: {message}")
        except ConnectionError:
            self.logger.error("WebSocket disconnected, reconnecting...")
            await self.publish_event(DataDisconnected())
            await asyncio.sleep(self.backoff.next())
```

### 7.2 Strategy Engine

**Responsibility:** Consume market data events, evaluate strategy logic, produce trading signals.

**Design Decisions:**

The strategy engine is a **plugin host**. It loads one or more `Strategy` implementations from configuration and routes market data events to them. Each strategy implementation is a self-contained module that receives data and returns signals. The engine itself knows nothing about the strategy logic.

**The Strategy Lifecycle:**

1. **Initialization.** On startup, the engine calls `strategy.on_start(context)`, providing the strategy with its configuration, historical data for warmup (e.g., the last 200 bars to initialize moving averages), and current portfolio state.
2. **Data Processing.** On each new bar or tick, the engine calls `strategy.on_bar()` or `strategy.on_tick()`. The strategy evaluates its logic and returns zero or more `Signal` objects.
3. **Fill Processing.** When an order is filled, the engine calls `strategy.on_fill()` so the strategy can update its internal state (e.g., it now has a position and should switch to exit-monitoring mode).
4. **Shutdown.** On market close or system shutdown, the engine calls `strategy.on_stop()`.

**State Management:**

Your strategy will have internal state — indicator values, current regime assessment, partial position tracking. This state must be:
- Serializable, so it can be saved and restored if the process restarts.
- Isolated per strategy instance, so multiple strategies don't interfere.
- Logged on every change, so you can reconstruct exactly what the strategy "thought" at any point in time.

### 7.3 Risk Manager

**Responsibility:** Validate every proposed trade against risk rules before it reaches the broker. This is the last line of defense.

**Design Decisions:**

The risk manager is called **synchronously** by the order manager before any order is submitted. It receives the proposed order and the current portfolio state, and returns either an approval or a rejection with a reason.

**Risk Checks (in order of evaluation):**

1. **Time check.** Is the market open? Are we within our configured trading window? (Some strategies should not trade in the first or last 5 minutes.)
2. **Symbol check.** Is this symbol on our allowed list? Is it currently halted?
3. **Order sanity check.** Is the quantity positive and reasonable? Is the limit price within some percentage of the current market price? (A limit buy at $1 for a $150 stock is probably a bug.)
4. **Position limit check.** Would this order cause us to exceed our maximum position size for this symbol?
5. **Portfolio exposure check.** Would this order cause our total portfolio exposure to exceed our maximum?
6. **Daily loss check.** Have we already lost more than our maximum daily loss? If so, no new entries are allowed.
7. **Trade count check.** Have we exceeded our maximum number of trades for the day?
8. **Buying power check.** Do we have sufficient cash or margin to fund this order?
9. **Maximum order value check.** Is the dollar value of this order within our configured maximum?
10. **Duplicate order check.** Have we already sent an identical order in the last N seconds? (Prevents accidental double-sends.)

**The Kill Switch:**

The risk manager must expose a **kill switch** that, when activated: immediately cancels all open orders, closes all positions with market orders, disables all new order submission, and sends an emergency alert. This must be triggerable from the mobile app, from the system's own monitoring (automatic), and from a direct API call.

### 7.4 Order Manager

**Responsibility:** Translate trading signals into orders, manage order lifecycle, handle partial fills, bracket orders, and order modifications.

**Design Decisions:**

The order manager is the stateful core of the system. It maintains the truth of what orders exist, what their status is, and what positions the system believes it holds.

**Order Lifecycle Management:**

```
Signal received from Strategy Engine
    │
    ▼
Construct Order object (type, size, price, TIF)
    │
    ▼
Submit to Risk Manager ──────▶ REJECTED ──▶ Log + Alert
    │ APPROVED
    ▼
Send to Execution Gateway ──▶ REJECTED by broker ──▶ Log + Alert
    │ ACCEPTED
    ▼
Order is OPEN (tracked in Order Book)
    │
    ├── Partial Fill ──▶ Update filled_qty, check if complete
    ├── Full Fill ──▶ Update Position, notify Strategy
    ├── Cancelled ──▶ Clean up, notify Strategy
    └── Expired ──▶ Clean up, notify Strategy
```

**Bracket Orders:**

For most strategies, when you enter a position, you immediately want a stop-loss and a take-profit order. The order manager should support a `BracketOrder` concept: enter + stop-loss + take-profit. When the entry fills, the stop and target are submitted. When either the stop or target fills, the other is cancelled (One-Cancels-Other / OCO). Alpaca supports bracket orders natively via their API, which simplifies this.

### 7.5 Execution Gateway

**Responsibility:** Communicate with the broker API. Translate internal order representations into broker-specific API calls. Handle broker-specific quirks.

**Design Decisions:**

The execution gateway is the **only component that talks to the broker**. Every other component uses internal abstractions. This means if you switch brokers (e.g., from Alpaca to Interactive Brokers), you only rewrite this one component.

**The Adapter Pattern:**

```python
class BrokerAdapter(ABC):
    async def connect(self) -> bool
    async def disconnect(self) -> None
    async def get_account(self) -> AccountInfo
    async def get_positions(self) -> list[Position]
    async def submit_order(self, order: Order) -> BrokerOrderResult
    async def cancel_order(self, broker_order_id: str) -> bool
    async def get_order_status(self, broker_order_id: str) -> OrderStatus
    async def subscribe_order_updates(self, callback) -> None
    async def subscribe_trade_updates(self, callback) -> None

class AlpacaAdapter(BrokerAdapter):
    # Implementation using alpaca-py SDK
    ...

class IBKRAdapter(BrokerAdapter):
    # Implementation using ib_insync
    ...
```

**Rate Limiting:** Broker APIs have rate limits. Alpaca allows 200 requests per minute for orders. Your execution gateway must track and respect this. If you're approaching the limit, queue orders and log a warning.

### 7.6 Event Store

**Responsibility:** Persist every event for audit, replay, debugging, and reporting.

**Design Decisions:**

Every event published to the event bus is also written to PostgreSQL. The schema looks like:

```sql
CREATE TABLE events (
    id            BIGSERIAL PRIMARY KEY,
    event_type    VARCHAR(100) NOT NULL,
    timestamp     TIMESTAMPTZ NOT NULL,
    source        VARCHAR(50) NOT NULL,
    payload       JSONB NOT NULL,
    strategy_id   VARCHAR(50),
    symbol        VARCHAR(20),
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_events_type_time ON events (event_type, timestamp);
CREATE INDEX idx_events_symbol_time ON events (symbol, timestamp);
CREATE INDEX idx_events_strategy ON events (strategy_id, timestamp);
```

This table will grow. For a moderately active system trading 5–10 symbols with 1-minute bars, expect roughly 10,000–50,000 events per day. At this rate, a single PostgreSQL instance will handle years of data without issue. Partition by month if you want to make archival easier.

---

## 8. Risk Management: The Non-Negotiable Layer {#8-risk-management}

This section deserves its own deep dive because risk management is what separates a trading system from a money-burning machine.

### 8.1 Layers of Defense

Think of risk management as concentric circles:

**Layer 1: Strategy-Level Risk.** Built into your strategy logic. Stop-losses, position sizing based on ATR (Average True Range), maximum holding period. This is the most granular level.

**Layer 2: System-Level Risk.** The risk manager component described above. Enforces portfolio-level limits regardless of what any individual strategy wants to do. This protects against strategy bugs.

**Layer 3: Broker-Level Risk.** Your broker (Alpaca) has its own risk checks — they won't let you exceed your buying power or sell shares you don't have (in a cash account). This is the backstop, but you should never rely on it as your primary defense.

**Layer 4: Infrastructure-Level Risk.** The watchdog process, the kill switch, the mobile override. This protects against the system itself being broken.

### 8.2 Position Sizing

Never let your strategy decide position size in isolation. Use a position sizing framework:

**Fixed Fractional Method:** Risk a fixed percentage of your account on each trade. If your account is $100,000 and you risk 1% per trade, your maximum loss per trade is $1,000. If your stop-loss is $5 below entry, your position size is 200 shares.

Formula: `position_size = (account_value × risk_percentage) / (entry_price - stop_loss_price)`

**Volatility-Based Sizing:** Adjust position size based on the instrument's volatility. Use ATR (Average True Range). If ATR is high, reduce size. If ATR is low, you can increase size. This keeps your *risk* constant even though your *position size* varies.

Formula: `position_size = (account_value × risk_percentage) / (N × ATR)` where N is typically 2-3.

### 8.3 Daily Loss Limits and Circuit Breakers

**Daily Loss Limit:** If the system's realized + unrealized P&L for the day crosses a threshold (e.g., -2% of account value), all new entries are blocked. This prevents a bad day from becoming a catastrophic day. The system continues to manage existing positions (trailing stops, take-profits) but cannot enter new ones.

**Emergency Circuit Breaker:** If the loss exceeds a more severe threshold (e.g., -5% of account value), the kill switch activates automatically: cancel all orders, close all positions, shut down for the day. This is your "the house is on fire, get out" mechanism. Market-wide circuit breakers on exchanges halt trading at 7% (Level 1), 13% (Level 2), and 20% (Level 3) declines in the S&P 500. Your personal circuit breaker should trigger well before these levels.

### 8.4 The Reconciliation Process

Every hour during market hours and once at end-of-day, the system must reconcile its internal position state with the broker's reported positions. Discrepancies indicate one of: a missed fill event (your WebSocket dropped a message), a manual trade made outside the system (someone logged into the broker's web UI), or a bug in position tracking. Any discrepancy must alert you immediately and, depending on your configuration, may trigger the kill switch.

---

## 9. Infrastructure and Cloud Deployment {#9-infrastructure}

### 9.1 Architecture on AWS (Recommended)

```
┌───────────────────────────────────────────────┐
│                     VPC                        │
│                                                │
│  ┌────────────────────────────────────────┐    │
│  │         Private Subnet                 │    │
│  │                                        │    │
│  │  ┌──────────┐     ┌──────────┐         │    │
│  │  │  EC2     │     │  RDS     │         │    │
│  │  │  Trading │────▶│  Postgres│         │    │
│  │  │  Engine  │     │  (Multi- │         │    │
│  │  │  (c5.lg) │     │   AZ)   │         │    │
│  │  └─────┬────┘     └──────────┘         │    │
│  │        │                               │    │
│  │        │          ┌──────────┐         │    │
│  │        └─────────▶│ElastiCache│        │    │
│  │                   │  Redis   │         │    │
│  │                   └──────────┘         │    │
│  └────────────────────────────────────────┘    │
│                                                │
│  ┌────────────────────────────────────────┐    │
│  │         Public Subnet                  │    │
│  │                                        │    │
│  │  ┌──────────┐     ┌──────────┐         │    │
│  │  │  ALB     │     │  NAT     │         │    │
│  │  │ (API for │     │ Gateway  │         │    │
│  │  │  mobile) │     │ (outbound│         │    │
│  │  └──────────┘     │  access) │         │    │
│  │                   └──────────┘         │    │
│  └────────────────────────────────────────┘    │
│                                                │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐     │
│  │CloudWatch│  │  Secrets │  │  S3      │     │
│  │ (alerts) │  │ Manager  │  │ (backups │     │
│  │          │  │ (API keys│  │  & logs) │     │
│  └──────────┘  └──────────┘  └──────────┘     │
└───────────────────────────────────────────────┘
```

### 9.2 Compute Sizing

For a non-HFT system trading 5–20 symbols on 1-minute or 5-minute bars, a `c5.large` (2 vCPU, 4 GB RAM) is more than sufficient. Your bottleneck is network I/O to the broker, not CPU or memory. You could even start with a `t3.medium` (2 vCPU, 4 GB RAM, burstable) for the MVP and upgrade if needed.

**Instance Selection Factors:**
- Use compute-optimized (c5) over general-purpose (t3) for production to avoid CPU throttling on burstable instances during volatile market periods.
- Choose a region close to your broker's servers. Alpaca's infrastructure is in AWS us-east-1 (Virginia). Deploy there to minimize network latency.
- Use a Dedicated Host or Reserved Instance for cost savings over time (up to 40-60% savings over on-demand).

### 9.3 High Availability Considerations

**What you need:** Managed services (RDS Multi-AZ, ElastiCache Multi-AZ) automatically failover if the primary node dies. Your trading engine on EC2 is the single point of failure.

**How to handle EC2 failure:**

You do not need a hot standby trading engine (that introduces dangerous split-brain problems where two instances trade simultaneously). Instead:

1. **Watchdog via AWS Lambda or a separate lightweight EC2.** A Lambda function runs every minute during market hours, pings your trading engine's health endpoint. If it doesn't respond for 3 consecutive minutes, it: sends you an emergency alert (SMS + push notification), optionally triggers the Alpaca API directly to cancel all orders and close all positions (the watchdog has its own copy of the API key, stored in Secrets Manager), and optionally triggers an auto-restart of the EC2 instance.
2. **Your mobile app is the ultimate fallback.** If the cloud system is completely down, you open the app, hit "Close All," and it calls Alpaca's API directly.

### 9.4 Deployment Strategy

**Blue-Green Deployment is dangerous for trading systems** because you cannot have two instances placing orders simultaneously. Instead:

1. Deploy the new version alongside the old one but in **paper trading mode**.
2. Run both for a full trading day. Compare their signals and orders.
3. If the new version behaves identically (or better), stop the old one and switch the new one to live.
4. Tag the Git commit. Record exactly which version went live and when.

**Automated Deployment Pipeline:**

```
Git push to main
    │
    ▼
CI (GitHub Actions): Run unit tests, integration tests, lint
    │
    ▼
Build Docker images, push to ECR
    │
    ▼
Deploy to PAPER TRADING environment automatically
    │
    ▼
Manual approval gate (you review paper trading results)
    │
    ▼
Deploy to LIVE environment (during non-market hours only)
```

**Critical Rule: Never deploy to production during market hours.** Deployments happen on evenings or weekends. The Knight Capital disaster was triggered by a flawed production deployment during market hours.

---

## 10. Mobile App and Manual Override System {#10-mobile-app}

### 10.1 Purpose

The mobile app serves two functions: **monitoring** (knowing what the system is doing) and **intervention** (stopping it or taking over when necessary).

### 10.2 Required Screens

**Dashboard:**
- Account value, buying power, daily P&L (real-time)
- System status: GREEN (running normally), YELLOW (degraded — e.g., data delay), RED (error — e.g., connectivity lost)
- Number of open positions, total exposure

**Positions:**
- List of all open positions with entry price, current price, unrealized P&L
- Tap a position → detail view with associated orders, entry time, strategy name
- "Close Position" button per position
- "Close All Positions" prominent red button at the top

**Orders:**
- Active orders with status
- Ability to cancel individual orders or cancel all

**Trade Log:**
- Today's completed trades with fill details
- Historical trades (searchable by date, symbol, strategy)

**Kill Switch:**
- A dedicated, prominently placed button that triggers the full kill switch: cancel all orders, close all positions, disable trading
- Requires confirmation (PIN or biometric) before activation
- Once activated, system enters "safe mode" — it continues monitoring but will not trade until you explicitly re-enable it

**Settings:**
- View current risk parameters (read-only from mobile for safety)
- Re-enable trading after a kill switch activation
- Notification preferences

### 10.3 Push Notification Design

| Event | Priority | Channel |
|---|---|---|
| Order filled | Normal | Push notification |
| Position closed (P&L > threshold) | Normal | Push + in-app |
| Daily loss limit approaching (-1.5%) | High | Push + SMS |
| Daily loss limit hit (-2%) | Critical | Push + SMS + email |
| Kill switch activated (auto) | Critical | Push + SMS + phone call (via Twilio) |
| System error / connectivity lost | Critical | Push + SMS |
| System recovered | Normal | Push |
| End-of-day report ready | Low | Email |

### 10.4 Offline Fallback

What if your mobile app can't reach your server (server is down, your phone has spotty connectivity)?

The mobile app should also have the ability to call Alpaca's API directly (not through your server). Store a separate read-only API key pair in the app's secure storage (Keychain on iOS, Keystore on Android) that can: query positions and orders directly from Alpaca, submit market-close orders for any open position, and cancel all open orders.

This is your absolute last resort. It bypasses your entire system and talks to the broker directly. The trade-off is that your system won't know about these manual interventions until it reconciles.

---

## 11. Notifications, Reporting, and Audit Trail {#11-notifications-and-reporting}

### 11.1 Notification Service

A dedicated service that subscribes to events on the event bus and routes them to the appropriate notification channel based on the event type and priority.

**Implementation:**

```python
class NotificationRouter:
    async def handle_event(self, event):
        rules = self.get_rules_for_event(event.type)
        for rule in rules:
            if rule.condition(event):
                for channel in rule.channels:
                    await channel.send(
                        self.format_message(event, channel.format)
                    )

# Example rule:
# IF event is FILL and abs(pnl) > $500 THEN push + sms
# IF event is SYSTEM_ERROR THEN push + sms + email
```

**Rate Limiting:** If the strategy is active and filling many orders, you don't want 50 push notifications per minute. Batch fills into a summary if more than N occur within a window. Critical alerts (kill switch, system error) are never batched.

### 11.2 End-of-Day Report

A structured report generated after market close containing:

**Executive Summary:** Total P&L (realized + unrealized change), number of trades, win rate, average win/loss, largest win, largest loss, net exposure at close.

**Trade Detail:** Each trade with entry time, exit time, symbol, side, quantity, entry price, exit price, P&L, slippage (intended price vs actual fill price), fees.

**Risk Metrics:** Maximum intraday drawdown, maximum exposure during the day, number of times any risk limit was approached (even if not breached).

**System Health:** Uptime percentage, data gaps (if any), order rejections, error count.

Format: HTML email (for readability) and CSV attachment (for analysis).

### 11.3 Audit Trail

Every decision the system makes must be traceable. If a regulator (or you, trying to understand a bad trade) asks "why did you buy 500 shares of AAPL at 10:32 AM?", you must be able to produce:

1. The market data that was active at that moment.
2. The strategy's evaluation result (which conditions were met, what indicators read).
3. The risk manager's approval (all checks passed, with specific values).
4. The order submitted to the broker (exact parameters).
5. The broker's acknowledgment and fill.

This is achieved by logging structured events at every step, with correlation IDs that link them together. Every signal carries a unique `signal_id`. The order created from that signal carries the same `signal_id`. The fill carries the `order_id` which links back to the `signal_id`.

---

## 12. Security Hardening {#12-security}

### 12.1 Threat Model

You are protecting: **direct API access to your brokerage account** (someone who compromises your API keys can drain your account), **your strategy's intellectual property** (your trading logic), and **system availability** (an attacker could cause your system to stop trading at a critical moment).

### 12.2 Security Requirements

**API Key Management:**
- Broker API keys are stored in AWS Secrets Manager (or Vault). Never in code, config files, environment variables on disk, or Docker images.
- Use separate API key pairs: one for the trading engine (full permissions), one for the mobile app (limited to read + close positions), one for the watchdog (limited to read + emergency close).
- Rotate keys quarterly. The system should handle key rotation without downtime.

**Network Security:**
- The trading engine runs in a private subnet. It has no public IP.
- Outbound access (to broker API, data providers) goes through a NAT Gateway.
- The only inbound access is through the Application Load Balancer for the mobile app's API, which requires authentication.
- Security groups restrict traffic to only necessary ports and IPs.

**Authentication and Authorization:**
- Mobile app → API: JWT tokens with short expiry (15 minutes) + refresh tokens. Biometric authentication on the device.
- Kill switch action requires MFA (Time-based One-Time Password from an authenticator app, verified server-side).
- All API endpoints are authenticated. No anonymous access.

**Encryption:**
- All communication is TLS 1.3 (broker API, mobile app API, database connections).
- Database encryption at rest (RDS default).
- S3 bucket encryption for log archives.
- Redis in-transit encryption (ElastiCache supports this).

**Code Security:**
- Private Git repository. 2FA on your GitHub account.
- No hardcoded secrets. Use `.gitignore` aggressively.
- Dependency scanning (Dependabot or Snyk) for known vulnerabilities in Python packages.

**Access Control:**
- Only you have SSH access to the EC2 instance (key-based, no password auth).
- AWS IAM: principle of least privilege. The EC2 instance's IAM role has permissions only for what it needs (Secrets Manager read, S3 write for logs, CloudWatch write for metrics).

### 12.3 Incident Response

If you suspect a security breach (unauthorized orders, unexpected API key usage, unusual login), the response is:

1. Activate kill switch from mobile app or Alpaca's web dashboard directly.
2. Revoke all API keys from Alpaca's dashboard.
3. Take the EC2 instance offline (stop, don't terminate — preserve for forensics).
4. Review CloudTrail logs and trading logs.
5. Generate new API keys and redeploy only after the breach is understood.

---

## 13. Regulatory and Compliance Considerations {#13-regulatory}

### 13.1 Are You a Retail Trader or Something More?

If you are trading your own money in your own personal brokerage account, you are a retail trader. You do not need to register with the SEC or FINRA as a broker-dealer. You are not subject to the same compliance requirements as institutional algo traders.

However, there are still rules you must follow:

### 13.2 Rules That Apply to You

**Pattern Day Trader (PDT) Rule:** If you have a margin account with less than $25,000 and execute 4 or more day trades within 5 business days, your account will be flagged and restricted. Your system must track day trades and enforce the PDT limit if your account is below the threshold. Alternatively, maintain $25,000+ in the account at all times. If using Alpaca with a cash account (not margin), the PDT rule does not apply, but you are subject to the T+1 settlement rule (funds from a sale are available the next business day).

**Wash Sale Rule (IRS):** If you sell a security at a loss and buy a substantially identical security within 30 days before or after the sale, the loss is disallowed for tax purposes. Your system should track this for tax reporting, but it does not prevent you from making the trade. Your reporting module should flag wash sales for your accountant.

**Market Manipulation:** Even as a retail trader, you are subject to rules against market manipulation (spoofing, layering, wash trading). Your strategy must not: place orders you intend to cancel before execution (spoofing), place orders on both sides of the market to create artificial activity (wash trading), or coordinate with others to move prices. If your strategy is a legitimate directional or mean-reversion strategy, you are very unlikely to run afoul of these rules. But be aware of them.

### 13.3 Tax Implications

Algorithmic trading can generate many short-term trades, all taxed as short-term capital gains (ordinary income rates). Consider:

- **Mark-to-Market Election (IRS Section 475(f)):** If you qualify as a "trader" (not an "investor"), you can elect to mark all positions to market at year-end. This converts all gains/losses to ordinary income/loss and eliminates the wash sale problem. Consult a tax professional before making this election — it has significant implications and is irrevocable for the year.
- **Record Keeping:** Your system's trade log and event store serve as your trade records. Export them in a format your accountant can use (CSV with: date, symbol, action, quantity, price, fees, proceeds, cost basis).

### 13.4 Broker Terms of Service

Read Alpaca's Terms of Service and Acceptable Use Policy carefully. Key things to look for: rate limits on API calls (Alpaca allows 200 order-related requests per minute), restrictions on types of trading (they may restrict certain penny stocks or options strategies), data redistribution rules (you cannot resell their market data), and any clauses about automated trading specifically.

---

## 14. MVP Implementation Roadmap {#14-mvp-roadmap}

### Phase 0: Foundation (Week 1–2)

**Goal:** Project setup, infrastructure, and the ability to receive market data.

- Set up Git repository with proper `.gitignore` and branch strategy.
- Create Docker Compose file with services: trading-engine, postgres, redis.
- Implement configuration management (YAML config files, environment-specific overrides).
- Implement structured logging (JSON format, log levels, correlation IDs).
- Implement the Market Data Handler: connect to Alpaca WebSocket, receive and normalize bar data, publish to Redis Streams.
- Write unit tests for data normalization and validation.
- Set up a paper trading account with Alpaca.

**Deliverable:** A running system that connects to Alpaca, receives live market data, and logs it.

### Phase 1: Strategy Engine and Signal Generation (Week 3–4)

**Goal:** Your strategy runs on live data and produces signals (but does not trade).

- Define the Strategy interface (abstract base class).
- Implement the Strategy Engine (plugin host, data routing, state management).
- Implement your first strategy as a plugin.
- Implement the Event Store (persist all events to PostgreSQL).
- Write tests: unit tests for strategy logic with synthetic data, integration tests with recorded market data.

**Deliverable:** The system produces signals in real-time based on your strategy, logged to the database. You can query signals and verify they align with what you'd expect.

### Phase 2: Order Management and Paper Trading (Week 5–7)

**Goal:** The system trades in Alpaca's paper trading environment.

- Implement the Order Manager (order lifecycle, bracket orders, position tracking).
- Implement the Risk Manager (all 10 risk checks from Section 8).
- Implement the Execution Gateway (Alpaca adapter, order submission, fill processing).
- Implement position reconciliation (compare internal state with broker state).
- Wire everything together: data → strategy → signal → risk check → order → fill → position update.
- Implement the kill switch (cancel all, close all, disable trading).
- Run the complete system on paper trading for at least 2 full weeks.
- Compare paper trading results with backtest expectations.

**Deliverable:** A fully functioning trading system in paper mode. You have confidence that signals lead to correct orders, fills are tracked, positions are accurate, and risk limits are enforced.

### Phase 3: Notifications and Basic Monitoring (Week 8–9)

**Goal:** You know what the system is doing at all times.

- Implement the Notification Service (push notifications via FCM, email via SendGrid, SMS via Twilio for critical alerts).
- Set up Prometheus metrics: order count, fill count, P&L, latency histograms, error counts.
- Set up Grafana dashboard with key metrics.
- Implement the End-of-Day report (email with HTML summary + CSV).
- Implement CloudWatch alarms for EC2 health, disk space, memory usage.

**Deliverable:** You receive real-time notifications of trades, a daily report, and can see system metrics on a dashboard.

### Phase 4: Mobile App (Minimal) (Week 10–12)

**Goal:** Monitor and intervene from your phone.

- Implement the FastAPI backend (authenticated endpoints for: account overview, positions, orders, kill switch).
- Build the Flutter mobile app with: Dashboard screen, Positions screen with close button, Kill Switch screen with MFA confirmation.
- Integrate FCM for push notifications.
- Deploy the API behind an ALB with TLS.

**Deliverable:** You can see your positions and P&L on your phone and close positions or activate the kill switch remotely.

### Phase 5: Production Deployment (Week 13–14)

**Goal:** Go live with real money, cautiously.

- Deploy to AWS (EC2, RDS, ElastiCache, ALB).
- Set up AWS Secrets Manager with Alpaca live API keys.
- Implement the Watchdog (Lambda function or separate EC2 instance).
- Implement the direct-to-Alpaca fallback in the mobile app.
- Start with very small position sizes (1/10th of your intended size). Run for 1 week.
- Verify: fills match expectations, P&L tracking is accurate, notifications work, reconciliation passes.
- Gradually increase position sizes over the next 2–4 weeks.

**Deliverable:** A live trading system running on real money with full monitoring, alerting, and intervention capability.

---

## 15. Post-MVP Feature Phases {#15-post-mvp}

### Phase 6: Backtesting Framework (Month 4)

Build a backtesting engine that reuses your production strategy code. Feed historical data through the same strategy interface. Simulate order fills with configurable slippage and fee models. Compare backtest results with live results to detect strategy drift.

### Phase 7: Multi-Strategy Support (Month 5)

Run multiple strategies simultaneously with portfolio-level risk management. Implement strategy-level P&L tracking and allocation. Allow enabling/disabling strategies independently.

### Phase 8: Advanced Order Types (Month 6)

Implement TWAP (Time-Weighted Average Price) and VWAP execution for larger orders. Implement iceberg orders (split large orders into smaller chunks). Implement smart order routing logic.

### Phase 9: Machine Learning Integration (Month 7+)

Add feature engineering pipelines fed by market data. Implement model training and evaluation infrastructure. Use ML models as inputs to your strategy (e.g., regime detection, volatility forecasting), not as the strategy itself (start simple).

### Phase 10: Web Dashboard (Month 8+)

Build a full web-based dashboard with historical analytics, strategy comparison, risk attribution, and system configuration. This is a nice-to-have, not a need-to-have. Your mobile app and email reports cover the essentials.

---

## 16. Edge Cases and Failure Scenarios {#16-edge-cases}

This is the section that separates a toy from a production system. Each of these scenarios has caused real losses for real traders.

### 16.1 Market-Related Edge Cases

| Scenario | Impact | Mitigation |
|---|---|---|
| **Trading halt on a symbol you hold** | Orders rejected, can't exit. Price may gap significantly on resume. | Detect halts via data feed. Pause strategy for that symbol. On resume, re-evaluate position before sending new orders. |
| **Market-wide circuit breaker (7%/13%/20% S&P decline)** | All trading halted for 15 minutes or rest of day. | Detect via data feed. Enter "circuit breaker mode": no new orders, but prepare exit orders for when trading resumes (Level 1/2) or accept that you're stuck (Level 3). |
| **Flash crash** | Prices drop and recover in seconds. Stop-losses may fill at terrible prices. | Use stop-limit orders instead of stop-market where appropriate (trade-off: may not fill at all). Set wider stops during high-volatility periods. |
| **Market open gap** | Price opens significantly different from yesterday's close. | Run pre-market analysis. If a held position gaps past your stop, the stop is already blown — decide whether to exit at market or wait for mean reversion. Your strategy should define this behavior explicitly. |
| **Stock split or reverse split** | Your historical data and position quantities change. | Alpaca handles this automatically for positions, but your historical data store needs adjustment. Subscribe to corporate action events. |
| **Ex-dividend date** | Price drops by dividend amount at open. | Factor dividends into your strategy if you hold overnight. Do not trigger short signals based on the dividend-adjusted gap. |
| **Half-trading days (early close at 1:00 PM ET)** | Strategy expects a full day but market closes early. | Maintain a calendar of half-days (typically before/after major holidays). Adjust end-of-day routines accordingly. |
| **Market holidays** | System starts but market is closed. | Maintain a holiday calendar. The pre-market check should recognize holidays and enter idle mode. |

### 16.2 System-Related Edge Cases

| Scenario | Impact | Mitigation |
|---|---|---|
| **WebSocket connection drops** | No market data; strategy doesn't evaluate. Orders in flight are unaffected (broker manages them). | Auto-reconnect with backoff. After reconnect, fetch missed data via REST API. Alert if reconnection takes > 60 seconds. |
| **Broker API returns 500 errors** | Orders can't be submitted. | Circuit breaker: after 3 consecutive errors, stop sending orders, alert you. Don't retry order submissions blindly — you could create duplicates. |
| **Duplicate order submission** | Two identical orders fill, doubling your position unexpectedly. | Generate a unique client_order_id for each order. Alpaca rejects duplicates. Also implement a deduplication check in the order manager. |
| **Process crash and restart** | Internal state is lost. Open orders and positions may be unknown. | On startup, always query the broker for current positions and open orders. Rebuild internal state from the broker's truth, not from local state. This is why the reconciliation step in the boot sequence is critical. |
| **Database goes down** | Events can't be persisted. Trading can continue but audit trail is broken. | Log events to local file as a fallback. Alert immediately. Do not halt trading over a database issue — the broker is the source of truth for positions. |
| **Redis goes down** | Event bus is unavailable. Components can't communicate. | For the hot path (data → strategy → order), consider a fallback to direct function calls within a monolith process. Redis is nice for decoupling but must not be a single point of failure on the critical path. Alternatively, run Redis with an in-memory fallback. |
| **Clock drift** | Timestamps are wrong. Orders may be submitted outside market hours. | Use NTP. Sync with a reliable time source. Verify that the system clock matches the broker's server time during pre-market checks. |
| **Disk fills up** | Logging fails, database fails. | Monitor disk usage. Set up log rotation. CloudWatch alarm on disk usage > 80%. |
| **AWS outage in us-east-1** | Everything goes down. | Your mobile app can talk to Alpaca directly as a last resort. Consider running the watchdog in a different AWS region (e.g., us-west-2). |

### 16.3 Human Error Edge Cases

| Scenario | Impact | Mitigation |
|---|---|---|
| **Deploy bad strategy code** | Incorrect trades. | Never deploy during market hours. Paper test every change. Automated tests catch regressions. |
| **Fat-finger a config change** | Position sizes or risk limits are wrong. | Config changes require a validation step (is max_position_size a reasonable number?). Git-track all config changes. |
| **Manually trade in the broker web UI** | System doesn't know about the manual trade. Reconciliation fails. | Detect via reconciliation. Alert. Consider making the live Alpaca API key restricted so only the system can trade, and use a separate account for manual trading. |
| **Forget to fund the account** | Orders rejected for insufficient funds. | Pre-market check verifies buying power is above a minimum threshold. Alert if it's below. |

---

## 17. Testing Strategy {#17-testing}

### 17.1 Test Pyramid

**Unit Tests (hundreds):** Test every function in isolation. Strategy logic with synthetic data. Risk checks with mock portfolio states. Order construction. Data normalization. Position P&L calculations. These run in seconds and catch the majority of bugs.

**Integration Tests (dozens):** Test component interactions. Strategy engine receiving data and producing signals. Order manager submitting to a mock broker and processing fills. Risk manager rejecting orders that breach limits. These require a test database and Redis instance.

**End-to-End Tests (handful):** Run the entire system in paper trading mode with Alpaca's sandbox. Submit a known scenario and verify the full chain: data → signal → order → fill → position → notification.

**Replay Tests:** Record a full day of market data and events. Replay it through the system. Verify that the same signals and orders are produced. This is your regression test suite.

### 17.2 What to Test Specifically

- **Strategy logic:** Given specific bar sequences, does the strategy produce the expected signals? Test entry conditions, exit conditions, and edge cases (exactly at the threshold, just above, just below).
- **Risk manager:** Does it correctly reject orders that violate each limit? Does the kill switch work? Does it correctly allow orders that are within limits?
- **Order lifecycle:** Submitted → filled, submitted → partially filled → filled, submitted → rejected, submitted → cancelled. Does the system handle each correctly?
- **Position tracking:** After a series of buys and sells (including partial fills), is the position quantity, average price, and P&L correct?
- **Reconciliation:** Introduce a deliberate discrepancy between internal state and mock broker state. Does the system detect it and alert?
- **Reconnection:** Simulate a WebSocket disconnection. Does the system reconnect and resume correctly?
- **Kill switch:** Does it cancel all orders, close all positions, and disable trading? Can it be reactivated?

---

## 18. Operational Runbook {#18-operational-runbook}

### 18.1 Daily Operations

**Before Market Open (automated, but verify):**
- Check your phone for the "System Ready" notification (or "System Error" if something went wrong).
- Glance at the Grafana dashboard for any anomalies from the pre-market check.
- Verify that the account balance shown in the mobile app matches your expectation.

**During Market Hours:**
- Notifications arrive for each trade. Review them for sanity.
- Check the dashboard periodically for latency spikes or error counts.
- Do not interfere unless something is clearly wrong.

**After Market Close:**
- Review the end-of-day email report.
- Check reconciliation results (should be automatic and error-free).
- If you have ideas for strategy adjustments, make a note but don't change anything in the heat of the moment.

### 18.2 Weekly Operations

- Review week's P&L, trade count, slippage, win rate.
- Review system health: uptime, error count, any close calls.
- Update the system if security patches are available (deploy on weekends).
- Verify backups: can you restore the database from the latest backup?

### 18.3 Monthly Operations

- Rotate API keys (create new ones, update Secrets Manager, verify system works, revoke old ones).
- Review and optimize AWS costs (right-size instances, check for unused resources).
- Strategy review: is the strategy performing as expected? Are market conditions still favorable?
- Stress-test the kill switch and mobile override in the paper trading environment.

### 18.4 Emergency Procedures

**"The system is down and I have open positions":**

1. Open the mobile app. Can you see positions? If yes, use the app to close them.
2. If the app can't reach the server, it should fall back to direct Alpaca API. Close positions.
3. If the app is also broken, log into Alpaca's web dashboard directly and close positions manually.
4. After the crisis: investigate why the system went down. Fix. Redeploy. Run paper test. Go live again.

**"The system is making trades I don't understand":**

1. Activate the kill switch from the mobile app. This cancels all orders, closes all positions, and disables trading.
2. Review the event log to understand what happened.
3. Do not re-enable trading until you understand the root cause.

**"I've been hacked / unauthorized trades":**

1. Revoke all Alpaca API keys from their web dashboard.
2. Stop the EC2 instance.
3. Change all passwords (AWS, GitHub, email).
4. Contact Alpaca support.
5. Review all logs to understand the scope of the breach.

---

## 19. Cost Estimation {#19-cost-estimation}

### 19.1 Monthly Infrastructure Costs (Estimated for AWS)

| Service | Config | Monthly Cost |
|---|---|---|
| EC2 (trading engine) | c5.large, reserved 1-year | ~$60 |
| RDS PostgreSQL | db.t3.medium, Multi-AZ | ~$65 |
| ElastiCache Redis | cache.t3.micro | ~$15 |
| ALB | For mobile API | ~$20 |
| NAT Gateway | Outbound traffic | ~$35 |
| S3 | Log archives, backups | ~$5 |
| Secrets Manager | 3-5 secrets | ~$2 |
| CloudWatch | Alarms, logs | ~$10 |
| **AWS Total** | | **~$210/month** |

### 19.2 Monthly Service Costs

| Service | Config | Monthly Cost |
|---|---|---|
| Alpaca | Trading + data (included with account) | $0 |
| Polygon.io | Advanced plan (if needed) | $0–$199 |
| SendGrid | Free tier (100 emails/day) | $0 |
| Twilio | SMS (~50 messages/month) | ~$5 |
| Firebase | FCM (free tier) | $0 |
| GitHub | Private repo (free tier) | $0 |
| Apple Developer | For iOS app distribution | ~$8/month ($99/year) |
| **Services Total** | | **~$13–$212/month** |

### 19.3 Total Estimated Cost

**MVP (minimal data):** ~$225/month
**Full setup (with Polygon.io):** ~$425/month

This is significantly less than what most people lose on their first month of manual trading due to emotional decisions. The system pays for itself if it prevents even one impulsive trade.

---

## 20. Final Checklist Before Going Live {#20-final-checklist}

Before you trade the first real dollar, every single item must be checked:

**System Verification:**
- [ ] Paper traded for at least 2 full weeks with no bugs.
- [ ] All risk limits are configured and tested (each one individually tripped and verified).
- [ ] Kill switch tested (both manual from app and automatic from risk breach).
- [ ] Reconciliation runs and passes at end-of-day in paper mode.
- [ ] Pre-market boot sequence completes without intervention.
- [ ] Post-market shutdown and reporting works.
- [ ] Mobile app connects, displays data, and can close positions.

**Infrastructure Verification:**
- [ ] EC2 instance is in us-east-1, properly sized, and security group is locked down.
- [ ] RDS Multi-AZ failover tested.
- [ ] Secrets Manager contains all API keys, and the system reads from it correctly.
- [ ] CloudWatch alarms fire for: EC2 down, high CPU, disk full, application errors.
- [ ] Watchdog (Lambda or secondary instance) is running and has been tested.
- [ ] Backups are configured and a restore has been tested.

**Security Verification:**
- [ ] No API keys in code or config files.
- [ ] SSH access requires key, password auth is disabled.
- [ ] Mobile API requires authentication.
- [ ] Kill switch requires MFA.
- [ ] 2FA enabled on AWS, GitHub, Alpaca, email.

**Operational Verification:**
- [ ] You know exactly how to activate the kill switch from your phone.
- [ ] You know exactly how to access Alpaca's web dashboard to close positions manually.
- [ ] You have Alpaca's support number saved in your phone.
- [ ] You have a secondary device (tablet, spouse's phone, work computer) from which you can access the mobile app or Alpaca's website if your primary phone is unavailable.
- [ ] Your family/partner knows that if you are unreachable and receive a critical alert forwarded to them, they should call you immediately.

**Financial Verification:**
- [ ] Account is funded with money you can afford to lose entirely.
- [ ] Starting position sizes are 1/10th of your intended sizes.
- [ ] Daily loss limit is set to an amount that won't ruin your month.
- [ ] You have consulted a tax professional about the implications of algorithmic trading.

---

## Appendix A: Recommended Learning Resources

**Books:** "Algorithmic Trading" by Ernest Chan (practical, Python-focused), "Trading and Exchanges" by Larry Harris (market microstructure), "Advances in Financial Machine Learning" by Marcos López de Prado (quantitative methods).

**Documentation:** Alpaca API Docs (docs.alpaca.markets), FINRA's Regulatory Notice 15-09 on Algorithmic Trading (finra.org), FIA's Best Practices for Automated Trading Risk Controls.

**Communities:** Alpaca's community forums and Slack, QuantConnect community, Reddit r/algotrading.

---

## Appendix B: Key API Reference

### Alpaca Trading API (Python SDK: alpaca-py)

```python
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import MarketOrderRequest, LimitOrderRequest
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.data.live import StockDataStream

# Authentication
client = TradingClient("API_KEY", "SECRET_KEY", paper=True)

# Get account info
account = client.get_account()
print(account.buying_power, account.equity)

# Submit market order
order = client.submit_order(
    MarketOrderRequest(
        symbol="AAPL",
        qty=10,
        side=OrderSide.BUY,
        time_in_force=TimeInForce.DAY
    )
)

# Real-time data stream
stream = StockDataStream("API_KEY", "SECRET_KEY")

@stream.on("bars")  
async def on_bar(bar):
    print(f"{bar.symbol}: {bar.close}")

stream.subscribe_bars(on_bar, "AAPL", "MSFT")
stream.run()
```

---

*This document is a living artifact. Update it as you learn, as the system evolves, and as the market teaches you things your backtest didn't.*

# Algorithmic Trading System — System Design Document

## A Staff Engineer's Comprehensive Technical Deep Dive

---

## Table of Contents

1. [Use Case Definition](#1-use-case-definition)
2. [Functional Requirements](#2-functional-requirements)
3. [Non-Functional Requirements](#3-non-functional-requirements)
4. [Core Entities and Data Models](#4-core-entities-and-data-models)
5. [API Design](#5-api-design)
6. [High-Level System Design](#6-high-level-system-design)
7. [Deep Dive: Market Data Handler](#7-deep-dive-market-data-handler)
8. [Deep Dive: Strategy Engine](#8-deep-dive-strategy-engine)
9. [Deep Dive: Risk Manager](#9-deep-dive-risk-manager)
10. [Deep Dive: Order Manager](#10-deep-dive-order-manager)
11. [Deep Dive: Execution Gateway](#11-deep-dive-execution-gateway)
12. [Deep Dive: Event Bus](#12-deep-dive-event-bus)
13. [Deep Dive: Event Store](#13-deep-dive-event-store)
14. [Deep Dive: Notification Service](#14-deep-dive-notification-service)
15. [Deep Dive: Watchdog Service](#15-deep-dive-watchdog-service)
16. [Deep Dive: Position Reconciliation](#16-deep-dive-position-reconciliation)
17. [Deep Dive: API Server and Mobile App](#17-deep-dive-api-server-and-mobile-app)
18. [Deep Dive: Monitoring, Metrics, and Logging](#18-deep-dive-monitoring-metrics-and-logging)
19. [Deep Dive: Security Architecture](#19-deep-dive-security-architecture)
20. [Deep Dive: Infrastructure and Deployment](#20-deep-dive-infrastructure-and-deployment)
21. [Deep Dive: Regulatory Compliance](#21-deep-dive-regulatory-compliance)
22. [Scale, Numbers, and Capacity Planning](#22-scale-numbers-and-capacity-planning)
23. [Failure Modes and Disaster Recovery](#23-failure-modes-and-disaster-recovery)
24. [Testing Strategy](#24-testing-strategy)
25. [Cost Analysis](#25-cost-analysis)

---

## 1. Use Case Definition

### What Problem Are We Solving?

We are building a **production-grade, fully automated algorithmic trading system** for US equities. This system automates the entire trading lifecycle that a human discretionary trader performs daily:

1. **Pre-market**: Authenticate with the broker, verify account state, reconcile positions, load strategies.
2. **Market hours**: Consume real-time market data, evaluate strategy conditions on every data event, generate trading signals, enforce risk constraints, submit orders, track order lifecycles, manage positions.
3. **Post-market**: Generate end-of-day reports, reconcile positions against the broker, archive logs, send summaries.

This is **not a web application**. It is a **real-time, mission-critical system operating directly on financial capital** in a market environment the operator does not control. Bugs cost real money instantly — the Knight Capital incident in 2012 ($460M loss in 45 minutes from a flawed deployment) is the canonical cautionary tale.

### Who Is the User?

A single private trader managing a personal brokerage account. The system is not multi-tenant. There is exactly one operator, one account, and one deployment. The operator needs:

- **Automation**: The system trades autonomously during market hours based on configured strategies.
- **Safety**: Multiple layers of risk management prevent catastrophic losses.
- **Visibility**: Real-time monitoring, push notifications, and daily reports.
- **Override**: The ability to intervene instantly from a mobile device — close positions, cancel orders, activate an emergency kill switch.

### Why Automation?

| Manual Trading Pain Point | Automated Solution |
|---|---|
| Emotional decision-making during drawdowns | Rule-based execution immune to psychology |
| Missing entry/exit signals while away | 24/5 vigilance during market hours |
| Inconsistent position sizing | Algorithmic sizing based on risk parameters |
| No audit trail of decisions | Full event-sourced decision log |
| Delayed response to market events | Sub-second signal-to-order latency |
| Inability to monitor multiple strategies simultaneously | Multi-strategy plugin architecture |

---

## 2. Functional Requirements

### Core User Stories

| ID | Story | Acceptance Criteria |
|---|---|---|
| **US-01** | Auto-start before market open, authenticate with broker | System starts at 9:15 AM ET, authenticates, reports readiness by 9:25 AM. Failure triggers SMS alert. |
| **US-02** | Define strategy as configuration, not hard-coded | Strategy parameters (symbols, indicators, thresholds) in YAML config. Changes take effect on restart. |
| **US-03** | Consume real-time market data and evaluate strategy | Subscribe to live data for configured symbols. Strategy evaluation fires within 100ms of bar close. |
| **US-04** | Place, modify, and cancel orders based on signals | Orders placed with correct type, size, price, TIF. Full lifecycle tracked. Fills logged. |
| **US-05** | Enforce max position sizes, daily loss limits, trade caps | 11 risk checks evaluated synchronously before every order. Breaches halt new orders + alert. |
| **US-06** | Push notifications for trades, P&L events, errors | Delivered within 30 seconds. Supports fills, daily loss breach, system health alerts via FCM/SMS/email. |
| **US-07** | Mobile app: view positions, P&L, emergency close | Real-time data. "Close All" works within 2 seconds. Biometric/PIN authentication. |
| **US-08** | End-of-day report with all activity | Trades, P&L, slippage, fees, open positions, risk metrics. Delivered by 4:30 PM ET. |
| **US-09** | Kill switch: cancel all orders, close all positions | Triggerable from: mobile app, automatic risk breach, direct API. MFA required for manual activation. |
| **US-10** | Position reconciliation against broker state | Broker is source of truth. Reconcile on startup, periodically (hourly), and end-of-day. Alert on discrepancy. |

### Functional Decomposition

```
                    ┌────────────────────────────────────┐
                    │         User / Mobile App           │
                    └─────────────┬──────────────────────┘
                                  │ REST / WebSocket
                    ┌─────────────▼──────────────────────┐
                    │         API Server (FastAPI)         │
                    │  Auth, Positions, Orders, Kill Switch│
                    └─────────────┬──────────────────────┘
                                  │
    ┌─────────────────────────────┼──────────────────────────────────┐
    │                    Trading Engine Core                         │
    │                                                                │
    │  Market Data ──▶ Strategy Engine ──▶ Risk Manager ──▶ Order Mgr│
    │     Handler        (Plugin Host)       (Sync Gate)     (State) │
    │                                                    │           │
    │                                            Execution Gateway   │
    │                                            (Broker Adapter)    │
    └────────────────────────────┬───────────────────────────────────┘
                                 │
                    ┌────────────▼───────────────────────┐
                    │        Event Bus (Redis Streams)    │
                    └────────────┬───────────────────────┘
                                 │
        ┌────────────────────────┼────────────────────────┐
        │                        │                         │
  Event Store (PG)    Notification Service     Report Generator
                    (FCM, SendGrid, Twilio)     (EOD Email)
```

---

## 3. Non-Functional Requirements

### Latency Budget

This is **not** high-frequency trading. We are trading on 1-minute and 5-minute bars. But consistency matters — we need predictable, bounded latency, not microsecond optimization.

```
Total latency budget: < 700ms (data arrival to broker API call)
├── Market data ingestion + normalization:  < 50ms
├── Event bus publish/subscribe:            < 20ms
├── Strategy evaluation (on_bar):           < 100ms  (target < 1ms)
├── Risk manager (11 checks):              < 50ms
├── Order construction:                     < 10ms
├── Rate limiter acquisition:               < 5ms
├── Network to Alpaca API:                  ~15-20ms (us-east-1)
└── Margin for GC/scheduling:              ~445ms buffer
```

### Availability

| Metric | Target | Rationale |
|---|---|---|
| **Uptime during market hours** | 99.9% | = max 23.4 minutes downtime/month (9:30–16:00 ET, ~252 trading days/year). Missed trades are unrecoverable. |
| **Recovery Time Objective (RTO)** | < 5 minutes | Stateless services with externalized state. Watchdog detects failure in 3 minutes, triggers restart. |
| **Recovery Point Objective (RPO)** | 0 events | Event sourcing + write-ahead to PostgreSQL. No event loss. |

### Data Integrity

- **Zero lost events**: Every order, fill, signal, and market data point is persisted.
- **Decimal precision**: All prices use `Decimal` with 4 decimal places, all dollar amounts use 2 decimal places. Never `float`.
- **Deterministic replay**: Given the same sequence of bars/ticks, the system produces the same signals. This is enforced by the strategy plugin contract.

### Security

- Broker API keys encrypted at rest (AWS Secrets Manager) and in transit (TLS 1.3).
- Three scoped API key pairs: trading engine (full), mobile app (read + close), watchdog (read + emergency close).
- JWT authentication with 15-minute access tokens, 7-day refresh tokens.
- MFA (TOTP) required for kill switch activation.
- Non-root container user, private subnet, no public IP on trading engine.

---

## 4. Core Entities and Data Models

### Entity Relationship Diagram

```
┌──────────────┐     ┌──────────────┐     ┌──────────────┐
│     Bar      │     │    Quote     │     │    Trade     │
│ (OHLCV)     │     │ (Bid/Ask)    │     │ (Tick)       │
│              │     │              │     │              │
│ symbol       │     │ symbol       │     │ symbol       │
│ timestamp    │     │ timestamp    │     │ timestamp    │
│ open: Dec    │     │ bid: Dec     │     │ price: Dec   │
│ high: Dec    │     │ ask: Dec     │     │ size: int    │
│ low: Dec     │     │ bid_size     │     │ exchange     │
│ close: Dec   │     │ ask_size     │     └──────────────┘
│ volume: int  │     └──────────────┘
│ timeframe    │
└──────┬───────┘
       │ feeds into
       ▼
┌──────────────┐     generates      ┌──────────────┐
│   Strategy   │ ──────────────────▶│    Signal     │
│              │                    │              │
│ on_bar()     │                    │ id: UUID     │
│ on_tick()    │                    │ signal_type  │
│ on_fill()    │                    │ symbol       │
│ on_start()   │                    │ quantity     │
│ on_stop()    │                    │ price: Dec?  │
│              │                    │ stop_loss?   │
└──────────────┘                    │ take_profit? │
                                    │ reason       │
                                    │ urgency      │
                                    │ strategy_id  │
                                    │ metadata     │
                                    └──────┬───────┘
                                           │ evaluated by
                                           ▼
                                    ┌──────────────┐
                                    │ RiskManager   │
                                    │              │
                                    │ 11 checks:   │
                                    │ time,kill,sym │
                                    │ sanity,pos,  │
                                    │ exposure,loss│
                                    │ count,buying │
                                    │ power,value, │
                                    │ duplicate    │
                                    └──────┬───────┘
                                           │ approved → creates
                                           ▼
┌──────────────┐     fills into     ┌──────────────┐
│   Position   │ ◀─────────────────│    Order      │
│              │                    │              │
│ symbol       │                    │ id: UUID     │
│ quantity:Dec │                    │ client_id    │
│ avg_entry    │                    │ broker_id    │
│ current_price│                    │ symbol       │
│ unreal_pnl   │                    │ side         │
│ real_pnl     │                    │ type         │
│ strategy_id  │                    │ quantity:Dec │
└──────────────┘                    │ limit_price? │
                                    │ stop_price?  │
       ┌──────────────┐             │ tif          │
       │ RiskEnvelope │             │ status       │
       │              │             │ filled_qty   │
       │ max_pos_size │             │ avg_fill_px  │
       │ max_exposure │             │ strategy_id  │
       │ max_loss_trade│            │ signal_id    │
       │ max_daily_loss│            │ intended_px  │
       │ max_trades   │             │ bracket_id   │
       │ max_positions│             │ oco_group_id │
       │ forbidden[]  │             │ tags{}       │
       │ max_ord_value│             │ created_at   │
       └──────────────┘             │ updated_at   │
                                    └──────────────┘
       ┌──────────────┐
       │    Event     │  (persisted to Event Store)
       │              │
       │ id: UUID     │
       │ event_type   │ ← 25+ event types
       │ timestamp    │
       │ source       │
       │ correl_id    │  ← links related events
       │ payload:JSONB│
       │ strategy_id? │
       │ symbol?      │
       └──────────────┘
```

### Key Design Decisions in the Data Model

**1. Why Decimal, not float?**

```python
# Float arithmetic introduces cumulative rounding errors
>>> 0.1 + 0.2
0.30000000000000004

# Decimal is exact
>>> from decimal import Decimal
>>> Decimal("0.1") + Decimal("0.2")
Decimal('0.3')
```

Over thousands of P&L calculations per day, float rounding errors compound into real dollar discrepancies. This is a non-negotiable rule: `Decimal` for all prices and monetary values. We use Pydantic's `Field(gt=Decimal("0"))` validators to enforce this at the boundary.

**2. Why frozen (immutable) models?**

All our market data and event models use `model_config = {"frozen": True}`. Once created, a `Bar`, `Quote`, `Signal`, or `Event` cannot be modified. This provides:
- **Thread safety** — no locks needed when passing data between components.
- **Audit integrity** — events cannot be accidentally mutated after creation.
- **Hash stability** — frozen objects can be used as dict keys or set members.

**3. Order Status as a State Machine**

```
PENDING_NEW ──▶ NEW ──▶ PARTIALLY_FILLED ──▶ FILLED
    │              │            │
    │              │            └──▶ CANCELLED
    │              │
    │              └──▶ REJECTED
    │              └──▶ CANCELLED
    │              └──▶ EXPIRED
    │
    └──▶ REJECTED (pre-submission)
```

Each transition is an event published to the event bus and persisted in the event store. The `Order` model carries both the `client_order_id` (our generated UUID for deduplication) and the `broker_id` (assigned by Alpaca after submission).

**4. Signal as a Request, Not a Command**

A `Signal` is the strategy's *suggestion* to trade. It carries a `signal_type` (ENTRY_LONG, ENTRY_SHORT, EXIT, SCALE_IN, SCALE_OUT), a `quantity`, optional `price`, `stop_loss`, and `take_profit`. The risk manager may reject it. The order manager decides execution details (market vs. limit, bracket construction). Strategies must not assume their signals will be executed — this is critical for the plugin isolation contract.

The `Signal` model includes a `model_validator` that checks stop-loss/take-profit consistency:
```python
# For a long entry at $150:
#   stop_loss MUST be below price (e.g., $147)
#   take_profit MUST be above price (e.g., $157.50)
if self.signal_type in (SignalType.ENTRY_LONG, SignalType.SCALE_IN):
    if self.stop_loss is not None and self.stop_loss >= self.price:
        raise ValueError("Long stop_loss must be below price")
```

---

## 5. API Design

### Authentication Flow

```
┌──────────┐                    ┌──────────┐
│  Mobile  │                    │   API    │
│   App    │                    │  Server  │
└────┬─────┘                    └────┬─────┘
     │  POST /auth/login             │
     │  {username, password}         │
     │──────────────────────────────▶│
     │                               │ Verify credentials
     │  200 {access_token,           │ (bcrypt hash compare)
     │       refresh_token}          │
     │◀──────────────────────────────│
     │                               │
     │  GET /positions               │
     │  Authorization: Bearer <jwt>  │
     │──────────────────────────────▶│
     │                               │ Validate JWT (15 min expiry)
     │  200 [{symbol, qty, pnl}]     │ Check rate limit (120/min)
     │◀──────────────────────────────│
     │                               │
     │  POST /kill-switch/activate   │
     │  Authorization: Bearer <jwt>  │
     │  {totp_code: "123456"}        │
     │──────────────────────────────▶│
     │                               │ Validate JWT
     │                               │ Verify TOTP (MFA)
     │  200 {status: "activated"}    │ Execute kill switch
     │◀──────────────────────────────│
```

### Endpoint Reference

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/auth/login` | None | Authenticate, receive JWT tokens |
| `POST` | `/auth/refresh` | Refresh token | Rotate access token |
| `POST` | `/auth/mfa/verify` | JWT | Verify TOTP code |
| `GET` | `/account` | JWT | Account equity, buying power, cash |
| `GET` | `/positions` | JWT | All open positions with P&L |
| `POST` | `/positions/{symbol}/close` | JWT | Close a specific position |
| `GET` | `/orders` | JWT | Active orders with status |
| `GET` | `/orders/history` | JWT | Historical filled/cancelled orders |
| `DELETE` | `/orders/{id}` | JWT | Cancel a specific order |
| `DELETE` | `/orders` | JWT | Cancel all open orders |
| `GET` | `/trades` | JWT | Today's completed trades |
| `POST` | `/kill-switch/activate` | JWT + MFA | Cancel all, close all, disable trading |
| `POST` | `/kill-switch/reset` | JWT + MFA | Re-enable trading after kill switch |
| `GET` | `/kill-switch/status` | JWT | Current kill switch state |
| `GET` | `/system/status` | JWT | System health, component states |
| `GET` | `/health` | None | Liveness probe (always 200) |
| `GET` | `/health/ready` | None | Readiness probe (checks dependencies) |
| `WS` | `/ws` | JWT (query param) | Real-time position/order updates |
| `GET` | `/metrics` | None | Prometheus metrics endpoint |

### Rate Limiting

Token bucket algorithm: 120 requests/minute sustained, 30 burst. Implemented as middleware with per-client-IP tracking. Response headers:

```http
X-RateLimit-Limit: 150
X-RateLimit-Remaining: 142
X-RateLimit-Reset: 45

# When rate limited:
HTTP/1.1 429 Too Many Requests
Retry-After: 12
{"error": {"message": "rate_limited", "status": 429}}
```

Health and metrics endpoints are exempt from rate limiting.

---

## 6. High-Level System Design

### Architecture Diagram

```
┌────────────────────────────────────────────────────────────────────────────────────┐
│                                 AWS us-east-1                                       │
│                                                                                     │
│  ┌───────────────────────── VPC (10.0.0.0/16) ─────────────────────────────────┐   │
│  │                                                                               │   │
│  │  ┌─────────── Private Subnet (10.0.1.0/24) ──────────────────────────────┐   │   │
│  │  │                                                                         │   │   │
│  │  │  ┌────────────────────────────────────────────────────────────────┐    │   │   │
│  │  │  │              EC2 c5.large (Trading Engine)                     │    │   │   │
│  │  │  │                                                                │    │   │   │
│  │  │  │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐     │    │   │   │
│  │  │  │  │ Market   │─▶│ Strategy │─▶│   Risk   │─▶│  Order   │     │    │   │   │
│  │  │  │  │ Data     │  │ Engine   │  │ Manager  │  │ Manager  │     │    │   │   │
│  │  │  │  │ Handler  │  │ (Plugin  │  │ (11      │  │ (State,  │     │    │   │   │
│  │  │  │  │          │  │  Host)   │  │  Checks) │  │ Bracket) │     │    │   │   │
│  │  │  │  └────┬─────┘  └──────────┘  └──────────┘  └────┬─────┘     │    │   │   │
│  │  │  │       │                                          │           │    │   │   │
│  │  │  │       │    ┌────────────────────────────┐        │           │    │   │   │
│  │  │  │       │    │   Event Bus                │        │           │    │   │   │
│  │  │  │       │    │   (Redis Streams)          │        │           │    │   │   │
│  │  │  │       │    │                            │        │           │    │   │   │
│  │  │  │       │    │   Streams:                 │        │           │    │   │   │
│  │  │  │       ├───▶│   • market_data            │◀───────┘           │    │   │   │
│  │  │  │       │    │   • signals                │                    │    │   │   │
│  │  │  │       │    │   • orders                 │                    │    │   │   │
│  │  │  │       │    │   • positions              │──────┐             │    │   │   │
│  │  │  │       │    │   • risk                   │      │             │    │   │   │
│  │  │  │       │    │   • system                 │      │             │    │   │   │
│  │  │  │       │    └────────────────────────────┘      │             │    │   │   │
│  │  │  │       │                                        │             │    │   │   │
│  │  │  │       │    ┌──────────────┐  ┌─────────────┐   │             │    │   │   │
│  │  │  │       │    │ Execution    │  │ Notification│   │             │    │   │   │
│  │  │  │       │    │ Gateway      │  │ Service     │◀──┘             │    │   │   │
│  │  │  │       │    │ (Alpaca      │  │ (FCM, SG,   │                │    │   │   │
│  │  │  │       │    │  Adapter)    │  │  Twilio)    │                │    │   │   │
│  │  │  │       │    └──────┬───────┘  └─────────────┘                │    │   │   │
│  │  │  │       │           │                                          │    │   │   │
│  │  │  │  ┌────▼───────────▼──────────────────────────────┐          │    │   │   │
│  │  │  │  │           FastAPI Server (:8000)               │          │    │   │   │
│  │  │  │  │  /auth  /positions  /orders  /kill-switch      │          │    │   │   │
│  │  │  │  │  /health  /metrics  /ws                        │          │    │   │   │
│  │  │  │  └────────────────────────────────────────────────┘          │    │   │   │
│  │  │  └────────────────────────────────────────────────────────────────┘    │   │   │
│  │  │                                                                         │   │   │
│  │  │  ┌──────────────────┐    ┌──────────────────┐                          │   │   │
│  │  │  │ RDS PostgreSQL   │    │ ElastiCache Redis │                          │   │   │
│  │  │  │ (Multi-AZ)       │    │ (cache.t3.micro) │                          │   │   │
│  │  │  │                  │    │                  │                          │   │   │
│  │  │  │ • events table   │    │ • market_data    │                          │   │   │
│  │  │  │ • orders table   │    │ • signals        │                          │   │   │
│  │  │  │ • positions      │    │ • orders         │                          │   │   │
│  │  │  │ • market_data    │    │ • 100K msg cap   │                          │   │   │
│  │  │  │ db.t3.medium     │    │                  │                          │   │   │
│  │  │  └──────────────────┘    └──────────────────┘                          │   │   │
│  │  └─────────────────────────────────────────────────────────────────────────┘   │   │
│  │                                                                               │   │
│  │  ┌─────────── Public Subnet (10.0.2.0/24) ───────────────────────────────┐   │   │
│  │  │                                                                         │   │   │
│  │  │  ┌──────────────┐         ┌──────────────┐                             │   │   │
│  │  │  │     ALB      │         │  NAT Gateway │                             │   │   │
│  │  │  │ (HTTPS:443)  │         │  (outbound   │                             │   │   │
│  │  │  │  Mobile API  │         │   only)      │                             │   │   │
│  │  │  └──────────────┘         └──────────────┘                             │   │   │
│  │  └─────────────────────────────────────────────────────────────────────────┘   │   │
│  └───────────────────────────────────────────────────────────────────────────────┘   │
│                                                                                     │
│  ┌─────────────────────── AWS Services ──────────────────────────────────────────┐   │
│  │                                                                               │   │
│  │  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐     │   │
│  │  │   Secrets    │  │  CloudWatch  │  │     S3       │  │   Lambda     │     │   │
│  │  │   Manager    │  │  (Alarms +   │  │  (Backups,   │  │  (Watchdog   │     │   │
│  │  │              │  │   Metrics)   │  │   Logs)      │  │   Cross-     │     │   │
│  │  │ 3 scoped     │  │              │  │              │  │   Region)    │     │   │
│  │  │ API key pairs│  │ CPU > 80%    │  │              │  │              │     │   │
│  │  │              │  │ Disk > 80%   │  │              │  │ us-west-2    │     │   │
│  │  │ trading_engn │  │ Error rate   │  │              │  │ (resilience) │     │   │
│  │  │ mobile_app   │  │ Health fail  │  │              │  │              │     │   │
│  │  │ watchdog     │  │              │  │              │  │              │     │   │
│  │  └──────────────┘  └──────────────┘  └──────────────┘  └──────────────┘     │   │
│  └───────────────────────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────────────────────┘

     ▲                          ▲                          ▲
     │                          │                          │
     ▼                          ▼                          ▼
┌──────────┐            ┌──────────────┐            ┌──────────┐
│ Alpaca   │            │  Mobile App  │            │  Email/  │
│ Markets  │            │  (React      │            │  SMS     │
│ API      │            │   Native)    │            │ (SendGrid│
│          │            │              │            │  Twilio) │
│ REST +   │            │ Dashboard    │            │          │
│ WebSocket│            │ Positions    │            │          │
│          │            │ Kill Switch  │            │          │
└──────────┘            └──────────────┘            └──────────┘
```

### Architectural Pattern: Event-Driven with Synchronous Hot Path

The system uses a hybrid communication model:

**Synchronous Hot Path** (the critical trading flow):
```
Data → Strategy.on_bar() → RiskManager.evaluate() → OrderManager.submit()
                                                          │
                                                          ▼
                                                   ExecutionGateway
                                                   .submit_order()
```

This path is a direct function call chain — no message queue, no async I/O between components. When a bar arrives and the strategy generates a signal, the risk check happens *inline* before the function returns. This ensures:
- **Atomicity**: Risk check and order submission are a single operation.
- **No split-brain**: There's no window where a signal is "approved but not yet submitted."
- **Predictable latency**: No queue depth uncertainty.

**Asynchronous Event Bus** (everything else):
```
Events ──▶ Redis Streams ──▶ Event Store (PostgreSQL)
                          ──▶ Notification Service
                          ──▶ Report Generator
                          ──▶ Metrics Collector
```

Every component publishes events to the bus for: logging, audit, notifications, reporting, and monitoring. These consumers can tolerate latency and are decoupled from the trading flow.

### Why This Architecture?

| Alternative | Why We Rejected It |
|---|---|
| **Fully async (Kafka/NATS for hot path)** | Introduces unbounded latency between signal and order. Unacceptable for trading. |
| **Monolith with no event bus** | Works but loses the audit trail, replay capability, and component decoupling. |
| **Microservices** | Massive over-engineering for a single-user system. Introduces network hops on the hot path. |
| **Serverless (Lambda per component)** | Cold starts are unacceptable for real-time trading. State management across invocations is a nightmare. |

The pattern we chose — **monolith with internal event bus** — gives us the simplicity of a single process with the observability of event-driven architecture.

---

## 7. Deep Dive: Market Data Handler

### Responsibility

Connect to Alpaca's WebSocket API, normalize incoming data into internal `Bar`/`Quote`/`Trade` objects, validate data integrity, and publish to the event bus.

### Architecture

```
Alpaca WebSocket ──▶ Raw Message ──▶ Normalizer ──▶ Validator ──▶ Event Bus
    │                                                                │
    │ Disconnection ──▶ Exponential Backoff ──▶ Reconnect            │
    │                      │                                         │
    │                      └──▶ REST gap-fill (missed bars)          │
    │                                                                │
    └──▶ Heartbeat Monitor ──▶ DataStale event (if no data in N sec) │
```

### Implementation Details

```python
# Core data handler loop (simplified from market_data/handler.py)
async def run(self):
    while self.running:
        try:
            async with self.create_websocket_connection() as ws:
                await self.subscribe(ws, self.symbols)
                async for message in ws:
                    event = self.normalizer.normalize(message)
                    if self.validator.validate(event):
                        await self.event_bus.publish("market_data", event)
                        self.update_heartbeat(event.symbol)
                    else:
                        self.logger.warning("invalid_data", message=message)
        except ConnectionError:
            await self.publish_event(DataDisconnected())
            await asyncio.sleep(self.backoff.next())  # exponential backoff
```

### Data Validation Rules

The `Bar` model enforces structural integrity via Pydantic validators:

```python
class Bar(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=10)
    timestamp: datetime  # Must be UTC, not in future
    open: Decimal = Field(..., gt=Decimal("0"))
    high: Decimal = Field(..., gt=Decimal("0"))
    low: Decimal = Field(..., gt=Decimal("0"))
    close: Decimal = Field(..., gt=Decimal("0"))
    volume: int = Field(..., ge=0)

    @model_validator(mode="after")
    def ohlc_consistency(self) -> Bar:
        # high >= low, high >= open, high >= close
        # low <= open, low <= close
```

### Failure Modes and Mitigations

| Failure | Detection | Mitigation |
|---|---|---|
| WebSocket disconnect | `ConnectionError` exception | Exponential backoff reconnect (1s → 30s max). REST API gap-fill for missed bars. |
| Stale data (no updates) | Heartbeat monitor per symbol | Publish `DataStale` event after N seconds. Strategy engine pauses evaluation for that symbol. |
| Malformed data | Pydantic validation failure | Reject and log. Never pass invalid data downstream. |
| Exchange halt | Halt notification from Alpaca | Publish `TradingHalt` event. Strategy engine stops sending orders for halted symbol. |
| Clock drift | Timestamp validation | Reject timestamps > 5 seconds in the future. NTP sync on host. |

### Design Trade-offs

**Option A: One WebSocket per symbol** — Provides isolation. If AAPL's stream dies, MSFT continues. But multiplies connections and complexity.

**Option B: Single multiplexed WebSocket** — Alpaca supports subscribing to multiple symbols on one connection. Simpler, fewer connections, but a single disconnect affects all symbols.

**Our choice: Option B** — For 5-20 symbols, the operational simplicity outweighs the isolation benefit. We handle reconnection at the connection level and gap-fill from REST.

---

## 8. Deep Dive: Strategy Engine

### Responsibility

The Strategy Engine is a **plugin host**. It discovers, loads, and manages strategy instances. It routes market data to strategies and collects their signals. It routes fill events back to originating strategies. It serializes/restores strategy state across restarts.

### The Plugin Contract

This is the most critical abstraction in the system. Every strategy must implement 5 methods:

```python
class Strategy(ABC):
    def on_start(self, context: StrategyContext) -> list[Signal]: ...
    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]: ...
    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]: ...
    def on_fill(self, symbol: str, fill_price: Decimal,
                fill_quantity: int, signal_id: str) -> list[Signal]: ...
    def on_stop(self) -> list[Signal]: ...
```

**7 rules of the plugin contract:**

1. **Strategies are pure functions of data.** `on_bar()` receives data, returns signals. No side effects.
2. **No external access.** No brokers, databases, network, filesystem, notifications.
3. **Signals are requests, not orders.** The risk manager may reject them.
4. **Deterministic replay.** Same inputs → same outputs. No wall-clock time, no random (unless seeded).
5. **Lightweight and fast.** `on_bar()` should complete in < 1ms.
6. **Graceful shutdown.** `on_stop()` may return exit signals (e.g., flatten positions at EOD).
7. **Fill awareness.** `on_fill()` updates internal tracking but must not assume every signal produces a fill.

### Concrete Strategy Example: SMA Crossover

```python
class SMACrossover(Strategy):
    """Dual SMA crossover: golden cross → entry, death cross → exit."""

    def __init__(self, config: StrategyPluginConfig):
        super().__init__(config)
        self.fast_period = int(config.parameters.get("fast_period", 10))
        self.slow_period = int(config.parameters.get("slow_period", 30))
        self.quantity = int(config.parameters.get("quantity", 10))
        self.stop_loss_pct = Decimal(str(config.parameters.get("stop_loss_pct", "0.02")))
        self.take_profit_pct = Decimal(str(config.parameters.get("take_profit_pct", "0.05")))

        # Per-symbol close-price buffers
        self._buffers: dict[str, deque[Decimal]] = {}
        self._was_above: dict[str, bool | None] = {}
        self._in_position: dict[str, bool] = {}

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        self._buffers[symbol].append(bar.close)
        fast = self._sma(self._buffers[symbol], self.fast_period)
        slow = self._sma(self._buffers[symbol], self.slow_period)

        if fast is None or slow is None:
            return []

        is_above = fast > slow
        was_above = self._was_above[symbol]
        self._was_above[symbol] = is_above

        # Golden cross: fast crosses above slow
        if was_above is not None and not was_above and is_above:
            if not self._in_position[symbol]:
                return [Signal(
                    signal_type=SignalType.ENTRY_LONG,
                    symbol=symbol,
                    quantity=self.quantity,
                    price=bar.close,
                    stop_loss=bar.close * (Decimal("1") - self.stop_loss_pct),
                    take_profit=bar.close * (Decimal("1") + self.take_profit_pct),
                    reason=f"SMA golden cross: fast({self.fast_period})={fast:.4f} "
                           f"> slow({self.slow_period})={slow:.4f}",
                    strategy_id=self.strategy_id,
                )]
        return []
```

### Plugin Discovery and Loading

Strategies are configured in YAML:

```yaml
strategy:
  plugins:
    sma_crossover:
      class: "algo_trading.strategy.sma_crossover.SMACrossover"
      symbols: ["AAPL", "MSFT"]
      timeframe: "5m"
      parameters:
        fast_period: 10
        slow_period: 30
```

The engine resolves the class dynamically:

```python
def _resolve_class(class_path: str) -> type[Strategy]:
    module_path, _, class_name = class_path.rpartition(".")
    module = importlib.import_module(module_path)
    cls = getattr(module, class_name)
    if not issubclass(cls, Strategy):
        raise TypeError(f"'{class_path}' is not a Strategy subclass")
    return cls
```

### Symbol Routing Table

The engine builds a routing table: `symbol → [strategy_ids]`. When a bar for AAPL arrives, only strategies that have AAPL in their symbols list receive it. This avoids unnecessary computation:

```python
# Internal routing table
{
    "AAPL": ["sma_crossover", "mean_reversion"],
    "MSFT": ["sma_crossover"],
    "GOOGL": ["momentum_strategy"],
}
```

### Strategy Isolation

Strategy errors must **never** crash the engine. Every call is wrapped:

```python
def _safe_call(self, strategy_id, method_name, fn, *args) -> list[Signal]:
    try:
        result = fn(*args)
        if not isinstance(result, list):
            logger.error("strategy_invalid_return", ...)
            return []
        return result
    except Exception:
        logger.exception("strategy_error", strategy_id=strategy_id, method=method_name)
        return []
```

### State Serialization

On shutdown, strategy state is serialized to JSON for recovery:

```json
// data/strategy_state/sma_crossover.json
{
  "fast_period": 10,
  "slow_period": 30,
  "_saved_at": "2026-03-20T20:15:00+00:00",
  "_strategy_id": "sma_crossover"
}
```

On restart, the engine restores public attributes, then calls `on_start()` with warmup bars so indicators can be re-primed.

### Design Trade-offs

| Decision | Alternative | Why We Chose This |
|---|---|---|
| Strategies as in-process plugins | Separate processes per strategy | Process isolation is safer but adds IPC latency on the hot path. For a single-user system with 1-5 strategies, in-process isolation via exception catching is sufficient. |
| Dynamic class loading | Static strategy registration | Dynamic loading enables adding strategies without code changes — just update YAML config. |
| State via JSON serialization | State in database | JSON files are simpler and sufficient. Strategies typically hold small amounts of state (indicator buffers, position flags). |

---

## 9. Deep Dive: Risk Manager

### Responsibility

The Risk Manager is the **synchronous gatekeeper** on the hot path. Every proposed order must pass through 11 risk checks before reaching the broker. It is the last line of defense against strategy bugs, configuration errors, and runaway trading.

### The 11-Check Pipeline

```
Order + PortfolioState
    │
    ▼
1. Time Check ──────────────── Is the market open? Within trading window?
    │ PASS
    ▼
2. Kill Switch Check ───────── Is the kill switch active? Should it auto-trigger?
    │ PASS
    ▼
3. Symbol Check ────────────── Is symbol on watchlist? Not forbidden? Not halted?
    │ PASS
    ▼
4. Order Sanity Check ──────── Quantity > 0? Limit price within 5% of market price?
    │ PASS
    ▼
5. Position Limit Check ────── Would this exceed max 100 shares per symbol?
    │ PASS
    ▼
6. Portfolio Exposure Check ── Would total exposure exceed 80% of equity?
    │ PASS
    ▼
7. Daily Loss Check ────────── Has daily P&L breached -$1,000?
    │ PASS
    ▼
8. Trade Count Check ───────── Have we exceeded 20 trades today?
    │ PASS
    ▼
9. Buying Power Check ──────── Sufficient cash/margin for this order?
    │ PASS
    ▼
10. Max Order Value Check ──── Is order value under $25,000?
    │ PASS
    ▼
11. Duplicate Order Check ──── Same order within 5 seconds? (dedup)
    │ PASS
    ▼
    APPROVED ──▶ Order Manager submits to broker
```

**Short-circuiting**: The pipeline stops on the first failure. Failed checks after the first are marked as SKIPPED. This is both an optimization and a clarity feature — you always know *exactly* which check rejected the order.

### Risk Check Details

**Kill Switch Auto-Trigger (Check 2)**:
The kill switch has two modes: manual activation (from the API) and automatic activation when the daily loss exceeds a configurable threshold (default: 5% of starting equity).

```python
# Auto-trigger logic
starting_equity = state.account.equity - total_pnl
loss_pct = (-total_pnl) / starting_equity

if loss_pct >= self._risk.kill_switch_daily_loss_pct:
    self._kill_switch.activate(
        triggered_by="daily_loss",
        reason="daily_loss_circuit_breaker",
    )
    return FAILED("kill_switch_triggered")
```

**Order Sanity Check (Check 4)**:
Validates that limit prices aren't obviously wrong. A limit buy at $1 for a $150 stock is almost certainly a bug:

```python
deviation = abs(limit_price - market_price) / market_price
if deviation > self._risk.max_limit_price_deviation_pct:  # default 5%
    return FAILED("limit_price_deviation")
```

**Portfolio Exposure (Check 6)**:
Calculates projected exposure including the proposed order. For closing orders (selling shares you hold), exposure *decreases*:

```python
def _delta_exposure(order, current_qty, price):
    if order.side == BUY:
        if current_qty < 0:  # Covering a short
            closing = min(order.quantity, abs(current_qty))
            extra = order.quantity - closing
            return -(closing * price) + (extra * price)  # Net: closing reduces, extra adds
        return order.quantity * price  # New long exposure
```

### Risk Decision Output

Every decision is a `RiskDecision` containing:
- `approved: bool`
- `reason: str` (e.g., "approved" or "position_limit_exceeded")
- `checks: list[RiskCheckResult]` — each check's name, status (PASSED/FAILED/SKIPPED), reason, and detailed metrics

This is fully logged as structured JSON for audit:

```json
{
  "event": "risk_decision",
  "approved": false,
  "reason": "daily_loss_exceeded",
  "order_id": "abc-123",
  "symbol": "AAPL",
  "checks": [
    {"name": "time_check", "status": "PASSED", "reason": "market_open"},
    {"name": "kill_switch_check", "status": "PASSED", "reason": "kill_switch_ok"},
    {"name": "symbol_check", "status": "PASSED", "reason": "symbol_allowed"},
    {"name": "order_sanity_check", "status": "PASSED", "reason": "order_sane"},
    {"name": "position_limit_check", "status": "PASSED", "reason": "position_within_limit"},
    {"name": "portfolio_exposure_check", "status": "PASSED", "reason": "portfolio_exposure_ok"},
    {"name": "daily_loss_check", "status": "FAILED", "reason": "daily_loss_exceeded",
     "details": {"realized": "-800.00", "unrealized": "-250.00", "total": "-1050.00", "limit": "-1000.00"}},
    {"name": "trade_count_check", "status": "SKIPPED", "reason": "skipped_after_failure"},
    {"name": "buying_power_check", "status": "SKIPPED", "reason": "skipped_after_failure"},
    {"name": "max_order_value_check", "status": "SKIPPED", "reason": "skipped_after_failure"},
    {"name": "duplicate_order_check", "status": "SKIPPED", "reason": "skipped_after_failure"}
  ]
}
```

### Live vs. Paper Risk Configuration

```yaml
# Paper trading (dev/test): Relaxed limits
risk:
  max_position_size_per_symbol: 100
  max_portfolio_exposure: "0.8"
  max_daily_loss: "1000"
  max_trades_per_day: 20
  kill_switch_daily_loss_pct: "0.05"

# Live trading: Conservative limits
risk:
  max_position_size_per_symbol: 50
  max_portfolio_exposure: "0.6"
  max_daily_loss: "500"
  max_trades_per_day: 10
  kill_switch_daily_loss_pct: "0.03"
```

---

## 10. Deep Dive: Order Manager

### Responsibility

Translate trading signals into broker orders, manage the full order lifecycle, handle partial fills, bracket orders (entry + stop-loss + take-profit), and maintain internal position state.

### Order Lifecycle State Machine

```
                ┌──────────────────────────────────────────────────┐
                │              Order Lifecycle                       │
                │                                                    │
 Signal ───▶ Construct Order ───▶ Risk Manager ──FAIL──▶ LOG + ALERT│
                │                      │                             │
                │                   APPROVE                          │
                │                      │                             │
                │            Execution Gateway ──REJECT──▶ LOG + ALERT
                │                      │                             │
                │                   ACCEPT                           │
                │                      │                             │
                │              Order is OPEN                         │
                │                      │                             │
                │         ┌────────────┼───────────────┐             │
                │         │            │               │             │
                │    Partial Fill   Full Fill      Cancelled          │
                │         │            │               │             │
                │    Update qty    Update Position  Clean up          │
                │    Check done    Notify Strategy  Notify Strategy   │
                │                  Update P&L                        │
                └──────────────────────────────────────────────────┘
```

### Position Tracking

The Order Manager maintains a `PositionTracker` that updates positions based on fills. Positions are keyed by symbol:

```python
class Position(BaseModel):
    symbol: str
    quantity: Decimal       # Positive = long, negative = short
    avg_entry_price: Decimal
    current_price: Decimal
    unrealized_pnl: Decimal  # (current_price - avg_entry) * quantity
    realized_pnl: Decimal    # Accumulated from closed trades
    strategy_id: str | None
```

### Bracket Orders

When a strategy signals ENTRY_LONG with stop_loss and take_profit, the Order Manager constructs a bracket:

1. **Entry order** (e.g., market buy 10 shares of AAPL)
2. **Stop-loss order** (e.g., stop sell at $147)
3. **Take-profit order** (e.g., limit sell at $157.50)

The stop and take-profit form an OCO (One-Cancels-Other) pair. When either fills, the other is automatically cancelled. Alpaca supports this natively.

### Client Order ID for Deduplication

Every order carries a `client_order_id` (UUID). If the system crashes after sending an order but before recording the response, on restart it can check whether the order was received by querying Alpaca with the `client_order_id`. Alpaca rejects duplicate `client_order_id`s, preventing double-sends.

---

## 11. Deep Dive: Execution Gateway

### Responsibility

The Execution Gateway is the **only component that talks to the broker**. It implements the Broker Adapter pattern — an abstract interface that can be backed by Alpaca, Interactive Brokers, or any other broker.

### The Adapter Pattern

```python
class BrokerAdapter(ABC):
    async def connect(self) -> bool: ...
    async def disconnect(self) -> None: ...
    async def get_account(self) -> AccountInfo: ...
    async def get_positions(self) -> list[Position]: ...
    async def submit_order(self, order: Order) -> BrokerOrderResult: ...
    async def cancel_order(self, broker_order_id: str) -> bool: ...
    async def get_order_status(self, broker_order_id: str) -> OrderStatus: ...
    async def subscribe_order_updates(self, callback: OrderUpdateHandler) -> None: ...
```

If we switch from Alpaca to Interactive Brokers, we rewrite only this adapter. All other components use the internal `Order`, `Position`, and `AccountInfo` models.

### Rate Limiter

Alpaca allows 200 order requests per minute. Our rate limiter uses a sliding window algorithm:

```python
class RateLimiter:
    def __init__(self, max_calls: int = 200, interval_seconds: float = 60.0):
        self._calls: deque[float] = deque()

    async def acquire(self):
        while True:
            now = time.monotonic()
            # Remove calls outside the window
            while self._calls and (now - self._calls[0]) >= self._interval:
                self._calls.popleft()
            if len(self._calls) < self._max_calls:
                self._calls.append(now)
                return
            # Wait for the oldest call to expire
            wait_for = self._interval - (now - self._calls[0])
            await asyncio.sleep(wait_for)
```

### Circuit Breaker

If the broker API returns consecutive errors, the circuit breaker opens to prevent hammering a failing service:

```python
class CircuitBreaker:
    def __init__(self, threshold: int = 3):
        self._error_count = 0
        self._open = False

    def record_error(self, exc: Exception):
        self._error_count += 1
        if self._error_count >= self._threshold:
            self._open = True
            self._alerter.send_broker_alert(
                title="Broker circuit breaker opened",
                message=f"{self._error_count} consecutive errors",
            )

    def record_success(self):
        self._error_count = 0

    def assert_closed(self):
        if self._open:
            raise CircuitBreakerOpenError("Broker circuit breaker is open")
```

The circuit breaker is critical because blindly retrying order submissions against a failing broker could create duplicate orders or miss fills.

---

## 12. Deep Dive: Event Bus

### Responsibility

The Event Bus provides durable, ordered event delivery between components. It is the backbone of the system's observability and decoupling.

### Implementation: Redis Streams

We use Redis Streams (not Pub/Sub) because:

| Feature | Redis Pub/Sub | Redis Streams | Kafka |
|---|---|---|---|
| Persistence | No | Yes | Yes |
| Consumer groups | No | Yes | Yes |
| Replay/redelivery | No | Yes | Yes |
| Ordering guarantee | Per-channel | Per-stream | Per-partition |
| Operational complexity | Low | Low | High (ZK, brokers) |
| Suitable for our scale | No (data loss) | Yes | Overkill |

### Stream Topology

```
┌──────────────────────────────────────────────────────────┐
│                     Redis Streams                         │
│                                                           │
│  market_data ─── Consumer Group: strategy-engine          │
│               ── Consumer Group: event-store               │
│                                                           │
│  signals ─────── Consumer Group: order-manager             │
│               ── Consumer Group: event-store               │
│                                                           │
│  orders ──────── Consumer Group: strategy-engine (fills)   │
│               ── Consumer Group: notification-service       │
│               ── Consumer Group: event-store               │
│                                                           │
│  positions ──── Consumer Group: notification-service       │
│               ── Consumer Group: event-store               │
│                                                           │
│  risk ────────── Consumer Group: notification-service       │
│               ── Consumer Group: event-store               │
│                                                           │
│  system ──────── Consumer Group: notification-service       │
│               ── Consumer Group: event-store               │
│                                                           │
│  MAXLEN: ~100,000 per stream (approximate trimming)       │
└──────────────────────────────────────────────────────────┘
```

### Event Serialization

Events are serialized as flat string maps for XADD:

```python
def _serialize_event(event: Event) -> dict[str, str]:
    return {
        "id": event.id,
        "event_type": event.event_type.value,
        "timestamp": event.timestamp.isoformat(),
        "source": event.source,
        "correlation_id": event.correlation_id,
        "payload": json.dumps(event.payload, default=str),
        "strategy_id": event.strategy_id or "",
        "symbol": event.symbol or "",
    }
```

### Fallback: File-Based Logging

If Redis goes down, events fall back to a JSONL file:

```python
def _write_fallback(self, stream: str, event: Event) -> str:
    record = {"stream": stream, "fallback_timestamp": datetime.now(UTC).isoformat(),
              **self._serialize_event(event)}
    with open(self._fallback_path, "a") as f:
        f.write(json.dumps(record) + "\n")
    return f"fallback-{event.id}"
```

This ensures the hot path (data → signal → order) never blocks on Redis availability. Trading continues; audit logging is degraded but not lost.

### Reconnection with Exponential Backoff

```python
async def _consume_loop(self, sub: Subscription):
    reconnect_delay = 1.0  # Start at 1 second
    while self._running:
        try:
            messages = await self._read_messages(sub)
            if messages:
                reconnect_delay = 1.0  # Reset on success
                for msg_id, fields in messages:
                    await self._dispatch(sub, msg_id, fields)
        except (RedisConnectionError, RedisTimeoutError):
            self._connected = False
            await asyncio.sleep(reconnect_delay)
            reconnect_delay = min(reconnect_delay * 2, 30.0)  # Cap at 30 seconds
            await self._connect()
```

---

## 13. Deep Dive: Event Store

### Responsibility

Persist every event for audit, replay, debugging, and reporting. The Event Store writes to PostgreSQL asynchronously (via the event bus consumer group).

### Schema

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

### Scale Estimation

For a moderately active system (5 symbols, 5-minute bars, 5-10 trades/day):

| Event Type | Volume/Day |
|---|---|
| BAR_ARRIVED | 5 symbols × 78 bars/day × 1 = 390 |
| QUOTE_UPDATED | ~5,000-50,000 (depends on tick subscriptions) |
| SIGNAL_GENERATED | 5-20 |
| ORDER_SUBMITTED/FILLED | 10-40 |
| Risk checks, system events | ~200 |
| **Total** | **~6,000-51,000 events/day** |

At 51K events/day × 252 trading days = ~12.8M events/year. Each event averages ~500 bytes of JSONB payload → **~6.4 GB/year**. A single PostgreSQL instance handles this easily. Partition by month for archival.

---

## 14. Deep Dive: Notification Service

### Responsibility

Subscribe to event bus streams, match events against routing rules, apply rate limiting, and dispatch to configured channels (FCM push, SendGrid email, Twilio SMS).

### Routing Rules

Defined in code, matching the blueprint's notification matrix:

| Event | Priority | Channels |
|---|---|---|
| `ORDER_FILLED` | Normal | Push |
| `POSITION_CLOSED` (P&L > threshold) | Normal | Push + In-App |
| `RISK_CHECK_FAILED` (daily loss approaching) | High | Push + SMS |
| `KILL_SWITCH_ACTIVATED` | Critical | Push + SMS + Email |
| `SYSTEM_ERROR` / `DATA_DISCONNECTED` | Critical | Push + SMS |
| `EOD_REPORT_READY` | Low | Email |

### Rate Limiting for Bursty Events

If the strategy fills 20 orders in a minute, we don't want 20 separate push notifications. The `NotificationRateLimiter` batches non-critical events:

```python
class NotificationRateLimiter:
    def should_send_immediately(self, notification: Notification) -> bool:
        # Critical alerts are NEVER batched
        if notification.priority == NotificationPriority.CRITICAL:
            return True
        # Normal/low are buffered and batched
        return False

    def buffer(self, notification: Notification):
        self._buffers[notification.event_type].append(notification)
```

A periodic flush task (every 30 seconds) creates batch summaries:

```
"5 ORDER_FILLED events — Batched notifications for: AAPL, MSFT"
```

### Channel Implementation

```python
class FCMSender(ChannelSender):
    """Firebase Cloud Messaging — push notifications to mobile."""
    async def send(self, notification: Notification) -> DeliveryResult: ...

class SendGridSender(ChannelSender):
    """SendGrid — email notifications."""
    async def send(self, notification: Notification) -> DeliveryResult: ...

class TwilioSender(ChannelSender):
    """Twilio — SMS for critical alerts."""
    async def send(self, notification: Notification) -> DeliveryResult: ...
```

---

## 15. Deep Dive: Watchdog Service

### Responsibility

An **independent** health monitor that runs separately from the trading engine (as a Lambda function in a different AWS region or a Docker sidecar). It pings the trading engine's health endpoint and takes emergency action if the engine becomes unresponsive.

### Why a Separate Watchdog?

The trading engine cannot monitor itself — if it's crashed or hung, it can't alert you. The watchdog solves the "who watches the watchers?" problem by running independently with its own credentials.

### Health Check Flow

```
                    ┌─────────────────────────────┐
                    │   Watchdog Service            │
                    │   (Lambda in us-west-2)       │
                    │                               │
                    │   Every 60 seconds:           │
                    │   GET /health/ready            │
                    │                               │
                    │   Healthy?                     │
                    │     ├── Yes: reset counter     │
                    │     └── No: increment counter  │
                    │                               │
                    │   Counter >= 3?               │
                    │     ├── No: wait, retry       │
                    │     └── Yes: EMERGENCY        │
                    │           │                   │
                    │           ├── SMS + Push alert │
                    │           ├── Cancel all orders│
                    │           ├── Close positions  │
                    │           └── Restart container│
                    └─────────────────────────────┘
```

### Emergency Actions

The watchdog has escalating responses:

1. **Alert** (always): SMS + push notification to the operator.
2. **Emergency Close** (configurable): Use the watchdog's own Alpaca API key (scoped to `watchdog` — read + emergency close only) to cancel all orders and close all positions directly.
3. **Container Restart** (configurable): Trigger `docker restart` on the trading engine container.

```python
class DefaultAlpacaEmergencyClient:
    async def cancel_all_orders(self) -> int:
        api_key, api_secret = self.secrets_provider.get_scoped_credentials(APIKeyScope.WATCHDOG)
        client = TradingClient(api_key, api_secret, paper=self.paper)
        cancelled = client.cancel_orders()
        return len(cancelled) if cancelled else 0

    async def close_all_positions(self) -> int:
        client = TradingClient(api_key, api_secret, paper=self.paper)
        closed = client.close_all_positions(cancel_orders=True)
        return len(closed) if closed else 0
```

### Cross-Region Resilience

The watchdog Lambda is deployed in **us-west-2**, while the trading engine is in **us-east-1**. If the entire us-east-1 region goes down, the watchdog can still:
- Detect the failure
- Alert the operator
- Close positions via Alpaca's API (which is not in a single AWS region)

---

## 16. Deep Dive: Position Reconciliation

### Responsibility

Verify that the system's internal position state matches the broker's reported positions. The **broker is always the source of truth**.

### Reconciliation Schedule

| Trigger | When | Purpose |
|---|---|---|
| Startup | On system boot | Detect positions opened outside the system (manual trades) |
| Periodic | Every 60 minutes during market hours | Detect missed fills or state drift |
| End-of-Day | 10 minutes after market close | Final verification, catch any last-second fills |

### Discrepancy Detection

```python
def _find_discrepancies(self, internal, broker):
    discrepancies = []
    for symbol in set(internal) | set(broker):
        internal_qty = internal.get(symbol, 0)
        broker_qty = broker.get(symbol, 0)
        if internal_qty != broker_qty:
            discrepancies.append(PositionDiscrepancy(
                symbol=symbol,
                issue="quantity_mismatch",
                internal_quantity=internal_qty,
                broker_quantity=broker_qty,
            ))
        elif internal_qty != 0:
            # Check avg entry price (with 4 decimal precision tolerance)
            if round(internal_avg, 4) != round(broker_avg, 4):
                discrepancies.append(PositionDiscrepancy(
                    symbol=symbol,
                    issue="avg_entry_mismatch",
                    ...
                ))
    return discrepancies
```

### Response to Discrepancies

Configurable escalation:
1. **Alert** (default): Log + send notification.
2. **Kill switch** (optional): If `trigger_kill_switch_on_discrepancy: true`, immediately halt trading. This is conservative but safe — a discrepancy means something unexpected happened, and continuing to trade with wrong position state is dangerous.

---

## 17. Deep Dive: API Server and Mobile App

### API Server: FastAPI

FastAPI was chosen for:
- **Async native**: Built on Starlette/uvicorn with native asyncio support — critical for WebSocket connections and non-blocking DB queries.
- **Pydantic integration**: Our domain models are already Pydantic — automatic request/response validation.
- **Automatic OpenAPI**: Interactive docs at `/docs` for development.
- **Performance**: On par with Node.js/Go for I/O-bound workloads.

### Security Layers

```
Request
    │
    ▼
Rate Limiter ────── 120 req/min + 30 burst (exempt: /health, /metrics)
    │
    ▼
JWT Validation ──── 15-minute access tokens, RS256 signing
    │
    ▼
Route Handler
    │
    ├── Normal endpoints: JWT is sufficient
    │
    └── Kill switch: JWT + TOTP verification (6-digit code from authenticator app)
```

### Mobile App Architecture

```
React Native App (Expo)
    │
    ├── Dashboard Screen
    │   └── GET /account (equity, buying_power, daily_pnl)
    │   └── GET /system/status (GREEN/YELLOW/RED)
    │
    ├── Positions Screen
    │   └── GET /positions (list with P&L)
    │   └── POST /positions/{symbol}/close
    │   └── "CLOSE ALL" → POST /kill-switch/activate (MFA required)
    │
    ├── Orders Screen
    │   └── GET /orders (active)
    │   └── DELETE /orders/{id} (cancel)
    │
    ├── Trade Log
    │   └── GET /trades (today's fills)
    │
    └── Kill Switch
        └── POST /kill-switch/activate {totp_code}
        └── Biometric/PIN confirmation before submission
```

### WebSocket for Real-Time Updates

```python
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    # Subscribe to position and order updates from event bus
    # Push to client in real-time
    while True:
        update = await event_bus.next_event()
        await websocket.send_json(update)
```

### Offline Fallback

The mobile app stores a separate read-only Alpaca API key in secure storage (iOS Keychain / Android Keystore). If the server is unreachable, the app can:
- Query positions directly from Alpaca
- Close positions with market orders
- Cancel all open orders

This bypasses the entire system — a last resort when the cloud infrastructure is completely down.

---

## 18. Deep Dive: Monitoring, Metrics, and Logging

### Prometheus Metrics

All metrics are defined as Prometheus instruments:

```python
# Order counts by status
ORDER_COUNT = Counter("algo_orders_total", "Total orders by status", ["status"])

# P&L gauges
PNL_REALIZED = Gauge("algo_pnl_realized_dollars", "Realized P&L in dollars")
PNL_UNREALIZED = Gauge("algo_pnl_unrealized_dollars", "Unrealized P&L in dollars")
PNL_DAILY_TOTAL = Gauge("algo_pnl_daily_total_dollars", "Daily total P&L")

# Latency histograms (tuned for trading latency)
LATENCY_DATA_TO_SIGNAL = Histogram(
    "algo_latency_data_to_signal_seconds",
    "Data arrival to signal generation",
    buckets=(0.0001, 0.0005, 0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0),
)
LATENCY_SIGNAL_TO_ORDER = Histogram(
    "algo_latency_signal_to_order_seconds",
    "Signal generation to order submission",
    buckets=...,
)

# Risk metrics
RISK_BREACHES = Counter("algo_risk_breaches_total", "Risk check failures", ["check"])
KILL_SWITCH_ACTIVE = Gauge("algo_kill_switch_active", "1=active, 0=inactive")
DAILY_LOSS_RATIO = Gauge("algo_daily_loss_ratio", "Current loss / max limit (0.0 to 1.0+)")

# Error counts
ERROR_COUNT = Counter("algo_errors_total", "Errors by category", ["category"])

# Position gauges
POSITIONS_ACTIVE = Gauge("algo_positions_active_count", "Active positions")
POSITIONS_TOTAL_EXPOSURE = Gauge("algo_positions_total_exposure_dollars", "Total exposure")
```

### Grafana Dashboard Panels

```
┌─────────────────────────────────────────────────────────────────────┐
│  ALGO TRADING DASHBOARD                                             │
│                                                                     │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌────────────┐│
│  │ Daily P&L    │ │ Active       │ │ Kill Switch  │ │ System     ││
│  │ +$342.50     │ │ Positions: 3 │ │ ⬤ INACTIVE  │ │ ⬤ GREEN   ││
│  │ ▲ +1.2%      │ │ Exposure: 62%│ │              │ │ Uptime: 99%││
│  └──────────────┘ └──────────────┘ └──────────────┘ └────────────┘│
│                                                                     │
│  ┌──────────────────────────────┐ ┌──────────────────────────────┐ │
│  │ Latency Distribution         │ │ Orders by Status (Today)     │ │
│  │                              │ │                              │ │
│  │  p50: 2.3ms    p99: 45ms    │ │  FILLED: 8  REJECTED: 1     │ │
│  │  ████████████░░░░░░░░░░░░░  │ │  CANCELLED: 2  PENDING: 1   │ │
│  │  data→signal: 0.8ms         │ │                              │ │
│  │  signal→order: 12ms         │ │                              │ │
│  │  order→fill: 28ms           │ │                              │ │
│  └──────────────────────────────┘ └──────────────────────────────┘ │
│                                                                     │
│  ┌──────────────────────────────┐ ┌──────────────────────────────┐ │
│  │ Daily Loss Ratio             │ │ Risk Breaches                │ │
│  │                              │ │                              │ │
│  │  ██████░░░░░░░░░░ 43%/100%  │ │  position_limit: 0          │ │
│  │  (of max daily loss)         │ │  daily_loss: 0              │ │
│  │  ████░░░░░░░░░░░░ 28%/100%  │ │  duplicate: 1              │ │
│  │  (of kill switch threshold)  │ │  buying_power: 0            │ │
│  └──────────────────────────────┘ └──────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────┘
```

### Structured Logging

All logging is structured JSON with category-based routing:

```python
# Logger categories: DATA, STRATEGY, ORDER, RISK, SYSTEM
logger = get_logger("ORDER")

logger.info(
    "order_submitted",           # Event name
    order_id="abc-123",          # Structured fields
    symbol="AAPL",
    side="BUY",
    quantity="10",
    type="MARKET",
    strategy_id="sma_crossover",
    signal_id="def-456",
)
```

Output:
```json
{
  "timestamp": "2026-03-20T14:32:15.123456+00:00",
  "level": "INFO",
  "category": "ORDER",
  "event": "order_submitted",
  "order_id": "abc-123",
  "symbol": "AAPL",
  "side": "BUY",
  "quantity": "10",
  "type": "MARKET",
  "strategy_id": "sma_crossover",
  "signal_id": "def-456"
}
```

Log rotation: 100 MB per file, 5 backup files. JSON logs ship to Grafana Loki for centralized querying.

### CloudWatch Alarms

| Alarm | Threshold | Action |
|---|---|---|
| EC2 CPU | > 80% for 5 min | SNS notification |
| EC2 StatusCheck | Failed | SNS + auto-restart |
| Disk usage | > 80% | SNS notification |
| Application errors | > 10/minute | SNS notification |
| RDS CPU | > 70% | SNS notification |
| Redis memory | > 80% | SNS notification |

---

## 19. Deep Dive: Security Architecture

### Threat Model

| Threat | Impact | Mitigation |
|---|---|---|
| **API key compromise** | Attacker drains brokerage account | Keys in Secrets Manager, 3 scoped key pairs, quarterly rotation |
| **Strategy IP theft** | Competitive advantage lost | Private repo, 2FA on GitHub, encrypted instance storage |
| **System availability attack** | Missed trades during market hours | Private subnet, security groups, WAF on ALB |
| **Man-in-the-middle** | Order interception or manipulation | TLS 1.3 everywhere, certificate pinning in mobile app |

### Scoped API Key Architecture

```
┌────────────────────────────────────────────────────────────────┐
│                     AWS Secrets Manager                         │
│                                                                 │
│  Secret: algo-trading/secrets                                  │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │                                                         │   │
│  │  trading_engine:                                        │   │
│  │    api_key: "PKXXXXXXXXXX"       ← Full permissions     │   │
│  │    api_secret: "XXXXXXXX"          (read/write/trade)   │   │
│  │                                                         │   │
│  │  mobile_app:                                            │   │
│  │    api_key: "PKYYYYYYYYYY"       ← Read + close only    │   │
│  │    api_secret: "YYYYYYYY"          (no new orders)      │   │
│  │                                                         │   │
│  │  watchdog:                                              │   │
│  │    api_key: "PKZZZZZZZZZZ"       ← Read + emergency    │   │
│  │    api_secret: "ZZZZZZZZ"          close only           │   │
│  │                                                         │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                                                 │
│  Cache TTL: 300 seconds (5 minutes)                            │
│  Rotation: Quarterly                                           │
└────────────────────────────────────────────────────────────────┘
```

### Network Security

```
Internet
    │
    ▼
ALB (Public Subnet) ──── HTTPS only, WAF rules
    │
    ▼ (Port 8000)
EC2 Trading Engine (Private Subnet)
    │
    ├──▶ RDS PostgreSQL (Private Subnet, SG: port 5432 from EC2 only)
    ├──▶ ElastiCache Redis (Private Subnet, SG: port 6379 from EC2 only)
    └──▶ NAT Gateway ──▶ Internet (outbound only: Alpaca API, FCM, SendGrid, Twilio)
```

The trading engine has **no public IP**. It can only be reached through the ALB (for the mobile API) or via SSH through a bastion host (which doesn't exist in production — use AWS SSM Session Manager instead).

### Container Security

```dockerfile
# Non-root user
RUN groupadd -r algo && useradd -r -g algo algo
USER algo

# Health check (liveness)
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1
```

The Docker image uses multi-stage builds: build dependencies (gcc, libpq-dev) are discarded in the final image, reducing the attack surface.

---

## 20. Deep Dive: Infrastructure and Deployment

### Terraform Infrastructure

The infrastructure is managed as Terraform modules:

```
infra/
├── main.tf                      # Root module
├── modules/
│   ├── vpc/                     # VPC, subnets, NAT, security groups
│   ├── ec2_trading/             # Trading engine instance
│   ├── rds/                     # PostgreSQL Multi-AZ
│   ├── elasticache/             # Redis
│   ├── alb/                     # Application Load Balancer
│   ├── secrets/                 # Secrets Manager
│   ├── monitoring/              # CloudWatch alarms, Grafana
│   ├── cicd/                    # CodePipeline, CodeBuild
│   └── watchdog_cross_region/   # Lambda in us-west-2
```

### Deployment Pipeline

```
Git push to main
    │
    ▼
GitHub Actions CI
    ├── Lint (ruff)
    ├── Type check (mypy)
    ├── Unit tests (pytest)
    ├── Integration tests (pytest + docker compose)
    │
    ▼
Build Docker image ──▶ Push to ECR
    │
    ▼
Deploy to PAPER TRADING ──▶ Automatic
    │
    ▼
Run for 1 full trading day
    │
    ▼
Manual approval gate (review paper trading signals)
    │
    ▼
Deploy to LIVE ──▶ During non-market hours ONLY
```

**Critical rule**: Never deploy to production during market hours. The Knight Capital disaster was triggered by a flawed deployment during market hours.

### Go-Live Ramp Schedule

Gradual position sizing increase over 4 weeks:

```yaml
# config/golive_week1.yaml — 10% of target size
risk:
  max_position_size_per_symbol: 5     # 10% of 50
  max_portfolio_exposure: "0.1"        # 10% of 60%
  max_daily_loss: "50"                 # 10% of $500
  max_trades_per_day: 3

# config/golive_week4.yaml — Full size
risk:
  max_position_size_per_symbol: 50
  max_portfolio_exposure: "0.6"
  max_daily_loss: "500"
  max_trades_per_day: 10
```

### Environment Configuration Layering

```
base.yaml (shared defaults)
    │
    └── Merged with environment overlay:
        ├── dev.yaml    (local development)
        ├── paper.yaml  (paper trading)
        └── live.yaml   (production)
```

Live environment enforces safety via Pydantic model validators:

```python
@model_validator(mode="after")
def live_safety_checks(self) -> Settings:
    if self.env == Environment.LIVE:
        if not self.trading.enabled:
            raise ValueError("trading.enabled must be true in live environment")
        if not self.risk.trading_hours_only:
            raise ValueError("trading_hours_only must be true in live")
        if "paper" in self.broker.alpaca.base_url:
            raise ValueError("Live environment must not use paper trading URL")
```

---

## 21. Deep Dive: Regulatory Compliance

### Pattern Day Trader (PDT) Rule

If the account is a margin account with < $25,000 equity and makes 4+ day trades in 5 business days, it gets flagged. Our `PDTTracker` module:

```python
class PDTTracker:
    """Track day trades to warn before PDT threshold."""

    def record_round_trip(self, symbol, entry_time, exit_time):
        """A day trade is a buy and sell of the same security on the same day."""
        if entry_time.date() == exit_time.date():
            self._day_trades.append(DayTrade(symbol, entry_time, exit_time))

    def rolling_day_trade_count(self, lookback_days=5) -> int:
        cutoff = date.today() - timedelta(days=lookback_days)
        return sum(1 for t in self._day_trades if t.date >= cutoff)

    def is_pdt_restricted(self, equity: Decimal) -> bool:
        return equity < Decimal("25000") and self.rolling_day_trade_count() >= 4
```

### Wash Sale Rule

The IRS disallows losses on securities repurchased within 30 days. Our `WashSaleDetector` flags these for tax reporting:

```python
class WashSaleDetector:
    def check_wash_sale(self, symbol, loss_date, repurchase_date) -> bool:
        delta = abs((repurchase_date - loss_date).days)
        return delta <= 30  # 30-day wash sale window
```

### Tax Export

The system generates CSV exports for the accountant:

```
date,symbol,action,quantity,price,fees,proceeds,cost_basis
2026-03-15,AAPL,BUY,10,150.00,0.00,,1500.00
2026-03-20,AAPL,SELL,10,157.50,0.00,1575.00,1500.00
```

---

## 22. Scale, Numbers, and Capacity Planning

### Daily Volume Estimates

| Metric | Conservative | Active |
|---|---|---|
| Symbols traded | 5 | 20 |
| Bar timeframe | 5-minute | 1-minute |
| Bars per symbol per day | 78 | 390 |
| Total bars per day | 390 | 7,800 |
| Quotes per day | ~25,000 | ~200,000 |
| Signals per day | 5-10 | 50-100 |
| Orders per day | 10-20 | 50-100 |
| Events per day | ~6,000 | ~250,000 |
| Events per year | ~1.5M | ~63M |
| Data storage per year | ~750 MB | ~31 GB |

### Resource Sizing

| Component | Specification | Utilization |
|---|---|---|
| **EC2** | c5.large (2 vCPU, 4 GB) | CPU: 5-15% sustained, 30-50% during market open/close. Memory: ~500 MB Python process. |
| **RDS PostgreSQL** | db.t3.medium (2 vCPU, 4 GB) | Handles 500 writes/second easily. Our peak is ~4 writes/second. |
| **ElastiCache Redis** | cache.t3.micro (0.5 GB) | Stream data is trimmed at 100K messages per stream. Total memory: < 200 MB. |
| **Network** | Alpaca WebSocket: ~50 KB/s | NAT Gateway: < 1 GB/month outbound. |

### Why Not Horizontal Scale?

This is a single-user, single-account system. Horizontal scaling introduces dangerous split-brain problems:
- Two instances could both decide to buy AAPL simultaneously → double the intended position.
- Distributed consensus (Raft, ZooKeeper) adds latency and complexity.
- The bottleneck is network latency to the broker (15-20ms), not compute.

A single c5.large handles our workload with 90%+ headroom. If we ever need more capacity, we scale *vertically* to c5.xlarge before considering any distributed architecture.

---

## 23. Failure Modes and Disaster Recovery

### Failure Response Matrix

| Failure | Detection | Automated Response | Manual Response |
|---|---|---|---|
| **Trading engine crash** | Watchdog health check (3 consecutive failures) | SMS alert + emergency close + container restart | Open mobile app, verify positions |
| **WebSocket disconnect** | ConnectionError in data handler | Exponential backoff reconnect, REST gap-fill | None needed if auto-reconnect works |
| **Broker API 500 errors** | Circuit breaker (3 consecutive errors) | Stop sending orders, alert | Investigate via Alpaca status page |
| **Database down** | Health check /health/ready | File-based fallback logging, alert | Trading continues, audit trail degraded |
| **Redis down** | Health check, connection errors | In-process event fallback, JSONL file | Trading continues on hot path |
| **AWS us-east-1 outage** | Watchdog in us-west-2 detects failure | Emergency close via Alpaca API | Use mobile app direct-to-Alpaca fallback |
| **Kill switch auto-trigger** | Daily loss > 5% of equity | Cancel all, close all, disable trading | Review event log, decide whether to re-enable |
| **Position discrepancy** | Reconciliation check | Alert (optionally kill switch) | Investigate discrepancy, reconcile manually |
| **Disk full** | CloudWatch alarm at 80% | Alert | Log rotation configured (100 MB × 5 files) |

### Recovery Procedures

**Trading engine restart recovery:**
1. Boot sequence: connect to broker, fetch account state.
2. Reconcile: compare broker positions with last known internal state.
3. Restore strategy state from serialized JSON files.
4. Provide warmup bars (last 50-100 bars) to strategies via `on_start()`.
5. Resume normal operation.

The critical insight: **the broker is the source of truth**. On restart, we always query the broker for current positions and open orders. We never rely solely on local state.

---

## 24. Testing Strategy

### Test Pyramid

```
                    ╔══════════╗
                    ║  E2E (5) ║  Full system against Alpaca paper sandbox
                    ╠══════════╣
                  ╔══════════════╗
                  ║ Integration  ║  Component interactions with test DB + Redis
                  ║    (50+)     ║
                  ╠══════════════╣
              ╔══════════════════════╗
              ║      Unit (500+)     ║  Strategy logic, risk checks, P&L calcs
              ╚══════════════════════╝
```

### What We Test

**Strategy logic:**
```python
def test_sma_crossover_golden_cross():
    """Given 30+ bars where fast SMA crosses above slow SMA,
    strategy should emit ENTRY_LONG signal."""
    strategy = SMACrossover(config)
    # Feed warmup bars to prime indicators
    for bar in warmup_bars:
        strategy.on_bar("AAPL", bar)
    # Feed the crossover bar
    signals = strategy.on_bar("AAPL", crossover_bar)
    assert len(signals) == 1
    assert signals[0].signal_type == SignalType.ENTRY_LONG
    assert signals[0].stop_loss < crossover_bar.close
    assert signals[0].take_profit > crossover_bar.close
```

**Risk manager — each of 11 checks individually:**
```python
def test_daily_loss_exceeded():
    """When daily P&L breaches the limit, orders are rejected."""
    state = PortfolioState(
        daily_realized_pnl=Decimal("-800"),
        daily_unrealized_pnl=Decimal("-250"),  # Total: -$1,050
    )
    decision = risk_manager.evaluate(order, state)
    assert not decision.approved
    assert decision.reason == "daily_loss_exceeded"
    assert decision.checks[6].name == "daily_loss_check"
    assert decision.checks[6].status == RiskCheckStatus.FAILED
```

**Position tracking after partial fills:**
```python
def test_partial_fill_updates_position():
    """Buy 100, partial fill 60, then fill remaining 40.
    Average price should be weighted correctly."""
    # Fill 60 at $150.00
    order_manager.process_fill(order_id, filled_qty=60, avg_price=Decimal("150.00"))
    assert position.quantity == Decimal("60")
    assert position.avg_entry_price == Decimal("150.00")

    # Fill remaining 40 at $151.00
    order_manager.process_fill(order_id, filled_qty=40, avg_price=Decimal("151.00"))
    assert position.quantity == Decimal("100")
    # Weighted avg: (60*150 + 40*151) / 100 = $150.40
    assert position.avg_entry_price == Decimal("150.40")
```

**Reconciliation discrepancy detection:**
```python
def test_reconciliation_detects_quantity_mismatch():
    """When broker shows 50 shares but internal state shows 40,
    reconciliation should report a discrepancy."""
    internal_positions = {"AAPL": Position(symbol="AAPL", quantity=40)}
    broker_positions = [Position(symbol="AAPL", quantity=50)]
    result = reconciler.reconcile(reason="test")
    assert not result.ok
    assert result.discrepancies[0].issue == "quantity_mismatch"
```

**Replay tests:**
```python
def test_deterministic_replay():
    """Record a day's market data, replay through the system,
    verify identical signals are produced."""
    recorded_bars = load_recording("2026-03-15.jsonl")
    signals_run_1 = replay(strategy, recorded_bars)
    signals_run_2 = replay(strategy, recorded_bars)
    assert signals_run_1 == signals_run_2  # Deterministic
```

---

## 25. Cost Analysis

### Monthly Infrastructure Costs

| Service | Configuration | Monthly Cost |
|---|---|---|
| EC2 (trading engine) | c5.large, 1-year reserved | ~$60 |
| RDS PostgreSQL | db.t3.medium, Multi-AZ | ~$65 |
| ElastiCache Redis | cache.t3.micro | ~$15 |
| ALB | For mobile API | ~$20 |
| NAT Gateway | Outbound traffic | ~$35 |
| S3 | Log archives, backups | ~$5 |
| Secrets Manager | 3-5 secrets | ~$2 |
| CloudWatch | Alarms, metrics, logs | ~$10 |
| Lambda (watchdog) | ~1,000 invocations/day | ~$1 |
| **AWS Total** | | **~$213/month** |

### Monthly Service Costs

| Service | Usage | Monthly Cost |
|---|---|---|
| Alpaca | Trading + data (included with account) | $0 |
| SendGrid | Free tier (100 emails/day) | $0 |
| Twilio | ~50 SMS/month | ~$5 |
| Firebase (FCM) | Free tier | $0 |
| GitHub | Private repo (free tier) | $0 |
| Apple Developer | iOS distribution | ~$8 ($99/year) |
| **Services Total** | | **~$13/month** |

### Total: ~$226/month

This is less than what most traders lose on a single emotionally-driven bad trade. The system pays for itself if it prevents even one impulsive decision.

### Cost Optimization Opportunities

- **Reserved Instances**: 1-year reserved EC2 saves ~40% vs. on-demand.
- **Spot for non-critical**: Run paper trading on spot instances.
- **Right-sizing**: Start with t3.medium for MVP, upgrade to c5.large for production.
- **S3 lifecycle policies**: Move logs older than 90 days to Glacier.

---

## Summary: Why This Design Works

This system is deliberately **not** over-engineered. Every component exists because it solves a specific problem:

| Component | Problem It Solves |
|---|---|
| Event-driven architecture | Audit trail, replay, debugging, decoupling |
| Synchronous hot path | Predictable latency, atomic risk-check-and-execute |
| Plugin strategy contract | Testability, backtestability, swappability |
| 11-step risk pipeline | Defense against strategy bugs, configuration errors, market chaos |
| Kill switch (manual + auto) | Last resort when everything goes wrong |
| Watchdog (cross-region) | Who watches the watchers? |
| Position reconciliation | Broker is source of truth; detect drift |
| Scoped API keys | Principle of least privilege; limit blast radius |
| Gradual ramp schedule | Start at 10% size; verify before increasing |

The system embodies a philosophy: **be paranoid about what can go wrong, be conservative about how much capital is at risk, and be obsessive about observability**. Every decision is logged, every risk check leaves a trace, every component can be independently verified.

The architecture respects the Three Laws of Trading System Development:
1. **The market is hostile** → Multiple failure modes and mitigations for each.
2. **Bugs cost real money instantly** → 11 risk checks, kill switch, paper-first deployment.
3. **You are the weakest link** → The system protects the operator from themselves via guardrails, MFA on dangerous actions, and gradual ramp-up.

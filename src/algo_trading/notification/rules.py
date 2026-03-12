"""Default notification routing rules per blueprint §10.3.

Maps event types to priority levels and delivery channels:
- Order filled → Push (NORMAL)
- Position closed → Push (NORMAL)
- Daily loss approaching → Push + SMS (HIGH)
- Daily loss limit hit → Push + SMS + Email (CRITICAL)
- Kill switch activated → Push + SMS + Email (CRITICAL)
- Kill switch reset → Push (NORMAL)
- System error / connectivity lost → Push + SMS (CRITICAL)
- Data disconnected → Push + SMS (HIGH)
- Risk check failed → Push (NORMAL)
- System started/stopped → Email (LOW)
"""

from __future__ import annotations

from algo_trading.notification.models import (
    NotificationChannel,
    NotificationPriority,
    RoutingRule,
)
from algo_trading.shared.models import EventType

# The canonical set of routing rules derived from the blueprint.
DEFAULT_RULES: list[RoutingRule] = [
    # --- Order fills (batch-eligible, normal priority) ---
    RoutingRule(
        event_type=EventType.ORDER_FILLED,
        priority=NotificationPriority.NORMAL,
        channels=[NotificationChannel.PUSH],
        title_template="Order Filled",
        body_template="{symbol}: {filled_qty} shares @ ${avg_fill_price}",
    ),
    RoutingRule(
        event_type=EventType.ORDER_PARTIALLY_FILLED,
        priority=NotificationPriority.LOW,
        channels=[NotificationChannel.PUSH],
        title_template="Partial Fill",
        body_template="{symbol}: {filled_qty} shares filled",
    ),
    RoutingRule(
        event_type=EventType.ORDER_REJECTED,
        priority=NotificationPriority.HIGH,
        channels=[NotificationChannel.PUSH, NotificationChannel.SMS],
        title_template="Order Rejected",
        body_template="{symbol}: {reason}",
    ),
    # --- Position events ---
    RoutingRule(
        event_type=EventType.POSITION_CLOSED,
        priority=NotificationPriority.NORMAL,
        channels=[NotificationChannel.PUSH],
        title_template="Position Closed",
        body_template="{symbol}: P&L ${realized_pnl}",
    ),
    # --- Risk events (daily loss approaching = HIGH) ---
    RoutingRule(
        event_type=EventType.RISK_CHECK_FAILED,
        priority=NotificationPriority.NORMAL,
        channels=[NotificationChannel.PUSH],
        title_template="Risk Check Failed",
        body_template="{symbol}: {reason}",
    ),
    # --- Kill switch (CRITICAL — all channels) ---
    RoutingRule(
        event_type=EventType.KILL_SWITCH_ACTIVATED,
        priority=NotificationPriority.CRITICAL,
        channels=[
            NotificationChannel.PUSH,
            NotificationChannel.SMS,
            NotificationChannel.EMAIL,
        ],
        title_template="KILL SWITCH ACTIVATED",
        body_template="Trading halted: {reason}",
    ),
    RoutingRule(
        event_type=EventType.KILL_SWITCH_RESET,
        priority=NotificationPriority.NORMAL,
        channels=[NotificationChannel.PUSH],
        title_template="Kill Switch Reset",
        body_template="Trading re-enabled",
    ),
    # --- System errors (CRITICAL — push + SMS) ---
    RoutingRule(
        event_type=EventType.SYSTEM_ERROR,
        priority=NotificationPriority.CRITICAL,
        channels=[NotificationChannel.PUSH, NotificationChannel.SMS],
        title_template="System Error",
        body_template="{error}",
    ),
    # --- Data connectivity (HIGH — push + SMS) ---
    RoutingRule(
        event_type=EventType.DATA_DISCONNECTED,
        priority=NotificationPriority.HIGH,
        channels=[NotificationChannel.PUSH, NotificationChannel.SMS],
        title_template="Data Feed Disconnected",
        body_template="Market data connection lost",
    ),
    RoutingRule(
        event_type=EventType.DATA_STALE,
        priority=NotificationPriority.HIGH,
        channels=[NotificationChannel.PUSH, NotificationChannel.SMS],
        title_template="Data Feed Stale",
        body_template="No data received for {symbol}",
    ),
    RoutingRule(
        event_type=EventType.DATA_RECONNECTED,
        priority=NotificationPriority.LOW,
        channels=[NotificationChannel.PUSH],
        title_template="Data Feed Reconnected",
        body_template="Market data connection restored",
    ),
    # --- System lifecycle (LOW — email only for EOD summaries) ---
    RoutingRule(
        event_type=EventType.SYSTEM_STARTED,
        priority=NotificationPriority.LOW,
        channels=[NotificationChannel.EMAIL],
        title_template="Trading System Started",
        body_template="System started at {timestamp}",
    ),
    RoutingRule(
        event_type=EventType.SYSTEM_STOPPED,
        priority=NotificationPriority.LOW,
        channels=[NotificationChannel.EMAIL],
        title_template="Trading System Stopped",
        body_template="System stopped at {timestamp}",
    ),
]


def build_rules_index(rules: list[RoutingRule] | None = None) -> dict[str, RoutingRule]:
    """Build a lookup dict from event_type to routing rule.

    Parameters
    ----------
    rules:
        Custom rules list. Defaults to DEFAULT_RULES.

    Returns
    -------
    dict mapping event type string to its RoutingRule.
    """
    rules = rules or DEFAULT_RULES
    return {rule.event_type: rule for rule in rules}

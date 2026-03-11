"""US stock market holiday and early-close calendar.

Provides functions to check whether a given date is a market holiday,
an early-close day (market closes at 1:00 PM ET), or a regular trading day.

The calendar covers fixed and floating US market holidays as observed by
NYSE/NASDAQ. Holidays that fall on Saturday are observed on the preceding
Friday; holidays that fall on Sunday are observed on the following Monday.

This module is self-contained with no external dependencies beyond the
standard library and python-dateutil (already in project deps).
"""

from __future__ import annotations

import datetime
from functools import lru_cache
from typing import NamedTuple

from dateutil.easter import easter


class TradingDay(NamedTuple):
    """Classification of a single calendar date for trading."""

    date: datetime.date
    is_trading_day: bool
    early_close: bool  # True if market closes at 1:00 PM ET
    holiday_name: str | None  # Name of the holiday, if applicable


# ---------------------------------------------------------------------------
# Holiday rules
# ---------------------------------------------------------------------------


def _observe(dt: datetime.date) -> datetime.date:
    """Apply NYSE weekend observation rule.

    Saturday holidays → observed on Friday.
    Sunday holidays → observed on Monday.
    """
    if dt.weekday() == 5:  # Saturday
        return dt - datetime.timedelta(days=1)
    if dt.weekday() == 6:  # Sunday
        return dt + datetime.timedelta(days=1)
    return dt


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> datetime.date:
    """Return the nth occurrence of weekday in month/year.

    weekday: 0=Monday ... 6=Sunday
    n: 1-based (1=first, 2=second, etc.)
    """
    first_day = datetime.date(year, month, 1)
    # Days until the first occurrence of the target weekday
    days_ahead = (weekday - first_day.weekday()) % 7
    first_occurrence = first_day + datetime.timedelta(days=days_ahead)
    return first_occurrence + datetime.timedelta(weeks=n - 1)


def _last_weekday(year: int, month: int, weekday: int) -> datetime.date:
    """Return the last occurrence of weekday in month/year."""
    # Start from the last day of the month
    if month == 12:
        last_day = datetime.date(year + 1, 1, 1) - datetime.timedelta(days=1)
    else:
        last_day = datetime.date(year, month + 1, 1) - datetime.timedelta(days=1)
    days_back = (last_day.weekday() - weekday) % 7
    return last_day - datetime.timedelta(days=days_back)


@lru_cache(maxsize=10)
def get_holidays(year: int) -> dict[datetime.date, str]:
    """Return a dict mapping observed holiday dates to names for a given year.

    Covers all NYSE-observed holidays:
    - New Year's Day (Jan 1)
    - Martin Luther King Jr. Day (3rd Monday in January)
    - Presidents' Day (3rd Monday in February)
    - Good Friday (Friday before Easter)
    - Memorial Day (Last Monday in May)
    - Juneteenth (June 19) — observed since 2022
    - Independence Day (July 4)
    - Labor Day (1st Monday in September)
    - Thanksgiving Day (4th Thursday in November)
    - Christmas Day (December 25)
    """
    holidays: dict[datetime.date, str] = {}

    # New Year's Day
    holidays[_observe(datetime.date(year, 1, 1))] = "New Year's Day"

    # MLK Day — 3rd Monday in January
    holidays[_nth_weekday(year, 1, 0, 3)] = "Martin Luther King Jr. Day"

    # Presidents' Day — 3rd Monday in February
    holidays[_nth_weekday(year, 2, 0, 3)] = "Presidents' Day"

    # Good Friday — Friday before Easter Sunday
    easter_date = easter(year)
    good_friday = easter_date - datetime.timedelta(days=2)
    holidays[good_friday] = "Good Friday"

    # Memorial Day — Last Monday in May
    holidays[_last_weekday(year, 5, 0)] = "Memorial Day"

    # Juneteenth — June 19 (observed since 2022)
    if year >= 2022:
        holidays[_observe(datetime.date(year, 6, 19))] = "Juneteenth"

    # Independence Day — July 4
    holidays[_observe(datetime.date(year, 7, 4))] = "Independence Day"

    # Labor Day — 1st Monday in September
    holidays[_nth_weekday(year, 9, 0, 1)] = "Labor Day"

    # Thanksgiving Day — 4th Thursday in November
    holidays[_nth_weekday(year, 11, 3, 4)] = "Thanksgiving Day"

    # Christmas Day — December 25
    holidays[_observe(datetime.date(year, 12, 25))] = "Christmas Day"

    return holidays


@lru_cache(maxsize=10)
def get_early_close_dates(year: int) -> dict[datetime.date, str]:
    """Return dates when the market closes early (1:00 PM ET).

    NYSE early close days:
    - Day before Independence Day (July 3, if it's a weekday; or July 2 if July 4 is Saturday)
    - Day after Thanksgiving (Black Friday)
    - Christmas Eve (Dec 24, if it's a weekday)
    """
    early_closes: dict[datetime.date, str] = {}
    holidays = get_holidays(year)

    # Day before Independence Day
    july4_observed = _observe(datetime.date(year, 7, 4))
    july3 = july4_observed - datetime.timedelta(days=1)
    # Only if it's a weekday and not itself a holiday
    if july3.weekday() < 5 and july3 not in holidays:
        early_closes[july3] = "Day Before Independence Day"

    # Black Friday — day after Thanksgiving
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    black_friday = thanksgiving + datetime.timedelta(days=1)
    early_closes[black_friday] = "Day After Thanksgiving"

    # Christmas Eve
    dec24 = datetime.date(year, 12, 24)
    if dec24.weekday() < 5 and dec24 not in holidays:
        early_closes[dec24] = "Christmas Eve"

    return early_closes


def classify_date(date: datetime.date) -> TradingDay:
    """Classify a date as a trading day, holiday, or early-close day.

    Args:
        date: The date to classify.

    Returns:
        A TradingDay named tuple with classification details.
    """
    # Weekends are never trading days
    if date.weekday() >= 5:
        return TradingDay(
            date=date,
            is_trading_day=False,
            early_close=False,
            holiday_name="Weekend",
        )

    holidays = get_holidays(date.year)
    if date in holidays:
        return TradingDay(
            date=date,
            is_trading_day=False,
            early_close=False,
            holiday_name=holidays[date],
        )

    early_closes = get_early_close_dates(date.year)
    if date in early_closes:
        return TradingDay(
            date=date,
            is_trading_day=True,
            early_close=True,
            holiday_name=early_closes[date],
        )

    return TradingDay(
        date=date,
        is_trading_day=True,
        early_close=False,
        holiday_name=None,
    )


def is_market_holiday(date: datetime.date) -> bool:
    """Check if a date is a market holiday (market is closed)."""
    return date in get_holidays(date.year)


def is_early_close(date: datetime.date) -> bool:
    """Check if a date is an early-close day (1:00 PM ET close)."""
    return date in get_early_close_dates(date.year)


def is_trading_day(date: datetime.date) -> bool:
    """Check if a date is a regular or early-close trading day."""
    return classify_date(date).is_trading_day


def next_trading_day(date: datetime.date) -> datetime.date:
    """Return the next trading day after the given date."""
    candidate = date + datetime.timedelta(days=1)
    while not is_trading_day(candidate):
        candidate += datetime.timedelta(days=1)
    return candidate


def previous_trading_day(date: datetime.date) -> datetime.date:
    """Return the most recent trading day before the given date."""
    candidate = date - datetime.timedelta(days=1)
    while not is_trading_day(candidate):
        candidate -= datetime.timedelta(days=1)
    return candidate


def trading_days_in_range(
    start: datetime.date,
    end: datetime.date,
) -> list[TradingDay]:
    """Return all trading days (inclusive) in a date range."""
    days: list[TradingDay] = []
    current = start
    while current <= end:
        td = classify_date(current)
        if td.is_trading_day:
            days.append(td)
        current += datetime.timedelta(days=1)
    return days

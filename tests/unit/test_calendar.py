"""Unit tests for market holiday and early-close calendar."""

from __future__ import annotations

import datetime

from algo_trading.config.calendar import (
    classify_date,
    get_holidays,
    is_early_close,
    is_market_holiday,
    is_trading_day,
    next_trading_day,
    previous_trading_day,
    trading_days_in_range,
)


class TestHolidays:
    """Test that known holidays are correctly identified."""

    def test_new_years_day_2026(self):
        # Jan 1, 2026 is Thursday
        assert is_market_holiday(datetime.date(2026, 1, 1))

    def test_mlk_day_2026(self):
        # 3rd Monday in January 2026 = Jan 19
        assert is_market_holiday(datetime.date(2026, 1, 19))

    def test_presidents_day_2026(self):
        # 3rd Monday in February 2026 = Feb 16
        assert is_market_holiday(datetime.date(2026, 2, 16))

    def test_good_friday_2026(self):
        # Easter 2026 is April 5, Good Friday is April 3
        assert is_market_holiday(datetime.date(2026, 4, 3))

    def test_memorial_day_2026(self):
        # Last Monday in May 2026 = May 25
        assert is_market_holiday(datetime.date(2026, 5, 25))

    def test_juneteenth_2026(self):
        # June 19, 2026 is Friday
        assert is_market_holiday(datetime.date(2026, 6, 19))

    def test_independence_day_2026(self):
        # July 4, 2026 is Saturday → observed Friday July 3
        assert is_market_holiday(datetime.date(2026, 7, 3))

    def test_labor_day_2026(self):
        # 1st Monday in September 2026 = Sep 7
        assert is_market_holiday(datetime.date(2026, 9, 7))

    def test_thanksgiving_2026(self):
        # 4th Thursday in November 2026 = Nov 26
        assert is_market_holiday(datetime.date(2026, 11, 26))

    def test_christmas_2026(self):
        # Dec 25, 2026 is Friday
        assert is_market_holiday(datetime.date(2026, 12, 25))

    def test_regular_day_not_holiday(self):
        # A normal Tuesday
        assert not is_market_holiday(datetime.date(2026, 3, 10))

    def test_juneteenth_not_before_2022(self):
        holidays = get_holidays(2021)
        # June 19 2021 is Saturday, would be observed June 18 (Friday)
        assert datetime.date(2021, 6, 18) not in holidays

    def test_saturday_observation(self):
        # July 4, 2026 is Saturday → observed Friday July 3
        holidays = get_holidays(2026)
        assert datetime.date(2026, 7, 3) in holidays
        assert "Independence Day" in holidays[datetime.date(2026, 7, 3)]

    def test_sunday_observation(self):
        # Jan 1, 2023 is Sunday → observed Monday Jan 2
        holidays = get_holidays(2023)
        assert datetime.date(2023, 1, 2) in holidays


class TestEarlyClose:
    def test_black_friday_2026(self):
        # Day after Thanksgiving 2026 (Nov 27)
        assert is_early_close(datetime.date(2026, 11, 27))

    def test_christmas_eve_2026(self):
        # Dec 24, 2026 is Thursday
        assert is_early_close(datetime.date(2026, 12, 24))

    def test_regular_day_not_early_close(self):
        assert not is_early_close(datetime.date(2026, 3, 10))


class TestClassifyDate:
    def test_weekend(self):
        td = classify_date(datetime.date(2026, 3, 7))  # Saturday
        assert not td.is_trading_day
        assert td.holiday_name == "Weekend"

    def test_holiday(self):
        td = classify_date(datetime.date(2026, 1, 1))
        assert not td.is_trading_day
        assert td.holiday_name == "New Year's Day"

    def test_early_close(self):
        td = classify_date(datetime.date(2026, 11, 27))  # Black Friday
        assert td.is_trading_day
        assert td.early_close
        assert td.holiday_name is not None

    def test_regular_trading_day(self):
        td = classify_date(datetime.date(2026, 3, 10))  # Tuesday
        assert td.is_trading_day
        assert not td.early_close
        assert td.holiday_name is None


class TestTradingDayNavigation:
    def test_next_trading_day_skips_weekend(self):
        friday = datetime.date(2026, 3, 6)
        assert next_trading_day(friday) == datetime.date(2026, 3, 9)  # Monday

    def test_next_trading_day_skips_holiday(self):
        # Dec 24 (Thu) is early close, Dec 25 (Fri) is Christmas
        dec24 = datetime.date(2026, 12, 24)
        assert next_trading_day(dec24) == datetime.date(2026, 12, 28)  # Monday

    def test_previous_trading_day_skips_weekend(self):
        monday = datetime.date(2026, 3, 9)
        assert previous_trading_day(monday) == datetime.date(2026, 3, 6)  # Friday

    def test_is_trading_day_weekday(self):
        assert is_trading_day(datetime.date(2026, 3, 10))

    def test_is_trading_day_weekend(self):
        assert not is_trading_day(datetime.date(2026, 3, 7))


class TestTradingDaysInRange:
    def test_one_week(self):
        start = datetime.date(2026, 3, 9)  # Monday
        end = datetime.date(2026, 3, 13)  # Friday
        days = trading_days_in_range(start, end)
        assert len(days) == 5
        assert all(d.is_trading_day for d in days)

    def test_range_with_holiday(self):
        # Week containing MLK Day 2026 (Jan 19, Monday)
        start = datetime.date(2026, 1, 19)
        end = datetime.date(2026, 1, 23)
        days = trading_days_in_range(start, end)
        # Mon is holiday, so Tue-Fri = 4 days
        assert len(days) == 4

    def test_empty_range(self):
        # Saturday to Sunday
        days = trading_days_in_range(
            datetime.date(2026, 3, 7),
            datetime.date(2026, 3, 8),
        )
        assert len(days) == 0

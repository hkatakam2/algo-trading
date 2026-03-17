"""Unit tests for tax-ready trade record export."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from algo_trading.order.models import OrderSide
from algo_trading.regulatory.tax_export import (
    CSV_COLUMNS,
    TaxExporter,
    TradeAction,
    TradeRecord,
)


def _dt(year: int, month: int, day: int, hour: int = 10) -> datetime:
    return datetime(year, month, day, hour, 0, tzinfo=UTC)


class TestRecordFill:
    """Test TaxExporter.record_fill for various trade types."""

    def test_buy_record(self) -> None:
        exporter = TaxExporter()
        record = exporter.record_fill(
            fill_time=_dt(2026, 3, 16),
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("150"),
            fees=Decimal("1.50"),
        )
        assert record.action == TradeAction.BUY
        assert record.cost_basis == Decimal("1501.50")
        assert record.proceeds == Decimal("0")
        assert record.realized_pnl == Decimal("0")

    def test_sell_record(self) -> None:
        exporter = TaxExporter()
        record = exporter.record_fill(
            fill_time=_dt(2026, 3, 17),
            symbol="AAPL",
            side=OrderSide.SELL,
            quantity=Decimal("10"),
            price=Decimal("155"),
            fees=Decimal("1.50"),
            avg_entry_price=Decimal("150"),
        )
        assert record.action == TradeAction.SELL
        assert record.proceeds == Decimal("1550")
        assert record.cost_basis == Decimal("1500")
        assert record.realized_pnl == Decimal("48.50")

    def test_short_record(self) -> None:
        exporter = TaxExporter()
        record = exporter.record_fill(
            fill_time=_dt(2026, 3, 16),
            symbol="TSLA",
            side=OrderSide.BUY,
            quantity=Decimal("5"),
            price=Decimal("200"),
            is_short=True,
        )
        assert record.action == TradeAction.SHORT

    def test_cover_record(self) -> None:
        exporter = TaxExporter()
        record = exporter.record_fill(
            fill_time=_dt(2026, 3, 17),
            symbol="TSLA",
            side=OrderSide.SELL,
            quantity=Decimal("5"),
            price=Decimal("195"),
            avg_entry_price=Decimal("200"),
            is_short=True,
        )
        assert record.action == TradeAction.COVER
        assert record.proceeds == Decimal("975")
        assert record.cost_basis == Decimal("1000")

    def test_wash_sale_disallowed_tracked(self) -> None:
        exporter = TaxExporter()
        record = exporter.record_fill(
            fill_time=_dt(2026, 3, 16),
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("150"),
            wash_sale_disallowed=Decimal("50"),
        )
        assert record.wash_sale_disallowed == Decimal("50")


class TestCSVExport:
    """Test CSV export functionality."""

    def test_export_csv_string(self) -> None:
        exporter = TaxExporter()
        exporter.record_fill(
            fill_time=_dt(2026, 3, 16),
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("150"),
            order_id="order-1",
            strategy_id="sma_crossover",
        )
        exporter.record_fill(
            fill_time=_dt(2026, 3, 17),
            symbol="AAPL",
            side=OrderSide.SELL,
            quantity=Decimal("10"),
            price=Decimal("155"),
            avg_entry_price=Decimal("150"),
            order_id="order-2",
            strategy_id="sma_crossover",
        )

        csv_str = exporter.export_csv_string()
        reader = csv.reader(io.StringIO(csv_str))
        rows = list(reader)

        assert rows[0] == CSV_COLUMNS
        assert len(rows) == 3  # header + 2 records
        assert rows[1][1] == "AAPL"
        assert rows[1][2] == "BUY"
        assert rows[2][2] == "SELL"

    def test_export_csv_file(self, tmp_path: Path) -> None:
        exporter = TaxExporter()
        exporter.record_fill(
            fill_time=_dt(2026, 3, 16),
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("150"),
        )

        output_path = tmp_path / "trades.csv"
        count = exporter.export_csv(output_path)

        assert count == 1
        assert output_path.exists()

        content = output_path.read_text()
        assert "AAPL" in content
        assert "BUY" in content

    def test_export_filtered_by_year(self) -> None:
        exporter = TaxExporter()
        exporter.record_fill(
            fill_time=_dt(2025, 12, 15),
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("150"),
        )
        exporter.record_fill(
            fill_time=_dt(2026, 3, 16),
            symbol="MSFT",
            side=OrderSide.BUY,
            quantity=Decimal("5"),
            price=Decimal("300"),
        )

        csv_2026 = exporter.export_csv_string(year=2026)
        reader = csv.reader(io.StringIO(csv_2026))
        rows = list(reader)

        assert len(rows) == 2  # header + 1 record
        assert rows[1][1] == "MSFT"

    def test_export_sorted_by_date(self) -> None:
        exporter = TaxExporter()
        exporter.record_fill(
            fill_time=_dt(2026, 3, 17),
            symbol="MSFT",
            side=OrderSide.BUY,
            quantity=Decimal("5"),
            price=Decimal("300"),
        )
        exporter.record_fill(
            fill_time=_dt(2026, 3, 16),
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("150"),
        )

        csv_str = exporter.export_csv_string()
        reader = csv.reader(io.StringIO(csv_str))
        rows = list(reader)

        # AAPL (March 16) should come before MSFT (March 17)
        assert rows[1][1] == "AAPL"
        assert rows[2][1] == "MSFT"

    def test_empty_export(self) -> None:
        exporter = TaxExporter()
        csv_str = exporter.export_csv_string()
        reader = csv.reader(io.StringIO(csv_str))
        rows = list(reader)

        assert len(rows) == 1  # header only
        assert rows[0] == CSV_COLUMNS


class TestRecordFiltering:
    def test_get_records_for_year(self) -> None:
        exporter = TaxExporter()
        exporter.record_fill(
            fill_time=_dt(2025, 6, 15),
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("150"),
        )
        exporter.record_fill(
            fill_time=_dt(2026, 3, 16),
            symbol="AAPL",
            side=OrderSide.BUY,
            quantity=Decimal("10"),
            price=Decimal("160"),
        )

        records_2025 = exporter.get_records_for_year(2025)
        records_2026 = exporter.get_records_for_year(2026)

        assert len(records_2025) == 1
        assert len(records_2026) == 1
        assert records_2025[0].price == Decimal("150")
        assert records_2026[0].price == Decimal("160")

    def test_add_record_directly(self) -> None:
        exporter = TaxExporter()
        record = TradeRecord(
            date=_dt(2026, 3, 16),
            symbol="AAPL",
            action=TradeAction.BUY,
            quantity=Decimal("10"),
            price=Decimal("150"),
        )
        exporter.add_record(record)
        assert len(exporter.records) == 1

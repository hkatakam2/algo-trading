"""Tax-ready trade record export in CSV format.

Exports trade records with all fields needed for tax reporting:
date, symbol, action, quantity, price, fees, proceeds, cost basis.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from algo_trading.logging import get_logger
from algo_trading.order.models import OrderSide

logger = get_logger("SYSTEM")


class TradeAction(StrEnum):
    """Trade action for tax reporting."""

    BUY = "BUY"
    SELL = "SELL"
    SHORT = "SHORT"
    COVER = "COVER"


@dataclass(frozen=True)
class TradeRecord:
    """A single trade record for tax reporting."""

    date: datetime
    symbol: str
    action: TradeAction
    quantity: Decimal
    price: Decimal
    fees: Decimal = Decimal("0")
    proceeds: Decimal = Decimal("0")
    cost_basis: Decimal = Decimal("0")
    realized_pnl: Decimal = Decimal("0")
    order_id: str = ""
    strategy_id: str = ""
    wash_sale_disallowed: Decimal = Decimal("0")


CSV_COLUMNS = [
    "date",
    "symbol",
    "action",
    "quantity",
    "price",
    "fees",
    "proceeds",
    "cost_basis",
    "realized_pnl",
    "wash_sale_disallowed",
    "order_id",
    "strategy_id",
]


class TaxExporter:
    """Collects trade records and exports them in tax-ready CSV format."""

    def __init__(self) -> None:
        self._records: list[TradeRecord] = []

    def add_record(self, record: TradeRecord) -> None:
        """Add a trade record."""
        self._records.append(record)

    def record_fill(
        self,
        *,
        fill_time: datetime,
        symbol: str,
        side: OrderSide,
        quantity: Decimal,
        price: Decimal,
        fees: Decimal = Decimal("0"),
        avg_entry_price: Decimal | None = None,
        order_id: str = "",
        strategy_id: str = "",
        is_short: bool = False,
        wash_sale_disallowed: Decimal = Decimal("0"),
    ) -> TradeRecord:
        """Record a fill as a tax trade record.

        Computes proceeds and cost basis automatically.
        """
        if side == OrderSide.SELL:
            action = TradeAction.COVER if is_short else TradeAction.SELL
            proceeds = price * quantity
            cost_basis = (avg_entry_price or Decimal("0")) * quantity
            realized_pnl = proceeds - cost_basis - fees
        else:
            action = TradeAction.SHORT if is_short else TradeAction.BUY
            proceeds = Decimal("0")
            cost_basis = price * quantity + fees
            realized_pnl = Decimal("0")

        record = TradeRecord(
            date=fill_time,
            symbol=symbol.upper().strip(),
            action=action,
            quantity=quantity,
            price=price,
            fees=fees,
            proceeds=proceeds,
            cost_basis=cost_basis,
            realized_pnl=realized_pnl,
            order_id=order_id,
            strategy_id=strategy_id,
            wash_sale_disallowed=wash_sale_disallowed,
        )
        self._records.append(record)
        return record

    @property
    def records(self) -> list[TradeRecord]:
        return list(self._records)

    def get_records_for_year(self, year: int) -> list[TradeRecord]:
        """Return records for a specific tax year, sorted by date."""
        filtered = [r for r in self._records if r.date.year == year]
        return sorted(filtered, key=lambda r: r.date)

    def export_csv(
        self,
        output_path: Path,
        *,
        year: int | None = None,
    ) -> int:
        """Export trade records to a CSV file.

        Returns the number of records exported.
        """
        records = (
            self.get_records_for_year(year) if year else sorted(self._records, key=lambda r: r.date)
        )

        with open(output_path, "w", newline="", encoding="utf-8") as f:
            count = self._write_csv(f, records)

        logger.info(
            "tax_export_complete",
            path=str(output_path),
            record_count=count,
            year=year,
        )
        return count

    def export_csv_string(self, *, year: int | None = None) -> str:
        """Export trade records to a CSV string (for API responses)."""
        records = (
            self.get_records_for_year(year) if year else sorted(self._records, key=lambda r: r.date)
        )
        buf = io.StringIO()
        self._write_csv(buf, records)
        return buf.getvalue()

    @staticmethod
    def _write_csv(f: io.StringIO | io.TextIOWrapper, records: list[TradeRecord]) -> int:
        writer = csv.writer(f)
        writer.writerow(CSV_COLUMNS)

        for record in records:
            writer.writerow(
                [
                    record.date.strftime("%Y-%m-%d %H:%M:%S"),
                    record.symbol,
                    record.action.value,
                    str(record.quantity),
                    str(record.price),
                    str(record.fees),
                    str(record.proceeds),
                    str(record.cost_basis),
                    str(record.realized_pnl),
                    str(record.wash_sale_disallowed),
                    record.order_id,
                    record.strategy_id,
                ]
            )

        return len(records)

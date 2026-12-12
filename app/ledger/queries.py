"""Filtered SQLite queries for the transactions ledger."""

import sqlite3
from dataclasses import dataclass
from typing import Any

from app.enums import TransactionCategory, TransactionSubCategory
from app.fx import FX_RATE_DECIMALS, FxLookup


@dataclass(frozen=True, slots=True)
class TransactionFilter:
    """Query criteria for filtering ledger rows."""

    year: int | None = None
    category: str | None = None
    currency: str | None = None
    search: str | None = None
    include_memos: bool = False

    @property
    def hides_tax_memos(self) -> bool:
        """Return True when internal non-cash tax memos should be filtered out."""
        return not self.include_memos and self.category not in (TransactionCategory.TAX_MEMO, TransactionCategory.STOCK_SPLIT)

    @property
    def search_pattern(self) -> str | None:
        """Return a SQL LIKE pattern for non-blank search text."""
        term = self.search.strip() if self.search else ""
        return f"%{term}%" if term else None


def query_transactions(
    conn: sqlite3.Connection,
    filters: TransactionFilter | None = None,
) -> list[dict[str, Any]]:
    """Return filtered ledger rows with the cached USD/ILS rate for each date."""
    f = filters or TransactionFilter()
    fx = FxLookup.from_conn(conn)
    clauses, params = ["1=1"], []

    if f.year is not None:
        clauses.append("year = ?")
        params.append(f.year)
    if f.hides_tax_memos:
        clauses.append(f"(is_non_cash_memo = 0 OR category = '{TransactionCategory.STOCK_SPLIT}')")
    if f.category == "COMMISSION":
        clauses.append("total_commission > 0")
    elif f.category == "FEE":
        clauses.append(f"(category = '{TransactionCategory.HANDLING_FEE}' OR sub_category = '{TransactionSubCategory.DEBIT_INTEREST}' OR total_commission > 0)")
    elif f.category:
        clauses.append("category = ?")
        params.append(f.category)
    if f.currency:
        clauses.append("currency = ?")
        params.append(f.currency)
    if pattern := f.search_pattern:
        clauses.append("(security_name LIKE ? OR symbol LIKE ? OR clean_ticker LIKE ? OR op_type LIKE ?)")
        params.extend([pattern, pattern, pattern, pattern])

    rows = conn.execute(
        f"SELECT * FROM transactions WHERE {' AND '.join(clauses)} ORDER BY date_iso DESC, chrono_order DESC, id DESC",
        params,
    ).fetchall()
    return [{**dict(r), "boi_usd_ils": round(fx.get(r["date_iso"]), FX_RATE_DECIMALS)} for r in rows]


def count_hidden_memos(conn: sqlite3.Connection, year: int | None = None) -> int:
    """Count non-cash tax memo rows excluded by default from the ledger view."""
    query = f"SELECT COUNT(*) AS cnt FROM transactions WHERE is_non_cash_memo = 1 AND category != '{TransactionCategory.STOCK_SPLIT}'"
    params: tuple[int, ...] = ()
    if year is not None:
        query += " AND year = ?"
        params = (year,)
    return int(conn.execute(query, params).fetchone()["cnt"])

"""Shared builders for ledger rows and in-memory IBI workbooks."""

import io
import sqlite3
from typing import Any

import pandas as pd

TX_COLUMNS = [
    "תאריך",
    "סוג פעולה",
    "שם נייר",
    "מס' נייר / סימבול",
    "כמות",
    "שער ביצוע",
    "מטבע",
    "עמלת פעולה",
    "עמלות נלוות",
    'תמורה במט"ח',
    "תמורה בשקלים",
    "יתרה שקלית",
    "אומדן מס רווחי הון",
]

UM_COLUMNS = [
    "תאריך",
    "סוג פעולה",
    "שם נייר",
    "סימבול",
    "כמות",
    "שער מחיר",
    "עמלה פעולה",
    "עמלות נלוות",
    'תמורה במט"ח',
    "יתרה במטבע",
]

PF_COLUMNS = ["תאריך", "ערך החשבון", "נומינלית", "הפקדה/משיכה"]

_INSERT_TX = """
INSERT INTO transactions (
    date_iso, date_display, year, chrono_order, op_type, security_name, symbol, clean_ticker,
    quantity, execution_price, execution_price_raw, currency, commission, ancillary_fee, total_commission,
    fx_amount, ils_amount, usd_cash_delta, ils_balance, est_cap_gains_tax, category, sub_category,
    is_non_cash_memo, source_file
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

_TX_FIELDS = (
    "date_iso",
    "date_display",
    "year",
    "chrono_order",
    "op_type",
    "security_name",
    "symbol",
    "clean_ticker",
    "quantity",
    "execution_price",
    "execution_price_raw",
    "currency",
    "commission",
    "ancillary_fee",
    "total_commission",
    "fx_amount",
    "ils_amount",
    "usd_cash_delta",
    "ils_balance",
    "est_cap_gains_tax",
    "category",
    "sub_category",
    "is_non_cash_memo",
    "source_file",
)


def tx_row(**overrides: object) -> dict[str, object]:
    """One תנועות בחשבון row. Missing numeric cells stay blank on purpose."""
    row: dict[str, object] = dict.fromkeys(TX_COLUMNS)
    row.update(
        {
            "תאריך": "02/01/2025",
            "סוג פעולה": "העברה מזומן בשח",
            "שם נייר": "מזומן",
            "מס' נייר / סימבול": 900,
            "כמות": 0,
            "שער ביצוע": "-",
            "מטבע": "₪",
            "עמלת פעולה": 0,
            "עמלות נלוות": 0,
            'תמורה במט"ח': 0,
            "תמורה בשקלים": 0,
            "יתרה שקלית": 0,
            "אומדן מס רווחי הון": 0,
        }
    )
    row.update(overrides)
    return row


def excel_bytes(
    rows: list[dict[str, object]],
    columns: list[str],
    *,
    newest_first: bool = False,
    header: list[str] | None = None,
) -> bytes:
    """Build an .xlsx. Transaction exports are newest-first, matching IBI."""
    ordered = list(reversed(rows)) if newest_first else list(rows)
    frame = pd.DataFrame([{col: row.get(col) for col in columns} for row in ordered], columns=columns)
    if header is not None:
        frame.columns = header
    buf = io.BytesIO()
    frame.to_excel(buf, index=False)
    return buf.getvalue()


def ledger_row(**overrides: object) -> dict[str, Any]:
    """In-memory transaction shaped like a SQLite row. Amounts default to zero."""
    row: dict[str, Any] = {
        "id": 1,
        "date_iso": "2025-06-01",
        "date_display": "01/06/2025",
        "year": 2025,
        "chrono_order": 0,
        "op_type": "אחר",
        "security_name": "x",
        "symbol": "X",
        "clean_ticker": "",
        "quantity": 0.0,
        "execution_price": None,
        "execution_price_raw": "-",
        "currency": "ILS",
        "commission": 0.0,
        "ancillary_fee": 0.0,
        "total_commission": 0.0,
        "fx_amount": 0.0,
        "ils_amount": 0.0,
        "usd_cash_delta": 0.0,
        "ils_balance": 0.0,
        "est_cap_gains_tax": 0.0,
        "category": "OTHER",
        "sub_category": "UNCLASSIFIED",
        "is_non_cash_memo": 0,
        "source_file": "test.xlsx",
    }
    row.update(overrides)
    return row


def portfolio_row(**overrides: object) -> dict[str, Any]:
    """One mark-to-market point."""
    row: dict[str, Any] = {
        "date_iso": "2025-06-01",
        "date_display": "01/06/2025",
        "year": 2025,
        "account_value_ils": 0.0,
        "nominal_return_pct": 0.0,
        "deposit_withdrawal_ils": 0.0,
        "is_anchor": 0,
    }
    row.update(overrides)
    return row


def insert_tx(conn: sqlite3.Connection, **overrides: object) -> None:
    """Insert one transactions row, filling untouched columns with blanks."""
    row = ledger_row(**overrides)
    conn.execute(_INSERT_TX, [row[name] for name in _TX_FIELDS])

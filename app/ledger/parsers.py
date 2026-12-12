"""Parse IBI cells, classify Hebrew operation types, and normalize trade rows."""

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from typing import Self, cast

import pandas as pd

from app.enums import Currency, Market, TransactionCategory, TransactionSubCategory

type IbiCell = str | int | float | date | datetime | None

INTERNAL_SYMBOLS = {"900", "99028", "9992983", "9993983", "9992985"}

TAX_MEMO_MAP: dict[str, TransactionSubCategory] = {
    "מס לשלם": TransactionSubCategory.TAX_PAYABLE_ACCRUAL,
    "מגן מס": TransactionSubCategory.TAX_SHIELD_ACCRUAL,
    "מס עתידי": TransactionSubCategory.FUTURE_TAX_MEMO,
}

DIRECT_TRADE_MAP: dict[str, tuple[TransactionCategory, TransactionSubCategory, bool]] = {
    "קניה חול מטח": (TransactionCategory.BUY, TransactionSubCategory.US_BUY, False),
    "מכירה חול מטח": (TransactionCategory.SELL, TransactionSubCategory.US_SELL, False),
    "קניה רצף": (TransactionCategory.BUY, TransactionSubCategory.TASE_BUY, False),
    "מכירה רצף": (TransactionCategory.SELL, TransactionSubCategory.TASE_SELL, False),
    "הטבה": (TransactionCategory.STOCK_SPLIT, TransactionSubCategory.BONUS_SPLIT_SHARES, True),
}


def infer_market(sub_category: str, ticker: str) -> tuple[Market, Currency]:
    """Return the trading venue and settlement currency from sub-category and ticker."""
    if sub_category in (TransactionSubCategory.TASE_BUY, TransactionSubCategory.TASE_SELL) or ticker.isdigit():
        return Market.TASE, Currency.ILS
    return Market.US, Currency.USD


@dataclass(frozen=True, slots=True)
class TradeRow:
    """Normalized trade fields extracted from one SQLite transactions row."""

    date_iso: str
    date_display: str
    year: int
    ticker: str
    security_name: str
    market: Market
    currency: Currency
    category: str
    sub_category: str
    quantity: float
    commission: float
    flow: float
    execution_price: float | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Self:
        """Build a normalized trade view with TASE agorot converted to shekels."""
        ticker = row["clean_ticker"]
        market, currency = infer_market(row["sub_category"], ticker)
        flow = float(row["fx_amount"]) if currency == Currency.USD else float(row["ils_amount"])
        raw_price = row["execution_price"]
        exec_price = round(float(raw_price) * (0.01 if market == Market.TASE else 1.0), 2) if raw_price else None
        return cls(
            date_iso=row["date_iso"],
            date_display=row["date_display"],
            year=int(row["year"]),
            ticker=ticker,
            security_name=row["security_name"],
            market=market,
            currency=currency,
            category=row["category"],
            sub_category=row["sub_category"],
            quantity=float(row["quantity"]),
            commission=float(row["total_commission"]),
            flow=flow,
            execution_price=exec_price,
        )


def parse_ibi_date(val: IbiCell) -> tuple[str, str, int]:
    """Parse an IBI date cell into ISO, display text, and year."""
    if isinstance(val, (datetime, pd.Timestamp)):
        dt = val.date()
    elif isinstance(val, date):
        dt = val
    else:
        dt = datetime.strptime(str(val).strip()[:10], "%d/%m/%Y").date()
    return dt.isoformat(), dt.strftime("%d/%m/%Y"), dt.year


def parse_currency(val: IbiCell) -> str:
    """Map an IBI currency cell to USD or ILS."""
    s = str(val).strip()
    if s in ("$", Currency.USD):
        return Currency.USD
    if s in ("₪", Currency.ILS, 'ש"ח', "שח", ""):
        return Currency.ILS
    return s


def parse_optional_float(val: IbiCell) -> tuple[float | None, str]:
    """Parse a numeric cell, keeping the raw text when it is blank."""
    raw = str(val).strip()
    if val is None or raw in ("", "-", "- ", " - ", "nan", "None") or pd.isna(val):
        return None, "-"
    try:
        return float(str(val).replace(",", "").strip() if isinstance(val, str) else cast("int | float", val)), raw
    except (TypeError, ValueError):
        return None, raw


def extract_clean_ticker(security_name: str, symbol: str) -> str:
    """Return the tradable ticker, or empty for internal and dividend symbols."""
    if security_name.startswith(("דיב/", "מסח/")):
        inner = re.sub(r"^(דיב/|מסח/)\s*", "", security_name).strip()
        return re.sub(r"\s+US$", "", inner).strip()
    if symbol in INTERNAL_SYMBOLS or symbol.startswith("999"):
        return ""
    return symbol


def _classify_deposit_or_withdrawal(
    op_type: str,
    security_name: str,
    symbol: str,
    currency: str,
    fx_amount: float,
    ils_amount: float,
) -> tuple[TransactionCategory, TransactionSubCategory, float, bool]:
    if security_name in TAX_MEMO_MAP or symbol.startswith("999"):
        return TransactionCategory.TAX_MEMO, TAX_MEMO_MAP.get(security_name, TransactionSubCategory.INTERNAL_TAX_MEMO), 0.0, True
    if currency == Currency.USD or symbol == "99028":
        is_dep = op_type == "הפקדה" or fx_amount >= 0
        sub = TransactionSubCategory.USD_WIRE_DEPOSIT if is_dep else TransactionSubCategory.USD_WIRE_WITHDRAWAL
        return (TransactionCategory.DEPOSIT if is_dep else TransactionCategory.WITHDRAWAL), sub, fx_amount, False
    if ils_amount != 0:
        is_dep = ils_amount > 0
        sub = TransactionSubCategory.ILS_DEPOSIT if is_dep else TransactionSubCategory.ILS_WITHDRAWAL
        return (TransactionCategory.DEPOSIT if is_dep else TransactionCategory.WITHDRAWAL), sub, 0.0, False
    return TransactionCategory.OTHER, TransactionSubCategory.INTERNAL_MEMO, 0.0, True


def _classify_ils_action(
    op_type: str,
    security_name: str,
    symbol: str,
    quantity: float,
) -> tuple[TransactionCategory, TransactionSubCategory, float, bool]:
    if "USD/ILS" in security_name or symbol == "99028":
        is_buy = op_type == "קניה שח"
        sub = TransactionSubCategory.BUY_USD if is_buy else TransactionSubCategory.SELL_USD
        return TransactionCategory.FX_CONVERSION, sub, (abs(quantity) if is_buy else -abs(quantity)), False
    if security_name == "מס ששולם":
        return TransactionCategory.TAX, TransactionSubCategory.CAPITAL_GAINS_TAX, 0.0, False
    if security_name == "זיכוי מס":
        return TransactionCategory.TAX, TransactionSubCategory.TAX_REFUND, 0.0, False
    if op_type == "קניה שח":
        return TransactionCategory.BUY, TransactionSubCategory.ILS_BUY, 0.0, False
    return TransactionCategory.SELL, TransactionSubCategory.ILS_SELL, 0.0, False


def classify_transaction(
    op_type: str,
    security_name: str,
    symbol: str,
    currency: str,
    quantity: float,
    fx_amount: float,
    ils_amount: float,
) -> tuple[TransactionCategory, TransactionSubCategory, float, bool]:
    """Return (category, sub_category, usd_cash_delta, is_non_cash_memo)."""
    usd_delta = fx_amount if currency == Currency.USD else 0.0

    if op_type in DIRECT_TRADE_MAP:
        category, sub_category, is_memo = DIRECT_TRADE_MAP[op_type]
        return category, sub_category, (0.0 if is_memo else usd_delta), is_memo
    if op_type == "העברה מזומן בשח" or ("העברה" in op_type and symbol == "900"):
        is_dep = ils_amount >= 0
        sub = TransactionSubCategory.ILS_BANK_DEPOSIT if is_dep else TransactionSubCategory.ILS_BANK_WITHDRAWAL
        return (TransactionCategory.DEPOSIT if is_dep else TransactionCategory.WITHDRAWAL), sub, usd_delta, False
    if op_type in ("הפקדה", "משיכה"):
        return _classify_deposit_or_withdrawal(op_type, security_name, symbol, currency, fx_amount, ils_amount)
    if op_type in ("קניה שח", "מכירה שח"):
        return _classify_ils_action(op_type, security_name, symbol, quantity)
    if "דמי טפול" in op_type or "דמי טיפול" in op_type:
        return TransactionCategory.HANDLING_FEE, TransactionSubCategory.MONTHLY_CUSTODY_FEE, usd_delta, False
    if "דיבידנד" in op_type or security_name.startswith("דיב/"):
        sub = TransactionSubCategory.US_DIVIDEND if currency == Currency.USD else TransactionSubCategory.ILS_DIVIDEND
        return TransactionCategory.DIVIDEND, sub, usd_delta, False
    if op_type == "משיכת מס חול מטח" or security_name.startswith("מסח/"):
        return TransactionCategory.TAX, TransactionSubCategory.DIVIDEND_TAX, usd_delta, False
    if "ריבית" in op_type:
        is_debit = ils_amount < 0 or fx_amount < 0 or "חובה" in security_name
        sub = TransactionSubCategory.DEBIT_INTEREST if is_debit else TransactionSubCategory.CREDIT_INTEREST
        return TransactionCategory.INTEREST, sub, usd_delta, False
    if op_type == "שונות מזומן בשח" or "חבר מביא חבר" in security_name:
        return TransactionCategory.PROMO_BONUS, TransactionSubCategory.REFERRAL_BONUS, usd_delta, False
    return TransactionCategory.OTHER, TransactionSubCategory.UNCLASSIFIED, usd_delta, False

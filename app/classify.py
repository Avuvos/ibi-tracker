"""Parse IBI cells and classify Hebrew operation types."""

import re
from datetime import date, datetime
from enum import StrEnum
from typing import cast

import pandas as pd

type IbiCell = str | int | float | date | datetime | None


class TransactionCategory(StrEnum):
    """Normalized IBI ledger transaction categories."""

    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    BUY = "BUY"
    SELL = "SELL"
    FX_CONVERSION = "FX_CONVERSION"
    DIVIDEND = "DIVIDEND"
    TAX = "TAX"
    HANDLING_FEE = "HANDLING_FEE"
    INTEREST = "INTEREST"
    STOCK_SPLIT = "STOCK_SPLIT"
    PROMO_BONUS = "PROMO_BONUS"
    TAX_MEMO = "TAX_MEMO"
    OTHER = "OTHER"


INTERNAL_SYMBOLS = {"900", "99028", "9992983", "9993983", "9992985"}

TAX_MEMO_MAP = {
    "מס לשלם": "TAX_PAYABLE_ACCRUAL",
    "מגן מס": "TAX_SHIELD_ACCRUAL",
    "מס עתידי": "FUTURE_TAX_MEMO",
}

DIRECT_TRADE_MAP: dict[str, tuple[TransactionCategory, str, bool]] = {
    "קניה חול מטח": (TransactionCategory.BUY, "US_BUY", False),
    "מכירה חול מטח": (TransactionCategory.SELL, "US_SELL", False),
    "קניה רצף": (TransactionCategory.BUY, "TASE_BUY", False),
    "מכירה רצף": (TransactionCategory.SELL, "TASE_SELL", False),
    "הטבה": (TransactionCategory.STOCK_SPLIT, "BONUS_SPLIT_SHARES", True),
}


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
    if s in ("$", "USD"):
        return "USD"
    return "ILS" if s in ("₪", "ILS", 'ש"ח', "שח", "") else s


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


def classify_transaction(
    op_type: str,
    security_name: str,
    symbol: str,
    currency: str,
    quantity: float,
    fx_amount: float,
    ils_amount: float,
) -> tuple[TransactionCategory, str, float, bool]:
    """Return (category, sub_category, usd_cash_delta, is_non_cash_memo)."""
    usd_delta = fx_amount if currency == "USD" else 0.0

    if op_type in DIRECT_TRADE_MAP:
        category, sub_category, is_memo = DIRECT_TRADE_MAP[op_type]
        return category, sub_category, (0.0 if is_memo else usd_delta), is_memo

    if op_type == "העברה מזומן בשח" or ("העברה" in op_type and symbol == "900"):
        return (TransactionCategory.DEPOSIT, "ILS_BANK_DEPOSIT", usd_delta, False) if ils_amount >= 0 else (TransactionCategory.WITHDRAWAL, "ILS_BANK_WITHDRAWAL", usd_delta, False)

    if op_type in ("הפקדה", "משיכה"):
        if security_name in TAX_MEMO_MAP or symbol.startswith("999"):
            return TransactionCategory.TAX_MEMO, TAX_MEMO_MAP.get(security_name, "INTERNAL_TAX_MEMO"), 0.0, True
        if currency == "USD" or symbol == "99028":
            is_dep = op_type == "הפקדה" or fx_amount >= 0
            return (TransactionCategory.DEPOSIT, "USD_WIRE_DEPOSIT", fx_amount, False) if is_dep else (TransactionCategory.WITHDRAWAL, "USD_WIRE_WITHDRAWAL", fx_amount, False)
        if ils_amount != 0:
            return (TransactionCategory.DEPOSIT, "ILS_DEPOSIT", 0.0, False) if ils_amount > 0 else (TransactionCategory.WITHDRAWAL, "ILS_WITHDRAWAL", 0.0, False)
        return TransactionCategory.OTHER, "INTERNAL_MEMO", 0.0, True

    if op_type in ("קניה שח", "מכירה שח"):
        if "USD/ILS" in security_name or symbol == "99028":
            is_buy = op_type == "קניה שח"
            return TransactionCategory.FX_CONVERSION, ("BUY_USD" if is_buy else "SELL_USD"), (abs(quantity) if is_buy else -abs(quantity)), False
        if security_name == "מס ששולם":
            return TransactionCategory.TAX, "CAPITAL_GAINS_TAX", 0.0, False
        if security_name == "זיכוי מס":
            return TransactionCategory.TAX, "TAX_REFUND", 0.0, False
        return (TransactionCategory.BUY, "ILS_BUY", 0.0, False) if op_type == "קניה שח" else (TransactionCategory.SELL, "ILS_SELL", 0.0, False)

    if "דמי טפול" in op_type or "דמי טיפול" in op_type:
        return TransactionCategory.HANDLING_FEE, "MONTHLY_CUSTODY_FEE", usd_delta, False
    if "דיבידנד" in op_type or security_name.startswith("דיב/"):
        return TransactionCategory.DIVIDEND, ("US_DIVIDEND" if currency == "USD" else "ILS_DIVIDEND"), usd_delta, False
    if op_type == "משיכת מס חול מטח" or security_name.startswith("מסח/"):
        return TransactionCategory.TAX, "DIVIDEND_TAX", usd_delta, False
    if "ריבית" in op_type:
        is_debit = ils_amount < 0 or fx_amount < 0 or "חובה" in security_name
        return TransactionCategory.INTEREST, ("DEBIT_INTEREST" if is_debit else "CREDIT_INTEREST"), usd_delta, False
    if op_type == "שונות מזומן בשח" or "חבר מביא חבר" in security_name:
        return TransactionCategory.PROMO_BONUS, "REFERRAL_BONUS", usd_delta, False

    return TransactionCategory.OTHER, "UNCLASSIFIED", usd_delta, False

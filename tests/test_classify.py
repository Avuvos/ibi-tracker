"""Hebrew operation types, dates, currencies, and tickers."""

from datetime import date, datetime

import pandas as pd
import pytest

from app.ledger.parsers import classify_transaction, extract_clean_ticker, parse_currency, parse_ibi_date, parse_optional_float


def test_ibi_dates_accept_excel_datetimes_and_day_first_text() -> None:
    """IBI mixes Excel datetimes with dd/mm/yyyy text, including a trailing time."""
    assert parse_ibi_date(datetime(2025, 12, 5, 15, 30)) == ("2025-12-05", "05/12/2025", 2025)
    assert parse_ibi_date(date(2025, 1, 2)) == ("2025-01-02", "02/01/2025", 2025)
    assert parse_ibi_date(pd.Timestamp("2024-07-09 18:00")) == ("2024-07-09", "09/07/2024", 2024)
    assert parse_ibi_date("05/12/2026 13:45:00") == ("2026-12-05", "05/12/2026", 2026)
    with pytest.raises(ValueError, match=r"%d/%m/%Y"):
        parse_ibi_date("2026-12-05")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("$", "USD"),
        ("USD", "USD"),
        ("₪", "ILS"),
        ("₪ ", "ILS"),
        ("ILS", "ILS"),
        ('ש"ח', "ILS"),
        ("שח", "ILS"),
        ("", "ILS"),
        ("EUR", "EUR"),
    ],
)
def test_currency_cells_normalize_shekel_and_dollar_symbols(raw: str, expected: str) -> None:
    assert parse_currency(raw) == expected


@pytest.mark.parametrize(
    ("raw", "number", "text"),
    [
        (None, None, "-"),
        ("", None, "-"),
        ("-", None, "-"),
        (" - ", None, "-"),
        ("nan", None, "-"),
        (float("nan"), None, "-"),
        ("1,234.50", 1234.5, "1,234.50"),
        (" 12 ", 12.0, "12"),
        (0, 0.0, "0"),
        ("abc", None, "abc"),
    ],
)
def test_numeric_cells_keep_zero_and_drop_blanks(raw: object, number: float | None, text: str) -> None:
    """Zero is a real price. Commas are grouping, and garbage is not turned into zero."""
    assert parse_optional_float(raw) == (number, text)


@pytest.mark.parametrize(
    ("name", "symbol", "ticker"),
    [
        ("דיב/ AAPL US", "AAPL", "AAPL"),
        ("מסח/MSFT US", "MSFT", "MSFT"),
        ("מסח/BRK.B", "BRK.B", "BRK.B"),
        ("Apple", "999123", ""),
        ("Apple", "99028", ""),
        ("Apple", "900", ""),
        ("Apple", "AAPL", "AAPL"),
    ],
)
def test_clean_ticker_strips_dividend_wrappers_and_internal_symbols(name: str, symbol: str, ticker: str) -> None:
    assert extract_clean_ticker(name, symbol) == ticker


@pytest.mark.parametrize(
    ("op", "name", "symbol", "ccy", "qty", "fx", "ils", "expected"),
    [
        ("קניה חול מטח", "Apple", "AAPL", "USD", 10, -1000, 0, ("BUY", "US_BUY", -1000, False)),
        ("מכירה חול מטח", "Apple", "AAPL", "USD", 4, 500, 0, ("SELL", "US_SELL", 500, False)),
        ("קניה רצף", "טבע", "629014", "ILS", 1, 999, -50, ("BUY", "TASE_BUY", 0.0, False)),
        ("מכירה רצף", "טבע", "629014", "ILS", 1, 999, 50, ("SELL", "TASE_SELL", 0.0, False)),
        ("הטבה", "Apple", "AAPL", "USD", 6, 40, 0, ("STOCK_SPLIT", "BONUS_SPLIT_SHARES", 0.0, True)),
        ("העברה מזומן בשח", "מזומן", "900", "ILS", 0, 0, 1000, ("DEPOSIT", "ILS_BANK_DEPOSIT", 0.0, False)),
        ("העברה מזומן בשח", "מזומן", "900", "ILS", 0, 0, -40, ("WITHDRAWAL", "ILS_BANK_WITHDRAWAL", 0.0, False)),
        ("העברה", "מזומן", "900", "ILS", 0, 0, 15, ("DEPOSIT", "ILS_BANK_DEPOSIT", 0.0, False)),
        ("הפקדה", "מס לשלם", "9992983", "ILS", 80, 0, 0, ("TAX_MEMO", "TAX_PAYABLE_ACCRUAL", 0.0, True)),
        ("הפקדה", "מגן מס", "9992985", "ILS", 10, 0, 0, ("TAX_MEMO", "TAX_SHIELD_ACCRUAL", 0.0, True)),
        ("משיכה", "מס עתידי", "9990001", "ILS", 1, 0, 0, ("TAX_MEMO", "FUTURE_TAX_MEMO", 0.0, True)),
        ("הפקדה", "אחר", "999111", "ILS", 1, 0, 0, ("TAX_MEMO", "INTERNAL_TAX_MEMO", 0.0, True)),
        ("הפקדה", "wire", "111", "USD", 0, 500, 0, ("DEPOSIT", "USD_WIRE_DEPOSIT", 500, False)),
        ("הפקדה", "wire", "111", "USD", 0, -20, 0, ("DEPOSIT", "USD_WIRE_DEPOSIT", -20, False)),
        ("משיכה", "wire", "111", "USD", 0, -200, 0, ("WITHDRAWAL", "USD_WIRE_WITHDRAWAL", -200, False)),
        ("משיכה", "wire", "111", "USD", 0, 50, 0, ("DEPOSIT", "USD_WIRE_DEPOSIT", 50, False)),
        ("הפקדה", "B USD/ILS", "99028", "ILS", 0, 0, 100, ("DEPOSIT", "USD_WIRE_DEPOSIT", 0.0, False)),
        ("הפקדה", "הפקדה", "1", "ILS", 0, 0, 250, ("DEPOSIT", "ILS_DEPOSIT", 0.0, False)),
        ("משיכה", "משיכה", "1", "ILS", 0, 0, -80, ("WITHDRAWAL", "ILS_WITHDRAWAL", 0.0, False)),
        ("הפקדה", "הפקדה", "1", "ILS", 0, 0, 0, ("OTHER", "INTERNAL_MEMO", 0.0, True)),
        ("קניה שח", "B USD/ILS", "99028", "ILS", 1000, 0, -4000, ("FX_CONVERSION", "BUY_USD", 1000, False)),
        ("מכירה שח", "B USD/ILS", "99028", "ILS", 1000, 0, 4000, ("FX_CONVERSION", "SELL_USD", -1000, False)),
        ("קניה שח", "מס ששולם", "9993983", "ILS", 50, 0, -50, ("TAX", "CAPITAL_GAINS_TAX", 0.0, False)),
        ("מכירה שח", "זיכוי מס", "1", "ILS", 10, 0, 10, ("TAX", "TAX_REFUND", 0.0, False)),
        ("קניה שח", "קרן", "123", "ILS", 2, 0, -20, ("BUY", "ILS_BUY", 0.0, False)),
        ("מכירה שח", "קרן", "123", "ILS", 2, 0, 20, ("SELL", "ILS_SELL", 0.0, False)),
        ("דמי טפול", "דמי", "900", "ILS", 0, 0, -10, ("HANDLING_FEE", "MONTHLY_CUSTODY_FEE", 0.0, False)),
        ("דמי טיפול", "דמי", "900", "USD", 0, -3, 0, ("HANDLING_FEE", "MONTHLY_CUSTODY_FEE", -3, False)),
        ("דיבידנד", "דיב/AAPL US", "AAPL", "USD", 1, 12, 0, ("DIVIDEND", "US_DIVIDEND", 12, False)),
        ("אחר", "דיב/TEVA", "1", "ILS", 0, 0, 8, ("DIVIDEND", "ILS_DIVIDEND", 0.0, False)),
        ("משיכת מס חול מטח", "מסח/AAPL US", "AAPL", "USD", 0, -3, 0, ("TAX", "DIVIDEND_TAX", -3, False)),
        ("אחר", "מסח/TEVA", "1", "ILS", 0, 0, -2, ("TAX", "DIVIDEND_TAX", 0.0, False)),
        ("ריבית", "ריבית זכות", "900", "ILS", 0, 0, 5, ("INTEREST", "CREDIT_INTEREST", 0.0, False)),
        ("ריבית", "ריבית חובה", "900", "ILS", 0, 0, 5, ("INTEREST", "DEBIT_INTEREST", 0.0, False)),
        ("ריבית", "ריבית", "900", "USD", 0, -2, 0, ("INTEREST", "DEBIT_INTEREST", -2, False)),
        ("שונות מזומן בשח", "משהו", "900", "ILS", 0, 0, 300, ("PROMO_BONUS", "REFERRAL_BONUS", 0.0, False)),
        ("אחר", "חבר מביא חבר", "900", "ILS", 0, 0, 300, ("PROMO_BONUS", "REFERRAL_BONUS", 0.0, False)),
        ("לא מוכר", "xyz", "ABC", "USD", 0, 4, 0, ("OTHER", "UNCLASSIFIED", 4, False)),
    ],
)
def test_operation_type_sets_cash_delta_and_memo_flag(
    op: str,
    name: str,
    symbol: str,
    ccy: str,
    qty: float,
    fx: float,
    ils: float,
    expected: tuple[str, str, float, bool],
) -> None:
    """Splits and tax memos must not move cash. FX buys credit USD from quantity, not from a zero FX amount."""
    assert classify_transaction(op, name, symbol, ccy, qty, fx, ils) == expected

"""Closed buy-and-sell deal reconstruction across reopened, partial, and cross-year positions."""

from tests.support import ledger_row

from app.fx import FxLookup
from app.ledger import compute_closed_deals, reconstruct_positions

RATE = FxLookup([("2020-01-01", 4.0)], has_boi=True)


def test_closed_deals_include_reopened_and_partial_positions_and_match_realized_pnl() -> None:
    """Closed deals include both fully closed stocks and open stocks with past closed deals, excluding current open lots."""
    rows = [
        ledger_row(
            id=1,
            date_iso="2026-02-24",
            date_display="24/02/2026",
            year=2026,
            category="BUY",
            sub_category="US_BUY",
            currency="USD",
            clean_ticker="AVGO",
            security_name="BROADCOM",
            quantity=25,
            fx_amount=-8000,
            total_commission=7.5,
            execution_price=319.7,
        ),
        ledger_row(
            id=2,
            date_iso="2026-03-09",
            date_display="09/03/2026",
            year=2026,
            category="SELL",
            sub_category="US_SELL",
            currency="USD",
            clean_ticker="AVGO",
            security_name="BROADCOM",
            quantity=25,
            fx_amount=8500,
            total_commission=7.5,
            execution_price=340.3,
        ),
        ledger_row(
            id=3,
            date_iso="2026-03-13",
            date_display="13/03/2026",
            year=2026,
            category="BUY",
            sub_category="US_BUY",
            currency="USD",
            clean_ticker="AVGO",
            security_name="BROADCOM",
            quantity=40,
            fx_amount=-12000,
            total_commission=7.5,
            execution_price=299.81,
        ),
        ledger_row(
            id=4,
            date_iso="2026-04-08",
            date_display="08/04/2026",
            year=2026,
            category="SELL",
            sub_category="US_SELL",
            currency="USD",
            clean_ticker="AVGO",
            security_name="BROADCOM",
            quantity=40,
            fx_amount=13500,
            total_commission=7.5,
            execution_price=337.69,
        ),
        ledger_row(
            id=5,
            date_iso="2026-11-23",
            date_display="23/11/2026",
            year=2026,
            category="BUY",
            sub_category="US_BUY",
            currency="USD",
            clean_ticker="AVGO",
            security_name="BROADCOM",
            quantity=60,
            fx_amount=-18000,
            total_commission=7.5,
            execution_price=299.88,
        ),
        ledger_row(
            id=6,
            date_iso="2025-01-30",
            date_display="30/01/2025",
            year=2025,
            category="BUY",
            sub_category="TASE_BUY",
            currency="ILS",
            clean_ticker="1159094",
            security_name="MSCI EURO",
            quantity=20,
            ils_amount=-6000,
            total_commission=5,
            execution_price=30000,
        ),
        ledger_row(
            id=7,
            date_iso="2025-03-04",
            date_display="04/03/2025",
            year=2025,
            category="SELL",
            sub_category="TASE_SELL",
            currency="ILS",
            clean_ticker="1159094",
            security_name="MSCI EURO",
            quantity=5,
            ils_amount=1600,
            total_commission=2,
            execution_price=32000,
        ),
        ledger_row(
            id=8,
            date_iso="2025-08-28",
            date_display="28/08/2025",
            year=2025,
            category="BUY",
            sub_category="TASE_BUY",
            currency="ILS",
            clean_ticker="1159094",
            security_name="MSCI EURO",
            quantity=35,
            ils_amount=-12000,
            total_commission=10,
            execution_price=34200,
        ),
        ledger_row(
            id=9,
            date_iso="2025-11-24",
            date_display="24/11/2025",
            year=2025,
            category="SELL",
            sub_category="TASE_SELL",
            currency="ILS",
            clean_ticker="1159094",
            security_name="MSCI EURO",
            quantity=50,
            ils_amount=16900,
            total_commission=13,
            execution_price=33800,
        ),
        ledger_row(
            id=10,
            date_iso="2025-06-01",
            date_display="01/06/2025",
            year=2025,
            category="BUY",
            sub_category="US_BUY",
            currency="USD",
            clean_ticker="QQQ",
            security_name="QQQ",
            quantity=10,
            fx_amount=-5000,
            total_commission=7.5,
            execution_price=499.25,
        ),
    ]

    all_deals = compute_closed_deals(rows, RATE, year=None)
    y2025 = compute_closed_deals(rows, RATE, year=2025)
    y2026 = compute_closed_deals(rows, RATE, year=2026)
    book = reconstruct_positions(rows)
    pos_map = {p["ticker"]: p for p in book["open_positions"] + book["closed_positions"]}

    assert [s["ticker"] for s in all_deals["stocks"]] == ["AVGO", "1159094"]
    assert [s["ticker"] for s in y2025["stocks"]] == ["1159094"]
    assert [s["ticker"] for s in y2026["stocks"]] == ["AVGO"]

    avgo = all_deals["stocks"][0]
    assert avgo["deal_count"] == 2
    assert avgo["is_currently_open"] is True
    assert avgo["current_open_shares"] == 60
    assert avgo["current_open_cost_basis"] == 18000
    assert avgo["shares_closed"] == 65
    assert avgo["total_cost"] == 20000
    assert avgo["total_proceeds"] == 22000
    assert avgo["realized_pnl"] == 2000
    assert avgo["realized_pnl"] == pos_map["AVGO"]["realized_pnl"]
    assert avgo["commissions"] == 30
    assert [d["realized_pnl"] for d in avgo["deals"]] == [500, 1500]
    assert [t["action"] for t in avgo["deals"][0]["trades"]] == ["BUY", "SELL"]

    msci = all_deals["stocks"][1]
    assert msci["deal_count"] == 1
    assert msci["is_currently_open"] is False
    assert msci["shares_closed"] == 55
    assert msci["realized_pnl"] == 500
    assert msci["realized_pnl"] == pos_map["1159094"]["realized_pnl"]
    assert msci["deals"][0]["trades"][0]["exec_price"] == 300.0

    assert all_deals["summary"]["usd_realized_pnl"] == 2000
    assert all_deals["summary"]["ils_realized_pnl"] == 500
    assert all_deals["summary"]["total_realized_ils"] == 8500
    assert y2025["summary"]["total_realized_ils"] + y2026["summary"]["total_realized_ils"] == all_deals["summary"]["total_realized_ils"]


def test_closed_deals_handle_cross_year_partial_sales_and_empty_books() -> None:
    """Cross-year partial sales split realized P&L across years while keeping All Time as one deal."""
    rows = [
        ledger_row(
            id=1,
            date_iso="2025-01-01",
            date_display="01/01/2025",
            year=2025,
            category="BUY",
            sub_category="US_BUY",
            currency="USD",
            clean_ticker="AAPL",
            security_name="Apple",
            quantity=10,
            fx_amount=-1000,
            total_commission=4,
        ),
        ledger_row(
            id=2,
            date_iso="2025-06-01",
            date_display="01/06/2025",
            year=2025,
            category="SELL",
            sub_category="US_SELL",
            currency="USD",
            clean_ticker="AAPL",
            security_name="Apple",
            quantity=4,
            fx_amount=500,
            total_commission=2,
        ),
        ledger_row(
            id=3,
            date_iso="2026-02-01",
            date_display="01/02/2026",
            year=2026,
            category="SELL",
            sub_category="US_SELL",
            currency="USD",
            clean_ticker="AAPL",
            security_name="Apple",
            quantity=6,
            fx_amount=900,
            total_commission=3,
        ),
    ]
    empty = compute_closed_deals([], RATE)
    y2025 = compute_closed_deals(rows, RATE, year=2025)
    y2026 = compute_closed_deals(rows, RATE, year=2026)
    entire = compute_closed_deals(rows, RATE, year=None)

    assert empty["stocks"] == []
    assert empty["summary"]["deal_count"] == 0
    assert y2025["stocks"][0]["deals"][0]["status"] == "partial"
    assert y2025["stocks"][0]["realized_pnl"] == 100
    assert y2025["stocks"][0]["is_currently_open"] is True
    assert y2025["stocks"][0]["current_open_shares"] == 6
    assert y2026["stocks"][0]["deals"][0]["status"] == "closed"
    assert y2026["stocks"][0]["realized_pnl"] == 300
    assert y2026["stocks"][0]["is_currently_open"] is False
    assert entire["stocks"][0]["deal_count"] == 1
    assert entire["stocks"][0]["realized_pnl"] == 400
    assert entire["stocks"][0]["commissions"] == 9

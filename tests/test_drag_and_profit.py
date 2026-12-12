"""Broker drag, capital gains tax shields, FX spreads, and profit attribution tests."""

from tests.support import ledger_row

from app.db import get_conn
from app.drag import compute_broker_drag, compute_dashboard
from app.fx import FxLookup
from app.ledger import LedgerReplayState, reconstruct_positions
from app.profit import compute_profit_attribution
from app.timeline import compute_transfers_and_timeline

RATE = FxLookup([("2020-01-01", 4.0)], has_boi=True)


def _attr_inputs(profit_ils: float = 0.0) -> tuple[dict, dict, dict]:
    performance = {
        "profit_ils": profit_ils,
        "profit_usd": 0.0,
        "latest_usd_ils": 4.0,
        "has_timeline": False,
        "valuation_mode": "ledger_cost_basis",
    }
    drag = {
        "total_drag_ils": 0.0,
        "dividend_tax": {"gross_dividends_ils": 0.0, "gross_dividends_usd": 0.0, "dividend_count": 0},
        "account_credits": {"total_ils": 0.0, "promo_bonus_ils": 0.0, "credit_interest_ils": 0.0},
    }
    return performance, drag, {"open_positions": []}


def test_closed_book_waterfall_equals_cost_basis_profit() -> None:
    """Gross trading gain puts commissions back, and the drag line takes them off exactly once."""
    rows = [
        ledger_row(id=1, date_iso="2025-01-02", category="DEPOSIT", sub_category="ILS_BANK_DEPOSIT", ils_amount=8000),
        ledger_row(
            id=2,
            date_iso="2025-01-06",
            category="BUY",
            sub_category="US_BUY",
            currency="USD",
            clean_ticker="AAPL",
            security_name="Apple",
            quantity=10,
            fx_amount=-1000,
            usd_cash_delta=-1000,
            total_commission=5,
            execution_price=100,
        ),
        ledger_row(
            id=3,
            date_iso="2025-02-01",
            category="DIVIDEND",
            sub_category="US_DIVIDEND",
            currency="USD",
            clean_ticker="AAPL",
            fx_amount=20,
            usd_cash_delta=20,
            execution_price=4,
        ),
        ledger_row(
            id=4,
            date_iso="2025-02-01",
            chrono_order=1,
            category="TAX",
            sub_category="DIVIDEND_TAX",
            currency="USD",
            clean_ticker="AAPL",
            fx_amount=-5,
            usd_cash_delta=-5,
            execution_price=4,
        ),
        ledger_row(
            id=5,
            date_iso="2025-03-01",
            category="SELL",
            sub_category="US_SELL",
            currency="USD",
            clean_ticker="AAPL",
            quantity=10,
            fx_amount=1500,
            usd_cash_delta=1500,
            total_commission=3,
            execution_price=150,
        ),
        ledger_row(id=6, date_iso="2025-04-01", category="HANDLING_FEE", sub_category="MONTHLY_CUSTODY_FEE", ils_amount=-25),
        ledger_row(id=7, date_iso="2025-05-01", category="PROMO_BONUS", sub_category="REFERRAL_BONUS", ils_amount=300),
    ]
    transfers, performance, _series = compute_transfers_and_timeline(rows, [], RATE, None)
    drag = compute_broker_drag(rows, RATE, "boi", 2.0, performance["profit_ils"])
    book = reconstruct_positions(rows)
    attr = compute_profit_attribution(rows, RATE, performance, drag, book, None)
    waterfall = (
        attr["realized_gains"]["ils"]
        + attr["unrealized_gains"]["ils"]
        + attr["dividends_gross"]["ils"]
        + attr["account_credits"]["ils"]
        + attr["fx_currency_impact"]["ils"]
        + attr["broker_and_tax_drag"]["ils"]
    )

    assert transfers["net_transfers_ils"] == 8000
    assert performance["valuation_mode"] == "ledger_cost_basis"
    assert performance["profit_ils"] == 2335
    assert performance["profit_usd"] == 583.75
    assert book["closed_positions"][0]["realized_pnl"] == 500
    assert attr["realized_gains"]["usd"] - book["closed_positions"][0]["realized_pnl"] == drag["commissions"]["total_usd"]
    assert attr["realized_gains"] == {"ils": 2032, "usd": 508, "sell_count": 1}
    assert attr["dividends_gross"]["ils"] == 80
    assert attr["account_credits"]["ils"] == 300
    assert attr["fx_currency_impact"]["ils"] == 0
    assert drag["total_drag_ils"] == 77
    assert attr["unrealized_gains"]["ils"] == 0
    assert waterfall == 2335


def test_realized_gains_stay_inside_the_requested_year() -> None:
    """Open lots carry across years, but a 2026 sale is not profit of 2025."""
    rows = [
        ledger_row(id=1, date_iso="2025-01-01", year=2025, category="BUY", sub_category="US_BUY", currency="USD", clean_ticker="AAPL", quantity=10, fx_amount=-1000, usd_cash_delta=-1000),
        ledger_row(id=2, date_iso="2025-06-01", year=2025, category="SELL", sub_category="US_SELL", currency="USD", clean_ticker="AAPL", quantity=4, fx_amount=500, usd_cash_delta=500),
        ledger_row(id=3, date_iso="2026-02-01", year=2026, category="SELL", sub_category="US_SELL", currency="USD", clean_ticker="AAPL", quantity=6, fx_amount=900, usd_cash_delta=900),
    ]
    performance, drag, positions = _attr_inputs()
    y2025 = compute_profit_attribution(rows, RATE, performance, drag, positions, 2025)
    entire = compute_profit_attribution(rows, RATE, performance, drag, positions, None)

    assert y2025["realized_gains"] == {"ils": 400, "usd": 100, "sell_count": 1}
    assert entire["realized_gains"] == {"ils": 1600, "usd": 400, "sell_count": 2}


def test_tax_memos_do_not_move_cash_and_each_year_keeps_its_own_shield() -> None:
    """Paid tax and refunds hit cash. Accruals do not. A 2026 shield cannot cancel a 2025 bill."""
    fx = FxLookup([("2025-01-01", 4.0), ("2026-01-01", 5.0)], has_boi=True)
    rows = [
        ledger_row(id=1, date_iso="2025-03-01", category="TAX", sub_category="CAPITAL_GAINS_TAX", ils_amount=-100, quantity=100),
        ledger_row(id=2, date_iso="2025-03-02", category="TAX", sub_category="TAX_REFUND", ils_amount=30, quantity=30),
        ledger_row(id=3, date_iso="2025-03-03", category="TAX_MEMO", sub_category="TAX_PAYABLE_ACCRUAL", quantity=200, is_non_cash_memo=1),
        ledger_row(id=4, date_iso="2025-03-04", category="TAX_MEMO", sub_category="TAX_SHIELD_ACCRUAL", quantity=50, is_non_cash_memo=1),
        ledger_row(id=5, date_iso="2026-03-01", year=2026, category="TAX", sub_category="CAPITAL_GAINS_TAX", ils_amount=-10, quantity=10),
        ledger_row(id=6, date_iso="2026-03-02", year=2026, category="TAX_MEMO", sub_category="TAX_PAYABLE_ACCRUAL", quantity=10, is_non_cash_memo=1),
        ledger_row(id=7, date_iso="2026-03-03", year=2026, category="TAX_MEMO", sub_category="TAX_SHIELD_ACCRUAL", quantity=80, is_non_cash_memo=1),
    ]
    state = LedgerReplayState()
    for row in rows:
        state.apply(row)
    tax = compute_broker_drag(rows, fx, "boi", 2.0, 0)["capital_gains_tax"]

    assert state.ils_cash == -80
    assert tax["settled_net_ils"] == 80
    assert tax["pending_unpaid_ils"] == 80
    assert tax["unused_shield_ils"] == 80
    assert tax["combined_ils"] == 160
    assert tax["settled_net_usd"] == 19.5
    assert tax["pending_unpaid_usd"] == 20
    assert tax["combined_usd"] == 39.5


def test_fx_spread_is_the_gap_to_the_reference_rate_not_the_principal() -> None:
    """A $7.50 conversion that settles commission costs its 0.15 spread, not $7.50, and not the trade commission again."""
    rows = [
        ledger_row(id=1, date_iso="2025-01-10", category="FX_CONVERSION", sub_category="BUY_USD", quantity=100, ils_amount=-410),
        ledger_row(id=2, date_iso="2025-01-11", category="FX_CONVERSION", sub_category="SELL_USD", quantity=50, ils_amount=190),
        ledger_row(id=3, date_iso="2025-01-12", category="FX_CONVERSION", sub_category="BUY_USD", quantity=7.5, ils_amount=-30.15),
        ledger_row(id=4, date_iso="2025-01-13", category="BUY", sub_category="US_BUY", currency="USD", total_commission=5, fx_amount=-100, usd_cash_delta=-100),
    ]
    boi = compute_broker_drag(rows, RATE, "boi", 2.0, 1000)
    manual = compute_broker_drag(rows, RATE, "manual", 2.0, 1000)

    assert boi["fx_spread"]["active_ils"] == 20.15
    assert boi["fx_spread"]["usd_volume"] == 157.5
    assert boi["fx_spread"]["avg_exec_rate"] == 4.001
    assert boi["fx_spread"]["avg_boi_rate"] == 4
    assert boi["fx_spread"]["boi_weighted_agorot"] == 12.79
    assert boi["commissions"]["total_ils"] == 20
    assert boi["fees_total_ils"] == 40.15
    assert manual["fx_spread"]["active_ils"] == 3.15
    assert manual["fx_spread"]["active_usd"] == 0.79
    assert manual["fx_spread"]["boi_estimated_ils"] == 20.15


def test_dividend_shekel_value_uses_the_print_on_the_row() -> None:
    """A USD dividend with a 3.50 print is 35 shekels. A missing print falls back to the reference rate. An ILS dividend is already in shekels."""
    rows = [
        ledger_row(id=1, category="DIVIDEND", sub_category="US_DIVIDEND", currency="USD", clean_ticker="AAPL", fx_amount=10, execution_price=3.5),
        ledger_row(id=2, category="DIVIDEND", sub_category="US_DIVIDEND", currency="USD", clean_ticker="MSFT", fx_amount=10, execution_price=0),
        ledger_row(id=3, category="DIVIDEND", sub_category="US_DIVIDEND", currency="USD", clean_ticker="NVDA", fx_amount=10, execution_price=None),
        ledger_row(id=4, category="TAX", sub_category="DIVIDEND_TAX", currency="USD", clean_ticker="AAPL", fx_amount=-2, execution_price=3.5),
        ledger_row(id=5, category="DIVIDEND", sub_category="ILS_DIVIDEND", clean_ticker="629014", ils_amount=80, execution_price=99),
        ledger_row(id=6, category="TAX", sub_category="DIVIDEND_TAX", clean_ticker="629014", ils_amount=-20, execution_price=99),
    ]
    div = compute_broker_drag(rows, RATE, "boi", 2.0, 0)["dividend_tax"]

    assert div["gross_dividends_ils"] == 195
    assert div["gross_dividends_usd"] == 50
    assert div["total_ils"] == 27
    assert div["total_usd"] == 7
    assert div["net_dividends_ils"] == 168
    assert div["dividend_count"] == 4


def test_fees_are_costs_and_credits_stay_credits() -> None:
    """A negative fee is a cost. A credit-interest reversal reduces credits. It does not become a fee."""
    rows = [
        ledger_row(id=1, category="HANDLING_FEE", sub_category="MONTHLY_CUSTODY_FEE", ils_amount=-25),
        ledger_row(id=2, category="INTEREST", sub_category="DEBIT_INTEREST", ils_amount=-3),
        ledger_row(id=3, category="INTEREST", sub_category="CREDIT_INTEREST", ils_amount=5),
        ledger_row(id=4, category="INTEREST", sub_category="CREDIT_INTEREST", ils_amount=-1),
        ledger_row(id=5, category="PROMO_BONUS", sub_category="REFERRAL_BONUS", ils_amount=300),
        ledger_row(id=6, category="BUY", sub_category="TASE_BUY", total_commission=10, ils_amount=-100),
        ledger_row(id=7, category="BUY", sub_category="US_BUY", currency="USD", total_commission=5, fx_amount=-50),
    ]
    drag = compute_broker_drag(rows, RATE, "boi", 2.0, -50)

    assert drag["handling_fees"]["total_ils"] == 25
    assert drag["debit_interest"]["total_ils"] == 3
    assert drag["commissions"]["total_ils"] == 30
    assert drag["commissions"]["total_usd"] == 7.5
    assert drag["commissions"]["ils_native"] == 10
    assert drag["commissions"]["usd_native"] == 5
    assert drag["commissions"]["trade_count"] == 2
    assert drag["fees_total_ils"] == 58
    assert drag["account_credits"] == {"promo_bonus_ils": 300, "credit_interest_ils": 4, "total_ils": 304}
    assert drag["gross_pre_drag_profit_ils"] == 8
    assert drag["drag_pct_of_gross_profit"] == round(58 / 8 * 100, 1)


def test_negative_gross_profit_has_no_drag_ratio() -> None:
    drag = compute_broker_drag(
        [ledger_row(category="HANDLING_FEE", sub_category="MONTHLY_CUSTODY_FEE", ils_amount=-10)],
        RATE,
        "boi",
        2.0,
        -50,
    )
    assert drag["total_drag_ils"] == 10
    assert drag["gross_pre_drag_profit_ils"] == -40
    assert drag["drag_pct_of_gross_profit"] is None


def test_unreadable_manual_agorot_falls_back_to_two(db_path) -> None:
    with get_conn(db_path) as conn:
        conn.execute("UPDATE settings SET value = 'nope' WHERE key = 'fx_manual_agorot'")
        dashboard = compute_dashboard(conn)
    assert dashboard["settings"] == {"fx_spread_mode": "boi", "fx_manual_agorot": 2.0}
    assert dashboard["performance"]["valuation_mode"] == "empty"
    assert dashboard["broker_drag"]["drag_pct_of_gross_profit"] is None

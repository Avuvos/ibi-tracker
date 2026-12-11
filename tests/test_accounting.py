"""Cash, positions, fees, taxes, and the profit waterfall on a synthetic ledger."""

from tests.support import insert_tx, ledger_row, portfolio_row

from app.db import get_conn
from app.drag import compute_broker_drag, compute_dashboard
from app.fx import FxLookup
from app.positions import LedgerReplayState, compute_closed_deals, query_transactions, reconstruct_positions
from app.profit import compute_profit_attribution
from app.timeline import compute_transfer_valuations, compute_transfers_and_timeline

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


def test_replay_does_not_charge_commission_twice_and_prices_tase_in_shekels() -> None:
    """Trade cash is already net of commission. A TASE print of 15050 is 150.50 shekels, not 15,050."""
    rows = [
        ledger_row(id=1, date_iso="2025-01-02", category="DEPOSIT", sub_category="ILS_BANK_DEPOSIT", ils_amount=1000),
        ledger_row(
            id=2,
            date_iso="2025-01-03",
            category="BUY",
            sub_category="US_BUY",
            currency="USD",
            clean_ticker="AAPL",
            security_name="Apple",
            symbol="AAPL",
            quantity=10,
            fx_amount=-1000,
            usd_cash_delta=-1000,
            total_commission=5,
            execution_price=100,
        ),
        ledger_row(
            id=3,
            date_iso="2025-01-04",
            category="BUY",
            sub_category="ILS_BUY",
            clean_ticker="629014",
            security_name="טבע",
            symbol="629014",
            quantity=2,
            ils_amount=-301,
            total_commission=1,
            execution_price=15050,
        ),
        ledger_row(id=4, date_iso="2025-01-05", category="STOCK_SPLIT", sub_category="BONUS_SPLIT_SHARES", currency="USD", clean_ticker="AAPL", security_name="Apple", quantity=10),
        ledger_row(
            id=5,
            date_iso="2025-02-01",
            category="DIVIDEND",
            sub_category="US_DIVIDEND",
            currency="USD",
            clean_ticker="AAPL",
            fx_amount=20,
            usd_cash_delta=20,
        ),
        ledger_row(
            id=6,
            date_iso="2025-02-01",
            chrono_order=1,
            category="TAX",
            sub_category="DIVIDEND_TAX",
            currency="USD",
            clean_ticker="AAPL",
            fx_amount=-5,
            usd_cash_delta=-5,
        ),
        ledger_row(
            id=7,
            date_iso="2025-02-02",
            category="TAX",
            sub_category="CAPITAL_GAINS_TAX",
            clean_ticker="AAPL",
            ils_amount=-40,
        ),
        ledger_row(
            id=8,
            date_iso="2025-03-01",
            category="SELL",
            sub_category="US_SELL",
            currency="USD",
            clean_ticker="AAPL",
            security_name="Apple",
            quantity=20,
            fx_amount=2000,
            usd_cash_delta=2000,
            total_commission=2,
            execution_price=None,
        ),
        ledger_row(
            id=9,
            date_iso="2025-03-02",
            category="BUY",
            sub_category="US_BUY",
            currency="USD",
            clean_ticker="MSFT",
            security_name="Microsoft",
            quantity=1,
            fx_amount=-10,
            usd_cash_delta=-10,
            execution_price=None,
        ),
        ledger_row(
            id=10,
            date_iso="2025-03-03",
            category="SELL",
            sub_category="US_SELL",
            currency="USD",
            clean_ticker="ORPH",
            security_name="Orphan",
            quantity=1,
            fx_amount=10,
            usd_cash_delta=10,
            execution_price=0,
        ),
    ]
    state = LedgerReplayState()
    for row in rows:
        state.apply(row)
    book = reconstruct_positions(rows)
    by_ticker = {p["ticker"]: p for p in book["open_positions"] + book["closed_positions"]}

    assert book["ils_cash"] == 659
    assert book["usd_cash"] == 1015
    assert book["usd_cash_source"] == "transactions"
    assert state.total_cost_value_ils(4) == 5060
    assert by_ticker["AAPL"]["shares"] == 0
    assert by_ticker["AAPL"]["realized_pnl"] == 1000
    assert by_ticker["AAPL"]["commissions"] == 7
    assert by_ticker["AAPL"]["dividends_net"] == 15
    assert by_ticker["AAPL"]["last_trade_price"] == 100
    assert by_ticker["629014"]["market"] == "TASE"
    assert by_ticker["629014"]["last_trade_price"] == 150.5
    assert by_ticker["629014"]["cost_basis"] == 301
    assert by_ticker["MSFT"]["last_trade_price"] is None
    assert by_ticker["ORPH"]["realized_pnl"] == 10
    assert by_ticker["ORPH"]["shares"] == 0
    assert [p["ticker"] for p in book["open_positions"]] == ["629014", "MSFT"]
    assert [p["ticker"] for p in book["closed_positions"]] == ["AAPL", "ORPH"]


def test_usd_statement_balance_overrides_only_when_it_is_current() -> None:
    """A May statement must not replace June's replayed cash. A June statement does."""
    rows = [ledger_row(date_iso="2025-06-15", date_display="15/06/2025", usd_cash_delta=10, currency="USD")]
    stale = reconstruct_positions(rows, latest_um_row={"date_iso": "2025-05-31", "usd_balance": 99})
    current = reconstruct_positions(rows, latest_um_row={"date_iso": "2025-06-01", "usd_balance": 1.25})
    statement_only = reconstruct_positions([], latest_um_row={"date_iso": "2025-06-01", "usd_balance": 4})

    assert (stale["usd_cash"], stale["usd_cash_source"]) == (10, "transactions")
    assert (current["usd_cash"], current["usd_cash_source"]) == (1.25, "usd_movements")
    assert (statement_only["usd_cash"], statement_only["usd_cash_source"]) == (4, "usd_movements")


def test_split_dilutes_average_cost_before_a_partial_sale() -> None:
    """A 2-for-1 bonus issue doubles the shares and cuts the average cost in half. It does not move cash."""
    rows = [
        ledger_row(id=1, date_iso="2025-01-02", category="BUY", sub_category="US_BUY", currency="USD", clean_ticker="AAPL", quantity=10, fx_amount=-1000, usd_cash_delta=-1000),
        ledger_row(id=2, date_iso="2025-02-01", category="STOCK_SPLIT", sub_category="BONUS_SPLIT_SHARES", currency="USD", clean_ticker="AAPL", quantity=10),
        ledger_row(id=3, date_iso="2025-03-01", category="SELL", sub_category="US_SELL", currency="USD", clean_ticker="AAPL", quantity=10, fx_amount=800, usd_cash_delta=800),
    ]
    book = reconstruct_positions(rows)
    performance, drag, positions = _attr_inputs()
    attr = compute_profit_attribution(rows, RATE, performance, drag, positions, None)
    held = book["open_positions"][0]

    assert book["usd_cash"] == -200
    assert held["shares"] == 10
    assert held["avg_cost"] == 50
    assert held["cost_basis"] == 500
    assert held["realized_pnl"] == 300
    assert attr["realized_gains"] == {"ils": 1200, "usd": 300, "sell_count": 1}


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


def test_transfers_ignore_fx_conversions_and_price_wires_from_the_account_timeline() -> None:
    """Converting shekels to dollars is not a bank deposit. Same-day wires split the timeline's shekel figure."""
    rows = [
        ledger_row(id=1, date_iso="2025-01-10", category="DEPOSIT", sub_category="ILS_BANK_DEPOSIT", ils_amount=1000),
        ledger_row(id=2, date_iso="2025-01-10", category="DEPOSIT", sub_category="USD_WIRE_DEPOSIT", currency="USD", fx_amount=100, execution_price=9),
        ledger_row(id=3, date_iso="2025-01-10", category="DEPOSIT", sub_category="USD_WIRE_DEPOSIT", currency="USD", fx_amount=200, execution_price=9),
        ledger_row(id=4, date_iso="2025-01-11", category="DEPOSIT", sub_category="USD_WIRE_DEPOSIT", currency="USD", fx_amount=100, execution_price=3.5),
        ledger_row(id=5, date_iso="2025-01-12", category="DEPOSIT", sub_category="USD_WIRE_DEPOSIT", currency="USD", fx_amount=100, execution_price=None),
        ledger_row(id=6, date_iso="2025-01-13", category="FX_CONVERSION", sub_category="BUY_USD", ils_amount=-9999, quantity=2500, usd_cash_delta=2500),
        ledger_row(id=7, date_iso="2025-01-13", category="WITHDRAWAL", sub_category="ILS_BANK_WITHDRAWAL", ils_amount=-250),
        ledger_row(id=8, date_iso="2024-06-01", year=2024, category="DEPOSIT", sub_category="ILS_BANK_DEPOSIT", ils_amount=9999),
    ]
    timeline = {
        "2025-01-10": 4000.0,
        "2025-01-11": -50.0,
        "2025-01-12": 0.4,
    }
    priced = compute_transfer_valuations(rows, timeline, RATE)
    points = [
        portfolio_row(date_iso="2025-01-10", deposit_withdrawal_ils=4000),
        portfolio_row(date_iso="2025-01-11", deposit_withdrawal_ils=-50),
        portfolio_row(date_iso="2025-01-12", deposit_withdrawal_ils=0.4),
    ]
    scoped, _perf, _series = compute_transfers_and_timeline(rows, points, RATE, 2025)
    entire, _, _ = compute_transfers_and_timeline(rows, points, RATE, None)

    assert 6 not in priced
    assert priced[2] == {"ils_val": 1000, "usd_val": 100}
    assert priced[3] == {"ils_val": 2000, "usd_val": 200}
    assert priced[4] == {"ils_val": 350, "usd_val": 100}
    assert priced[5] == {"ils_val": 400, "usd_val": 100}
    assert priced[7] == {"ils_val": -250, "usd_val": -62.5}
    assert scoped["deposits_ils"] == 4750
    assert scoped["withdrawals_ils"] == 250
    assert scoped["net_transfers_ils"] == 4500
    assert scoped["usd_wire_deposits_ils"] == 3750
    assert scoped["ils_bank_deposits_ils"] == 1000
    assert scoped["deposit_count"] == 5
    assert scoped["withdrawal_count"] == 1
    assert entire["net_transfers_ils"] == 14499


def test_twr_compounds_traded_days_and_skips_anchors() -> None:
    """An anchor day, even with a stored 100% print, is not a return. 10% then -10% is -1%, not +100%."""
    points = [
        portfolio_row(date_iso="2025-01-01", account_value_ils=1000, nominal_return_pct=10),
        portfolio_row(date_iso="2025-01-02", account_value_ils=1000, nominal_return_pct=100, is_anchor=1),
        portfolio_row(date_iso="2025-01-03", account_value_ils=1000, nominal_return_pct=-10),
    ]
    _transfers, performance, series = compute_transfers_and_timeline([], points, RATE, 2025)

    assert performance["twr_pct"] == -1
    assert performance["starting_value_ils"] == 1000
    assert performance["profit_ils"] == 0
    assert [point["daily_return_pct"] for point in series] == [10, 0, -10]


def test_opening_balance_is_not_a_deposit_and_usd_return_follows_the_fx_rate() -> None:
    """The prior mark is the start. A flat shekel value still loses dollars when the rate moves from 4 to 5."""
    fx = FxLookup([("2024-12-31", 4.0), ("2025-01-02", 5.0)], has_boi=True)
    rows = [ledger_row(id=1, date_iso="2025-01-02", category="DEPOSIT", sub_category="ILS_BANK_DEPOSIT", ils_amount=500)]
    points = [
        portfolio_row(date_iso="2024-12-31", year=2024, date_display="31/12/2024", account_value_ils=1000, is_anchor=1),
        portfolio_row(date_iso="2025-01-02", account_value_ils=1500, deposit_withdrawal_ils=500),
    ]
    transfers, performance, series = compute_transfers_and_timeline(rows, points, fx, 2025)

    assert transfers["net_transfers_ils"] == 500
    assert performance["starting_value_ils"] == 1000
    assert performance["ending_value_ils"] == 1500
    assert performance["profit_ils"] == 0
    assert series[0]["transfer_ils"] == 0
    assert series[1]["transfer_ils"] == 500
    assert series[1]["transfer_usd"] == 100
    assert series[1]["daily_return_pct"] == 0
    assert performance["profit_usd"] == -50
    assert series[1]["daily_return_usd_pct"] == -14.29


def test_cost_basis_year_starts_from_the_position_carried_in() -> None:
    """January's fee is a 2025 loss. The December deposit and the next January deposit stay outside that year."""
    rows = [
        ledger_row(id=1, date_iso="2024-12-31", year=2024, category="DEPOSIT", sub_category="ILS_BANK_DEPOSIT", ils_amount=4000),
        ledger_row(id=2, date_iso="2025-01-02", category="HANDLING_FEE", sub_category="MONTHLY_CUSTODY_FEE", ils_amount=-10),
        ledger_row(id=3, date_iso="2026-01-01", year=2026, category="DEPOSIT", sub_category="ILS_BANK_DEPOSIT", ils_amount=100),
    ]
    transfers, performance, series = compute_transfers_and_timeline(rows, [], RATE, 2025)
    _empty_transfers, empty, empty_series = compute_transfers_and_timeline(rows, [], RATE, 2030)

    assert performance["valuation_mode"] == "ledger_cost_basis"
    assert performance["starting_value_ils"] == 4000
    assert performance["ending_value_ils"] == 3990
    assert performance["profit_ils"] == -10
    assert transfers["net_transfers_ils"] == 0
    assert [(point["date_iso"], point["daily_return_pct"], point["transfer_ils"]) for point in series] == [("2025-01-02", 0, 0)]
    assert empty["valuation_mode"] == "empty"
    assert empty["profit_ils"] == 0
    assert empty["has_timeline"] is False
    assert empty_series == []
    assert empty["latest_usd_ils"] == 3.35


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


def test_transaction_query_hides_tax_memos_and_keeps_fx_conversions_out_of_fees(db_path) -> None:
    with get_conn(db_path) as conn:
        conn.execute("INSERT INTO fx_rates (date_iso, usd_ils, source) VALUES ('2025-01-10', 3.5, 'boi')")
        conn.execute("INSERT INTO fx_rates (date_iso, usd_ils, source) VALUES ('2025-02-01', 9.0, 'boi')")
        insert_tx(conn, date_iso="2025-01-15", category="BUY", sub_category="US_BUY", currency="USD", clean_ticker="AAPL", symbol="AAPL", security_name="Apple", total_commission=5, chrono_order=1)
        insert_tx(conn, date_iso="2025-01-16", category="DEPOSIT", sub_category="ILS_BANK_DEPOSIT", ils_amount=1000, chrono_order=2)
        insert_tx(conn, date_iso="2025-01-17", category="TAX_MEMO", sub_category="TAX_PAYABLE_ACCRUAL", security_name="מס לשלם", is_non_cash_memo=1, chrono_order=3)
        insert_tx(
            conn,
            date_iso="2025-01-18",
            category="STOCK_SPLIT",
            sub_category="BONUS_SPLIT_SHARES",
            currency="USD",
            clean_ticker="AAPL",
            symbol="AAPL",
            security_name="Apple",
            is_non_cash_memo=1,
            chrono_order=4,
        )
        insert_tx(conn, date_iso="2025-01-19", category="HANDLING_FEE", sub_category="MONTHLY_CUSTODY_FEE", ils_amount=-10, chrono_order=5)
        insert_tx(conn, date_iso="2025-01-20", category="INTEREST", sub_category="DEBIT_INTEREST", ils_amount=-3, chrono_order=6)
        insert_tx(conn, date_iso="2025-01-21", category="FX_CONVERSION", sub_category="BUY_USD", quantity=7.5, ils_amount=-30, chrono_order=7)
        insert_tx(conn, date_iso="2024-12-01", year=2024, category="DEPOSIT", sub_category="ILS_BANK_DEPOSIT", ils_amount=50, chrono_order=0)

        visible = query_transactions(conn)
        fees = query_transactions(conn, category="FEE")
        assert visible[0]["date_iso"] == "2025-01-21"
        assert visible[-1]["date_iso"] == "2024-12-01"
        assert len(visible) == 7
        assert len(query_transactions(conn, include_memos=True)) == 8
        assert len(query_transactions(conn, category="TAX_MEMO")) == 1
        assert len(query_transactions(conn, category="COMMISSION")) == 1
        assert {row["category"] for row in fees} == {"BUY", "HANDLING_FEE", "INTEREST"}
        assert {row["category"] for row in query_transactions(conn, currency="USD")} == {"BUY", "STOCK_SPLIT"}
        assert len(query_transactions(conn, search="aapl")) == 2
        assert len(query_transactions(conn, search="   ")) == 7
        assert len(query_transactions(conn, year=2024)) == 1
        assert len(query_transactions(conn, year=2025, category="DEPOSIT")) == 1
        buy = next(row for row in visible if row["category"] == "BUY")
        assert buy["boi_usd_ils"] == 3.5


def test_closed_deals_include_reopened_and_partial_positions_and_match_realized_pnl() -> None:
    """Closed deals include both fully closed stocks and open stocks with past closed deals, excluding current open lots."""
    rows = [
        # AVGO: 2 closed round-trips in 2026 + 1 open lot not yet sold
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
        # TASE ETF: partial sell then buy then full close in 2025 (agorot price -> shekels)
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
        # QQQ: only bought, never sold -> must not appear in closed deals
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

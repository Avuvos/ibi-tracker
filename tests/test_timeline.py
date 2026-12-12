"""Bank transfers, mark-to-market TWR, and cost-basis timeline tests."""

from tests.support import ledger_row, portfolio_row

from app.analytics import compute_transfer_valuations, compute_transfers_and_timeline
from app.fx import FxLookup

RATE = FxLookup([("2020-01-01", 4.0)], has_boi=True)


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

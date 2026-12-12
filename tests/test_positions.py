"""Cash balances, open/closed position replay, splits, and ledger query filters."""

from tests.support import insert_tx, ledger_row

from app.analytics import compute_profit_attribution
from app.db import get_conn
from app.fx import FxLookup
from app.ledger import LedgerReplayState, TransactionFilter, query_transactions, reconstruct_positions

RATE = FxLookup([("2020-01-01", 4.0)], has_boi=True)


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
    performance = {"profit_ils": 0.0, "profit_usd": 0.0, "latest_usd_ils": 4.0, "has_timeline": False, "valuation_mode": "ledger_cost_basis"}
    drag = {
        "total_drag_ils": 0.0,
        "dividend_tax": {"gross_dividends_ils": 0.0, "gross_dividends_usd": 0.0, "dividend_count": 0},
        "account_credits": {"total_ils": 0.0, "promo_bonus_ils": 0.0, "credit_interest_ils": 0.0},
    }
    attr = compute_profit_attribution(rows, RATE, performance, drag, {"open_positions": []}, None)
    held = book["open_positions"][0]

    assert book["usd_cash"] == -200
    assert held["shares"] == 10
    assert held["avg_cost"] == 50
    assert held["cost_basis"] == 500
    assert held["realized_pnl"] == 300
    assert attr["realized_gains"] == {"ils": 1200, "usd": 300, "sell_count": 1}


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
        fees = query_transactions(conn, TransactionFilter(category="FEE"))
        assert visible[0]["date_iso"] == "2025-01-21"
        assert visible[-1]["date_iso"] == "2024-12-01"
        assert len(visible) == 7
        assert len(query_transactions(conn, TransactionFilter(include_memos=True))) == 8
        assert len(query_transactions(conn, TransactionFilter(category="TAX_MEMO"))) == 1
        assert len(query_transactions(conn, TransactionFilter(category="COMMISSION"))) == 1
        assert {row["category"] for row in fees} == {"BUY", "HANDLING_FEE", "INTEREST"}
        assert {row["category"] for row in query_transactions(conn, TransactionFilter(currency="USD"))} == {"BUY", "STOCK_SPLIT"}
        assert len(query_transactions(conn, TransactionFilter(search="aapl"))) == 2
        assert len(query_transactions(conn, TransactionFilter(search="   "))) == 7
        assert len(query_transactions(conn, TransactionFilter(year=2024))) == 1
        assert len(query_transactions(conn, TransactionFilter(year=2025, category="DEPOSIT"))) == 1
        buy = next(row for row in visible if row["category"] == "BUY")
        assert buy["boi_usd_ils"] == 3.5

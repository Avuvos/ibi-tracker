"""Replay the ledger into cash balances and holdings."""

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.fx import FxLookup

SHARE_DUST = 1e-6


@dataclass
class PositionAcc:
    """Running share, cost, and dividend totals for one ticker."""

    ticker: str
    security_name: str
    market: str
    currency: str
    shares: float = 0.0
    cost_basis: float = 0.0
    realized_pnl: float = 0.0
    dividends_gross: float = 0.0
    dividends_tax: float = 0.0
    commissions: float = 0.0
    last_trade_price: float | None = None


@dataclass
class LedgerReplayState:
    """Single source of truth for replaying chronological cash & equity position state."""

    ils_cash: float = 0.0
    usd_cash: float = 0.0
    last_date_display: str | None = None
    last_date_iso: str | None = None
    positions: dict[str, PositionAcc] = field(default_factory=dict)

    def apply(self, r: sqlite3.Row) -> None:
        """Replay one ledger row into cash and holdings."""
        self.last_date_display = r["date_display"]
        self.last_date_iso = r["date_iso"]
        self.ils_cash = round(self.ils_cash + float(r["ils_amount"]), 2)
        self.usd_cash = round(self.usd_cash + float(r["usd_cash_delta"]), 2)

        ticker = r["clean_ticker"]
        if not ticker:
            return

        pos = self.positions.get(ticker)
        if pos is None:
            is_tase = r["sub_category"] in ("TASE_BUY", "TASE_SELL") or ticker.isdigit()
            pos = PositionAcc(
                ticker=ticker,
                security_name=r["security_name"],
                market="TASE" if is_tase else "US",
                currency="ILS" if is_tase else "USD",
            )
            self.positions[ticker] = pos

        cat = r["category"]
        qty = float(r["quantity"])
        comm = float(r["total_commission"])
        flow = float(r["fx_amount"]) if pos.currency == "USD" else float(r["ils_amount"])

        if cat == "BUY":
            pos.security_name = r["security_name"]
            pos.shares = round(pos.shares + qty, 6)
            pos.cost_basis += abs(flow)
            pos.commissions += comm
            if r["execution_price"]:
                pos.last_trade_price = round(float(r["execution_price"]) * (0.01 if pos.market == "TASE" else 1.0), 2)
        elif cat == "STOCK_SPLIT":
            pos.shares = round(pos.shares + qty, 6)
        elif cat == "SELL":
            avg_cost = (pos.cost_basis / pos.shares) if pos.shares > 0 else 0.0
            cost_removed = avg_cost * qty
            pos.realized_pnl += flow - cost_removed
            pos.shares = round(max(0.0, pos.shares - qty), 6)
            pos.cost_basis = max(0.0, pos.cost_basis - cost_removed)
            pos.commissions += comm
            if r["execution_price"]:
                pos.last_trade_price = round(float(r["execution_price"]) * (0.01 if pos.market == "TASE" else 1.0), 2)
        elif cat == "DIVIDEND":
            pos.dividends_gross += float(r["fx_amount"]) if r["currency"] == "USD" else float(r["ils_amount"])
        elif cat == "TAX" and r["sub_category"] == "DIVIDEND_TAX":
            pos.dividends_tax += abs(float(r["fx_amount"]) if r["currency"] == "USD" else float(r["ils_amount"]))

    def total_cost_value_ils(self, usd_ils_rate: float) -> float:
        """Mark cash and cost basis to ILS at the given rate."""
        tase_cost = sum(p.cost_basis for p in self.positions.values() if p.currency == "ILS")
        us_cost = sum(p.cost_basis for p in self.positions.values() if p.currency == "USD")
        return round(self.ils_cash + tase_cost + (self.usd_cash + us_cost) * usd_ils_rate, 2)


def reconstruct_positions(tx_rows: list[sqlite3.Row], latest_um_row: sqlite3.Row | None = None) -> dict[str, Any]:
    """Replay the ledger into open and closed positions."""
    state = LedgerReplayState()
    for r in tx_rows:
        state.apply(r)

    usd_cash = state.usd_cash
    usd_cash_source = "transactions"
    if latest_um_row is not None and (state.last_date_iso is None or latest_um_row["date_iso"] >= state.last_date_iso[:7]):
        usd_cash = round(float(latest_um_row["usd_balance"]), 2)
        usd_cash_source = "usd_movements"

    open_positions, closed_positions = [], []
    for p in state.positions.values():
        avg_cost = (p.cost_basis / p.shares) if p.shares > SHARE_DUST else 0.0
        entry = {
            "ticker": p.ticker,
            "security_name": p.security_name,
            "market": p.market,
            "currency": p.currency,
            "shares": round(p.shares, 4),
            "avg_cost": round(avg_cost, 2),
            "cost_basis": round(p.cost_basis, 2),
            "realized_pnl": round(p.realized_pnl, 2),
            "dividends_gross": round(p.dividends_gross, 2),
            "dividends_net": round(p.dividends_gross - p.dividends_tax, 2),
            "commissions": round(p.commissions, 2),
            "last_trade_price": p.last_trade_price,
        }
        (open_positions if entry["shares"] > SHARE_DUST else closed_positions).append(entry)

    open_positions.sort(key=lambda x: x["cost_basis"], reverse=True)
    closed_positions.sort(key=lambda x: abs(x["realized_pnl"]), reverse=True)

    return {
        "as_of_ledger_date": state.last_date_display,
        "ils_cash": round(state.ils_cash, 2),
        "usd_cash": usd_cash,
        "usd_cash_source": usd_cash_source,
        "open_positions": open_positions,
        "closed_positions": closed_positions,
    }


def query_transactions(
    conn: sqlite3.Connection,
    year: int | None = None,
    category: str | None = None,
    currency: str | None = None,
    search: str | None = None,
    include_memos: bool = False,
) -> list[dict[str, Any]]:
    """Return filtered ledger rows with the Bank of Israel rate for each date."""
    fx = FxLookup.from_conn(conn)
    clauses, params = ["1=1"], []

    if year is not None:
        clauses.append("year = ?")
        params.append(year)
    if not include_memos and category not in ("TAX_MEMO", "STOCK_SPLIT"):
        clauses.append("(is_non_cash_memo = 0 OR category = 'STOCK_SPLIT')")
    if category == "COMMISSION":
        clauses.append("total_commission > 0")
    elif category == "FEE":
        clauses.append("(category = 'HANDLING_FEE' OR sub_category = 'DEBIT_INTEREST' OR total_commission > 0)")
    elif category:
        clauses.append("category = ?")
        params.append(category)
    if currency:
        clauses.append("currency = ?")
        params.append(currency)
    if search and search.strip():
        q = f"%{search.strip()}%"
        clauses.append("(security_name LIKE ? OR symbol LIKE ? OR clean_ticker LIKE ? OR op_type LIKE ?)")
        params.extend([q, q, q, q])

    rows = conn.execute(
        f"SELECT * FROM transactions WHERE {' AND '.join(clauses)} ORDER BY date_iso DESC, chrono_order DESC, id DESC",
        params,
    ).fetchall()
    return [{**dict(r), "boi_usd_ils": round(fx.get(r["date_iso"]), 4)} for r in rows]

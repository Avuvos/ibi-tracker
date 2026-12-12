"""Replay the ledger into cash balances, holdings, and closed deals."""

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.enums import Currency, DealStatus, Market, TransactionCategory, TransactionSubCategory
from app.fx import FxLookup

SHARE_DUST = 1e-6


@dataclass
class _DealTracker:
    """Running cycle state for reconstructing closed deals per ticker."""

    ticker: str
    security_name: str
    market: str
    currency: str
    shares: float = 0.0
    cost_basis: float = 0.0
    buy_comm_pool: float = 0.0
    cycle_opened_iso: str | None = None
    cycle_opened_display: str | None = None
    cycle_trades: list[dict[str, Any]] = field(default_factory=list)
    cycle_sells_in_scope: list[dict[str, Any]] = field(default_factory=list)
    closed_deals: list[dict[str, Any]] = field(default_factory=list)

    def finalize_cycle(self, status: str, year: int | None) -> None:
        if not self.cycle_sells_in_scope:
            return
        sells = self.cycle_sells_in_scope
        deal_cost = sum(s["cost_removed"] for s in sells)
        deal_proceeds = sum(s["proceeds"] for s in sells)
        deal_pnl = deal_proceeds - deal_cost
        deal_pnl_ils = sum(s["pnl_ils"] for s in sells)
        deal_pnl_usd = sum(s["pnl_usd"] for s in sells)
        deal_shares = sum(s["qty"] for s in sells)
        deal_comm = sum(s["comm"] for s in sells)
        trades = self.cycle_trades if year is None else [t for t in self.cycle_trades if t["action"] != TransactionCategory.SELL or t["year"] == year]

        self.closed_deals.append(
            {
                "deal_number": len(self.closed_deals) + 1,
                "status": status,
                "opened_date": self.cycle_opened_display or sells[0]["date_display"],
                "opened_date_iso": self.cycle_opened_iso or sells[0]["date_iso"],
                "closed_date": sells[-1]["date_display"],
                "closed_date_iso": sells[-1]["date_iso"],
                "sell_count": len(sells),
                "shares_closed": round(deal_shares, 4),
                "total_cost": round(deal_cost, 2),
                "total_proceeds": round(deal_proceeds, 2),
                "realized_pnl": round(deal_pnl, 2),
                "realized_pnl_ils": round(deal_pnl_ils, 2),
                "realized_pnl_usd": round(deal_pnl_usd, 2),
                "return_pct": round((deal_pnl / deal_cost) * 100.0, 2) if deal_cost > SHARE_DUST else None,
                "commissions": round(deal_comm, 2),
                "trades": trades,
            }
        )

    def reset_cycle(self) -> None:
        self.shares = 0.0
        self.cost_basis = 0.0
        self.buy_comm_pool = 0.0
        self.cycle_opened_iso = None
        self.cycle_opened_display = None
        self.cycle_trades = []
        self.cycle_sells_in_scope = []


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
            is_tase = r["sub_category"] in (TransactionSubCategory.TASE_BUY, TransactionSubCategory.TASE_SELL) or ticker.isdigit()
            pos = PositionAcc(
                ticker=ticker,
                security_name=r["security_name"],
                market=Market.TASE if is_tase else Market.US,
                currency=Currency.ILS if is_tase else Currency.USD,
            )
            self.positions[ticker] = pos

        category = r["category"]
        qty = float(r["quantity"])
        comm = float(r["total_commission"])
        flow = float(r["fx_amount"]) if pos.currency == Currency.USD else float(r["ils_amount"])

        if category == TransactionCategory.BUY:
            pos.security_name = r["security_name"]
            pos.shares = round(pos.shares + qty, 6)
            pos.cost_basis += abs(flow)
            pos.commissions += comm
            if r["execution_price"]:
                pos.last_trade_price = round(float(r["execution_price"]) * (0.01 if pos.market == Market.TASE else 1.0), 2)
        elif category == TransactionCategory.STOCK_SPLIT:
            pos.shares = round(pos.shares + qty, 6)
        elif category == TransactionCategory.SELL:
            avg_cost = (pos.cost_basis / pos.shares) if pos.shares > 0 else 0.0
            cost_removed = avg_cost * qty
            pos.realized_pnl += flow - cost_removed
            pos.shares = round(max(0.0, pos.shares - qty), 6)
            pos.cost_basis = max(0.0, pos.cost_basis - cost_removed)
            pos.commissions += comm
            if r["execution_price"]:
                pos.last_trade_price = round(float(r["execution_price"]) * (0.01 if pos.market == Market.TASE else 1.0), 2)
        elif category == TransactionCategory.DIVIDEND:
            pos.dividends_gross += float(r["fx_amount"]) if r["currency"] == Currency.USD else float(r["ils_amount"])
        elif category == TransactionCategory.TAX and r["sub_category"] == TransactionSubCategory.DIVIDEND_TAX:
            pos.dividends_tax += abs(float(r["fx_amount"]) if r["currency"] == Currency.USD else float(r["ils_amount"]))

    def total_cost_value_ils(self, usd_ils_rate: float) -> float:
        """Mark cash and cost basis to ILS at the given rate."""
        tase_cost = sum(p.cost_basis for p in self.positions.values() if p.currency == Currency.ILS)
        us_cost = sum(p.cost_basis for p in self.positions.values() if p.currency == Currency.USD)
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
    if not include_memos and category not in (TransactionCategory.TAX_MEMO, TransactionCategory.STOCK_SPLIT):
        clauses.append(f"(is_non_cash_memo = 0 OR category = '{TransactionCategory.STOCK_SPLIT}')")
    if category == "COMMISSION":
        clauses.append("total_commission > 0")
    elif category == "FEE":
        clauses.append(f"(category = '{TransactionCategory.HANDLING_FEE}' OR sub_category = '{TransactionSubCategory.DEBIT_INTEREST}' OR total_commission > 0)")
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


def compute_closed_deals(all_tx: list[sqlite3.Row], fx: FxLookup, year: int | None = None) -> dict[str, Any]:
    """Reconstruct closed buy-and-sell deals per stock, including stocks with current open positions."""
    trackers: dict[str, _DealTracker] = {}

    for r in all_tx:
        if year is not None and int(r["year"]) > year:
            continue
        ticker = r["clean_ticker"]
        if not ticker:
            continue
        category = r["category"]
        if category not in (TransactionCategory.BUY, TransactionCategory.SELL, TransactionCategory.STOCK_SPLIT):
            continue

        t = trackers.get(ticker)
        if t is None:
            is_tase = r["sub_category"] in (TransactionSubCategory.TASE_BUY, TransactionSubCategory.TASE_SELL) or ticker.isdigit()
            t = _DealTracker(
                ticker=ticker,
                security_name=r["security_name"],
                market=Market.TASE if is_tase else Market.US,
                currency=Currency.ILS if is_tase else Currency.USD,
            )
            trackers[ticker] = t

        qty = float(r["quantity"])
        comm = float(r["total_commission"])
        flow = float(r["fx_amount"]) if t.currency == Currency.USD else float(r["ils_amount"])
        exec_price = round(float(r["execution_price"]) * (0.01 if t.market == Market.TASE else 1.0), 2) if r["execution_price"] else None
        tx_year = int(r["year"])

        if category == TransactionCategory.BUY:
            t.security_name = r["security_name"]
            if t.shares <= SHARE_DUST:
                t.cycle_opened_iso = r["date_iso"]
                t.cycle_opened_display = r["date_display"]
                t.cycle_trades = []
                t.cycle_sells_in_scope = []
            cost = abs(flow)
            t.shares = round(t.shares + qty, 6)
            t.cost_basis += cost
            t.buy_comm_pool += comm
            t.cycle_trades.append(
                {
                    "date_iso": r["date_iso"],
                    "date_display": r["date_display"],
                    "year": tx_year,
                    "action": TransactionCategory.BUY,
                    "quantity": round(qty, 4),
                    "exec_price": exec_price,
                    "value": round(-cost, 2),
                    "cost_basis": round(cost, 2),
                    "commission": round(comm, 2),
                    "pnl": None,
                    "return_pct": None,
                }
            )
        elif category == TransactionCategory.STOCK_SPLIT:
            t.shares = round(t.shares + qty, 6)
            t.cycle_trades.append(
                {
                    "date_iso": r["date_iso"],
                    "date_display": r["date_display"],
                    "year": tx_year,
                    "action": TransactionCategory.STOCK_SPLIT,
                    "quantity": round(qty, 4),
                    "exec_price": None,
                    "value": 0.0,
                    "cost_basis": 0.0,
                    "commission": 0.0,
                    "pnl": None,
                    "return_pct": None,
                }
            )
        elif category == TransactionCategory.SELL:
            if t.shares > SHARE_DUST:
                ratio = min(1.0, qty / t.shares)
                cost_removed = t.cost_basis * ratio
                buy_comm_removed = t.buy_comm_pool * ratio
            else:
                cost_removed = 0.0
                buy_comm_removed = 0.0

            proceeds = flow
            pnl = proceeds - cost_removed
            rate = fx.get(r["date_iso"])
            pnl_ils = pnl * rate if t.currency == Currency.USD else pnl
            pnl_usd = pnl if t.currency == Currency.USD else (pnl / rate if rate > 0 else 0.0)

            t.shares = round(max(0.0, t.shares - qty), 6)
            t.cost_basis = max(0.0, t.cost_basis - cost_removed)
            t.buy_comm_pool = max(0.0, t.buy_comm_pool - buy_comm_removed)

            sell_trade = {
                "date_iso": r["date_iso"],
                "date_display": r["date_display"],
                "year": tx_year,
                "action": TransactionCategory.SELL,
                "quantity": round(qty, 4),
                "exec_price": exec_price,
                "value": round(proceeds, 2),
                "cost_basis": round(cost_removed, 2),
                "commission": round(comm, 2),
                "pnl": round(pnl, 2),
                "return_pct": round((pnl / cost_removed) * 100.0, 2) if cost_removed > SHARE_DUST else None,
            }
            t.cycle_trades.append(sell_trade)

            if year is None or tx_year == year:
                t.cycle_sells_in_scope.append(
                    {
                        "date_iso": r["date_iso"],
                        "date_display": r["date_display"],
                        "qty": qty,
                        "cost_removed": cost_removed,
                        "proceeds": proceeds,
                        "pnl": pnl,
                        "pnl_ils": pnl_ils,
                        "pnl_usd": pnl_usd,
                        "comm": buy_comm_removed + comm,
                    }
                )

            if t.shares <= SHARE_DUST:
                t.finalize_cycle(DealStatus.CLOSED, year)
                t.reset_cycle()

    stocks: list[dict[str, Any]] = []
    for t in trackers.values():
        if t.cycle_sells_in_scope:
            t.finalize_cycle(DealStatus.PARTIAL, year)
        if not t.closed_deals:
            continue

        open_shares = round(t.shares, 4) if t.shares > SHARE_DUST else 0.0
        open_cost = round(t.cost_basis, 2) if open_shares > 0 else 0.0
        tot_cost = sum(d["total_cost"] for d in t.closed_deals)
        tot_proceeds = sum(d["total_proceeds"] for d in t.closed_deals)
        tot_pnl = tot_proceeds - tot_cost
        tot_pnl_ils = sum(d["realized_pnl_ils"] for d in t.closed_deals)
        tot_pnl_usd = sum(d["realized_pnl_usd"] for d in t.closed_deals)

        stocks.append(
            {
                "ticker": t.ticker,
                "security_name": t.security_name,
                "market": t.market,
                "currency": t.currency,
                "deal_count": len(t.closed_deals),
                "sell_count": sum(d["sell_count"] for d in t.closed_deals),
                "shares_closed": round(sum(d["shares_closed"] for d in t.closed_deals), 4),
                "total_cost": round(tot_cost, 2),
                "total_proceeds": round(tot_proceeds, 2),
                "realized_pnl": round(tot_pnl, 2),
                "realized_pnl_ils": round(tot_pnl_ils, 2),
                "realized_pnl_usd": round(tot_pnl_usd, 2),
                "return_pct": round((tot_pnl / tot_cost) * 100.0, 2) if tot_cost > SHARE_DUST else None,
                "commissions": round(sum(d["commissions"] for d in t.closed_deals), 2),
                "first_opened_date": t.closed_deals[0]["opened_date"],
                "first_opened_date_iso": t.closed_deals[0]["opened_date_iso"],
                "last_closed_date": t.closed_deals[-1]["closed_date"],
                "last_closed_date_iso": t.closed_deals[-1]["closed_date_iso"],
                "is_currently_open": open_shares > 0,
                "current_open_shares": open_shares,
                "current_open_cost_basis": open_cost,
                "deals": t.closed_deals,
            }
        )

    stocks.sort(key=lambda s: (s["last_closed_date_iso"], abs(s["realized_pnl_ils"])), reverse=True)

    all_deals = [d for s in stocks for d in s["deals"]]
    return {
        "summary": {
            "ticker_count": len(stocks),
            "deal_count": len(all_deals),
            "sell_count": sum(s["sell_count"] for s in stocks),
            "usd_realized_pnl": round(sum(s["realized_pnl"] for s in stocks if s["currency"] == Currency.USD), 2),
            "ils_realized_pnl": round(sum(s["realized_pnl"] for s in stocks if s["currency"] == Currency.ILS), 2),
            "total_realized_ils": round(sum(s["realized_pnl_ils"] for s in stocks), 2),
            "total_realized_usd": round(sum(s["realized_pnl_usd"] for s in stocks), 2),
            "win_count": sum(1 for d in all_deals if d["realized_pnl"] > 0),
            "loss_count": sum(1 for d in all_deals if d["realized_pnl"] < 0),
        },
        "stocks": stocks,
    }

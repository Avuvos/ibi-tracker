"""Reconstruct closed buy-and-sell round-trip deals per stock."""

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.enums import Currency, DealStatus, Market, TransactionCategory
from app.fx import FxLookup
from app.ledger.parsers import TradeRow
from app.ledger.positions import SHARE_DECIMALS, SHARE_DISPLAY_DECIMALS, SHARE_DUST


@dataclass
class _DealTracker:
    """Running cycle state for reconstructing closed deals per ticker."""

    ticker: str
    security_name: str
    market: Market
    currency: Currency
    shares: float = 0.0
    cost_basis: float = 0.0
    buy_comm_pool: float = 0.0
    cycle_opened_iso: str | None = None
    cycle_opened_display: str | None = None
    cycle_trades: list[dict[str, Any]] = field(default_factory=list)
    cycle_sells_in_scope: list[dict[str, Any]] = field(default_factory=list)
    closed_deals: list[dict[str, Any]] = field(default_factory=list)

    @property
    def has_open_shares(self) -> bool:
        """Return True when the active cycle still holds shares above dust threshold."""
        return self.shares > SHARE_DUST

    def finalize_cycle(self, status: DealStatus, year: int | None) -> None:
        """Close out the current cycle's in-scope sells into a deal record."""
        if not self.cycle_sells_in_scope:
            return
        sells = self.cycle_sells_in_scope
        deal_cost = sum(s["cost_removed"] for s in sells)
        deal_proceeds = sum(s["proceeds"] for s in sells)
        deal_pnl = deal_proceeds - deal_cost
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
                "shares_closed": round(sum(s["qty"] for s in sells), SHARE_DISPLAY_DECIMALS),
                "total_cost": round(deal_cost, 2),
                "total_proceeds": round(deal_proceeds, 2),
                "realized_pnl": round(deal_pnl, 2),
                "realized_pnl_ils": round(sum(s["pnl_ils"] for s in sells), 2),
                "realized_pnl_usd": round(sum(s["pnl_usd"] for s in sells), 2),
                "return_pct": round((deal_pnl / deal_cost) * 100.0, 2) if deal_cost > SHARE_DUST else None,
                "commissions": round(sum(s["comm"] for s in sells), 2),
                "trades": trades,
            }
        )

    def reset_cycle(self) -> None:
        """Clear lot accumulators after a full exit."""
        self.shares = 0.0
        self.cost_basis = 0.0
        self.buy_comm_pool = 0.0
        self.cycle_opened_iso = None
        self.cycle_opened_display = None
        self.cycle_trades = []
        self.cycle_sells_in_scope = []


def _get_or_create_tracker(trackers: dict[str, _DealTracker], trade: TradeRow) -> _DealTracker:
    tracker = trackers.get(trade.ticker)
    if tracker is not None:
        return tracker
    tracker = _DealTracker(ticker=trade.ticker, security_name=trade.security_name, market=trade.market, currency=trade.currency)
    trackers[trade.ticker] = tracker
    return tracker


def _apply_buy(tracker: _DealTracker, trade: TradeRow) -> None:
    tracker.security_name = trade.security_name
    if not tracker.has_open_shares:
        tracker.cycle_opened_iso = trade.date_iso
        tracker.cycle_opened_display = trade.date_display
        tracker.cycle_trades = []
        tracker.cycle_sells_in_scope = []
    cost = abs(trade.flow)
    tracker.shares = round(tracker.shares + trade.quantity, SHARE_DECIMALS)
    tracker.cost_basis += cost
    tracker.buy_comm_pool += trade.commission
    tracker.cycle_trades.append(
        {
            "date_iso": trade.date_iso,
            "date_display": trade.date_display,
            "year": trade.year,
            "action": TransactionCategory.BUY,
            "quantity": round(trade.quantity, SHARE_DISPLAY_DECIMALS),
            "exec_price": trade.execution_price,
            "value": round(-cost, 2),
            "cost_basis": round(cost, 2),
            "commission": round(trade.commission, 2),
            "pnl": None,
            "return_pct": None,
        }
    )


def _apply_split(tracker: _DealTracker, trade: TradeRow) -> None:
    tracker.shares = round(tracker.shares + trade.quantity, SHARE_DECIMALS)
    tracker.cycle_trades.append(
        {
            "date_iso": trade.date_iso,
            "date_display": trade.date_display,
            "year": trade.year,
            "action": TransactionCategory.STOCK_SPLIT,
            "quantity": round(trade.quantity, SHARE_DISPLAY_DECIMALS),
            "exec_price": None,
            "value": 0.0,
            "cost_basis": 0.0,
            "commission": 0.0,
            "pnl": None,
            "return_pct": None,
        }
    )


def _apply_sell(tracker: _DealTracker, trade: TradeRow, fx: FxLookup, year: int | None) -> None:
    if tracker.has_open_shares:
        ratio = min(1.0, trade.quantity / tracker.shares)
        cost_removed = tracker.cost_basis * ratio
        buy_comm_removed = tracker.buy_comm_pool * ratio
    else:
        cost_removed = 0.0
        buy_comm_removed = 0.0

    proceeds = trade.flow
    pnl = proceeds - cost_removed
    rate = fx.get(trade.date_iso)
    pnl_ils = pnl * rate if tracker.currency == Currency.USD else pnl
    pnl_usd = pnl if tracker.currency == Currency.USD else (pnl / rate if rate > 0 else 0.0)

    tracker.shares = round(max(0.0, tracker.shares - trade.quantity), SHARE_DECIMALS)
    tracker.cost_basis = max(0.0, tracker.cost_basis - cost_removed)
    tracker.buy_comm_pool = max(0.0, tracker.buy_comm_pool - buy_comm_removed)

    tracker.cycle_trades.append(
        {
            "date_iso": trade.date_iso,
            "date_display": trade.date_display,
            "year": trade.year,
            "action": TransactionCategory.SELL,
            "quantity": round(trade.quantity, SHARE_DISPLAY_DECIMALS),
            "exec_price": trade.execution_price,
            "value": round(proceeds, 2),
            "cost_basis": round(cost_removed, 2),
            "commission": round(trade.commission, 2),
            "pnl": round(pnl, 2),
            "return_pct": round((pnl / cost_removed) * 100.0, 2) if cost_removed > SHARE_DUST else None,
        }
    )

    if year is None or trade.year == year:
        tracker.cycle_sells_in_scope.append(
            {
                "date_iso": trade.date_iso,
                "date_display": trade.date_display,
                "qty": trade.quantity,
                "cost_removed": cost_removed,
                "proceeds": proceeds,
                "pnl_ils": pnl_ils,
                "pnl_usd": pnl_usd,
                "comm": buy_comm_removed + trade.commission,
            }
        )

    if not tracker.has_open_shares:
        tracker.finalize_cycle(DealStatus.CLOSED, year)
        tracker.reset_cycle()


def _build_stock_entry(tracker: _DealTracker) -> dict[str, Any]:
    open_shares = round(tracker.shares, SHARE_DISPLAY_DECIMALS) if tracker.has_open_shares else 0.0
    open_cost = round(tracker.cost_basis, 2) if open_shares > 0 else 0.0
    tot_cost = sum(d["total_cost"] for d in tracker.closed_deals)
    tot_proceeds = sum(d["total_proceeds"] for d in tracker.closed_deals)
    tot_pnl = tot_proceeds - tot_cost

    return {
        "ticker": tracker.ticker,
        "security_name": tracker.security_name,
        "market": tracker.market,
        "currency": tracker.currency,
        "deal_count": len(tracker.closed_deals),
        "sell_count": sum(d["sell_count"] for d in tracker.closed_deals),
        "shares_closed": round(sum(d["shares_closed"] for d in tracker.closed_deals), SHARE_DISPLAY_DECIMALS),
        "total_cost": round(tot_cost, 2),
        "total_proceeds": round(tot_proceeds, 2),
        "realized_pnl": round(tot_pnl, 2),
        "realized_pnl_ils": round(sum(d["realized_pnl_ils"] for d in tracker.closed_deals), 2),
        "realized_pnl_usd": round(sum(d["realized_pnl_usd"] for d in tracker.closed_deals), 2),
        "return_pct": round((tot_pnl / tot_cost) * 100.0, 2) if tot_cost > SHARE_DUST else None,
        "commissions": round(sum(d["commissions"] for d in tracker.closed_deals), 2),
        "first_opened_date": tracker.closed_deals[0]["opened_date"],
        "first_opened_date_iso": tracker.closed_deals[0]["opened_date_iso"],
        "last_closed_date": tracker.closed_deals[-1]["closed_date"],
        "last_closed_date_iso": tracker.closed_deals[-1]["closed_date_iso"],
        "is_currently_open": open_shares > 0,
        "current_open_shares": open_shares,
        "current_open_cost_basis": open_cost,
        "deals": tracker.closed_deals,
    }


def _build_deals_summary(stocks: list[dict[str, Any]]) -> dict[str, Any]:
    all_deals = [d for s in stocks for d in s["deals"]]
    return {
        "ticker_count": len(stocks),
        "deal_count": len(all_deals),
        "sell_count": sum(s["sell_count"] for s in stocks),
        "usd_realized_pnl": round(sum(s["realized_pnl"] for s in stocks if s["currency"] == Currency.USD), 2),
        "ils_realized_pnl": round(sum(s["realized_pnl"] for s in stocks if s["currency"] == Currency.ILS), 2),
        "total_realized_ils": round(sum(s["realized_pnl_ils"] for s in stocks), 2),
        "total_realized_usd": round(sum(s["realized_pnl_usd"] for s in stocks), 2),
        "win_count": sum(1 for d in all_deals if d["realized_pnl"] > 0),
        "loss_count": sum(1 for d in all_deals if d["realized_pnl"] < 0),
    }


def compute_closed_deals(all_tx: list[sqlite3.Row], fx: FxLookup, year: int | None = None) -> dict[str, Any]:
    """Reconstruct closed buy-and-sell deals per stock, including stocks with open lots."""
    trackers: dict[str, _DealTracker] = {}

    for row in all_tx:
        if year is not None and int(row["year"]) > year:
            continue
        if not row["clean_ticker"] or row["category"] not in (TransactionCategory.BUY, TransactionCategory.SELL, TransactionCategory.STOCK_SPLIT):
            continue
        trade = TradeRow.from_row(row)
        tracker = _get_or_create_tracker(trackers, trade)
        match trade.category:
            case TransactionCategory.BUY:
                _apply_buy(tracker, trade)
            case TransactionCategory.STOCK_SPLIT:
                _apply_split(tracker, trade)
            case TransactionCategory.SELL:
                _apply_sell(tracker, trade, fx, year)

    stocks = []
    for tracker in trackers.values():
        if tracker.cycle_sells_in_scope:
            tracker.finalize_cycle(DealStatus.PARTIAL, year)
        if tracker.closed_deals:
            stocks.append(_build_stock_entry(tracker))

    stocks.sort(key=lambda s: (s["last_closed_date_iso"], abs(s["realized_pnl_ils"])), reverse=True)
    return {"summary": _build_deals_summary(stocks), "stocks": stocks}

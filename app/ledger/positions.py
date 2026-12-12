"""Replay the ledger chronologically into cash balances and open/closed holdings."""

import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.enums import Currency, Market, TransactionCategory, TransactionSubCategory
from app.ledger.parsers import TradeRow, infer_market

SHARE_DECIMALS = 6
SHARE_DUST = 10**-SHARE_DECIMALS
SHARE_DISPLAY_DECIMALS = 4


@dataclass
class PositionAcc:
    """Running share, cost, and dividend totals for one ticker."""

    ticker: str
    security_name: str
    market: Market
    currency: Currency
    shares: float = 0.0
    cost_basis: float = 0.0
    realized_pnl: float = 0.0
    dividends_gross: float = 0.0
    dividends_tax: float = 0.0
    commissions: float = 0.0
    last_trade_price: float | None = None

    @property
    def is_open(self) -> bool:
        """Return True when held shares exceed the dust threshold."""
        return self.shares > SHARE_DUST

    @property
    def avg_cost(self) -> float:
        """Return average cost per share for open holdings, or zero when closed."""
        return (self.cost_basis / self.shares) if self.is_open else 0.0

    @property
    def dividends_net(self) -> float:
        """Return gross dividends minus dividend withholding tax."""
        return self.dividends_gross - self.dividends_tax


@dataclass
class LedgerReplayState:
    """Single source of truth for replaying chronological cash and equity position state."""

    ils_cash: float = 0.0
    usd_cash: float = 0.0
    last_date_display: str | None = None
    last_date_iso: str | None = None
    positions: dict[str, PositionAcc] = field(default_factory=dict)

    def _get_or_create_position(self, row: sqlite3.Row, ticker: str) -> PositionAcc:
        pos = self.positions.get(ticker)
        if pos is not None:
            return pos
        market, currency = infer_market(row["sub_category"], ticker)
        pos = PositionAcc(ticker=ticker, security_name=row["security_name"], market=market, currency=currency)
        self.positions[ticker] = pos
        return pos

    def apply(self, row: sqlite3.Row) -> None:
        """Replay one ledger row into cash balances and ticker holdings."""
        self.last_date_display = row["date_display"]
        self.last_date_iso = row["date_iso"]
        self.ils_cash = round(self.ils_cash + float(row["ils_amount"]), 2)
        self.usd_cash = round(self.usd_cash + float(row["usd_cash_delta"]), 2)

        ticker = row["clean_ticker"]
        if not ticker:
            return

        pos = self._get_or_create_position(row, ticker)
        match (row["category"], row["sub_category"]):
            case (TransactionCategory.BUY | TransactionCategory.SELL | TransactionCategory.STOCK_SPLIT, _):
                self._apply_trade(pos, TradeRow.from_row(row))
            case (TransactionCategory.DIVIDEND, _):
                pos.dividends_gross += float(row["fx_amount"]) if row["currency"] == Currency.USD else float(row["ils_amount"])
            case (TransactionCategory.TAX, TransactionSubCategory.DIVIDEND_TAX):
                pos.dividends_tax += abs(float(row["fx_amount"]) if row["currency"] == Currency.USD else float(row["ils_amount"]))

    def _apply_trade(self, pos: PositionAcc, trade: TradeRow) -> None:
        match trade.category:
            case TransactionCategory.BUY:
                pos.security_name = trade.security_name
                pos.shares = round(pos.shares + trade.quantity, SHARE_DECIMALS)
                pos.cost_basis += abs(trade.flow)
                pos.commissions += trade.commission
                if trade.execution_price is not None:
                    pos.last_trade_price = trade.execution_price
            case TransactionCategory.STOCK_SPLIT:
                pos.shares = round(pos.shares + trade.quantity, SHARE_DECIMALS)
            case TransactionCategory.SELL:
                cost_removed = pos.avg_cost * trade.quantity
                pos.realized_pnl += trade.flow - cost_removed
                pos.shares = round(max(0.0, pos.shares - trade.quantity), SHARE_DECIMALS)
                pos.cost_basis = max(0.0, pos.cost_basis - cost_removed)
                pos.commissions += trade.commission
                if trade.execution_price is not None:
                    pos.last_trade_price = trade.execution_price

    def total_cost_value_ils(self, usd_ils_rate: float) -> float:
        """Mark cash and cost basis to ILS at the given USD/ILS rate."""
        tase_cost = sum(p.cost_basis for p in self.positions.values() if p.currency == Currency.ILS)
        us_cost = sum(p.cost_basis for p in self.positions.values() if p.currency == Currency.USD)
        return round(self.ils_cash + tase_cost + (self.usd_cash + us_cost) * usd_ils_rate, 2)


def reconstruct_positions(tx_rows: list[sqlite3.Row], latest_um_row: sqlite3.Row | None = None) -> dict[str, Any]:
    """Replay the ledger into open and closed positions."""
    state = LedgerReplayState()
    for row in tx_rows:
        state.apply(row)

    usd_cash = state.usd_cash
    usd_cash_source = "transactions"
    if latest_um_row is not None and (state.last_date_iso is None or latest_um_row["date_iso"] >= state.last_date_iso[:7]):
        usd_cash = round(float(latest_um_row["usd_balance"]), 2)
        usd_cash_source = "usd_movements"

    open_positions, closed_positions = [], []
    for pos in state.positions.values():
        entry = {
            "ticker": pos.ticker,
            "security_name": pos.security_name,
            "market": pos.market,
            "currency": pos.currency,
            "shares": round(pos.shares, SHARE_DISPLAY_DECIMALS),
            "avg_cost": round(pos.avg_cost, 2),
            "cost_basis": round(pos.cost_basis, 2),
            "realized_pnl": round(pos.realized_pnl, 2),
            "dividends_gross": round(pos.dividends_gross, 2),
            "dividends_net": round(pos.dividends_net, 2),
            "commissions": round(pos.commissions, 2),
            "last_trade_price": pos.last_trade_price,
        }
        (open_positions if pos.is_open else closed_positions).append(entry)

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

"""Additive profit attribution for the IBI account."""

import sqlite3
from collections import defaultdict
from typing import Any

from app.enums import Currency, TransactionCategory, ValuationMode
from app.fx import FxLookup
from app.ledger.parsers import TradeRow


def compute_profit_attribution(
    all_tx: list[sqlite3.Row],
    fx: FxLookup,
    performance: dict[str, Any],
    broker_drag: dict[str, Any],
    positions: dict[str, Any],
    year: int | None,
) -> dict[str, Any]:
    """Decompose Overall Net Profit (ILS) into exact additive components with zero double-counting.

      Realized Gross Trading Gains
    + Unrealized Open Equity Gains
    + Gross Dividends
    + Account Bonuses & Credit Interest (חבר מביא חבר + ריבית זכות)
    + USD/ILS Exchange Rate Impact
    - Total Broker & Tax Drag
    == Overall Net Profit (ILS)
    """
    holdings: dict[str, dict[str, Any]] = {}
    realized_ils_by_year: dict[int, float] = defaultdict(float)
    realized_usd_by_year: dict[int, float] = defaultdict(float)
    sell_count_by_year: dict[int, int] = defaultdict(int)

    for r in all_tx:
        if not r["clean_ticker"] or r["category"] not in (TransactionCategory.BUY, TransactionCategory.SELL, TransactionCategory.STOCK_SPLIT):
            continue
        trade = TradeRow.from_row(r)
        h = holdings.setdefault(trade.ticker, {"cur": trade.currency, "shares": 0.0, "gross_cost": 0.0})

        if trade.category == TransactionCategory.BUY:
            h["shares"] += trade.quantity
            h["gross_cost"] += max(0.0, abs(trade.flow) - trade.commission)
        elif trade.category == TransactionCategory.STOCK_SPLIT:
            h["shares"] += trade.quantity
        elif trade.category == TransactionCategory.SELL and h["shares"] > 0:
            avg_cost = h["gross_cost"] / h["shares"]
            gross_proceeds = trade.flow + trade.commission
            gain_native = gross_proceeds - avg_cost * trade.quantity
            h["gross_cost"] = max(0.0, h["gross_cost"] - avg_cost * trade.quantity)
            h["shares"] = max(0.0, h["shares"] - trade.quantity)

            rate = fx.get(trade.date_iso)
            sell_count_by_year[trade.year] += 1
            if trade.currency == Currency.USD:
                realized_usd_by_year[trade.year] += gain_native
                realized_ils_by_year[trade.year] += gain_native * rate
            else:
                realized_ils_by_year[trade.year] += gain_native
                realized_usd_by_year[trade.year] += gain_native / rate

    if year is None:
        realized_ils = round(sum(realized_ils_by_year.values()), 2)
        realized_usd = round(sum(realized_usd_by_year.values()), 2)
        sell_count = sum(sell_count_by_year.values())
    else:
        realized_ils = round(realized_ils_by_year[year], 2)
        realized_usd = round(realized_usd_by_year[year], 2)
        sell_count = sell_count_by_year[year]

    net_profit_ils = float(performance["profit_ils"])
    net_profit_usd = float(performance["profit_usd"])
    latest_fx = float(performance["latest_usd_ils"])

    div_gross_ils = float(broker_drag["dividend_tax"]["gross_dividends_ils"])
    div_gross_usd = float(broker_drag["dividend_tax"]["gross_dividends_usd"])
    div_count = int(broker_drag["dividend_tax"]["dividend_count"])

    account_credits = broker_drag["account_credits"]
    credits_ils = float(account_credits["total_ils"])
    drag_ils = float(broker_drag["total_drag_ils"])

    fx_impact_ils = round(net_profit_ils - (net_profit_usd * latest_fx), 2) if performance["has_timeline"] else 0.0

    unrealized_ils = round(net_profit_ils + drag_ils - realized_ils - div_gross_ils - credits_ils - fx_impact_ils, 2) if performance["valuation_mode"] == ValuationMode.PORTFOLIO_MTM else 0.0

    unrealized_usd = round(unrealized_ils / latest_fx, 2) if latest_fx > 0 else 0.0

    return {
        "net_profit_ils": net_profit_ils,
        "net_profit_usd": net_profit_usd,
        "realized_gains": {
            "ils": realized_ils,
            "usd": realized_usd,
            "sell_count": sell_count,
        },
        "unrealized_gains": {
            "ils": unrealized_ils,
            "usd": unrealized_usd,
            "open_count": len(positions["open_positions"]),
        },
        "dividends_gross": {
            "ils": div_gross_ils,
            "usd": div_gross_usd,
            "count": div_count,
        },
        "account_credits": {
            "ils": credits_ils,
            "promo_bonus_ils": float(account_credits["promo_bonus_ils"]),
            "credit_interest_ils": float(account_credits["credit_interest_ils"]),
        },
        "fx_currency_impact": {
            "ils": fx_impact_ils,
            "latest_usd_ils": latest_fx,
        },
        "broker_and_tax_drag": {
            "ils": -drag_ils,
        },
    }

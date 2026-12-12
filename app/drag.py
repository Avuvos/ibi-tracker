"""Broker fees, taxes, and the dashboard payload."""

import sqlite3
from collections import defaultdict
from typing import Any

from app.db import AppSettings
from app.enums import Currency, FxSource, FxSpreadMode, TransactionCategory, TransactionSubCategory
from app.fx import FxLookup
from app.positions import compute_closed_deals, reconstruct_positions
from app.profit import compute_profit_attribution
from app.timeline import compute_transfers_and_timeline


def _compute_cgt_for_year(tx_year_rows: list[sqlite3.Row], fx: FxLookup) -> dict[str, float]:
    paid_ils = paid_usd = refund_ils = refund_usd = accrued_ils = shields_ils = 0.0
    last_date = None

    for r in tx_year_rows:
        last_date = r["date_iso"]
        rate = fx.get(last_date)
        sub = r["sub_category"]
        if sub == TransactionSubCategory.CAPITAL_GAINS_TAX:
            amt = abs(float(r["ils_amount"]))
            paid_ils += amt
            paid_usd += amt / rate
        elif sub == TransactionSubCategory.TAX_REFUND:
            amt = float(r["ils_amount"])
            refund_ils += amt
            refund_usd += amt / rate
        elif sub == TransactionSubCategory.TAX_PAYABLE_ACCRUAL:
            accrued_ils += float(r["quantity"])
        elif sub == TransactionSubCategory.TAX_SHIELD_ACCRUAL:
            shields_ils += float(r["quantity"])

    settled_ils = round(paid_ils - refund_ils, 2)
    settled_usd = round(paid_usd - refund_usd, 2)
    net_shields = shields_ils - refund_ils
    pending_ils = max(0.0, round((accrued_ils - net_shields) - paid_ils, 2))
    unused_shield = max(0.0, round(net_shields - (accrued_ils - paid_ils), 2))
    end_rate = fx.get(last_date) if last_date else 3.35
    pending_usd = round(pending_ils / end_rate, 2) if end_rate else 0.0

    return {
        "paid_cash_ils": round(paid_ils, 2),
        "refund_cash_ils": round(refund_ils, 2),
        "settled_net_ils": settled_ils,
        "settled_net_usd": settled_usd,
        "accrued_payable_ils": round(accrued_ils, 2),
        "shields_accrued_ils": round(shields_ils, 2),
        "pending_unpaid_ils": pending_ils,
        "pending_unpaid_usd": pending_usd,
        "unused_shield_ils": unused_shield,
        "combined_ils": round(settled_ils + pending_ils, 2),
        "combined_usd": round(settled_usd + pending_usd, 2),
    }


def compute_broker_drag(
    scoped_tx: list[sqlite3.Row],
    fx: FxLookup,
    fx_mode: str,
    manual_agorot: float,
    profit_ils: float,
) -> dict[str, Any]:
    """Sum commissions, fees, interest, FX spread, dividend tax, and capital-gains tax."""
    comm = {"ils_native": 0.0, "usd_native": 0.0, "total_ils": 0.0, "total_usd": 0.0, "trade_count": 0}
    handling = {"total_ils": 0.0, "total_usd": 0.0, "count": 0}
    debit_int = {"total_ils": 0.0, "total_usd": 0.0, "count": 0}
    account_credits = {"promo_bonus_ils": 0.0, "credit_interest_ils": 0.0}
    div = {"gross_usd": 0.0, "gross_ils": 0.0, "tax_usd": 0.0, "tax_ils": 0.0, "count": 0}
    fx_acc = {"usd_vol": 0.0, "ils_vol": 0.0, "ref_cost_ils": 0.0, "boi_ils": 0.0, "boi_usd": 0.0, "count": 0}

    tx_by_year: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for r in scoped_tx:
        dt = r["date_iso"]
        tx_by_year[int(r["year"])].append(r)
        rate = fx.get(dt)
        category, sub_category = r["category"], r["sub_category"]
        c_amt = float(r["total_commission"])

        if c_amt > 0:
            comm["trade_count"] += 1
            if r["currency"] == Currency.ILS:
                comm["ils_native"] += c_amt
                comm["total_ils"] += c_amt
                comm["total_usd"] += c_amt / rate
            else:
                comm["usd_native"] += c_amt
                comm["total_usd"] += c_amt
                comm["total_ils"] += c_amt * rate

        if category == TransactionCategory.HANDLING_FEE:
            amt = abs(float(r["ils_amount"]))
            handling["count"] += 1
            handling["total_ils"] += amt
            handling["total_usd"] += amt / rate
        elif sub_category == TransactionSubCategory.DEBIT_INTEREST:
            amt = abs(float(r["ils_amount"]))
            debit_int["count"] += 1
            debit_int["total_ils"] += amt
            debit_int["total_usd"] += amt / rate
        elif sub_category == TransactionSubCategory.CREDIT_INTEREST:
            account_credits["credit_interest_ils"] += float(r["ils_amount"])
        elif category == TransactionCategory.PROMO_BONUS:
            account_credits["promo_bonus_ils"] += float(r["ils_amount"])
        elif category == TransactionCategory.FX_CONVERSION:
            usd_q, ils_v = abs(float(r["quantity"])), abs(float(r["ils_amount"]))
            fair = usd_q * rate
            spread = (ils_v - fair) if sub_category == TransactionSubCategory.BUY_USD else (fair - ils_v)
            fx_acc["count"] += 1
            fx_acc["usd_vol"] += usd_q
            fx_acc["ils_vol"] += ils_v
            fx_acc["ref_cost_ils"] += fair
            fx_acc["boi_ils"] += spread
            fx_acc["boi_usd"] += spread / rate
        elif category == TransactionCategory.DIVIDEND:
            div["count"] += 1
            ref = float(r["execution_price"]) if (r["execution_price"] and r["execution_price"] > 0) else rate
            if r["currency"] == Currency.USD:
                d_usd = float(r["fx_amount"])
                div["gross_usd"] += d_usd
                div["gross_ils"] += d_usd * ref
            else:
                d_ils = float(r["ils_amount"])
                div["gross_ils"] += d_ils
                div["gross_usd"] += d_ils / rate
        elif sub_category == TransactionSubCategory.DIVIDEND_TAX:
            ref = float(r["execution_price"]) if (r["execution_price"] and r["execution_price"] > 0) else rate
            if r["currency"] == Currency.USD:
                t_usd = abs(float(r["fx_amount"]))
                div["tax_usd"] += t_usd
                div["tax_ils"] += t_usd * ref
            else:
                t_ils = abs(float(r["ils_amount"]))
                div["tax_ils"] += t_ils
                div["tax_usd"] += t_ils / rate

    usd_vol = fx_acc["usd_vol"]
    manual_ils = usd_vol * (manual_agorot / 100.0)
    avg_exec = (fx_acc["ils_vol"] / usd_vol) if usd_vol > 0 else 0.0
    avg_ref = (fx_acc["ref_cost_ils"] / usd_vol) if usd_vol > 0 else 0.0
    manual_usd = (manual_ils / avg_ref) if avg_ref > 0 else 0.0
    active_fx_ils = round(fx_acc["boi_ils"] if fx_mode == FxSpreadMode.BOI else manual_ils, 2)
    active_fx_usd = round(fx_acc["boi_usd"] if fx_mode == FxSpreadMode.BOI else manual_usd, 2)

    cgt_keys = (
        "paid_cash_ils",
        "refund_cash_ils",
        "settled_net_ils",
        "settled_net_usd",
        "accrued_payable_ils",
        "shields_accrued_ils",
        "pending_unpaid_ils",
        "pending_unpaid_usd",
        "unused_shield_ils",
        "combined_ils",
        "combined_usd",
    )
    cgt = dict.fromkeys(cgt_keys, 0.0)
    for yr_rows in tx_by_year.values():
        yr_cgt = _compute_cgt_for_year(yr_rows, fx)
        for k in cgt_keys:
            cgt[k] = round(cgt[k] + yr_cgt[k], 2)

    fees_ils = round(comm["total_ils"] + handling["total_ils"] + debit_int["total_ils"] + active_fx_ils, 2)
    fees_usd = round(comm["total_usd"] + handling["total_usd"] + debit_int["total_usd"] + active_fx_usd, 2)
    taxes_ils = round(div["tax_ils"] + cgt["combined_ils"], 2)
    taxes_usd = round(div["tax_usd"] + cgt["combined_usd"], 2)
    total_ils = round(fees_ils + taxes_ils, 2)
    total_usd = round(fees_usd + taxes_usd, 2)
    gross_pre_drag = round(profit_ils + total_ils, 2)

    return {
        "total_drag_ils": total_ils,
        "total_drag_usd": total_usd,
        "fees_total_ils": fees_ils,
        "fees_total_usd": fees_usd,
        "taxes_total_ils": taxes_ils,
        "taxes_total_usd": taxes_usd,
        "gross_pre_drag_profit_ils": gross_pre_drag,
        "drag_pct_of_gross_profit": round((total_ils / gross_pre_drag) * 100.0, 1) if gross_pre_drag > 0 else None,
        "commissions": {k: (v if k == "trade_count" else round(v, 2)) for k, v in comm.items()},
        "handling_fees": {k: (v if k == "count" else round(v, 2)) for k, v in handling.items()},
        "debit_interest": {k: (v if k == "count" else round(v, 2)) for k, v in debit_int.items()},
        "fx_spread": {
            "mode": fx_mode,
            "has_boi_rates": fx.has_boi,
            "manual_agorot": manual_agorot,
            "active_ils": active_fx_ils,
            "active_usd": active_fx_usd,
            "boi_estimated_ils": round(fx_acc["boi_ils"], 2),
            "manual_estimated_ils": round(manual_ils, 2),
            "usd_volume": round(usd_vol, 2),
            "ils_volume": round(fx_acc["ils_vol"], 2),
            "avg_exec_rate": round(avg_exec, 4),
            "avg_boi_rate": round(avg_ref, 4),
            "boi_weighted_agorot": round(((fx_acc["boi_ils"] / usd_vol) * 100.0) if usd_vol > 0 else 0.0, 2),
            "conversion_count": fx_acc["count"],
        },
        "dividend_tax": {
            "usd_native": round(div["tax_usd"], 2),
            "total_ils": round(div["tax_ils"], 2),
            "total_usd": round(div["tax_usd"], 2),
            "gross_dividends_usd": round(div["gross_usd"], 2),
            "gross_dividends_ils": round(div["gross_ils"], 2),
            "net_dividends_usd": round(div["gross_usd"] - div["tax_usd"], 2),
            "net_dividends_ils": round(div["gross_ils"] - div["tax_ils"], 2),
            "dividend_count": div["count"],
        },
        "capital_gains_tax": cgt,
        "account_credits": {
            "promo_bonus_ils": round(account_credits["promo_bonus_ils"], 2),
            "credit_interest_ils": round(account_credits["credit_interest_ils"], 2),
            "total_ils": round(account_credits["promo_bonus_ils"] + account_credits["credit_interest_ils"], 2),
        },
    }


def compute_dashboard(conn: sqlite3.Connection, year: int | None = None) -> dict[str, Any]:
    """Build the dashboard payload for one year or the full history."""
    settings = AppSettings.from_conn(conn)
    fx_mode = settings.fx_spread_mode
    manual_agorot = settings.fx_manual_agorot

    fx = FxLookup.from_conn(conn)
    years = [
        int(r["year"])
        for r in conn.execute(
            "SELECT DISTINCT year FROM transactions UNION SELECT DISTINCT year FROM usd_movements UNION SELECT DISTINCT year FROM portfolio_timeline WHERE is_anchor = 0 ORDER BY year"
        ).fetchall()
    ]

    all_tx = conn.execute("SELECT * FROM transactions ORDER BY date_iso ASC, chrono_order ASC, id ASC").fetchall()
    all_pf = conn.execute("SELECT * FROM portfolio_timeline ORDER BY date_iso ASC").fetchall()

    transfers, performance, timeline = compute_transfers_and_timeline(all_tx, all_pf, fx, year)
    scoped_tx = [r for r in all_tx if (year is None or int(r["year"]) == year)]
    broker_drag = compute_broker_drag(scoped_tx, fx, fx_mode, manual_agorot, performance["profit_ils"])

    tx_up_to = [r for r in all_tx if (year is None or int(r["year"]) <= year)]
    latest_um = conn.execute(
        "SELECT * FROM usd_movements" + (" WHERE year <= ?" if year is not None else "") + " ORDER BY date_iso DESC, chrono_order DESC, id DESC LIMIT 1",
        (year,) if year is not None else (),
    ).fetchone()
    positions = reconstruct_positions(tx_up_to, latest_um_row=latest_um)
    closed_deals = compute_closed_deals(all_tx, fx, year=year)
    profit_attribution = compute_profit_attribution(all_tx, fx, performance, broker_drag, positions, year)

    imported_files = [dict(r) for r in conn.execute("SELECT * FROM imported_files ORDER BY dominant_year DESC, file_kind ASC").fetchall()]

    return {
        "scope_year": year,
        "available_years": years,
        "fx_source": FxSource.BOI if fx.has_boi else FxSource.LOCAL_IBI_FILES,
        "settings": {"fx_spread_mode": str(fx_mode), "fx_manual_agorot": manual_agorot},
        "transfers": transfers,
        "performance": performance,
        "profit_attribution": profit_attribution,
        "broker_drag": broker_drag,
        "positions": positions,
        "closed_deals": closed_deals,
        "timeline": timeline,
        "imported_files": imported_files,
    }

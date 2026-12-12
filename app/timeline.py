"""Bank-transfer valuation and portfolio value series."""

import sqlite3
from collections import defaultdict
from typing import Any

from app.enums import Currency, TransactionCategory, ValuationMode
from app.fx import FxLookup
from app.positions import LedgerReplayState


def compute_transfer_valuations(
    tx_rows: list[sqlite3.Row],
    timeline_dep_by_date: dict[str, float],
    fx: FxLookup,
) -> dict[int, dict[str, float]]:
    """Map DEPOSIT/WITHDRAWAL id -> {ils_val, usd_val}, using timeline ILS figure for USD wires when available."""
    ils_by_date: dict[str, float] = defaultdict(float)
    usd_by_date: dict[str, list[sqlite3.Row]] = defaultdict(list)
    valuations: dict[int, dict[str, float]] = {}

    for r in tx_rows:
        if r["category"] not in (TransactionCategory.DEPOSIT, TransactionCategory.WITHDRAWAL):
            continue
        dt = r["date_iso"]
        if r["currency"] == Currency.ILS:
            ils_val = float(r["ils_amount"])
            ils_by_date[dt] += ils_val
            rate = fx.get(dt)
            valuations[r["id"]] = {"ils_val": round(ils_val, 2), "usd_val": round(ils_val / rate if rate else 0.0, 2)}
        else:
            usd_by_date[dt].append(r)

    for dt, usd_list in usd_by_date.items():
        total_usd = sum(float(x["fx_amount"]) for x in usd_list)
        tl_total = timeline_dep_by_date.get(dt)
        tl_rem = (tl_total - ils_by_date.get(dt, 0.0)) if tl_total is not None else 0.0
        use_tl = tl_total is not None and abs(tl_rem) > 1.0 and abs(total_usd) > 0 and (tl_rem * total_usd > 0)

        for r in usd_list:
            usd_val = float(r["fx_amount"])
            if use_tl:
                ils_val = tl_rem * (usd_val / total_usd)
            else:
                ref = float(r["execution_price"]) if (r["execution_price"] and r["execution_price"] > 0) else fx.get(dt)
                ils_val = usd_val * ref
            valuations[r["id"]] = {"ils_val": round(ils_val, 2), "usd_val": round(usd_val, 2)}

    return valuations


def compute_transfers_and_timeline(
    all_tx: list[sqlite3.Row],
    all_pf: list[sqlite3.Row],
    fx: FxLookup,
    year: int | None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Build net transfers, portfolio value, and the chart series."""
    tl_dep_by_date = {r["date_iso"]: float(r["deposit_withdrawal_ils"]) for r in all_pf if float(r["deposit_withdrawal_ils"]) != 0.0}
    transfer_vals = compute_transfer_valuations(all_tx, tl_dep_by_date, fx)

    ils_bank_ils = usd_wire_usd = usd_wire_ils = 0.0
    dep_ils = dep_usd = wd_ils = wd_usd = 0.0
    dep_cnt = wd_cnt = 0
    transfer_usd_by_date: dict[str, float] = defaultdict(float)

    for r in all_tx:
        if r["category"] not in (TransactionCategory.DEPOSIT, TransactionCategory.WITHDRAWAL):
            continue
        tv = transfer_vals[r["id"]]
        transfer_usd_by_date[r["date_iso"]] += tv["usd_val"]
        if year is not None and int(r["year"]) != year:
            continue
        if r["category"] == TransactionCategory.DEPOSIT:
            dep_cnt += 1
            dep_ils += tv["ils_val"]
            dep_usd += tv["usd_val"]
            if r["currency"] == Currency.ILS:
                ils_bank_ils += tv["ils_val"]
            else:
                usd_wire_usd += tv["usd_val"]
                usd_wire_ils += tv["ils_val"]
        else:
            wd_cnt += 1
            wd_ils += abs(tv["ils_val"])
            wd_usd += abs(tv["usd_val"])

    net_transfers_ils = round(dep_ils - wd_ils, 2)
    net_transfers_usd = round(dep_usd - wd_usd, 2)
    transfers_summary = {
        "deposits_ils": round(dep_ils, 2),
        "deposits_usd": round(dep_usd, 2),
        "withdrawals_ils": round(wd_ils, 2),
        "withdrawals_usd": round(wd_usd, 2),
        "net_transfers_ils": net_transfers_ils,
        "net_transfers_usd": net_transfers_usd,
        "ils_bank_deposits_ils": round(ils_bank_ils, 2),
        "usd_wire_deposits_usd": round(usd_wire_usd, 2),
        "usd_wire_deposits_ils": round(usd_wire_ils, 2),
        "deposit_count": dep_cnt,
        "withdrawal_count": wd_cnt,
    }

    # Select Mark-to-Market portfolio rows if present, else fall back to Ledger Cost-Basis replay
    if year is None:
        has_mtm = any(int(r["is_anchor"]) == 0 for r in all_pf)
        prior_pf, pf_scope = None, (list(all_pf) if has_mtm else [])
    else:
        pf_in_year = [r for r in all_pf if f"{year}-01-01" <= r["date_iso"] <= f"{year}-12-31"]
        priors = [r for r in all_pf if r["date_iso"] < f"{year}-01-01"]
        prior_pf = priors[-1] if priors else None
        pf_scope = (([prior_pf] if prior_pf else []) + pf_in_year) if pf_in_year else []

    scoped_has_tx = any(year is None or int(r["year"]) == year for r in all_tx)
    if pf_scope:
        valuation_mode = ValuationMode.PORTFOLIO_MTM
        series, start_ils, start_usd, twr_pct = _build_mtm_series(pf_scope, prior_pf, transfer_usd_by_date, fx, year)
    elif scoped_has_tx:
        valuation_mode = ValuationMode.LEDGER_COST_BASIS
        series, start_ils, start_usd = _build_cost_basis_series(all_tx, transfer_vals, fx, year)
        twr_pct = None
    else:
        valuation_mode, series, start_ils, start_usd, twr_pct = ValuationMode.EMPTY, [], 0.0, 0.0, None

    if series:
        end_pt = series[-1]
        end_ils, end_usd = end_pt["portfolio_ils"], end_pt["portfolio_usd"]
        cap_ils = round(start_ils + net_transfers_ils, 2)
        cap_usd = round(start_usd + net_transfers_usd, 2)
        prof_ils, prof_usd = round(end_ils - cap_ils, 2), round(end_usd - cap_usd, 2)
        roi_ils = round((prof_ils / cap_ils) * 100.0, 2) if cap_ils > 0 else 0.0
        roi_usd = round((prof_usd / cap_usd) * 100.0, 2) if cap_usd > 0 else 0.0
        as_of, latest_fx = end_pt["date_display"], end_pt["usd_ils_rate"]
    else:
        end_ils = end_usd = cap_ils = cap_usd = prof_ils = prof_usd = roi_ils = roi_usd = 0.0
        as_of, latest_fx = "-", 3.35

    performance = {
        "valuation_mode": valuation_mode,
        "has_timeline": len(series) > 0,
        "as_of_date": as_of,
        "latest_usd_ils": latest_fx,
        "starting_value_ils": round(start_ils, 2),
        "starting_value_usd": round(start_usd, 2),
        "capital_base_ils": cap_ils,
        "capital_base_usd": cap_usd,
        "ending_value_ils": end_ils,
        "ending_value_usd": end_usd,
        "profit_ils": prof_ils,
        "profit_usd": prof_usd,
        "simple_roi_ils_pct": roi_ils,
        "simple_roi_usd_pct": roi_usd,
        "twr_pct": twr_pct,
    }
    return transfers_summary, performance, series


def _build_mtm_series(
    pf_scope: list[sqlite3.Row],
    prior_pf: sqlite3.Row | None,
    transfer_usd_by_date: dict[str, float],
    fx: FxLookup,
    year: int | None,
) -> tuple[list[dict[str, Any]], float, float, float]:
    if year is None:
        start_ils = start_usd = 0.0
    elif prior_pf is not None:
        start_ils = float(prior_pf["account_value_ils"])
        start_usd = round(start_ils / fx.get(prior_pf["date_iso"]), 2)
    else:
        f0 = pf_scope[0]
        start_ils = float(f0["account_value_ils"]) - float(f0["deposit_withdrawal_ils"])
        start_usd = round(start_ils / fx.get(f0["date_iso"]), 2)

    cum_ils, cum_usd, twr_factor = start_ils, start_usd, 1.0
    prev_port_usd: float | None = None
    series = []
    for idx, r in enumerate(pf_scope):
        dt = r["date_iso"]
        rate = fx.get(dt)
        is_baseline = prior_pf is not None and idx == 0 and dt == prior_pf["date_iso"]
        dep_ils = 0.0 if is_baseline else float(r["deposit_withdrawal_ils"])
        dep_usd = transfer_usd_by_date.get(dt, dep_ils / rate) if dep_ils != 0.0 else 0.0

        cum_ils = round(cum_ils + dep_ils, 2)
        cum_usd = round(cum_usd + dep_usd, 2)
        port_ils = round(float(r["account_value_ils"]), 2)
        port_usd = round(port_ils / rate, 2)
        nom_ret = 0.0 if (is_baseline or int(r["is_anchor"]) == 1) else float(r["nominal_return_pct"])
        if not is_baseline and int(r["is_anchor"]) == 0:
            twr_factor *= 1.0 + (nom_ret / 100.0)

        if is_baseline or int(r["is_anchor"]) == 1 or prev_port_usd is None:
            usd_ret = 0.0
        else:
            base_usd = prev_port_usd + dep_usd
            usd_ret = ((port_usd - base_usd) / base_usd) * 100.0 if base_usd > 0 else 0.0
        prev_port_usd = port_usd

        series.append(
            {
                "date_iso": dt,
                "date_display": r["date_display"],
                "portfolio_ils": port_ils,
                "invested_ils": cum_ils,
                "profit_ils": round(port_ils - cum_ils, 2),
                "portfolio_usd": port_usd,
                "invested_usd": cum_usd,
                "profit_usd": round(port_usd - cum_usd, 2),
                "daily_return_pct": round(nom_ret, 2),
                "daily_return_usd_pct": round(usd_ret, 2),
                "transfer_ils": round(dep_ils, 2),
                "transfer_usd": round(dep_usd, 2),
                "usd_ils_rate": round(rate, 4),
            }
        )
    return series, start_ils, start_usd, round((twr_factor - 1.0) * 100.0, 2)


def _build_cost_basis_series(
    all_tx: list[sqlite3.Row],
    transfer_vals: dict[int, dict[str, float]],
    fx: FxLookup,
    year: int | None,
) -> tuple[list[dict[str, Any]], float, float]:
    replay = LedgerReplayState()
    cum_ils = cum_usd = start_ils = start_usd = 0.0
    start_captured = year is None

    by_date: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for r in all_tx:
        by_date[r["date_iso"]].append(r)

    series = []
    for dt in sorted(by_date.keys()):
        rate = fx.get(dt)
        if not start_captured and dt >= f"{year}-01-01":
            start_ils = replay.total_cost_value_ils(rate)
            start_usd = round(start_ils / rate, 2)
            cum_ils, cum_usd, start_captured = start_ils, start_usd, True

        day_dep_ils = day_dep_usd = 0.0
        for r in by_date[dt]:
            replay.apply(r)
            if r["category"] in (TransactionCategory.DEPOSIT, TransactionCategory.WITHDRAWAL) and (year is None or int(r["year"]) == year):
                tv = transfer_vals[r["id"]]
                day_dep_ils += tv["ils_val"]
                day_dep_usd += tv["usd_val"]

        if year is not None and not (f"{year}-01-01" <= dt <= f"{year}-12-31"):
            continue

        cum_ils = round(cum_ils + day_dep_ils, 2)
        cum_usd = round(cum_usd + day_dep_usd, 2)
        val_ils = replay.total_cost_value_ils(rate)
        val_usd = round(val_ils / rate, 2)
        series.append(
            {
                "date_iso": dt,
                "date_display": by_date[dt][-1]["date_display"],
                "portfolio_ils": val_ils,
                "invested_ils": cum_ils,
                "profit_ils": round(val_ils - cum_ils, 2),
                "portfolio_usd": val_usd,
                "invested_usd": cum_usd,
                "profit_usd": round(val_usd - cum_usd, 2),
                "daily_return_pct": 0.0,
                "daily_return_usd_pct": 0.0,
                "transfer_ils": round(day_dep_ils, 2),
                "transfer_usd": round(day_dep_usd, 2),
                "usd_ils_rate": round(rate, 4),
            }
        )
    return series, start_ils, start_usd

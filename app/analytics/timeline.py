"""Bank-transfer valuation and portfolio value series."""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from app.enums import Currency, TransactionCategory, ValuationMode
from app.fx import FX_RATE_DECIMALS, FxLookup
from app.ledger import LedgerReplayState


@dataclass
class TransferTotals:
    """Aggregated deposit and withdrawal totals for a scoped period."""

    deposits_ils: float = 0.0
    deposits_usd: float = 0.0
    withdrawals_ils: float = 0.0
    withdrawals_usd: float = 0.0
    ils_bank_ils: float = 0.0
    usd_wire_usd: float = 0.0
    usd_wire_ils: float = 0.0
    deposit_count: int = 0
    withdrawal_count: int = 0

    @property
    def net_transfers_ils(self) -> float:
        """Return net bank deposits minus withdrawals in ILS."""
        return round(self.deposits_ils - self.withdrawals_ils, 2)

    @property
    def net_transfers_usd(self) -> float:
        """Return net bank deposits minus withdrawals in USD."""
        return round(self.deposits_usd - self.withdrawals_usd, 2)

    def to_dict(self) -> dict[str, Any]:
        """Serialize rounded transfer totals for the dashboard API."""
        return {
            "deposits_ils": round(self.deposits_ils, 2),
            "deposits_usd": round(self.deposits_usd, 2),
            "withdrawals_ils": round(self.withdrawals_ils, 2),
            "withdrawals_usd": round(self.withdrawals_usd, 2),
            "net_transfers_ils": self.net_transfers_ils,
            "net_transfers_usd": self.net_transfers_usd,
            "ils_bank_deposits_ils": round(self.ils_bank_ils, 2),
            "usd_wire_deposits_usd": round(self.usd_wire_usd, 2),
            "usd_wire_deposits_ils": round(self.usd_wire_ils, 2),
            "deposit_count": self.deposit_count,
            "withdrawal_count": self.withdrawal_count,
        }


@dataclass(frozen=True, slots=True)
class _SeriesConfig:
    """Parameters needed to build a mark-to-market timeline series."""

    year: int | None
    prior_pf: sqlite3.Row | None
    transfer_usd_by_date: dict[str, float]


def _resolve_usd_wire_ils(row: sqlite3.Row, dt: str, tl_rem: float, total_usd: float, use_tl: bool, fx: FxLookup) -> float:
    usd_val = float(row["fx_amount"])
    if use_tl:
        return tl_rem * (usd_val / total_usd)
    ref = float(row["execution_price"]) if (row["execution_price"] and row["execution_price"] > 0) else fx.get(dt)
    return usd_val * ref


def compute_transfer_valuations(
    tx_rows: list[sqlite3.Row],
    timeline_dep_by_date: dict[str, float],
    fx: FxLookup,
) -> dict[int, dict[str, float]]:
    """Map DEPOSIT/WITHDRAWAL row IDs to ILS and USD values."""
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
            ils_val = _resolve_usd_wire_ils(r, dt, tl_rem, total_usd, use_tl, fx)
            valuations[r["id"]] = {"ils_val": round(ils_val, 2), "usd_val": round(float(r["fx_amount"]), 2)}

    return valuations


def _summarize_transfers(
    all_tx: list[sqlite3.Row],
    transfer_vals: dict[int, dict[str, float]],
    year: int | None,
) -> tuple[TransferTotals, dict[str, float]]:
    totals = TransferTotals()
    transfer_usd_by_date: dict[str, float] = defaultdict(float)

    for r in all_tx:
        if r["category"] not in (TransactionCategory.DEPOSIT, TransactionCategory.WITHDRAWAL):
            continue
        tv = transfer_vals[r["id"]]
        transfer_usd_by_date[r["date_iso"]] += tv["usd_val"]
        if year is not None and int(r["year"]) != year:
            continue
        if r["category"] == TransactionCategory.DEPOSIT:
            totals.deposit_count += 1
            totals.deposits_ils += tv["ils_val"]
            totals.deposits_usd += tv["usd_val"]
            if r["currency"] == Currency.ILS:
                totals.ils_bank_ils += tv["ils_val"]
            else:
                totals.usd_wire_usd += tv["usd_val"]
                totals.usd_wire_ils += tv["ils_val"]
        else:
            totals.withdrawal_count += 1
            totals.withdrawals_ils += abs(tv["ils_val"])
            totals.withdrawals_usd += abs(tv["usd_val"])

    return totals, transfer_usd_by_date


def _select_portfolio_scope(all_pf: list[sqlite3.Row], year: int | None) -> tuple[sqlite3.Row | None, list[sqlite3.Row]]:
    if year is None:
        has_mtm = any(int(r["is_anchor"]) == 0 for r in all_pf)
        return None, (list(all_pf) if has_mtm else [])
    pf_in_year = [r for r in all_pf if f"{year}-01-01" <= r["date_iso"] <= f"{year}-12-31"]
    priors = [r for r in all_pf if r["date_iso"] < f"{year}-01-01"]
    prior_pf = priors[-1] if priors else None
    pf_scope = (([prior_pf] if prior_pf else []) + pf_in_year) if pf_in_year else []
    return prior_pf, pf_scope


def _compute_mtm_start(pf_scope: list[sqlite3.Row], prior_pf: sqlite3.Row | None, fx: FxLookup, year: int | None) -> tuple[float, float]:
    if year is None:
        return 0.0, 0.0
    if prior_pf is not None:
        start_ils = float(prior_pf["account_value_ils"])
        return start_ils, round(start_ils / fx.get(prior_pf["date_iso"]), 2)
    f0 = pf_scope[0]
    start_ils = float(f0["account_value_ils"]) - float(f0["deposit_withdrawal_ils"])
    return start_ils, round(start_ils / fx.get(f0["date_iso"]), 2)


def _build_mtm_series(
    pf_scope: list[sqlite3.Row],
    config: _SeriesConfig,
    fx: FxLookup,
) -> tuple[list[dict[str, Any]], float, float, float]:
    start_ils, start_usd = _compute_mtm_start(pf_scope, config.prior_pf, fx, config.year)
    cum_ils, cum_usd, twr_factor = start_ils, start_usd, 1.0
    prev_port_usd: float | None = None
    series = []

    for idx, r in enumerate(pf_scope):
        dt = r["date_iso"]
        rate = fx.get(dt)
        is_baseline = config.prior_pf is not None and idx == 0 and dt == config.prior_pf["date_iso"]
        is_anchor = int(r["is_anchor"]) == 1
        dep_ils = 0.0 if is_baseline else float(r["deposit_withdrawal_ils"])
        dep_usd = config.transfer_usd_by_date.get(dt, dep_ils / rate) if dep_ils != 0.0 else 0.0

        cum_ils = round(cum_ils + dep_ils, 2)
        cum_usd = round(cum_usd + dep_usd, 2)
        port_ils = round(float(r["account_value_ils"]), 2)
        port_usd = round(port_ils / rate, 2)
        nom_ret = 0.0 if (is_baseline or is_anchor) else float(r["nominal_return_pct"])
        if not is_baseline and not is_anchor:
            twr_factor *= 1.0 + (nom_ret / 100.0)

        if is_baseline or is_anchor or prev_port_usd is None:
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
                "usd_ils_rate": round(rate, FX_RATE_DECIMALS),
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
                "usd_ils_rate": round(rate, FX_RATE_DECIMALS),
            }
        )
    return series, start_ils, start_usd


def _build_performance_summary(
    valuation_mode: ValuationMode,
    series: list[dict[str, Any]],
    starts: tuple[float, float],
    totals: TransferTotals,
    twr_pct: float | None,
) -> dict[str, Any]:
    start_ils, start_usd = starts
    if series:
        end_pt = series[-1]
        end_ils, end_usd = end_pt["portfolio_ils"], end_pt["portfolio_usd"]
        cap_ils = round(start_ils + totals.net_transfers_ils, 2)
        cap_usd = round(start_usd + totals.net_transfers_usd, 2)
        prof_ils, prof_usd = round(end_ils - cap_ils, 2), round(end_usd - cap_usd, 2)
        roi_ils = round((prof_ils / cap_ils) * 100.0, 2) if cap_ils > 0 else 0.0
        roi_usd = round((prof_usd / cap_usd) * 100.0, 2) if cap_usd > 0 else 0.0
        as_of, latest_fx = end_pt["date_display"], end_pt["usd_ils_rate"]
    else:
        end_ils = end_usd = cap_ils = cap_usd = prof_ils = prof_usd = roi_ils = roi_usd = 0.0
        as_of, latest_fx = "-", 3.35

    return {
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


def compute_transfers_and_timeline(
    all_tx: list[sqlite3.Row],
    all_pf: list[sqlite3.Row],
    fx: FxLookup,
    year: int | None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Build net transfers, portfolio valuation summary, and chart series."""
    tl_dep_by_date = {r["date_iso"]: float(r["deposit_withdrawal_ils"]) for r in all_pf if float(r["deposit_withdrawal_ils"]) != 0.0}
    transfer_vals = compute_transfer_valuations(all_tx, tl_dep_by_date, fx)
    totals, transfer_usd_by_date = _summarize_transfers(all_tx, transfer_vals, year)

    prior_pf, pf_scope = _select_portfolio_scope(all_pf, year)
    scoped_has_tx = any(year is None or int(r["year"]) == year for r in all_tx)

    if pf_scope:
        valuation_mode = ValuationMode.PORTFOLIO_MTM
        series, start_ils, start_usd, twr_pct = _build_mtm_series(pf_scope, _SeriesConfig(year, prior_pf, transfer_usd_by_date), fx)
    elif scoped_has_tx:
        valuation_mode = ValuationMode.LEDGER_COST_BASIS
        series, start_ils, start_usd = _build_cost_basis_series(all_tx, transfer_vals, fx, year)
        twr_pct = None
    else:
        valuation_mode, series, start_ils, start_usd, twr_pct = ValuationMode.EMPTY, [], 0.0, 0.0, None

    performance = _build_performance_summary(valuation_mode, series, (start_ils, start_usd), totals, twr_pct)
    return totals.to_dict(), performance, series

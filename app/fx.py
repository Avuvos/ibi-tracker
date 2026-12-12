"""Bank of Israel USD/ILS rates with a local IBI fallback."""

import csv
import io
import sqlite3
from bisect import bisect_right
from datetime import date, timedelta
from typing import Self

import requests

from app.db import get_settings, update_settings
from app.enums import Currency, FxSource, TransactionCategory, TransactionSubCategory

BOI_SDMX_URL = "https://edge.boi.gov.il/FusionEdgeServer/sdmx/v2/data/dataflow/BOI.STATISTICS/EXR/1.0/RER_USD_ILS?startperiod={start}&endperiod={end}&format=csv"
DEFAULT_SPREAD_ILS = 0.02
FX_RATE_DECIMALS = 4
MIN_IMPLIED_USD_ILS = 2.0
MAX_IMPLIED_USD_ILS = 6.0


def seed_local_fx_rates(conn: sqlite3.Connection) -> int:
    """Seed fallback USD/ILS rates locally from embedded IBI dividend/deposit/FX rows (never overwrites 'boi')."""
    ref_rows = conn.execute(
        f"""
        SELECT date_iso, AVG(rate) AS ref_rate FROM (
            SELECT date_iso, execution_price AS rate FROM transactions
            WHERE (category = '{TransactionCategory.DIVIDEND}' AND currency = '{Currency.USD}'
                   OR (category = '{TransactionCategory.DEPOSIT}' AND currency = '{Currency.USD}')
                   OR sub_category = '{TransactionSubCategory.DIVIDEND_TAX}')
              AND execution_price BETWEEN 2.0 AND 6.0
            UNION ALL
            SELECT date_iso, price_or_rate AS rate FROM usd_movements
            WHERE (op_type LIKE '%דיבידנד%' OR security_name LIKE 'דיב/%' OR op_type = 'הפקדה')
              AND price_or_rate BETWEEN 2.0 AND 6.0
        ) GROUP BY date_iso
        """
    ).fetchall()

    conn.executemany(
        f"""
        INSERT INTO fx_rates (date_iso, usd_ils, source) VALUES (?, ?, '{FxSource.IBI_REF}')
        ON CONFLICT(date_iso) DO UPDATE SET usd_ils = excluded.usd_ils, source = '{FxSource.IBI_REF}'
        WHERE fx_rates.source != '{FxSource.BOI}'
        """,
        [(r["date_iso"], round(float(r["ref_rate"]), FX_RATE_DECIMALS)) for r in ref_rows],
    )

    conv_rows = conn.execute(
        f"""
        SELECT date_iso, sub_category, SUM(ABS(ils_amount)) AS tot_ils, SUM(ABS(quantity)) AS tot_usd
        FROM transactions
        WHERE category = '{TransactionCategory.FX_CONVERSION}' AND ABS(quantity) > 0 AND ABS(ils_amount) > 0
        GROUP BY date_iso, sub_category
        """
    ).fetchall()

    implied = []
    for r in conv_rows:
        exec_rate = float(r["tot_ils"]) / float(r["tot_usd"])
        est_mid = exec_rate - DEFAULT_SPREAD_ILS if r["sub_category"] == TransactionSubCategory.BUY_USD else exec_rate + DEFAULT_SPREAD_ILS
        if MIN_IMPLIED_USD_ILS <= est_mid <= MAX_IMPLIED_USD_ILS:
            implied.append((r["date_iso"], round(est_mid, FX_RATE_DECIMALS)))

    conn.executemany(
        f"INSERT OR IGNORE INTO fx_rates (date_iso, usd_ils, source) VALUES (?, ?, '{FxSource.IBI_FX_IMPLIED}')",
        implied,
    )
    return len(ref_rows) + len(implied)


def _fetch_boi_range(start_iso: str, end_iso: str, timeout: float = 8.0) -> list[tuple[str, float]]:
    resp = requests.get(
        BOI_SDMX_URL.format(start=start_iso, end=end_iso),
        headers={"User-Agent": "ibi-tracker/0.3"},
        timeout=timeout,
    )
    resp.raise_for_status()
    rates: list[tuple[str, float]] = []
    for row in csv.DictReader(io.StringIO(resp.text)):
        dt, val_str = (row.get("TIME_PERIOD") or "").strip(), (row.get("OBS_VALUE") or "").strip()
        if dt and val_str:
            try:
                rates.append((dt, float(val_str)))
            except ValueError:
                continue
    return rates


def ensure_fx_rates(conn: sqlite3.Connection, force_refresh: bool = False) -> dict[str, int | str]:
    """Smart incremental Bank of Israel USD/ILS sync with automatic local IBI failover.

    - Tracks covered date window in SQLite settings so already-queried days are NEVER fetched twice.
    - Fetches only missing delta date ranges via `requests`.
    - Falls back seamlessly to `seed_local_fx_rates` when offline or unreachable.
    """
    local_seeded = seed_local_fx_rates(conn)

    bounds = conn.execute(
        """
        SELECT MIN(d) AS min_d, MAX(d) AS max_d FROM (
            SELECT MIN(date_iso) AS d FROM transactions
            UNION ALL SELECT MAX(date_iso) FROM transactions
            UNION ALL SELECT MIN(date_iso) FROM portfolio_timeline
            UNION ALL SELECT MAX(date_iso) FROM portfolio_timeline
        ) WHERE d IS NOT NULL
        """
    ).fetchone()

    if not bounds or not bounds["min_d"] or not bounds["max_d"]:
        return {"status": "empty", "fetched": 0, "total_cached": 0}

    req_start = date.fromisoformat(bounds["min_d"]) - timedelta(days=10)
    req_end = min(date.fromisoformat(bounds["max_d"]), date.today())
    req_end = max(req_end, req_start)

    settings = get_settings(conn)
    cov_from_str = None if force_refresh else settings.get("boi_covered_from")
    cov_to_str = None if force_refresh else settings.get("boi_covered_to")

    missing_ranges: list[tuple[date, date]] = []
    if not cov_from_str or not cov_to_str:
        missing_ranges.append((req_start, req_end))
    else:
        cov_from, cov_to = date.fromisoformat(cov_from_str), date.fromisoformat(cov_to_str)
        if req_start < cov_from:
            missing_ranges.append((req_start, cov_from - timedelta(days=1)))
        if req_end > cov_to:
            missing_ranges.append((cov_to + timedelta(days=1), req_end))

    fetched = 0
    status = "boi_cache_hit" if not missing_ranges else "boi_synced"
    new_from = date.fromisoformat(cov_from_str) if cov_from_str else req_start
    new_to = date.fromisoformat(cov_to_str) if cov_to_str else req_end

    for start_d, end_d in missing_ranges:
        if start_d > end_d:
            continue
        try:
            rates = _fetch_boi_range(start_d.isoformat(), end_d.isoformat())
            if rates:
                conn.executemany(
                    f"INSERT INTO fx_rates (date_iso, usd_ils, source) VALUES (?, ?, '{FxSource.BOI}') ON CONFLICT(date_iso) DO UPDATE SET usd_ils = excluded.usd_ils, source = '{FxSource.BOI}'",
                    rates,
                )
                fetched += len(rates)
            new_from = min(new_from, start_d)
            new_to = max(new_to, end_d)
        except requests.RequestException:
            status = "local_failover"
            break

    if status == "boi_synced":
        update_settings(conn, {"boi_covered_from": new_from.isoformat(), "boi_covered_to": new_to.isoformat()})

    total_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM fx_rates").fetchone()["cnt"]
    return {"status": status, "fetched": fetched, "local_seeded": local_seeded, "total_cached": total_cnt}


class FxLookup:
    """Fast in-memory as-of date lookup for USD/ILS rates."""

    def __init__(self, rate_rows: list[tuple[str, float]], has_boi: bool = False) -> None:
        """Store rates sorted by date."""
        sorted_rows = sorted(rate_rows, key=lambda x: x[0])
        self.dates = [r[0] for r in sorted_rows]
        self.values = [r[1] for r in sorted_rows]
        self.has_boi = has_boi

    @classmethod
    def from_conn(cls, conn: sqlite3.Connection) -> Self:
        """Load cached USD/ILS rates from SQLite."""
        rows = conn.execute("SELECT date_iso, usd_ils, source FROM fx_rates ORDER BY date_iso").fetchall()
        return cls([(r["date_iso"], float(r["usd_ils"])) for r in rows], has_boi=any(r["source"] == FxSource.BOI for r in rows))

    def get(self, date_iso: str, default: float = 3.35) -> float:
        """Return the USD/ILS rate on or before this date."""
        if not self.dates:
            return default
        idx = bisect_right(self.dates, date_iso) - 1
        return self.values[idx] if idx >= 0 else self.values[0]

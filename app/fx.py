import csv
import io
import sqlite3
import urllib.request
from bisect import bisect_right
from datetime import date, timedelta
from typing import Self

BOI_SDMX_URL = (
    "https://edge.boi.gov.il/FusionEdgeServer/sdmx/v2/data/dataflow/"
    "BOI.STATISTICS/EXR/1.0/RER_USD_ILS?startperiod={start}&endperiod={end}&format=csv"
)
DEFAULT_SPREAD_ILS = 0.02


def seed_local_fx_rates(conn: sqlite3.Connection) -> dict[str, int | str]:
    """Seed USD/ILS rates locally from embedded IBI dividend/deposit/FX rows (zero external API calls)."""
    ref_rows = conn.execute(
        """
        SELECT date_iso, AVG(rate) AS ref_rate FROM (
            SELECT date_iso, execution_price AS rate FROM transactions
            WHERE (category = 'DIVIDEND' AND currency = 'USD'
                   OR (category = 'DEPOSIT' AND currency = 'USD')
                   OR sub_category = 'DIVIDEND_TAX')
              AND execution_price BETWEEN 2.0 AND 6.0
            UNION ALL
            SELECT date_iso, price_or_rate AS rate FROM usd_movements
            WHERE (op_type LIKE '%דיבידנד%' OR security_name LIKE 'דיב/%' OR op_type = 'הפקדה')
              AND price_or_rate BETWEEN 2.0 AND 6.0
        ) GROUP BY date_iso
        """
    ).fetchall()

    conn.executemany(
        """
        INSERT INTO fx_rates (date_iso, usd_ils, source) VALUES (?, ?, 'ibi_ref')
        ON CONFLICT(date_iso) DO UPDATE SET usd_ils = excluded.usd_ils, source = 'ibi_ref'
        WHERE fx_rates.source != 'boi'
        """,
        [(r["date_iso"], round(float(r["ref_rate"]), 4)) for r in ref_rows],
    )

    conv_rows = conn.execute(
        """
        SELECT date_iso, sub_category, SUM(ABS(ils_amount)) AS tot_ils, SUM(ABS(quantity)) AS tot_usd
        FROM transactions
        WHERE category = 'FX_CONVERSION' AND ABS(quantity) > 0 AND ABS(ils_amount) > 0
        GROUP BY date_iso, sub_category
        """
    ).fetchall()

    implied_inserts = []
    for r in conv_rows:
        exec_rate = float(r["tot_ils"]) / float(r["tot_usd"])
        est_mid = exec_rate - DEFAULT_SPREAD_ILS if r["sub_category"] == "BUY_USD" else exec_rate + DEFAULT_SPREAD_ILS
        if 2.0 <= est_mid <= 6.0:
            implied_inserts.append((r["date_iso"], round(est_mid, 4)))

    conn.executemany(
        "INSERT OR IGNORE INTO fx_rates (date_iso, usd_ils, source) VALUES (?, ?, 'ibi_fx_implied')",
        implied_inserts,
    )

    total_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM fx_rates").fetchone()["cnt"]
    boi_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM fx_rates WHERE source = 'boi'").fetchone()["cnt"]
    return {
        "mode": "boi_cached" if boi_cnt > 0 else "local_only",
        "local_points_seeded": len(ref_rows) + len(implied_inserts),
        "total_cached": total_cnt,
        "boi_cached": boi_cnt,
    }


def sync_boi_rates_on_demand(conn: sqlite3.Connection, timeout: float = 8.0) -> dict[str, int | str]:
    """Explicit on-demand sync from Bank of Israel SDMX API."""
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

    start_iso = (date.fromisoformat(bounds["min_d"]) - timedelta(days=10)).isoformat()
    end_iso = max(date.fromisoformat(bounds["max_d"]), date.today()).isoformat()

    req = urllib.request.Request(BOI_SDMX_URL.format(start=start_iso, end=end_iso), headers={"User-Agent": "ibi-tracker/0.2"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")

    rates = []
    for row in csv.DictReader(io.StringIO(raw)):
        dt, val_str = (row.get("TIME_PERIOD") or "").strip(), (row.get("OBS_VALUE") or "").strip()
        if dt and val_str:
            try:
                rates.append((dt, float(val_str)))
            except ValueError:
                continue

    if rates:
        conn.executemany(
            "INSERT INTO fx_rates (date_iso, usd_ils, source) VALUES (?, ?, 'boi') "
            "ON CONFLICT(date_iso) DO UPDATE SET usd_ils = excluded.usd_ils, source = 'boi'",
            rates,
        )
    total_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM fx_rates").fetchone()["cnt"]
    return {"status": "synced_boi", "fetched": len(rates), "total_cached": total_cnt}


class FxLookup:
    """Fast in-memory as-of date lookup for USD/ILS rates."""

    def __init__(self, rate_rows: list[tuple[str, float]], has_boi: bool = False):
        sorted_rows = sorted(rate_rows, key=lambda x: x[0])
        self.dates = [r[0] for r in sorted_rows]
        self.values = [r[1] for r in sorted_rows]
        self.has_boi = has_boi

    @classmethod
    def from_conn(cls, conn: sqlite3.Connection) -> Self:
        rows = conn.execute("SELECT date_iso, usd_ils, source FROM fx_rates ORDER BY date_iso").fetchall()
        return cls([(r["date_iso"], float(r["usd_ils"])) for r in rows], has_boi=any(r["source"] == "boi" for r in rows))

    def get(self, date_iso: str, default: float = 3.35) -> float:
        if not self.dates:
            return default
        idx = bisect_right(self.dates, date_iso) - 1
        return self.values[idx] if idx >= 0 else self.values[0]

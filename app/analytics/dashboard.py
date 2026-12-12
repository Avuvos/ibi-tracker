"""Top-level dashboard payload assembly."""

import sqlite3
from typing import Any

from app.analytics.drag import compute_broker_drag
from app.analytics.profit import compute_profit_attribution
from app.analytics.timeline import compute_transfers_and_timeline
from app.db import AppSettings
from app.enums import FxSource
from app.fx import FxLookup
from app.ledger import compute_closed_deals, reconstruct_positions


def compute_dashboard(conn: sqlite3.Connection, year: int | None = None) -> dict[str, Any]:
    """Build the dashboard payload for one calendar year or the full ledger."""
    settings = AppSettings.from_conn(conn)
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
    broker_drag = compute_broker_drag(scoped_tx, fx, settings.fx_spread_mode, settings.fx_manual_agorot, performance["profit_ils"])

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
        "settings": {"fx_spread_mode": str(settings.fx_spread_mode), "fx_manual_agorot": settings.fx_manual_agorot},
        "transfers": transfers,
        "performance": performance,
        "profit_attribution": profit_attribution,
        "broker_drag": broker_drag,
        "positions": positions,
        "closed_deals": closed_deals,
        "timeline": timeline,
        "imported_files": imported_files,
    }

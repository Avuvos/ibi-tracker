"""SQLite schema and settings for the IBI ledger."""

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from app.enums import FxSpreadMode

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
DEFAULT_DB_PATH = DATA_DIR / "ibi_tracker.db"
DEFAULT_MANUAL_AGOROT = 2.0


@dataclass(frozen=True, slots=True)
class AppSettings:
    """Validated runtime settings persisted in SQLite."""

    fx_spread_mode: FxSpreadMode = FxSpreadMode.BOI
    fx_manual_agorot: float = DEFAULT_MANUAL_AGOROT

    @classmethod
    def from_dict(cls, raw: dict[str, str]) -> Self:
        """Parse settings rows with safe defaults on invalid values."""
        mode_raw = raw.get("fx_spread_mode", FxSpreadMode.BOI)
        try:
            mode = FxSpreadMode(mode_raw)
        except ValueError:
            mode = FxSpreadMode.BOI
        try:
            agorot = float(raw.get("fx_manual_agorot", str(DEFAULT_MANUAL_AGOROT)))
        except ValueError:
            agorot = DEFAULT_MANUAL_AGOROT
        return cls(fx_spread_mode=mode, fx_manual_agorot=agorot)

    @classmethod
    def from_conn(cls, conn: sqlite3.Connection) -> Self:
        """Load validated application settings from SQLite."""
        return cls.from_dict(get_settings(conn))


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date_iso TEXT NOT NULL,
    date_display TEXT NOT NULL,
    year INTEGER NOT NULL,
    chrono_order INTEGER NOT NULL,
    op_type TEXT NOT NULL,
    security_name TEXT NOT NULL,
    symbol TEXT NOT NULL,
    clean_ticker TEXT NOT NULL,
    quantity REAL NOT NULL,
    execution_price REAL,
    execution_price_raw TEXT NOT NULL,
    currency TEXT NOT NULL,
    commission REAL NOT NULL,
    ancillary_fee REAL NOT NULL,
    total_commission REAL NOT NULL,
    fx_amount REAL NOT NULL,
    ils_amount REAL NOT NULL,
    usd_cash_delta REAL NOT NULL,
    ils_balance REAL NOT NULL,
    est_cap_gains_tax REAL NOT NULL,
    category TEXT NOT NULL,
    sub_category TEXT NOT NULL,
    is_non_cash_memo INTEGER NOT NULL DEFAULT 0,
    source_file TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date_iso, chrono_order);
CREATE INDEX IF NOT EXISTS idx_tx_year ON transactions(year);
CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions(category);

CREATE TABLE IF NOT EXISTS usd_movements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date_iso TEXT NOT NULL,
    date_display TEXT NOT NULL,
    year INTEGER NOT NULL,
    chrono_order INTEGER NOT NULL,
    op_type TEXT NOT NULL,
    security_name TEXT NOT NULL,
    symbol TEXT NOT NULL,
    quantity REAL NOT NULL,
    price_or_rate REAL,
    commission REAL NOT NULL,
    ancillary_fee REAL NOT NULL,
    fx_amount REAL NOT NULL,
    usd_balance REAL NOT NULL,
    source_file TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_um_date ON usd_movements(date_iso, chrono_order);
CREATE INDEX IF NOT EXISTS idx_um_year ON usd_movements(year);

CREATE TABLE IF NOT EXISTS portfolio_timeline (
    date_iso TEXT PRIMARY KEY,
    date_display TEXT NOT NULL,
    year INTEGER NOT NULL,
    account_value_ils REAL NOT NULL,
    nominal_return_pct REAL NOT NULL,
    deposit_withdrawal_ils REAL NOT NULL,
    is_anchor INTEGER NOT NULL DEFAULT 0,
    source_file TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pf_year ON portfolio_timeline(year);

CREATE TABLE IF NOT EXISTS fx_rates (
    date_iso TEXT PRIMARY KEY,
    usd_ils REAL NOT NULL,
    source TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS imported_files (
    file_key TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    file_kind TEXT NOT NULL,
    dominant_year INTEGER NOT NULL,
    row_count INTEGER NOT NULL,
    min_date TEXT NOT NULL,
    max_date TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def init_db(db_path: Path = DEFAULT_DB_PATH) -> None:
    """Create the SQLite schema and default settings if they are missing."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with get_conn(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.executemany(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
            [("fx_spread_mode", FxSpreadMode.BOI), ("fx_manual_agorot", str(DEFAULT_MANUAL_AGOROT))],
        )


@contextmanager
def get_conn(db_path: Path = DEFAULT_DB_PATH) -> Generator[sqlite3.Connection, None, None]:
    """Open a connection that commits on success and rolls back on error."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_settings(conn: sqlite3.Connection) -> dict[str, str]:
    """Return the settings table as a key-value map."""
    return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings").fetchall()}


def update_settings(conn: sqlite3.Connection, updates: dict[str, str]) -> dict[str, str]:
    """Upsert settings and return the updated map."""
    conn.executemany(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        [(k, str(v)) for k, v in updates.items()],
    )
    return get_settings(conn)

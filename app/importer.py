"""Idempotent importers for the three IBI Excel exports."""

import hashlib
import io
import re
import sqlite3
from contextlib import suppress
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from app.classify import (
    classify_transaction,
    extract_clean_ticker,
    parse_currency,
    parse_ibi_date,
    parse_optional_float,
)
from app.db import DATA_DIR

CANONICAL_FILE_GAP_DAYS = 7

TX_REQUIRED_COLS = {
    "תאריך",
    "סוג פעולה",
    "שם נייר",
    "מס' נייר / סימבול",
    "כמות",
    "שער ביצוע",
    "מטבע",
    "עמלת פעולה",
    "עמלות נלוות",
    'תמורה במט"ח',
    "תמורה בשקלים",
    "יתרה שקלית",
    "אומדן מס רווחי הון",
}
UM_REQUIRED_COLS = {
    "תאריך",
    "סוג פעולה",
    "שם נייר",
    "סימבול",
    "כמות",
    "שער מחיר",
    "עמלה פעולה",
    "עמלות נלוות",
    'תמורה במט"ח',
    "יתרה במטבע",
}
PF_REQUIRED_COLS = {"תאריך", "ערך החשבון", "נומינלית", "הפקדה/משיכה"}

KIND_TO_TABLE = {
    "transactions": "transactions",
    "usd_movements": "usd_movements",
    "portfolio": "portfolio_timeline",
}


def _cell_float(val: object) -> float:
    """Parse an IBI amount. Blanks are zero.

    IBI writes US thousands separators (``1,234.56``), not a decimal comma.
    """
    if val is None or (not isinstance(val, str) and pd.isna(val)):
        return 0.0
    if isinstance(val, str):
        raw = val.replace(",", "").strip()
        if raw in {"", "-"}:
            return 0.0
        return float(raw)
    if isinstance(val, int | float):
        return float(val)
    return float(str(val).replace(",", "").strip())


def _cell_symbol(val: object) -> str:
    """Normalize a symbol cell: blanks become empty and ``99028.0`` becomes ``99028``."""
    if val is None or pd.isna(val):
        return ""
    if isinstance(val, int | float):
        as_float = float(val)
        return str(int(as_float)) if as_float.is_integer() else str(as_float)
    return str(val).strip()


def import_excel_bytes(
    conn: sqlite3.Connection,
    filename: str,
    content: bytes,
    save_canonical: bool = False,
    canonical_dir: Path = DATA_DIR,
) -> dict[str, Any]:
    """Idempotently parse and upsert an IBI Excel export (transactions, usd_movements, or portfolio)."""
    canonical_dir.mkdir(parents=True, exist_ok=True)
    sha256 = hashlib.sha256(content).hexdigest()
    df = pd.read_excel(io.BytesIO(content))
    df.columns = [re.sub(r"\s+", " ", str(c).strip()) for c in df.columns]
    if df.empty:
        raise ValueError(f"Excel file '{filename}' contains 0 rows.")

    col_set = set(df.columns)
    if TX_REQUIRED_COLS.issubset(col_set):
        return _import_transactions(conn, df, filename, content, sha256, save_canonical, canonical_dir)
    if UM_REQUIRED_COLS.issubset(col_set):
        return _import_usd_movements(conn, df, filename, content, sha256, save_canonical, canonical_dir)
    if PF_REQUIRED_COLS.issubset(col_set):
        return _import_portfolio(conn, df, filename, content, sha256, save_canonical, canonical_dir)

    raise ValueError(f"Unrecognized Excel columns in '{filename}'. Expected IBI תנועות בחשבון (13 cols), תנועות במט\"ח (10 cols), or ערך החשבון (4 cols).")


def _prepare_file_dates(
    df: pd.DataFrame,
    file_kind: str,
    filename: str,
    content: bytes,
    save_canonical: bool,
    canonical_dir: Path,
) -> tuple[list[tuple[str, str, int]], int, str, str, str, bool]:
    parsed_dates = [parse_ibi_date(v) for v in df["תאריך"]]
    years = pd.Series([p[2] for p in parsed_dates])
    dominant_year = int(years.mode().iloc[0])
    min_date = min(p[0] for p in parsed_dates)
    max_date = max(p[0] for p in parsed_dates)

    unique_years = set(years)
    if file_kind == "portfolio":
        is_single_year = unique_years.issubset({dominant_year - 1, dominant_year}) and (years == dominant_year).sum() >= len(df) - 2
        check_min = min((p[0] for p in parsed_dates if p[2] == dominant_year), default=min_date)
    else:
        is_single_year = len(unique_years) == 1
        check_min = min_date

    saved_name = filename
    if save_canonical and is_single_year:
        saved_name = _maybe_save_canonical(content, file_kind, dominant_year, check_min, canonical_dir)

    return parsed_dates, dominant_year, min_date, max_date, saved_name, is_single_year


def _maybe_save_canonical(content: bytes, file_kind: str, year: int, new_min_date: str, canonical_dir: Path) -> str:
    canonical_name = f"{file_kind}_{year}.xlsx"
    target = canonical_dir / canonical_name
    if target.exists():
        with suppress(Exception):
            existing_dates = [parse_ibi_date(v)[0] for v in pd.read_excel(target, usecols=["תאריך"])["תאריך"].dropna()]
            if existing_dates and (date.fromisoformat(new_min_date) - date.fromisoformat(min(existing_dates))).days > CANONICAL_FILE_GAP_DAYS:
                return canonical_name
    target.write_bytes(content)
    return canonical_name


def _finalize_import(
    conn: sqlite3.Connection,
    file_kind: str,
    dominant_year: int,
    is_single_year: bool,
    saved_name: str,
    row_count: int,
    min_date: str,
    max_date: str,
    sha256: str,
) -> dict[str, Any]:
    file_key = f"{file_kind}_{dominant_year}" if is_single_year else f"{file_kind}_{min_date}_{max_date}"
    existing = conn.execute("SELECT min_date, max_date FROM imported_files WHERE file_key = ?", (file_key,)).fetchone()
    eff_min = min(min_date, existing["min_date"]) if existing else min_date
    eff_max = max(max_date, existing["max_date"]) if existing else max_date

    table = KIND_TO_TABLE[file_kind]
    actual_cnt = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table} WHERE year = ?", (dominant_year,)).fetchone()["cnt"] if is_single_year else row_count

    conn.execute(
        """
        INSERT INTO imported_files (
            file_key, filename, file_kind, dominant_year, row_count, min_date, max_date, sha256, imported_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(file_key) DO UPDATE SET
            filename = excluded.filename, row_count = excluded.row_count,
            min_date = excluded.min_date, max_date = excluded.max_date,
            sha256 = excluded.sha256, imported_at = excluded.imported_at
        """,
        (file_key, saved_name, file_kind, dominant_year, actual_cnt, eff_min, eff_max, sha256, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    return {
        "file_kind": file_kind,
        "dominant_year": dominant_year,
        "saved_filename": saved_name,
        "rows_imported": row_count,
        "min_date": min_date,
        "max_date": max_date,
    }


def _import_transactions(conn: sqlite3.Connection, df: pd.DataFrame, filename: str, content: bytes, sha256: str, save_canonical: bool, canonical_dir: Path) -> dict[str, Any]:
    parsed_dates, dominant_year, min_date, max_date, saved_name, is_single_year = _prepare_file_dates(df, "transactions", filename, content, save_canonical, canonical_dir)
    records = df.to_dict(orient="records")
    day_counter: dict[str, int] = {}
    rows: list[tuple[Any, ...]] = []

    # IBI exports transactions newest-first; iterate bottom-to-top for true chronological sequence
    for idx in range(len(records) - 1, -1, -1):
        r = records[idx]
        date_iso, date_display, yr = parsed_dates[idx]
        chrono_idx = day_counter.get(date_iso, 0)
        day_counter[date_iso] = chrono_idx + 1

        op_type = str(r["סוג פעולה"]).strip()
        sec_name = str(r["שם נייר"]).strip()
        symbol = _cell_symbol(r["מס' נייר / סימבול"])
        ticker = extract_clean_ticker(sec_name, symbol)

        qty = _cell_float(r["כמות"])
        exec_price, exec_price_raw = parse_optional_float(r["שער ביצוע"])
        currency = parse_currency(r["מטבע"])
        comm = _cell_float(r["עמלת פעולה"])
        anc_fee = _cell_float(r["עמלות נלוות"])
        fx_amt = _cell_float(r['תמורה במט"ח'])
        ils_amt = _cell_float(r["תמורה בשקלים"])
        ils_bal = _cell_float(r["יתרה שקלית"])
        est_cgt = _cell_float(r["אומדן מס רווחי הון"])

        cat, sub_cat, usd_delta, is_memo = classify_transaction(op_type, sec_name, symbol, currency, qty, fx_amt, ils_amt)
        rows.append(
            (
                date_iso,
                date_display,
                yr,
                chrono_idx,
                op_type,
                sec_name,
                symbol,
                ticker,
                qty,
                exec_price,
                exec_price_raw,
                currency,
                comm,
                anc_fee,
                round(comm + anc_fee, 4),
                fx_amt,
                ils_amt,
                usd_delta,
                ils_bal,
                est_cgt,
                cat,
                sub_cat,
                int(is_memo),
                saved_name,
            )
        )

    conn.execute("DELETE FROM transactions WHERE date_iso BETWEEN ? AND ?", (min_date, max_date))
    conn.executemany(
        """
        INSERT INTO transactions (
            date_iso, date_display, year, chrono_order, op_type, security_name, symbol, clean_ticker,
            quantity, execution_price, execution_price_raw, currency, commission, ancillary_fee, total_commission,
            fx_amount, ils_amount, usd_cash_delta, ils_balance, est_cap_gains_tax, category, sub_category, is_non_cash_memo, source_file
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return _finalize_import(conn, "transactions", dominant_year, is_single_year, saved_name, len(rows), min_date, max_date, sha256)


def _import_usd_movements(conn: sqlite3.Connection, df: pd.DataFrame, filename: str, content: bytes, sha256: str, save_canonical: bool, canonical_dir: Path) -> dict[str, Any]:
    parsed_dates, dominant_year, min_date, max_date, saved_name, is_single_year = _prepare_file_dates(df, "usd_movements", filename, content, save_canonical, canonical_dir)
    records = df.to_dict(orient="records")
    day_counter: dict[str, int] = {}
    rows: list[tuple[Any, ...]] = []

    for idx in range(len(records) - 1, -1, -1):
        r = records[idx]
        date_iso, date_display, yr = parsed_dates[idx]
        chrono_idx = day_counter.get(date_iso, 0)
        day_counter[date_iso] = chrono_idx + 1

        price_or_rate, _ = parse_optional_float(r["שער מחיר"])
        rows.append(
            (
                date_iso,
                date_display,
                yr,
                chrono_idx,
                str(r["סוג פעולה"]).strip(),
                str(r["שם נייר"]).strip(),
                _cell_symbol(r["סימבול"]),
                _cell_float(r["כמות"]),
                price_or_rate,
                _cell_float(r["עמלה פעולה"]),
                _cell_float(r["עמלות נלוות"]),
                _cell_float(r['תמורה במט"ח']),
                _cell_float(r["יתרה במטבע"]),
                saved_name,
            )
        )

    conn.execute("DELETE FROM usd_movements WHERE date_iso BETWEEN ? AND ?", (min_date, max_date))
    conn.executemany(
        """
        INSERT INTO usd_movements (
            date_iso, date_display, year, chrono_order, op_type, security_name, symbol,
            quantity, price_or_rate, commission, ancillary_fee, fx_amount, usd_balance, source_file
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return _finalize_import(conn, "usd_movements", dominant_year, is_single_year, saved_name, len(rows), min_date, max_date, sha256)


def _import_portfolio(conn: sqlite3.Connection, df: pd.DataFrame, filename: str, content: bytes, sha256: str, save_canonical: bool, canonical_dir: Path) -> dict[str, Any]:
    parsed_dates, dominant_year, min_date, max_date, saved_name, is_single_year = _prepare_file_dates(df, "portfolio", filename, content, save_canonical, canonical_dir)
    anchor_rows: list[tuple[Any, ...]] = []
    regular_rows: list[tuple[Any, ...]] = []

    for idx, r in enumerate(df.to_dict(orient="records")):
        date_iso, date_display, yr = parsed_dates[idx]
        acct_val = _cell_float(r["ערך החשבון"])
        nom_ret = _cell_float(r["נומינלית"])
        dep_wd = _cell_float(r["הפקדה/משיכה"])
        is_anchor = int(idx == 0 and yr < dominant_year and nom_ret == 0.0 and dep_wd == 0.0)
        tup = (date_iso, date_display, yr, acct_val, nom_ret, dep_wd, is_anchor, saved_name)
        (anchor_rows if is_anchor else regular_rows).append(tup)

    if regular_rows:
        conn.execute("DELETE FROM portfolio_timeline WHERE date_iso BETWEEN ? AND ?", (regular_rows[0][0], regular_rows[-1][0]))
        conn.executemany(
            "INSERT INTO portfolio_timeline (date_iso, date_display, year, account_value_ils, nominal_return_pct, deposit_withdrawal_ils, is_anchor, source_file) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            regular_rows,
        )

    conn.executemany(
        """
        INSERT INTO portfolio_timeline (date_iso, date_display, year, account_value_ils, nominal_return_pct, deposit_withdrawal_ils, is_anchor, source_file)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(date_iso) DO UPDATE SET
            account_value_ils = excluded.account_value_ils, nominal_return_pct = excluded.nominal_return_pct,
            deposit_withdrawal_ils = excluded.deposit_withdrawal_ils, source_file = excluded.source_file
        WHERE portfolio_timeline.is_anchor = 1
        """,
        anchor_rows,
    )
    return _finalize_import(conn, "portfolio", dominant_year, is_single_year, saved_name, len(df), min_date, max_date, sha256)


def sync_workspace_excel_files(conn: sqlite3.Connection, directory: Path = DATA_DIR) -> list[dict[str, Any]]:
    """Auto-import any .xlsx files in data/ whose sha256 is not yet recorded in imported_files."""
    if not directory.exists():
        return []
    known = {r["sha256"] for r in conn.execute("SELECT sha256 FROM imported_files").fetchall()}
    imported = []
    for path in sorted(directory.glob("*.xlsx")):
        if path.name.startswith("~$"):
            continue
        content = path.read_bytes()
        sha = hashlib.sha256(content).hexdigest()
        if sha in known:
            continue
        try:
            imported.append(import_excel_bytes(conn, path.name, content, save_canonical=False, canonical_dir=directory))
            known.add(sha)
        except ValueError:
            continue
    return imported

"""Load each IBI yearly export into SQLite."""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd

from app.classify import classify_transaction, extract_clean_ticker, parse_currency, parse_optional_float
from app.db import DATA_DIR
from app.imports.config import IbiExportKind
from app.imports.pipeline import WorkbookImport, finalize_import, prepare_file_dates
from app.imports.workbook import cell_float, cell_symbol, detect_file_kind, load_ibi_dataframe

ImportFn = Callable[[sqlite3.Connection, pd.DataFrame, WorkbookImport], dict[str, Any]]


def _import_transactions(conn: sqlite3.Connection, df: pd.DataFrame, job: WorkbookImport) -> dict[str, Any]:
    parsed_dates, export_year, min_date, max_date, saved_name = prepare_file_dates(df, IbiExportKind.TRANSACTIONS, job)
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
        symbol = cell_symbol(r["מס' נייר / סימבול"])
        ticker = extract_clean_ticker(sec_name, symbol)

        qty = cell_float(r["כמות"])
        exec_price, exec_price_raw = parse_optional_float(r["שער ביצוע"])
        currency = parse_currency(r["מטבע"])
        comm = cell_float(r["עמלת פעולה"])
        anc_fee = cell_float(r["עמלות נלוות"])
        fx_amt = cell_float(r['תמורה במט"ח'])
        ils_amt = cell_float(r["תמורה בשקלים"])
        ils_bal = cell_float(r["יתרה שקלית"])
        est_cgt = cell_float(r["אומדן מס רווחי הון"])

        category, sub_category, usd_delta, is_memo = classify_transaction(op_type, sec_name, symbol, currency, qty, fx_amt, ils_amt)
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
                category,
                sub_category,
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
    return finalize_import(conn, IbiExportKind.TRANSACTIONS, export_year, saved_name, len(rows), min_date, max_date, job)


def _import_usd_movements(conn: sqlite3.Connection, df: pd.DataFrame, job: WorkbookImport) -> dict[str, Any]:
    parsed_dates, export_year, min_date, max_date, saved_name = prepare_file_dates(df, IbiExportKind.USD_MOVEMENTS, job)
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
                cell_symbol(r["סימבול"]),
                cell_float(r["כמות"]),
                price_or_rate,
                cell_float(r["עמלה פעולה"]),
                cell_float(r["עמלות נלוות"]),
                cell_float(r['תמורה במט"ח']),
                cell_float(r["יתרה במטבע"]),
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
    return finalize_import(conn, IbiExportKind.USD_MOVEMENTS, export_year, saved_name, len(rows), min_date, max_date, job)


def _import_portfolio(conn: sqlite3.Connection, df: pd.DataFrame, job: WorkbookImport) -> dict[str, Any]:
    parsed_dates, export_year, min_date, max_date, saved_name = prepare_file_dates(df, IbiExportKind.PORTFOLIO, job)
    anchor_rows: list[tuple[Any, ...]] = []
    regular_rows: list[tuple[Any, ...]] = []

    for idx, r in enumerate(df.to_dict(orient="records")):
        date_iso, date_display, yr = parsed_dates[idx]
        acct_val = cell_float(r["ערך החשבון"])
        nom_ret = cell_float(r["נומינלית"])
        dep_wd = cell_float(r["הפקדה/משיכה"])
        is_anchor = int(idx == 0 and yr < export_year and nom_ret == 0.0 and dep_wd == 0.0)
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
    return finalize_import(conn, IbiExportKind.PORTFOLIO, export_year, saved_name, len(df), min_date, max_date, job)


IMPORTERS: dict[IbiExportKind, ImportFn] = {
    IbiExportKind.TRANSACTIONS: _import_transactions,
    IbiExportKind.USD_MOVEMENTS: _import_usd_movements,
    IbiExportKind.PORTFOLIO: _import_portfolio,
}


def import_excel_bytes(
    conn: sqlite3.Connection,
    filename: str,
    content: bytes,
    save_canonical: bool = False,
    canonical_dir: Path = DATA_DIR,
) -> dict[str, Any]:
    """Idempotently parse and upsert an IBI Excel export (transactions, usd_movements, or portfolio)."""
    job = WorkbookImport.from_bytes(filename, content, save_canonical=save_canonical, canonical_dir=canonical_dir)
    job.canonical_dir.mkdir(parents=True, exist_ok=True)
    try:
        df = load_ibi_dataframe(job.content)
    except ValueError as exc:
        raise ValueError(f"Excel file '{job.filename}' contains 0 rows.") from exc
    try:
        file_kind = detect_file_kind(set(df.columns))
    except ValueError as exc:
        raise ValueError(f"Unrecognized Excel columns in '{job.filename}'. {exc}") from exc

    result = IMPORTERS[file_kind](conn, df, job)
    result["original_filename"] = job.filename
    return result

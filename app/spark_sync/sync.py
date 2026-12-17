"""Orchestrate SPARK API fetching, canonical .xlsx export, and SQLite import."""

from __future__ import annotations

import os
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

import pandas as pd

from app.fx import ensure_fx_rates
from app.imports import sync_workspace_excel_files
from app.ledger.parsers import parse_ibi_date
from app.spark_sync.client import SparkError, SparkSession
from app.spark_sync.rows import PF_COLS, TX_COLS, UM_COLS, portfolio_rows, transactions_rows, usd_movements_rows, write_xlsx

if TYPE_CHECKING:
    import sqlite3
    from pathlib import Path

MAX_BACKFILL_YEARS = 10
SATURDAY_WEEKDAY = 5


@dataclass(frozen=True, slots=True)
class YearWorkbook:
    """Validated SPARK export rows ready to write to data/."""

    path: Path
    rows: list[dict[str, Any]]
    columns: list[str]


def _is_complete_past_year(data_dir: Path, year: int) -> bool:
    """Return True if a past year has transactions and portfolio coverage through year-end."""
    tx_path = data_dir / f"transactions_{year}.xlsx"
    pf_path = data_dir / f"portfolio_{year}.xlsx"
    if not (tx_path.is_file() and pf_path.is_file()):
        return False
    end_cutoff = f"{year}-12-30" if date(year, 12, 31).weekday() == SATURDAY_WEEKDAY else f"{year}-12-31"
    with suppress(Exception):
        dates = [parse_ibi_date(v)[0] for v in pd.read_excel(pf_path, usecols=["תאריך"])["תאריך"].dropna()]
        return bool(dates) and max(dates) >= end_cutoff
    return False


def _disk_year_plan(data_dir: Path, current_year: int) -> tuple[list[int], list[int], bool]:
    """Return (years_to_sync, years_skipped, should_probe_backwards)."""
    all_years = {int(m.group(1)) for p in data_dir.glob("*_*.xlsx") if (m := re.search(r"_(\d{4})\.xlsx$", p.name))}
    if not all_years:
        return [current_year], [], True

    complete_years = {year for year in range(min(all_years), current_year) if _is_complete_past_year(data_dir, year)}
    to_sync = [year for year in range(min(all_years), current_year) if year not in complete_years] + [current_year]
    return to_sync, sorted(complete_years), False


def _fetch_year(spark: SparkSession, year: int, data_dir: Path) -> list[YearWorkbook]:
    """Fetch and validate non-empty datasets for one calendar year without touching disk."""
    start, end = f"{year}-01-01T00:00:00.000Z", f"{year}-12-31T00:00:00.000Z"
    workbooks = [
        YearWorkbook(data_dir / f"{prefix}_{year}.xlsx", rows, cols)
        for prefix, rows, cols in (
            ("transactions", transactions_rows(spark.fetch_rows("Account/GetNewAccountTransactions", startDate=start, endDate=end)), TX_COLS),
            ("usd_movements", usd_movements_rows(spark.fetch_rows("Account/GetNewAccountDollarTransactions", startDate=start, endDate=end, currency=2)), UM_COLS),
            ("portfolio", portfolio_rows(spark.fetch_rows("Account/GetAccountDailyYields", year=year)), PF_COLS),
        )
        if rows
    ]
    for workbook in workbooks:
        allowed = {year, year - 1} if workbook.path.name.startswith("portfolio_") else {year}
        try:
            row_years = {parse_ibi_date(row["תאריך"])[2] for row in workbook.rows}
        except (KeyError, ValueError) as exc:
            raise SparkError(f"SPARK returned invalid {workbook.path.name} date for {year}: {exc}") from exc
        if not row_years.issubset(allowed):
            raise SparkError(f"SPARK returned unexpected years {sorted(row_years)} for {workbook.path.name}.")
    return workbooks


def sync_spark_to_workspace(
    conn: sqlite3.Connection,
    data_dir: Path,
    year: int | None = None,
) -> dict[str, Any]:
    """Log into SPARK once, write missing/current .xlsx exports to data/, and re-import."""
    username = os.getenv("SPARK_USERNAME", "").strip()
    password = os.getenv("SPARK_PASSWORD", "").strip()
    if not username or not password:
        raise SparkError(
            "SPARK sync is not configured. Add SPARK_USERNAME and SPARK_PASSWORD to repo-root .env, restart the server, then try again.",
            status_code=503,
        )

    spark = SparkSession.connect(username, password)
    current_year = date.today().year
    pending: list[YearWorkbook] = []
    years_synced: list[int] = []

    if year is not None:
        years_to_sync, years_skipped, probe_backwards = [year], [], False
    else:
        years_to_sync, years_skipped, probe_backwards = _disk_year_plan(data_dir, current_year)

    for target_year in years_to_sync:
        if workbooks := _fetch_year(spark, target_year, data_dir):
            pending.extend(workbooks)
            years_synced.append(target_year)

    if probe_backwards:
        for offset in range(1, MAX_BACKFILL_YEARS + 1):
            target_year = current_year - offset
            workbooks = _fetch_year(spark, target_year, data_dir)
            if not workbooks:
                break
            pending.extend(workbooks)
            years_synced.append(target_year)

    if pending:
        data_dir.mkdir(parents=True, exist_ok=True)
        for workbook in pending:
            write_xlsx(workbook.path, workbook.rows, workbook.columns)

    scan = sync_workspace_excel_files(conn, data_dir)
    return {
        "status": "ok",
        "years_synced": sorted(years_synced),
        "years_skipped": years_skipped,
        "synced": scan["imported"],
        "failed": scan["failed"],
        "fx_sync": ensure_fx_rates(conn),
    }

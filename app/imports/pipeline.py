"""Canonical file naming and imported_files bookkeeping."""

import hashlib
import sqlite3
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Self

import pandas as pd

from app.imports.config import EXPORT_KIND_TO_TABLE, IbiExportKind
from app.imports.workbook import export_year
from app.ledger.parsers import parse_ibi_date

CANONICAL_FILE_GAP_DAYS = 7


@dataclass(frozen=True, slots=True)
class WorkbookImport:
    """Everything known about one IBI workbook before rows are written to SQLite.

    filename: Upload or disk basename (e.g. SPARK export name); stored in imported_files and source_file.
    content: Raw ``.xlsx`` bytes for parsing, optional canonical copy under data/, and hashing.
    sha256: Hex digest of ``content``; workspace sync skips unchanged files already in imported_files.
    save_canonical: When True, may write ``{kind}_YYYY.xlsx`` under ``canonical_dir`` (upload / re-scan).
    canonical_dir: App data folder (typically ``data/``) for normalized yearly filenames.
    """

    filename: str
    content: bytes
    sha256: str
    save_canonical: bool
    canonical_dir: Path

    @classmethod
    def from_bytes(
        cls,
        filename: str,
        content: bytes,
        save_canonical: bool,
        canonical_dir: Path,
    ) -> Self:
        """Build a job from raw workbook bytes (computes ``sha256``)."""
        return cls(filename, content, hashlib.sha256(content).hexdigest(), save_canonical, canonical_dir)


@dataclass(frozen=True, slots=True)
class PreparedImport:
    """Validated dates and target filename computed before row insertion."""

    file_kind: IbiExportKind
    parsed_dates: list[tuple[str, str, int]]
    export_year: int
    min_date: str
    max_date: str
    saved_name: str
    row_count: int = 0


def prepare_file_dates(
    df: pd.DataFrame,
    file_kind: IbiExportKind,
    job: WorkbookImport,
) -> PreparedImport:
    """Parse row dates and choose the ``source_file`` label (canonical or original name)."""
    parsed_dates = [parse_ibi_date(v) for v in df["תאריך"]]
    export_yr, min_date, max_date = export_year(df, file_kind)
    check_min = min((p[0] for p in parsed_dates if p[2] == export_yr), default=min_date) if file_kind is IbiExportKind.PORTFOLIO else min_date

    saved_name = job.filename
    if job.save_canonical:
        saved_name = maybe_save_canonical(job.content, file_kind, export_yr, check_min, job.canonical_dir)

    return PreparedImport(
        file_kind=file_kind,
        parsed_dates=parsed_dates,
        export_year=export_yr,
        min_date=min_date,
        max_date=max_date,
        saved_name=saved_name,
        row_count=len(df),
    )


def maybe_save_canonical(content: bytes, file_kind: IbiExportKind, year: int, new_min_date: str, canonical_dir: Path) -> str:
    """Write ``{kind}_{year}.xlsx`` unless an existing file is much earlier (partial-export guard)."""
    canonical_name = f"{file_kind}_{year}.xlsx"
    target = canonical_dir / canonical_name
    if target.exists():
        with suppress(Exception):
            existing_dates = [parse_ibi_date(v)[0] for v in pd.read_excel(target, usecols=["תאריך"])["תאריך"].dropna()]
            if existing_dates and (date.fromisoformat(new_min_date) - date.fromisoformat(min(existing_dates))).days > CANONICAL_FILE_GAP_DAYS:
                return canonical_name
    target.write_bytes(content)
    return canonical_name


def finalize_import(
    conn: sqlite3.Connection,
    job: WorkbookImport,
    prepared: PreparedImport,
) -> dict[str, Any]:
    """Upsert ``imported_files`` and return API-facing import metadata."""
    file_key = f"{prepared.file_kind}_{prepared.export_year}"
    existing = conn.execute("SELECT min_date, max_date FROM imported_files WHERE file_key = ?", (file_key,)).fetchone()
    eff_min = min(prepared.min_date, existing["min_date"]) if existing else prepared.min_date
    eff_max = max(prepared.max_date, existing["max_date"]) if existing else prepared.max_date

    table = EXPORT_KIND_TO_TABLE[prepared.file_kind]
    actual_cnt = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table} WHERE year = ?", (prepared.export_year,)).fetchone()["cnt"]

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
        (
            file_key,
            prepared.saved_name,
            str(prepared.file_kind),
            prepared.export_year,
            actual_cnt,
            eff_min,
            eff_max,
            job.sha256,
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    return {
        "file_kind": str(prepared.file_kind),
        "dominant_year": prepared.export_year,
        "saved_filename": prepared.saved_name,
        "rows_imported": prepared.row_count,
        "min_date": prepared.min_date,
        "max_date": prepared.max_date,
    }

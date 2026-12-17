"""Read and classify IBI Excel workbooks."""

import io
import re

import pandas as pd

from app.imports.config import PF_REQUIRED_COLS, TX_REQUIRED_COLS, UM_REQUIRED_COLS, IbiExportKind
from app.ledger.parsers import parse_ibi_date


def cell_float(val: object) -> float:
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


def cell_symbol(val: object) -> str:
    """Normalize a symbol cell: blanks become empty and ``99028.0`` becomes ``99028``."""
    if val is None or pd.isna(val):
        return ""
    if isinstance(val, int | float):
        as_float = float(val)
        return str(int(as_float)) if as_float.is_integer() else str(as_float)
    return str(val).strip()


def load_ibi_dataframe(content: bytes) -> pd.DataFrame:
    """Read the first sheet and normalize Hebrew header spacing."""
    df = pd.read_excel(io.BytesIO(content))
    df.columns = [re.sub(r"\s+", " ", str(c).strip()) for c in df.columns]
    if df.empty:
        raise ValueError("Excel workbook contains 0 rows.")
    return df


def detect_file_kind(columns: set[str]) -> IbiExportKind:
    """Match SPARK export type by required Hebrew column sets."""
    if TX_REQUIRED_COLS.issubset(columns):
        return IbiExportKind.TRANSACTIONS
    if UM_REQUIRED_COLS.issubset(columns):
        return IbiExportKind.USD_MOVEMENTS
    if PF_REQUIRED_COLS.issubset(columns):
        return IbiExportKind.PORTFOLIO
    raise ValueError('Unrecognized Excel columns. Expected IBI תנועות בחשבון (13 cols), תנועות במט"ח (10 cols), or ערך החשבון (4 cols).')


def export_year(df: pd.DataFrame, file_kind: IbiExportKind) -> tuple[int, str, str]:
    """Infer calendar year and date span; reject multi-year tx/usd exports."""
    parsed_dates = [parse_ibi_date(v) for v in df["תאריך"]]
    years = pd.Series([p[2] for p in parsed_dates])
    year = max(p[2] for p in parsed_dates) if file_kind is IbiExportKind.PORTFOLIO else int(years.mode().iloc[0])
    min_date = min(p[0] for p in parsed_dates)
    max_date = max(p[0] for p in parsed_dates)
    if file_kind is not IbiExportKind.PORTFOLIO and len(set(years)) > 1:
        raise ValueError(f"Expected one calendar year in '{file_kind}' export, got {sorted(set(years))}.")
    return year, min_date, max_date

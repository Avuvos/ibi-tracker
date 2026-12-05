"""Print the shape and date span of each Excel file in data/."""

import sys
from io import TextIOWrapper
from pathlib import Path

import openpyxl
import pandas as pd

if isinstance(sys.stdout, TextIOWrapper):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"


def inspect_data_folder() -> None:
    """Print sheet shape and date span for each Excel file in data/."""
    xlsx_files = sorted(DATA_DIR.glob("*.xlsx"))
    print("=" * 90)
    print(f"FOUND {len(xlsx_files)} EXCEL FILES IN {DATA_DIR}:")
    for p in xlsx_files:
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        sheets = wb.sheetnames
        wb.close()
        df = pd.read_excel(p)
        dates = pd.to_datetime(df["תאריך"], format="%d/%m/%Y")
        print(
            f"  - {p.name:26s} | sheets={sheets} | rows={len(df):3d}, cols={len(df.columns):2d} | "
            f"dates: {dates.min().strftime('%d/%m/%Y')} -> {dates.max().strftime('%d/%m/%Y')}"
        )


if __name__ == "__main__":
    inspect_data_folder()

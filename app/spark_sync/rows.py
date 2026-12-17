"""Map decoded SPARK API rows to the Hebrew columns used by IBI Excel exports."""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

import pandas as pd

if TYPE_CHECKING:
    from pathlib import Path

TX_COLS = [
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
]

# SPARK USD export uses two spaces in this header; imports normalize whitespace on read.
UM_COLS = [
    "תאריך",
    "סוג פעולה",
    "שם נייר",
    "סימבול",
    "כמות",
    "שער  מחיר",
    "עמלה פעולה",
    "עמלות נלוות",
    'תמורה במט"ח',
    "יתרה במטבע",
]

PF_COLS = ["תאריך", "ערך החשבון", "נומינלית", "הפקדה/משיכה"]


def _ibi_date(val: object) -> str:
    if isinstance(val, datetime):
        return val.strftime("%d/%m/%Y")
    text = str(val or "").strip()
    if "T" in text:
        return datetime.fromisoformat(text.replace("Z", "")).strftime("%d/%m/%Y")
    return text


def _currency(cell: object) -> str:
    sym = str(cell or "").strip()
    if sym in ("$", "₪", "שח", 'ש"ח'):
        return "$ " if sym == "$" else "₪ "
    return f"{sym} " if sym and not sym.endswith(" ") else sym


def _num(val: object) -> float:
    try:
        return float(val) if isinstance(val, int | float) else float(str(val))
    except (TypeError, ValueError):
        return 0.0


def _round2(val: object) -> str | float:
    if isinstance(val, str):
        return val
    try:
        return float(Decimal(str(val)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except (TypeError, ValueError):
        return _num(val)


def _excel_price(display: object, numeric: object) -> str | float:
    text = str(display or "").strip().strip("\t")
    if text == "-":
        return "-"
    if text:
        try:
            return float(text.replace(",", ""))
        except ValueError:
            pass
    try:
        return float(Decimal(str(numeric)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except (TypeError, ValueError):
        return "-"


def _tx_symbol(row: dict[str, Any]) -> int | float | str:
    label = str(row.get("BnoOrSymbol") or "").strip()
    if label:
        return int(label) if label.isdigit() else label
    raw = row.get("ANS_BNO")
    if raw is None or raw == "":
        return ""
    try:
        f = float(raw) if isinstance(raw, int | float) else float(str(raw))
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return str(raw).strip()


def transactions_rows(api_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build תנועות בחשבון rows sorted newest-first."""
    return [
        {
            "תאריך": _ibi_date(r.get("ANS_VL_DAT")),
            "סוג פעולה": r.get("ANS_OP_NAME_LONG") or r.get("ANS_OP_NAME") or "",
            "שם נייר": r.get("ANS_BNO_NAME") or "",
            "מס' נייר / סימבול": _tx_symbol(r),
            "כמות": _num(r.get("ANS_NV")),
            "שער ביצוע": _excel_price(r.get("m2"), r.get("ANS_PRC")),
            "מטבע": _currency(r.get("k2")),
            "עמלת פעולה": _num(r.get("ANS_COM")),
            "עמלות נלוות": _num(r.get("ANS_FRGN_COM")),
            'תמורה במט"ח': _num(r.get("ANS_VAL_FRGN")),
            "תמורה בשקלים": _num(r.get("ANS_VAL_NIS")),
            "יתרה שקלית": _num(r.get("ANS_ITRA")),
            "אומדן מס רווחי הון": _num(r.get("ANS_TAX_PROF")),
        }
        for r in sorted(api_rows, key=lambda r: _num(r.get("z1")), reverse=True)
    ]


def usd_movements_rows(api_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build תנועות במט"ח rows sorted newest-first."""
    return [
        {
            "תאריך": _ibi_date(r.get("ANS_VL_DAT")),
            "סוג פעולה": r.get("ANS_OP_NAME") or "",
            "שם נייר": r.get("ANS_BNO_NAME") or "",
            "סימבול": str(r.get("ANS_SYMBOL_BN") or "").strip() or None,
            "כמות": _num(r.get("ANS_NV")),
            "שער  מחיר": _round2(r.get("ANS_PRC")),
            "עמלה פעולה": _num(r.get("ANS_LNK_FACTOR")),
            "עמלות נלוות": _num(r.get("ANS_FRGN_COM")),
            'תמורה במט"ח': _num(r.get("ANS_MTCH_VAL")),
            "יתרה במטבע": _num(r.get("ANS_ITRA")),
        }
        for r in sorted(api_rows, key=lambda r: _num(r.get("Numerator")), reverse=True)
    ]


def portfolio_rows(api_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build ערך החשבון daily rows sorted chronologically."""
    return [
        {
            "תאריך": _ibi_date(r.get("Date")),
            "ערך החשבון": _num(r.get("Value")),
            "נומינלית": _num(r.get("NominalYield")),
            "הפקדה/משיכה": _num(r.get("Deposite")),
        }
        for r in sorted(api_rows, key=lambda r: str(r.get("Date", "")))
    ]


def write_xlsx(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    """Write mapped row dicts to an .xlsx workbook atomically."""
    tmp = path.with_suffix(".xlsx.tmp")
    pd.DataFrame(rows, columns=pd.Index(columns)).to_excel(tmp, index=False, engine="openpyxl")
    tmp.replace(path)

"""IBI SPARK yearly export kinds, column schemas, and SQLite tables."""

from enum import StrEnum


class IbiExportKind(StrEnum):
    """The three IBI SPARK yearly Excel export types."""

    TRANSACTIONS = "transactions"
    USD_MOVEMENTS = "usd_movements"
    PORTFOLIO = "portfolio"


EXPORT_KIND_TO_TABLE: dict[IbiExportKind, str] = {
    IbiExportKind.TRANSACTIONS: "transactions",
    IbiExportKind.USD_MOVEMENTS: "usd_movements",
    IbiExportKind.PORTFOLIO: "portfolio_timeline",
}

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

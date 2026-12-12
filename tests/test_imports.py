"""Excel parsing, overlapping re-imports, and canonical yearly files."""

from pathlib import Path

import pandas as pd
import pytest
from tests.support import PF_COLUMNS, TX_COLUMNS, UM_COLUMNS, excel_bytes, tx_row

from app.analytics import compute_dashboard
from app.db import get_conn, get_settings, update_settings
from app.imports import import_excel_bytes, sync_workspace_excel_files
from app.ledger import reconstruct_positions


def _import(conn, name: str, content: bytes, directory: Path, *, save: bool = False) -> dict:
    return import_excel_bytes(conn, name, content, save_canonical=save, canonical_dir=directory)


def test_import_parses_blanks_commas_and_does_not_treat_fx_as_a_deposit(db_path, tmp_path: Path) -> None:
    """A USD buy's cash delta is the net FX amount. The $1,000 principal is not also a commission, and the FX leg is not a deposit."""
    rows = [
        tx_row(
            **{
                "תאריך": "02/01/2025",
                "מטבע": "₪ ",
                "מס' נייר / סימבול": None,
                "כמות": None,
                "שער ביצוע": "-",
                "עמלות נלוות": "-",
                "אומדן מס רווחי הון": "-",
                "תמורה בשקלים": "10,000.50",
            }
        ),
        tx_row(
            **{
                "תאריך": "03/01/2025",
                "סוג פעולה": "קניה שח",
                "שם נייר": "B USD/ILS",
                "מס' נייר / סימבול": 99028.0,
                "כמות": 1000,
                "שער ביצוע": 400,
                'תמורה במט"ח': 0,
                "תמורה בשקלים": -4000,
            }
        ),
        tx_row(
            **{
                "תאריך": "06/01/2025",
                "סוג פעולה": "קניה חול מטח",
                "שם נייר": "Apple",
                "מס' נייר / סימבול": "AAPL",
                "כמות": 10,
                "שער ביצוע": "99.50",
                "מטבע": "$",
                "עמלת פעולה": 5,
                "עמלות נלוות": "-",
                'תמורה במט"ח': -1000,
                "תמורה בשקלים": 0,
            }
        ),
        tx_row(
            **{
                "תאריך": "01/02/2025",
                "סוג פעולה": "דיבידנד",
                "שם נייר": "דיב/AAPL US",
                "מס' נייר / סימבול": "AAPL",
                "כמות": 10,
                "שער ביצוע": 4,
                "מטבע": "USD",
                'תמורה במט"ח': 20,
            }
        ),
        tx_row(
            **{
                "תאריך": "01/02/2025",
                "סוג פעולה": "משיכת מס חול מטח",
                "שם נייר": "מסח/AAPL US",
                "מס' נייר / סימבול": "AAPL",
                "שער ביצוע": 4,
                "מטבע": "$",
                'תמורה במט"ח': -5,
            }
        ),
        tx_row(
            **{
                "תאריך": "01/03/2025",
                "סוג פעולה": "מכירה חול מטח",
                "שם נייר": "Apple",
                "מס' נייר / סימבול": "AAPL",
                "כמות": 4,
                "שער ביצוע": 125,
                "מטבע": "USD",
                "עמלת פעולה": 2,
                'תמורה במט"ח': 500,
            }
        ),
        tx_row(
            **{
                "תאריך": "01/04/2025",
                "סוג פעולה": "דמי טיפול",
                "שם נייר": "דמי טיפול",
                "מטבע": 'ש"ח',
                "כמות": None,
                "תמורה בשקלים": -25,
            }
        ),
        tx_row(
            **{
                "תאריך": "15/04/2025",
                "סוג פעולה": "הפקדה",
                "שם נייר": "מס לשלם",
                "מס' נייר / סימבול": 9992983,
                "כמות": 80,
                "תמורה בשקלים": 0,
            }
        ),
        tx_row(**{"תאריך": "20/04/2025", "סוג פעולה": "משיכה", "שם נייר": "משיכה", "מטבע": "שח", "תמורה בשקלים": -500.50}),
        tx_row(**{"תאריך": "01/05/2025", "סוג פעולה": "שונות מזומן בשח", "שם נייר": "חבר מביא חבר", "תמורה בשקלים": 300}),
        tx_row(**{"תאריך": "01/06/2025", "סוג פעולה": "הטבה", "שם נייר": "Apple", "מס' נייר / סימבול": "AAPL", "כמות": 6, "מטבע": "$"}),
    ]
    header = [("סוג  פעולה" if col == "סוג פעולה" else f"{col} ") for col in TX_COLUMNS]
    content = excel_bytes(rows, TX_COLUMNS, newest_first=True, header=header)

    with get_conn(db_path) as conn:
        _import(conn, "transactions_2025.xlsx", content, tmp_path)
        stored = conn.execute("SELECT * FROM transactions ORDER BY date_iso, chrono_order").fetchall()
        book = reconstruct_positions(stored)
        _import(conn, "transactions_2025.xlsx", content, tmp_path)
        again = conn.execute("SELECT COUNT(*) AS cnt FROM transactions").fetchone()["cnt"]

    by_cat = {}
    for row in stored:
        by_cat.setdefault(row["category"], []).append(row)
    buy = by_cat["BUY"][0]
    fx = by_cat["FX_CONVERSION"][0]
    dividend = by_cat["DIVIDEND"][0]
    withholding = by_cat["TAX"][0]

    assert len(stored) == 11
    assert again == 11
    assert buy["usd_cash_delta"] == -1000
    assert buy["total_commission"] == 5
    assert buy["execution_price"] == 99.5
    assert buy["currency"] == "USD"
    assert buy["ancillary_fee"] == 0
    assert fx["usd_cash_delta"] == 1000
    assert fx["fx_amount"] == 0
    assert fx["symbol"] == "99028"
    assert fx["clean_ticker"] == ""
    assert by_cat["DEPOSIT"][0]["ils_amount"] == 10000.50
    assert by_cat["DEPOSIT"][0]["currency"] == "ILS"
    assert by_cat["DEPOSIT"][0]["symbol"] == ""
    assert by_cat["DEPOSIT"][0]["quantity"] == 0
    assert by_cat["DEPOSIT"][0]["est_cap_gains_tax"] == 0
    assert len(by_cat["DEPOSIT"]) == 1
    assert by_cat["TAX_MEMO"][0]["is_non_cash_memo"] == 1
    assert by_cat["TAX_MEMO"][0]["ils_amount"] == 0
    assert set(by_cat) == {"DEPOSIT", "FX_CONVERSION", "BUY", "DIVIDEND", "TAX", "SELL", "HANDLING_FEE", "TAX_MEMO", "WITHDRAWAL", "PROMO_BONUS", "STOCK_SPLIT"}
    assert dividend["clean_ticker"] == "AAPL"
    assert dividend["chrono_order"] < withholding["chrono_order"]
    assert book["ils_cash"] == 5775
    assert book["usd_cash"] == 515
    assert book["open_positions"][0]["shares"] == 12
    assert book["open_positions"][0]["cost_basis"] == 600


def test_overlapping_window_replaces_rows_instead_of_duplicating_them(db_path, tmp_path: Path) -> None:
    """The second file covers 20-25 Jan, so the corrected deposit replaces the old one and 10 Jan survives."""
    first = excel_bytes(
        [
            tx_row(**{"תאריך": "10/01/2025", "תמורה בשקלים": 1000}),
            tx_row(**{"תאריך": "20/01/2025", "תמורה בשקלים": 2000}),
        ],
        TX_COLUMNS,
        newest_first=True,
    )
    second = excel_bytes(
        [
            tx_row(**{"תאריך": "20/01/2025", "תמורה בשקלים": 2500}),
            tx_row(**{"תאריך": "25/01/2025", "סוג פעולה": "משיכה", "שם נייר": "משיכה", "תמורה בשקלים": -100}),
        ],
        TX_COLUMNS,
        newest_first=True,
    )
    with get_conn(db_path) as conn:
        _import(conn, "a.xlsx", first, tmp_path)
        _import(conn, "b.xlsx", second, tmp_path)
        amounts = {row["date_iso"]: row["ils_amount"] for row in conn.execute("SELECT date_iso, ils_amount FROM transactions")}
        net = compute_dashboard(conn)["transfers"]["net_transfers_ils"]

    assert amounts == {"2025-01-10": 1000, "2025-01-20": 2500, "2025-01-25": -100}
    assert net == 3400


def test_later_partial_export_does_not_clobber_the_yearly_file(db_path, tmp_path: Path) -> None:
    """A February-only file starts more than a week after the saved year, so the yearly workbook stays byte-for-byte."""
    canon = tmp_path / "canon"
    opening = excel_bytes([tx_row(**{"תאריך": "02/01/2025", "תמורה בשקלים": 100})], TX_COLUMNS, newest_first=True)
    partial = excel_bytes([tx_row(**{"תאריך": "01/02/2025", "תמורה בשקלים": 5})], TX_COLUMNS, newest_first=True)
    close = excel_bytes([tx_row(**{"תאריך": "06/01/2025", "תמורה בשקלים": 7})], TX_COLUMNS, newest_first=True)
    repaired = excel_bytes([tx_row(**{"תאריך": "05/01/2025", "תמורה בשקלים": 9})], TX_COLUMNS, newest_first=True)

    with get_conn(db_path) as conn:
        _import(conn, "jan.xlsx", opening, canon, save=True)
        saved = (canon / "transactions_2025.xlsx").read_bytes()
        _import(conn, "feb.xlsx", partial, canon, save=True)
        assert (canon / "transactions_2025.xlsx").read_bytes() == saved
        _import(conn, "fix.xlsx", close, canon, save=True)
        assert (canon / "transactions_2025.xlsx").read_bytes() != saved
        (canon / "transactions_2025.xlsx").write_bytes(b"not-a-workbook")
        _import(conn, "repair.xlsx", repaired, canon, save=True)

    reloaded = pd.read_excel(canon / "transactions_2025.xlsx")
    assert reloaded["תמורה בשקלים"].tolist() == [9]


def test_rejects_multi_year_transaction_export(db_path, tmp_path: Path) -> None:
    content = excel_bytes(
        [
            tx_row(**{"תאריך": "15/12/2024", "תמורה בשקלים": 10}),
            tx_row(**{"תאריך": "02/01/2025", "תמורה בשקלים": 20}),
        ],
        TX_COLUMNS,
        newest_first=True,
    )
    with get_conn(db_path) as conn, pytest.raises(ValueError, match="one calendar year"):
        _import(conn, "span.xlsx", content, tmp_path, save=True)


def test_portfolio_anchor_and_usd_balance_reimport_keep_one_row(db_path, tmp_path: Path) -> None:
    portfolio = excel_bytes(
        [
            {"תאריך": "31/12/2024", "ערך החשבון": 1000, "נומינלית": 0, "הפקדה/משיכה": 0},
            {"תאריך": "02/01/2025", "ערך החשבון": "1,600.50", "נומינלית": 1.5, "הפקדה/משיכה": 500},
            {"תאריך": "03/01/2025", "ערך החשבון": 1610, "נומינלית": 0.2, "הפקדה/משיכה": 0},
        ],
        PF_COLUMNS,
    )
    updated = excel_bytes(
        [{"תאריך": "02/01/2025", "ערך החשבון": 1700, "נומינלית": 0.4, "הפקדה/משיכה": 500}],
        PF_COLUMNS,
    )
    movements = excel_bytes(
        [
            {
                "תאריך": "02/01/2025",
                "סוג פעולה": "הפקדה",
                "שם נייר": "wire",
                "סימבול": 99028.0,
                "כמות": None,
                "שער מחיר": "-",
                "עמלה פעולה": None,
                "עמלות נלוות": None,
                'תמורה במט"ח': "1,000.00",
                "יתרה במטבע": "1,234.50",
            }
        ],
        UM_COLUMNS,
        newest_first=True,
    )
    corrected = excel_bytes(
        [
            {
                "תאריך": "02/01/2025",
                "סוג פעולה": "הפקדה",
                "שם נייר": "wire",
                "סימבול": "AAPL",
                "כמות": 1,
                "שער מחיר": 4,
                "עמלה פעולה": 0,
                "עמלות נלוות": 0,
                'תמורה במט"ח': 10,
                "יתרה במטבע": 9,
            }
        ],
        UM_COLUMNS,
        newest_first=True,
    )
    with get_conn(db_path) as conn:
        _import(conn, "portfolio_2025.xlsx", portfolio, tmp_path, save=True)
        first_day = conn.execute("SELECT account_value_ils FROM portfolio_timeline WHERE date_iso = '2025-01-02'").fetchone()["account_value_ils"]
        _import(conn, "day.xlsx", updated, tmp_path, save=True)
        points = conn.execute("SELECT date_iso, account_value_ils, is_anchor FROM portfolio_timeline ORDER BY date_iso").fetchall()
        key = conn.execute("SELECT file_key FROM imported_files WHERE file_kind = 'portfolio'").fetchone()["file_key"]
        _import(conn, "usd_2025.xlsx", movements, tmp_path)
        first_usd = conn.execute("SELECT symbol, usd_balance FROM usd_movements").fetchone()
        _import(conn, "usd_2025.xlsx", corrected, tmp_path)
        usd = conn.execute("SELECT symbol, fx_amount, usd_balance, commission FROM usd_movements").fetchall()

    assert first_day == 1600.50
    assert (first_usd["symbol"], first_usd["usd_balance"]) == ("99028", 1234.50)
    assert key == "portfolio_2025"
    assert [(r["date_iso"], r["account_value_ils"], r["is_anchor"]) for r in points] == [
        ("2024-12-31", 1000, 1),
        ("2025-01-02", 1700, 0),
        ("2025-01-03", 1610, 0),
    ]
    assert len(usd) == 1
    assert (usd[0]["symbol"], usd[0]["fx_amount"], usd[0]["usd_balance"], usd[0]["commission"]) == ("AAPL", 10, 9, 0)


def test_rejects_empty_and_unrecognized_workbooks(db_path, tmp_path: Path) -> None:
    with get_conn(db_path) as conn:
        with pytest.raises(ValueError, match="0 rows"):
            _import(conn, "empty.xlsx", excel_bytes([], TX_COLUMNS), tmp_path)
        with pytest.raises(ValueError, match=r"mystery\.xlsx"):
            _import(conn, "mystery.xlsx", excel_bytes([{"foo": 1}], ["foo"]), tmp_path)


def test_sync_skips_locks_bad_files_and_unchanged_hashes(db_path, tmp_path: Path) -> None:
    missing = tmp_path / "absent"
    drop = tmp_path / "drop"
    drop.mkdir()
    (drop / "~$skip.xlsx").write_bytes(excel_bytes([tx_row(**{"תמורה בשקלים": 1})], TX_COLUMNS, newest_first=True))
    (drop / "empty.xlsx").write_bytes(excel_bytes([], TX_COLUMNS))
    (drop / "bad.xlsx").write_bytes(excel_bytes([{"foo": 1}], ["foo"]))
    good = excel_bytes([tx_row(**{"תאריך": "02/01/2025", "תמורה בשקלים": 1000})], TX_COLUMNS, newest_first=True)
    (drop / "good.xlsx").write_bytes(good)

    with get_conn(db_path) as conn:
        assert sync_workspace_excel_files(conn, missing) == {"imported": [], "failed": []}
        first = sync_workspace_excel_files(conn, drop)
        second = sync_workspace_excel_files(conn, drop)
        (drop / "fresh.xlsx").write_bytes(excel_bytes([tx_row(**{"תאריך": "02/01/2025", "תמורה בשקלים": 1500})], TX_COLUMNS, newest_first=True))
        third = sync_workspace_excel_files(conn, drop)
        amounts = [row["ils_amount"] for row in conn.execute("SELECT ils_amount FROM transactions")]

    assert [item["saved_filename"] for item in first["imported"]] == ["transactions_2025.xlsx"]
    assert {s["original_filename"] for s in first["failed"]} == {"empty.xlsx", "bad.xlsx"}
    assert not (drop / "empty.xlsx").exists()
    assert not (drop / "bad.xlsx").exists()
    assert not (drop / "good.xlsx").exists()
    assert (drop / "transactions_2025.xlsx").exists()
    assert second == {"imported": [], "failed": []}
    assert len(third["imported"]) == 1
    assert not (drop / "fresh.xlsx").exists()
    assert amounts == [1500]


def test_failed_write_rolls_back(db_path) -> None:
    with pytest.raises(RuntimeError, match="fail"), get_conn(db_path) as conn:
        update_settings(conn, {"fx_spread_mode": "manual"})
        raise RuntimeError("fail")
    with get_conn(db_path) as conn:
        assert get_settings(conn)["fx_spread_mode"] == "boi"

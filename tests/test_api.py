"""Dashboard routes: empty books, bad uploads, settings, and idempotent sync."""

from pathlib import Path

import requests
from fastapi.testclient import TestClient
from tests.support import PF_COLUMNS, TX_COLUMNS, UM_COLUMNS, excel_bytes, tx_row

from app.main import create_app

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BOI_CSV = "TIME_PERIOD,OBS_VALUE\n2020-01-01,4.0\n2025-01-15,4.0\n2026-12-31,4.0\n"


class _Resp:
    text = BOI_CSV

    def raise_for_status(self) -> None:
        return None


def _online(*_args: object, **_kwargs: object) -> _Resp:
    return _Resp()


def _offline(*_args: object, **_kwargs: object) -> None:
    raise requests.ConnectionError("offline")


def _app(tmp_path: Path, monkeypatch, *, auto_sync: bool = True, online: bool = True) -> tuple[TestClient, Path]:
    monkeypatch.setattr(requests, "get", _online if online else _offline)
    data = tmp_path / "data"
    data.mkdir()
    app = create_app(db_path=tmp_path / "api.db", data_dir=data, auto_sync_on_startup=auto_sync)
    return TestClient(app), data


def _activity() -> bytes:
    rows = [
        tx_row(**{"תאריך": "02/01/2025", "תמורה בשקלים": 1000}),
        tx_row(**{"תאריך": "01/02/2025", "סוג פעולה": "דמי טיפול", "שם נייר": "דמי טיפול", "תמורה בשקלים": -10}),
        tx_row(**{"תאריך": "01/03/2025", "סוג פעולה": "הפקדה", "שם נייר": "מס לשלם", "מס' נייר / סימבול": 9992983, "כמות": 40, "תמורה בשקלים": 0}),
        tx_row(**{"תאריך": "01/04/2025", "סוג פעולה": "הטבה", "שם נייר": "Apple", "מס' נייר / סימבול": "AAPL", "כמות": 1, "מטבע": "$"}),
    ]
    return excel_bytes(rows, TX_COLUMNS, newest_first=True)


def test_empty_dashboard_does_not_touch_the_network(tmp_path: Path, monkeypatch) -> None:
    def _explode(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("empty book must not fetch rates")

    client, _data = _app(tmp_path, monkeypatch)
    monkeypatch.setattr(requests, "get", _explode)
    with client:
        dashboard = client.get("/api/dashboard").json()
        ledger = client.get("/api/transactions").json()

    assert dashboard["performance"]["valuation_mode"] == "empty"
    assert dashboard["performance"]["profit_ils"] == 0
    assert dashboard["timeline"] == []
    assert dashboard["fx_source"] == "local_ibi_files"
    assert ledger == {"count": 0, "hidden_memo_count": 0, "transactions": []}


def test_upload_scopes_years_and_a_bad_file_rolls_the_batch_back(tmp_path: Path, monkeypatch) -> None:
    client, _data = _app(tmp_path, monkeypatch)
    good = excel_bytes([tx_row(**{"תמורה בשקלים": 500})], TX_COLUMNS, newest_first=True)
    bad = excel_bytes([{"foo": 1}], ["foo"])
    with client:
        rejected = client.post("/api/upload", files=[("files", ("notes.txt", b"hi", "text/plain"))])
        empty = client.post("/api/upload", files=[("files", ("empty.xlsx", excel_bytes([], TX_COLUMNS), MIME))])
        mixed = client.post(
            "/api/upload",
            files=[
                ("files", ("ok.xlsx", good, MIME)),
                ("files", ("bad.xlsx", bad, MIME)),
            ],
        )
        rejected_body = rejected.json()
        empty_body = empty.json()
        mixed_body = mixed.json()
        assert rejected.status_code == 200
        assert rejected_body["failed"][0]["original_filename"] == "notes.txt"
        assert empty.status_code == 200
        assert empty_body["failed"][0]["original_filename"] == "empty.xlsx"
        assert mixed.status_code == 200
        assert len(mixed_body["imported"]) == 1
        assert mixed_body["failed"][0]["original_filename"] == "bad.xlsx"
        assert client.get("/api/dashboard").json()["transfers"]["net_transfers_ils"] == 500

        uploaded = client.post("/api/upload", files=[("files", ("activity.xlsx", _activity(), MIME))])
        tx_2026 = excel_bytes([tx_row(**{"תאריך": "05/01/2026", "תמורה בשקלים": 40})], TX_COLUMNS, newest_first=True)
        uploaded_2026 = client.post("/api/upload", files=[("files", ("activity_2026.xlsx", tx_2026, MIME))])
        assert uploaded.status_code == 200
        assert uploaded_2026.status_code == 200
        again = client.post("/api/upload", files=[("files", ("activity.xlsx", _activity(), MIME))])
        assert again.status_code == 200

        entire = client.get("/api/dashboard").json()
        y2025 = client.get("/api/dashboard?year=2025").json()
        y2026 = client.get("/api/dashboard?year=2026").json()
        visible = client.get("/api/transactions").json()
        with_memos = client.get("/api/transactions?include_memos=true").json()
        deposits = client.get("/api/transactions?category=DEPOSIT").json()
        older = client.get("/api/transactions?year=2025").json()
        newer = client.get("/api/transactions?year=2026").json()

    assert entire["transfers"]["net_transfers_ils"] == 1040
    assert entire["positions"]["ils_cash"] == 1030
    assert entire["broker_drag"]["handling_fees"]["total_ils"] == 10
    assert y2025["transfers"]["net_transfers_ils"] == 1000
    assert y2025["positions"]["ils_cash"] == 990
    assert y2025["broker_drag"]["handling_fees"]["total_ils"] == 10
    assert y2026["transfers"]["net_transfers_ils"] == 40
    assert y2026["broker_drag"]["handling_fees"]["total_ils"] == 0
    assert visible["count"] == 4
    assert visible["hidden_memo_count"] == 1
    assert any(row["category"] == "STOCK_SPLIT" for row in visible["transactions"])
    assert all(row["category"] != "TAX_MEMO" for row in visible["transactions"])
    assert with_memos["count"] == 5
    assert deposits["count"] == 2
    assert older["hidden_memo_count"] == 1
    assert newer == {"count": 1, "hidden_memo_count": 0, "transactions": newer["transactions"]}
    assert len(newer["transactions"]) == 1


def test_manual_agorot_changes_the_spread_and_rejects_bad_values(tmp_path: Path, monkeypatch) -> None:
    client, _data = _app(tmp_path, monkeypatch)
    conversion = excel_bytes(
        [
            tx_row(
                **{
                    "תאריך": "15/01/2025",
                    "סוג פעולה": "קניה שח",
                    "שם נייר": "B USD/ILS",
                    "מס' נייר / סימבול": 99028,
                    "כמות": 100,
                    'תמורה במט"ח': 0,
                    "תמורה בשקלים": -400,
                }
            )
        ],
        TX_COLUMNS,
        newest_first=True,
    )
    with client:
        assert client.put("/api/settings", json={"fx_spread_mode": "nope"}).status_code == 400
        assert client.put("/api/settings", json={"fx_manual_agorot": -1}).status_code == 400
        assert client.put("/api/settings", json={"fx_manual_agorot": 50.01}).status_code == 400
        assert client.post("/api/upload", files=[("files", ("fx.xlsx", conversion, MIME))]).status_code == 200
        assert client.get("/api/dashboard").json()["broker_drag"]["fx_spread"]["active_ils"] == 0

        saved = client.put("/api/settings", json={"fx_spread_mode": "manual", "fx_manual_agorot": 10})
        manual = client.get("/api/dashboard").json()
        assert client.put("/api/settings", json={"fx_manual_agorot": 0}).status_code == 200
        zero = client.get("/api/dashboard").json()
        assert client.put("/api/settings", json={"fx_manual_agorot": 50}).status_code == 200
        restored = client.put("/api/settings", json={"fx_spread_mode": "boi"})
        boi = client.get("/api/dashboard").json()

    assert saved.status_code == 200
    assert float(saved.json()["settings"]["fx_manual_agorot"]) == 10
    assert manual["settings"]["fx_spread_mode"] == "manual"
    assert manual["broker_drag"]["fx_spread"]["active_ils"] == 10
    assert manual["broker_drag"]["fx_spread"]["boi_estimated_ils"] == 0
    assert manual["broker_drag"]["fx_spread"]["ils_volume"] == 400
    assert zero["broker_drag"]["fx_spread"]["active_ils"] == 0
    assert restored.status_code == 200
    assert boi["settings"]["fx_spread_mode"] == "boi"
    assert boi["broker_drag"]["fx_spread"]["active_ils"] == 0


def test_resync_imports_a_waiting_file_once(tmp_path: Path, monkeypatch) -> None:
    client, data = _app(tmp_path, monkeypatch, auto_sync=False)
    content = excel_bytes([tx_row(**{"תאריך": "02/01/2025", "תמורה בשקלים": 1000})], TX_COLUMNS, newest_first=True)
    (data / "transactions_2025.xlsx").write_bytes(content)
    with client:
        assert client.get("/api/dashboard").json()["transfers"]["net_transfers_ils"] == 0
        first = client.post("/api/resync").json()
        assert len(first["synced"]) == 1
        assert client.get("/api/dashboard").json()["transfers"]["net_transfers_ils"] == 1000
        assert client.post("/api/resync").json()["synced"] == []
        assert client.get("/api/transactions").json()["count"] == 1


def test_boi_sync_failure_keeps_the_current_mode(tmp_path: Path, monkeypatch) -> None:
    client, _data = _app(tmp_path, monkeypatch, online=False)
    deposit = excel_bytes([tx_row(**{"תמורה בשקלים": 100})], TX_COLUMNS, newest_first=True)
    with client:
        uploaded = client.post("/api/upload", files=[("files", ("t.xlsx", deposit, MIME))])
        assert uploaded.json()["fx_sync"]["status"] == "local_failover"
        assert client.put("/api/settings", json={"fx_spread_mode": "manual"}).status_code == 200
        failed = client.post("/api/sync-boi")
        assert failed.status_code == 502
        assert client.get("/api/dashboard").json()["settings"]["fx_spread_mode"] == "manual"

        monkeypatch.setattr(requests, "get", _online)
        synced = client.post("/api/sync-boi")
        dashboard = client.get("/api/dashboard").json()

    assert synced.status_code == 200
    assert dashboard["settings"]["fx_spread_mode"] == "boi"
    assert dashboard["fx_source"] == "boi"


def test_multi_year_mtm_waterfall_and_idempotent_tax_settlement(tmp_path: Path, monkeypatch) -> None:
    """Verify MTM profit waterfall reconciles across all scopes and updated yearly exports settle accrued tax."""
    client, _data = _app(tmp_path, monkeypatch)
    tx_2025 = excel_bytes(
        [
            tx_row(**{"תאריך": "02/01/2025", "תמורה בשקלים": 4000, "יתרה שקלית": 4000}),
            tx_row(**{"תאריך": "03/01/2025", "סוג פעולה": "קניה שח", "שם נייר": "B USD/ILS", "מס' נייר / סימבול": 99028, "כמות": 500, "תמורה בשקלים": -2000, "יתרה שקלית": 2000}),
            tx_row(
                **{"תאריך": "04/01/2025", "סוג פעולה": "קניה חול מטח", "שם נייר": "Apple", "מס' נייר / סימבול": "AAPL", "כמות": 4, "שער ביצוע": 100, "מטבע": "$", 'תמורה במט"ח': -405, "עמלת פעולה": 5}
            ),
            tx_row(**{"תאריך": "05/01/2025", "סוג פעולה": "שונות מזומן בשח", "שם נייר": "מבצע חבר מביא חבר", "תמורה בשקלים": 300, "יתרה שקלית": 2300}),
        ],
        TX_COLUMNS,
        newest_first=True,
    )
    tx_2026_rows = [
        tx_row(**{"תאריך": "10/01/2026", "סוג פעולה": "מכירה חול מטח", "שם נייר": "Apple", "מס' נייר / סימבול": "AAPL", "כמות": 4, "שער ביצוע": 150, "מטבע": "$", 'תמורה במט"ח': 595, "עמלת פעולה": 5}),
        tx_row(**{"תאריך": "11/01/2026", "סוג פעולה": "הפקדה", "שם נייר": "מס לשלם", "מס' נייר / סימבול": 9992983, "כמות": 100}),
    ]
    tx_2026 = excel_bytes(tx_2026_rows, TX_COLUMNS, newest_first=True)
    um_2026 = excel_bytes(
        [
            {
                "תאריך": "10/01/2026",
                "סוג פעולה": "מכירה חול מטח",
                "שם נייר": "Apple",
                "סימבול": "AAPL",
                "כמות": 4,
                "שער מחיר": 150,
                "עמלה פעולה": 5,
                "עמלות נלוות": 0,
                'תמורה במט"ח': 595,
                "יתרה במטבע": 690.0,
            }
        ],
        UM_COLUMNS,
        newest_first=True,
    )
    pf_2025 = excel_bytes(
        [
            {"תאריך": "02/01/2025", "ערך החשבון": 4000, "נומינלית": 0.0, "הפקדה/משיכה": 4000},
            {"תאריך": "31/12/2025", "ערך החשבון": 4500, "נומינלית": 12.5, "הפקדה/משיכה": 0},
        ],
        PF_COLUMNS,
    )
    pf_2026 = excel_bytes(
        [
            {"תאריך": "31/12/2025", "ערך החשבון": 4500, "נומינלית": 0.0, "הפקדה/משיכה": 0},
            {"תאריך": "10/01/2026", "ערך החשבון": 5200, "נומינלית": 15.56, "הפקדה/משיכה": 0},
        ],
        PF_COLUMNS,
    )

    with client:
        upload_resp = client.post(
            "/api/upload",
            files=[
                ("files", ("t25.xlsx", tx_2025, MIME)),
                ("files", ("t26.xlsx", tx_2026, MIME)),
                ("files", ("u26.xlsx", um_2026, MIME)),
                ("files", ("p25.xlsx", pf_2025, MIME)),
                ("files", ("p26.xlsx", pf_2026, MIME)),
            ],
        )
        assert upload_resp.status_code == 200
        assert upload_resp.json()["failed"] == []

        for yr_param in ("", "?year=2025", "?year=2026"):
            d = client.get(f"/api/dashboard{yr_param}").json()
            pa = d["profit_attribution"]
            waterfall = round(
                pa["realized_gains"]["ils"]
                + pa["unrealized_gains"]["ils"]
                + pa["dividends_gross"]["ils"]
                + pa["account_credits"]["ils"]
                + pa["fx_currency_impact"]["ils"]
                + pa["broker_and_tax_drag"]["ils"],
                2,
            )
            assert abs(waterfall - d["performance"]["profit_ils"]) <= 0.02

        d_all = client.get("/api/dashboard").json()
        assert d_all["positions"]["usd_cash"] == 690.0
        assert d_all["positions"]["usd_cash_source"] == "usd_movements"
        assert d_all["profit_attribution"]["account_credits"]["promo_bonus_ils"] == 300.0
        assert d_all["closed_deals"]["summary"]["deal_count"] == 1
        assert "daily_return_usd_pct" in d_all["timeline"][-1] and "transfer_usd" in d_all["timeline"][-1]
        assert d_all["broker_drag"]["capital_gains_tax"]["pending_unpaid_ils"] == 100.0

        settled_row = tx_row(
            **{"תאריך": "31/01/2026", "סוג פעולה": "קניה שח", "שם נייר": "מס ששולם", "מס' נייר / סימבול": 9993983, "כמות": 100, "שער ביצוע": 100, "תמורה בשקלים": -100, "יתרה שקלית": 2200}
        )
        tx_2026_updated = excel_bytes([*tx_2026_rows, settled_row], TX_COLUMNS, newest_first=True)
        reupload = client.post("/api/upload", files=[("files", ("transactions_2026.xlsx", tx_2026_updated, MIME))])
        assert reupload.status_code == 200
        cgt = client.get("/api/dashboard").json()["broker_drag"]["capital_gains_tax"]
        assert cgt["settled_net_ils"] == 100.0
        assert cgt["pending_unpaid_ils"] == 0.0
        assert cgt["combined_ils"] == 100.0

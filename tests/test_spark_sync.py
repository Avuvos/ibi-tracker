"""Tests for optional IBI SPARK sync (client, row mapping, year planning, financial parity)."""

from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
import requests
from fastapi.testclient import TestClient

from app.analytics import compute_dashboard
from app.db import get_conn, init_db
from app.imports.config import IbiExportKind
from app.imports.workbook import export_year
from app.main import create_app
from app.spark_sync.client import SparkError, SparkSession, decode_payload, login_ibi
from app.spark_sync.rows import PF_COLS, TX_COLS, portfolio_rows, transactions_rows, usd_movements_rows, write_xlsx
from app.spark_sync.sync import sync_spark_to_workspace


def test_spark_sync_missing_creds_returns_503(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("SPARK_USERNAME", raising=False)
    monkeypatch.delenv("SPARK_PASSWORD", raising=False)
    app = create_app(db_path=tmp_path / "t.db", data_dir=tmp_path / "data", auto_sync_on_startup=False)
    with patch("app.main.load_dotenv"), TestClient(app) as client:
        resp = client.post("/api/spark/sync")
    assert resp.status_code == 503
    assert "SPARK_USERNAME" in resp.json()["detail"]


def test_export_year_portfolio_picks_latest_year_on_tie() -> None:
    df = pd.DataFrame([{"תאריך": "31/12/2025"}, {"תאריך": "10/01/2026"}])
    year, min_d, max_d = export_year(df, IbiExportKind.PORTFOLIO)
    assert year == 2026
    assert (min_d, max_d) == ("2025-12-31", "2026-01-10")


def test_decode_and_row_mappers_and_non_list_rejection() -> None:
    maps = {
        "Tx": {
            "a": "z1",
            "b": "ANS_VL_DAT",
            "c": "ANS_OP_NAME_LONG",
            "d": "ANS_BNO_NAME",
            "e": "BnoOrSymbol",
            "f": "ANS_NV",
            "g": "m2",
            "h": "k2",
            "i": "ANS_COM",
            "j": "ANS_FRGN_COM",
            "k": "ANS_VAL_FRGN",
            "l": "ANS_VAL_NIS",
            "m": "ANS_ITRA",
            "n": "ANS_TAX_PROF",
        },
    }
    raw = [
        {"_t": "Tx", "a": 1, "b": "2025-01-02T00:00:00", "c": "הפקדה/משיכה", "d": "מזומן", "e": "900", "f": 0, "g": "-", "h": "₪", "i": 0, "j": 0, "k": 0, "l": 10000, "m": 10000, "n": 0},
    ]
    decoded = decode_payload(raw, maps)
    assert isinstance(decoded, list)

    tx = transactions_rows(decoded)
    assert len(tx) == 1
    assert tx[0]["תאריך"] == "02/01/2025"
    assert tx[0]["תמורה בשקלים"] == 10000.0
    assert tx[0]["מטבע"] == "₪ "

    um = usd_movements_rows(
        [
            {
                "Numerator": 1,
                "ANS_VL_DAT": "2025-01-03T00:00:00",
                "ANS_OP_NAME": "העברה",
                "ANS_BNO_NAME": "דולר",
                "ANS_SYMBOL_BN": "",
                "ANS_NV": 100,
                "ANS_PRC": 1.0,
                "ANS_LNK_FACTOR": 0,
                "ANS_FRGN_COM": 0,
                "ANS_MTCH_VAL": 100,
                "ANS_ITRA": 100,
            }
        ]
    )
    assert um[0]["סימבול"] is None
    assert um[0]['תמורה במט"ח'] == 100.0

    pf = portfolio_rows([{"Date": "2025-01-02T00:00:00", "Value": 10000, "NominalYield": 0.0, "Deposite": 10000}])
    assert pf[0]["ערך החשבון"] == 10000.0

    fake_spark = SparkSession(session=requests.Session(), token="tok", maps={}, account_key="acc1")
    with patch.object(SparkSession, "get_json", return_value={"error": "bad"}), pytest.raises(SparkError, match="non-list"):
        fake_spark.fetch_rows("Account/GetNewAccountTransactions")


def test_login_ibi_auto_installs_chromium_when_missing() -> None:
    with (
        patch(
            "app.spark_sync.client._launch_and_login",
            side_effect=[RuntimeError("Executable doesn't exist at /tmp/chromium"), "tok"],
        ),
        patch("app.spark_sync.client.subprocess.run") as run,
    ):
        assert login_ibi("u", "p") == "tok"
    run.assert_called_once()


def test_login_ibi_maps_linux_shared_library_errors() -> None:
    with patch("app.spark_sync.client._launch_and_login", side_effect=RuntimeError("libnspr4.so: cannot open shared object file")), pytest.raises(SparkError, match="install-deps") as raised:
        login_ibi("u", "p")
    assert raised.value.status_code == 503


def test_sync_skips_complete_past_years_and_refreshes_incomplete(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SPARK_USERNAME", "user@example.com")
    monkeypatch.setenv("SPARK_PASSWORD", "pw")

    db_path = tmp_path / "t.db"
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    init_db(db_path)

    cur = date.today().year
    for complete_year in (cur - 3, cur - 2):
        write_xlsx(data_dir / f"transactions_{complete_year}.xlsx", [{"תאריך": f"02/01/{complete_year}"}], TX_COLS)
        write_xlsx(data_dir / f"portfolio_{complete_year}.xlsx", [{"תאריך": f"31/12/{complete_year}"}], PF_COLS)
    # Dec 28 must not be marked complete (Dec 30 trades could still be missing after rollover).
    write_xlsx(data_dir / f"transactions_{cur - 1}.xlsx", [{"תאריך": f"28/12/{cur - 1}"}], TX_COLS)
    write_xlsx(data_dir / f"portfolio_{cur - 1}.xlsx", [{"תאריך": f"28/12/{cur - 1}"}], PF_COLS)

    fetched_years: list[int] = []

    def fake_fetch(path: str, **params):
        if path == "Account/GetNewAccountTransactions":
            yr = int(str(params["startDate"])[:4])
            fetched_years.append(yr)
            return [
                {
                    "z1": 1,
                    "ANS_VL_DAT": f"{yr}-01-02T00:00:00",
                    "ANS_OP_NAME_LONG": "העברה מזומן בשח",
                    "ANS_BNO_NAME": "מזומן",
                    "BnoOrSymbol": "900",
                    "ANS_NV": 0,
                    "m2": "-",
                    "k2": "₪",
                    "ANS_COM": 0,
                    "ANS_FRGN_COM": 0,
                    "ANS_VAL_FRGN": 0,
                    "ANS_VAL_NIS": 5000,
                    "ANS_ITRA": 5000,
                    "ANS_TAX_PROF": 0,
                }
            ]
        if path == "Account/GetAccountDailyYields":
            yr = int(params["year"])
            return [{"Date": f"{yr}-01-02T00:00:00", "Value": 5000, "NominalYield": 0.0, "Deposite": 5000}]
        return []

    fake_spark = SparkSession(session=requests.Session(), token="tok", maps={}, account_key="acc1")
    with (
        patch("app.spark_sync.sync.SparkSession.connect", return_value=fake_spark),
        patch.object(SparkSession, "fetch_rows", side_effect=fake_fetch),
        patch("app.spark_sync.sync.sync_workspace_excel_files", return_value={"imported": [], "failed": []}),
        patch("app.spark_sync.sync.ensure_fx_rates", return_value={"status": "ok"}),
        get_conn(db_path) as conn,
    ):
        res = sync_spark_to_workspace(conn, data_dir)

    assert fetched_years == [cur - 1, cur]
    assert res["years_synced"] == [cur - 1, cur]
    assert res["years_skipped"] == [cur - 3, cur - 2]


def test_interrupted_backfill_leaves_disk_clean_and_recovers(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SPARK_USERNAME", "user@example.com")
    monkeypatch.setenv("SPARK_PASSWORD", "pw")

    db_path = tmp_path / "t.db"
    data_dir = tmp_path / "data"
    init_db(db_path)

    cur = date.today().year
    fail_on_past = True

    def fake_fetch(path: str, **params):
        if path == "Account/GetNewAccountTransactions":
            yr = int(str(params["startDate"])[:4])
            if yr < cur and fail_on_past:
                raise requests.Timeout("simulated network drop")
            if yr < cur - 1:
                return []
            return [
                {
                    "z1": 1,
                    "ANS_VL_DAT": f"{yr}-01-05T00:00:00",
                    "ANS_OP_NAME_LONG": "העברה מזומן בשח",
                    "ANS_BNO_NAME": "מזומן",
                    "BnoOrSymbol": "900",
                    "ANS_NV": 0,
                    "m2": "-",
                    "k2": "₪",
                    "ANS_COM": 0,
                    "ANS_FRGN_COM": 0,
                    "ANS_VAL_FRGN": 0,
                    "ANS_VAL_NIS": 1000,
                    "ANS_ITRA": 1000,
                    "ANS_TAX_PROF": 0,
                }
            ]
        if path == "Account/GetAccountDailyYields":
            yr = int(params["year"])
            return [] if yr < cur - 1 else [{"Date": f"{yr}-01-05T00:00:00", "Value": 1000, "NominalYield": 0.0, "Deposite": 1000}]
        return []

    fake_spark = SparkSession(session=requests.Session(), token="tok", maps={}, account_key="acc1")
    with (
        patch("app.spark_sync.sync.SparkSession.connect", return_value=fake_spark),
        patch.object(SparkSession, "fetch_rows", side_effect=fake_fetch),
        patch("app.spark_sync.sync.ensure_fx_rates", return_value={"status": "ok"}),
        get_conn(db_path) as conn,
    ):
        with pytest.raises(requests.Timeout):
            sync_spark_to_workspace(conn, data_dir)
        assert not (data_dir / f"transactions_{cur}.xlsx").exists()

        fail_on_past = False
        res = sync_spark_to_workspace(conn, data_dir)
        assert res["years_synced"] == [cur - 1, cur]


def test_spark_financial_parity_and_idempotent_resync(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SPARK_USERNAME", "user@example.com")
    monkeypatch.setenv("SPARK_PASSWORD", "pw")

    db_path = tmp_path / "t.db"
    data_dir = tmp_path / "data"
    init_db(db_path)

    cur = date.today().year
    # Covers deposit, single-leg FX (99028), US buy+sell with commissions, TASE agorot buy, tax memo + cash tax.
    ils_rows = [
        {
            "z1": 1,
            "ANS_VL_DAT": f"{cur}-01-02T00:00:00",
            "ANS_OP_NAME_LONG": "העברה מזומן בשח",
            "ANS_BNO_NAME": "מזומן",
            "BnoOrSymbol": "900",
            "ANS_NV": 0,
            "m2": "-",
            "k2": "₪",
            "ANS_COM": 0,
            "ANS_FRGN_COM": 0,
            "ANS_VAL_FRGN": 0,
            "ANS_VAL_NIS": 20000,
            "ANS_ITRA": 20000,
            "ANS_TAX_PROF": 0,
        },
        {
            "z1": 2,
            "ANS_VL_DAT": f"{cur}-01-03T00:00:00",
            "ANS_OP_NAME_LONG": "קניה שח",
            "ANS_BNO_NAME": "B USD/ILS",
            "BnoOrSymbol": "99028",
            "ANS_NV": 1000,
            "m2": "360",
            "k2": "₪",
            "ANS_COM": 0,
            "ANS_FRGN_COM": 0,
            "ANS_VAL_FRGN": 0,
            "ANS_VAL_NIS": -3600,
            "ANS_ITRA": 16400,
            "ANS_TAX_PROF": 0,
        },
        {
            "z1": 3,
            "ANS_VL_DAT": f"{cur}-01-04T00:00:00",
            "ANS_OP_NAME_LONG": "קניה חול מטח",
            "ANS_BNO_NAME": "Apple",
            "BnoOrSymbol": "AAPL",
            "ANS_NV": 5,
            "m2": "100",
            "k2": "$",
            "ANS_COM": 7.5,
            "ANS_FRGN_COM": 0,
            "ANS_VAL_FRGN": -507.5,
            "ANS_VAL_NIS": 0,
            "ANS_ITRA": 16400,
            "ANS_TAX_PROF": 0,
        },
        {
            "z1": 4,
            "ANS_VL_DAT": f"{cur}-01-05T00:00:00",
            "ANS_OP_NAME_LONG": "מכירה חול מטח",
            "ANS_BNO_NAME": "Apple",
            "BnoOrSymbol": "AAPL",
            "ANS_NV": 5,
            "m2": "120",
            "k2": "$",
            "ANS_COM": 7.5,
            "ANS_FRGN_COM": 0,
            "ANS_VAL_FRGN": 592.5,
            "ANS_VAL_NIS": 0,
            "ANS_ITRA": 16400,
            "ANS_TAX_PROF": 0,
        },
        {
            "z1": 5,
            "ANS_VL_DAT": f"{cur}-01-06T00:00:00",
            "ANS_OP_NAME_LONG": "קניה רצף",
            "ANS_BNO_NAME": "טבע",
            "BnoOrSymbol": "629014",
            "ANS_NV": 10,
            "m2": "5000",
            "k2": "₪",
            "ANS_COM": 5.0,
            "ANS_FRGN_COM": 0,
            "ANS_VAL_FRGN": 0,
            "ANS_VAL_NIS": -505,
            "ANS_ITRA": 15895,
            "ANS_TAX_PROF": 0,
        },
        {
            "z1": 6,
            "ANS_VL_DAT": f"{cur}-01-07T00:00:00",
            "ANS_OP_NAME_LONG": "הפקדה",
            "ANS_BNO_NAME": "מס לשלם",
            "BnoOrSymbol": "9992983",
            "ANS_NV": 80,
            "m2": "-",
            "k2": "₪",
            "ANS_COM": 0,
            "ANS_FRGN_COM": 0,
            "ANS_VAL_FRGN": 0,
            "ANS_VAL_NIS": 0,
            "ANS_ITRA": 15895,
            "ANS_TAX_PROF": 0,
        },
        {
            "z1": 7,
            "ANS_VL_DAT": f"{cur}-01-08T00:00:00",
            "ANS_OP_NAME_LONG": "קניה שח",
            "ANS_BNO_NAME": "מס ששולם",
            "BnoOrSymbol": "9993983",
            "ANS_NV": 80,
            "m2": "-",
            "k2": "₪",
            "ANS_COM": 0,
            "ANS_FRGN_COM": 0,
            "ANS_VAL_FRGN": 0,
            "ANS_VAL_NIS": -80,
            "ANS_ITRA": 15815,
            "ANS_TAX_PROF": 0,
        },
    ]
    usd_rows = [
        {
            "Numerator": 1,
            "ANS_VL_DAT": f"{cur}-01-05T00:00:00",
            "ANS_OP_NAME": "מכירה חול מטח",
            "ANS_BNO_NAME": "Apple",
            "ANS_SYMBOL_BN": "AAPL",
            "ANS_NV": 5,
            "ANS_PRC": 120.0,
            "ANS_LNK_FACTOR": 7.5,
            "ANS_FRGN_COM": 0,
            "ANS_MTCH_VAL": 592.5,
            "ANS_ITRA": 1085.0,
        },
    ]
    pf_rows = [
        {"Date": f"{cur}-01-02T00:00:00", "Value": 20000, "NominalYield": 0.0, "Deposite": 20000},
        {"Date": f"{cur}-01-08T00:00:00", "Value": 20220, "NominalYield": 1.1, "Deposite": 0},
    ]

    def fake_fetch(path: str, **params):
        yr = int(params["year"]) if "year" in params else int(str(params["startDate"])[:4])
        if yr != cur:
            return []
        if path == "Account/GetNewAccountTransactions":
            return ils_rows
        if path == "Account/GetNewAccountDollarTransactions":
            return usd_rows
        return pf_rows

    fake_spark = SparkSession(session=requests.Session(), token="tok", maps={}, account_key="acc1")
    with (
        patch("app.spark_sync.sync.SparkSession.connect", return_value=fake_spark),
        patch.object(SparkSession, "fetch_rows", side_effect=fake_fetch),
        patch("app.spark_sync.sync.ensure_fx_rates", return_value={"status": "local_failover"}),
        get_conn(db_path) as conn,
    ):
        sync_spark_to_workspace(conn, data_dir)
        first = compute_dashboard(conn)
        fx_delta = conn.execute("SELECT usd_cash_delta FROM transactions WHERE symbol = '99028'").fetchone()[0]
        sync_spark_to_workspace(conn, data_dir)
        second = compute_dashboard(conn)

    assert fx_delta == pytest.approx(1000.0)
    assert first["transfers"]["net_transfers_ils"] == 20000.0
    assert first["positions"]["ils_cash"] == pytest.approx(15815.0)
    assert first["positions"]["usd_cash"] == pytest.approx(1085.0)
    assert first["positions"]["usd_cash_source"] == "usd_movements"
    assert first["positions"]["open_positions"][0]["ticker"] == "629014"
    assert first["positions"]["open_positions"][0]["avg_cost"] == pytest.approx(50.5)
    assert first["positions"]["open_positions"][0]["last_trade_price"] == pytest.approx(50.0)
    assert first["positions"]["closed_positions"][0]["realized_pnl"] == pytest.approx(85.0)
    assert first["broker_drag"]["capital_gains_tax"]["settled_net_ils"] == pytest.approx(80.0)
    assert first["broker_drag"]["capital_gains_tax"]["accrued_payable_ils"] == pytest.approx(80.0)
    assert first["broker_drag"]["commissions"]["usd_native"] == pytest.approx(15.0)
    assert first["broker_drag"]["commissions"]["ils_native"] == pytest.approx(5.0)
    for key in ("transfers", "performance", "profit_attribution", "broker_drag", "positions", "closed_deals"):
        assert first[key] == second[key]

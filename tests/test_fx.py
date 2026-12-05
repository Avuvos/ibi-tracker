"""Bank of Israel cache, implied IBI rates, and as-of lookup."""

from datetime import date, timedelta

import requests
from tests.support import insert_tx

from app.db import get_conn, get_settings, update_settings
from app.fx import FxLookup, ensure_fx_rates, seed_local_fx_rates


class _Resp:
    def __init__(self, text: str) -> None:
        self.text = text

    def raise_for_status(self) -> None:
        return None


def test_lookup_uses_the_latest_rate_on_or_before_the_date() -> None:
    """A date before the first print still gets that print, not the 3.35 placeholder."""
    fx = FxLookup([("2025-01-10", 3.5), ("2025-01-20", 3.8)], has_boi=True)
    assert fx.get("2020-01-01") == 3.5
    assert fx.get("2025-01-10") == 3.5
    assert fx.get("2025-01-15") == 3.5
    assert fx.get("2025-01-25") == 3.8
    assert FxLookup([]).get("2025-01-01") == 3.35
    assert FxLookup([]).get("2025-01-01", default=1.5) == 1.5


def test_empty_ledger_does_not_call_the_bank(db_path, monkeypatch) -> None:
    def _explode(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("empty ledger must not fetch rates")

    monkeypatch.setattr(requests, "get", _explode)
    with get_conn(db_path) as conn:
        assert ensure_fx_rates(conn) == {"status": "empty", "fetched": 0, "total_cached": 0}


def test_failed_fetch_does_not_mark_the_range_covered(db_path, monkeypatch) -> None:
    """An outage must leave the window open so the next sync tries the same days again."""
    calls: list[str] = []

    def _fail(url: str, *_args: object, **_kwargs: object) -> None:
        calls.append(url)
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "get", _fail)
    with get_conn(db_path) as conn:
        insert_tx(conn, date_iso="2025-06-15", year=2025)
        failed = ensure_fx_rates(conn)
        assert failed["status"] == "local_failover"
        assert "boi_covered_from" not in get_settings(conn)

        monkeypatch.setattr(requests, "get", lambda url, *_a, **_k: calls.append(url) or _Resp("TIME_PERIOD,OBS_VALUE\n2025-06-05,4.0\n"))
        synced = ensure_fx_rates(conn)
        assert synced["status"] == "boi_synced"
        assert FxLookup.from_conn(conn).has_boi is True
        assert len(calls) == 2


def test_cache_skips_covered_days_and_backfills_only_the_gap(db_path, monkeypatch) -> None:
    """Days already stored are not requested again. A later earlier bound fetches only the missing prefix."""
    calls: list[str] = []

    def _ok(url: str, *_args: object, **_kwargs: object) -> _Resp:
        calls.append(url)
        return _Resp("TIME_PERIOD,OBS_VALUE\n")

    monkeypatch.setattr(requests, "get", _ok)
    with get_conn(db_path) as conn:
        insert_tx(conn, date_iso="2025-06-15", year=2025)
        first = ensure_fx_rates(conn)
        assert first["status"] == "boi_synced"
        assert first["fetched"] == 0
        assert get_settings(conn)["boi_covered_from"] == "2025-06-05"
        assert get_settings(conn)["boi_covered_to"] == "2025-06-15"

        second = ensure_fx_rates(conn)
        assert second["status"] == "boi_cache_hit"
        assert len(calls) == 1

        forced = ensure_fx_rates(conn, force_refresh=True)
        assert forced["status"] == "boi_synced"
        assert len(calls) == 2

        update_settings(conn, {"boi_covered_from": "2025-06-15", "boi_covered_to": "2025-06-15"})
        ensure_fx_rates(conn)
        gap_start = (date(2025, 6, 15) - timedelta(days=10)).isoformat()
        assert f"startperiod={gap_start}" in calls[-1]
        assert "endperiod=2025-06-14" in calls[-1]
        assert "endperiod=2025-06-15" not in calls[-1]


def test_boi_csv_ignores_blank_and_non_numeric_observations(db_path, monkeypatch) -> None:
    csv_text = "TIME_PERIOD,OBS_VALUE\n,3.5\n2025-01-01,\n2025-01-02,nope\n2025-01-03,3.7\n"
    monkeypatch.setattr(requests, "get", lambda *_a, **_k: _Resp(csv_text))
    with get_conn(db_path) as conn:
        insert_tx(conn, date_iso="2025-01-03", year=2025)
        result = ensure_fx_rates(conn)
        stored = conn.execute("SELECT date_iso, usd_ils, source FROM fx_rates").fetchall()
    assert result["fetched"] == 1
    assert [(r["date_iso"], r["usd_ils"], r["source"]) for r in stored] == [("2025-01-03", 3.7, "boi")]


def test_implied_rates_skip_out_of_band_prints_and_never_replace_boi(db_path) -> None:
    """A dividend print on the same day wins over the conversion mid, and a BoI print is left alone."""
    with get_conn(db_path) as conn:
        insert_tx(
            conn,
            date_iso="2025-01-10",
            category="FX_CONVERSION",
            sub_category="BUY_USD",
            quantity=100,
            ils_amount=-400,
        )
        insert_tx(
            conn,
            date_iso="2025-01-10",
            category="DIVIDEND",
            sub_category="US_DIVIDEND",
            currency="USD",
            execution_price=4.25,
            chrono_order=1,
        )
        insert_tx(
            conn,
            date_iso="2025-01-11",
            category="FX_CONVERSION",
            sub_category="BUY_USD",
            quantity=100,
            ils_amount=-100,
        )
        insert_tx(
            conn,
            date_iso="2025-01-12",
            category="FX_CONVERSION",
            sub_category="SELL_USD",
            quantity=100,
            ils_amount=450,
        )
        insert_tx(
            conn,
            date_iso="2025-02-01",
            category="DIVIDEND",
            sub_category="US_DIVIDEND",
            currency="USD",
            execution_price=9,
        )
        insert_tx(
            conn,
            date_iso="2025-03-01",
            category="DEPOSIT",
            sub_category="USD_WIRE_DEPOSIT",
            currency="USD",
            execution_price=3.6,
            fx_amount=100,
        )
        seed_local_fx_rates(conn)
        rates = {r["date_iso"]: (r["usd_ils"], r["source"]) for r in conn.execute("SELECT * FROM fx_rates")}
        assert rates["2025-01-10"] == (4.25, "ibi_ref")
        assert "2025-01-11" not in rates
        assert rates["2025-01-12"] == (4.52, "ibi_fx_implied")
        assert "2025-02-01" not in rates
        assert rates["2025-03-01"] == (3.6, "ibi_ref")

        conn.execute("UPDATE fx_rates SET usd_ils = 3.2, source = 'boi' WHERE date_iso = '2025-01-10'")
        seed_local_fx_rates(conn)
        kept = conn.execute("SELECT usd_ils, source FROM fx_rates WHERE date_iso = '2025-01-10'").fetchone()
        implied = conn.execute("SELECT usd_ils, source FROM fx_rates WHERE date_iso = '2025-01-12'").fetchone()
        assert (kept["usd_ils"], kept["source"]) == (3.2, "boi")
        assert (implied["usd_ils"], implied["source"]) == (4.52, "ibi_fx_implied")

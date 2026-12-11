# AGENTS.md

Guidance for AI coding agents working in this repository.

## Commands & Environment

- **Package manager:** `uv` with Python `>=3.12`.
  - Install/sync: `uv sync`
  - Run server (`http://127.0.0.1:8000`): `uv run run.py`
  - Run tests: `uv run pytest -v`
  - Run pre-commit: `uv run pre-commit run --all-files`
- `tests/test_tracker.py` **skips** when gitignored `data/transactions_2025.xlsx` / `data/transactions_2026.xlsx` are missing. Other `tests/test_*.py` modules use in-memory workbooks.

## Architecture

- `app/db.py` — SQLite schema (`data/ibi_tracker.db`) and settings helpers.
- `app/classify.py` — Stateless IBI field parsers and Hebrew `סוג פעולה` transaction classification.
- `app/imports/` — IBI SPARK `.xlsx` → SQLite and app-managed `data/`; import from `app.imports` (`import_excel_bytes`, `sync_workspace_excel_files`).
  - **Flow:** `config` + `workbook` (kind/year) → `pipeline` (`WorkbookImport`, canonical `*_YYYY.xlsx`, `imported_files` sha skip) → `importers` (`IMPORTERS` upserts); `workspace` re-scans `data/`.
  - **Upload / re-scan:** each file yields `imported` or `failed` (partial success OK). Re-scan groups by `(kind, year)`, newest wins, normalizes names, deletes older copies plus invalid/`~$` lock files.
- `app/fx.py` — Incremental Bank of Israel (`RER_USD_ILS`) fetcher using `requests` (caches covered ranges in SQLite so days are never re-queried) with automatic failover to embedded IBI file rates.
- `app/positions.py` — `LedgerReplayState` cash/holdings reconstruction (including `הטבה` stock splits) and filtered ledger queries.
- `app/timeline.py` — Bank transfer valuation and Mark-to-Market (`portfolio_YYYY.xlsx`) + Cost-Basis fallback timelines.
- `app/drag.py` — Commissions, handling fees, debit interest, FX spread, dividend tax, capital gains tax, and `compute_dashboard`.
- `app/profit.py` — Exact additive Profit Attribution waterfall (`Sold Stocks + Open Stocks + Dividends + Credits + FX Impact - Drag == Net Profit`).
- `app/main.py` & `app/static/` — FastAPI routes and zero-dependency ES-module frontend (`app.js`, `chart.js`, `styles.css`).

## Critical IBI Accounting Invariants (Do Not Break)

1. **No commission double-counting:** `תמורה במט"ח` (US trades) and `תמורה בשקלים` (TASE trades) in `transactions_YYYY.xlsx` are **already net of `עמלת פעולה`**. Never subtract commissions again from cash balances; add `total_commission` back only when computing pre-commission gross principal.
2. **Single-leg FX conversions:** `קניה שח | B USD/ILS` (`symbol = 99028`) has `תמורה במט"ח = 0` in `transactions_YYYY.xlsx`. Its USD credit is `+כמות` (`usd_cash_delta = +abs(quantity)`). Small `$7.50`/`$15.00` conversions settle USD trade commissions—do not count them as fees.
3. **Israeli Capital Gains Tax subledger:** `הפקדה/משיכה` rows for `מס לשלם`, `מגן מס`, and `מס עתידי` (`999*`) are non-cash memos (`תמורה בשקלים = 0`), **not** bank deposits/withdrawals. Actual cash tax is `קניה שח | מס ששולם` minus `מכירה שח | זיכוי מס`, plus unpaid `מס לשלם` net of unused `מגן מס`.
4. **TASE pricing units:** `רצף` security prices (`שער ביצוע`) and `B USD/ILS` rates are quoted in **Agorot** (`0.01 ₪`), whereas US stock prices are in `$` and dividend/wire FX rates are in `₪/$`.
5. **No `usd_movements` duplication:** `usd_movements_YYYY.xlsx` is a subset of `transactions_YYYY.xlsx`; use it only for `יתרה במטבע` USD cash verification and fallback FX rates.

## Code Style

- Use modern Python 3.12+ typing (`int | None`, `list[str]`, `collections.abc.Iterator`, `typing.Self`).
- Keep modules focused (~100–350 lines), avoid speculative abstractions, and run `pytest` after every logic change.
- Before finishing a change, run `uv run pre-commit run --all-files`.

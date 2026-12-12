# AGENTS.md

Personal Israeli brokerage (IBI SPARK) tracker: FastAPI + SQLite (`app/`) and vanilla ES modules (`app/static/`), managed with `uv` (Python 3.12+).

## Commands

- Install/sync: `uv sync`
- Run dev server (`http://127.0.0.1:8000`): `uv run run.py` (`reload=False`; restart after Python edits)
- Run deterministic tests: `uv run pytest -v --ignore=tests/test_tracker.py`
- Run full suite (requires gitignored `data/*.xlsx`): `uv run pytest -v`
- Run lint, typecheck & hooks: `uv run pre-commit run --all-files`
- Shell note (Windows): default shell is PowerShell—chain commands with `;`, not `&&`.

## Project Map & Index

- `app/enums.py` — shared `StrEnum`s (`TransactionCategory`, `TransactionSubCategory`, `Currency`, `Market`, `DealStatus`, `ValuationMode`, `FxSpreadMode`, `FxSource`).
- `app/db.py`, `app/routes.py`, `app/main.py` — SQLite schema/settings (`data/ibi_tracker.db`) and FastAPI routes.
- `app/imports/` — IBI SPARK `.xlsx` parsing, canonical `data/*_YYYY.xlsx` management, SQLite upserts (`import_excel_bytes`, `sync_workspace_excel_files`).
- `app/ledger/` — IBI field parsers (`TradeRow`), Hebrew `סוג פעולה` classifier, `LedgerReplayState` holdings/cash replay, `compute_closed_deals`, and filtered ledger queries (`TransactionFilter`).
- `app/fx.py` — Incremental Bank of Israel (`RER_USD_ILS`) cache + local IBI failover.
- `app/analytics/` — Transfer valuation and timelines (`timeline.py`), broker/tax drag (`drag.py`), additive Profit Attribution waterfall (`profit.py`), and `compute_dashboard` (`dashboard.py`).
- `app/static/` — Zero-build ES-module UI (`app.js`, `format.js`, `chart.js`, `renderers/`, `styles.css`, `index.html`).
- Reference docs: [README.md](README.md) (IBI SPARK export guide).

## Critical IBI Accounting Invariants (Do Not Break)

1. **No commission double-counting:** `תמורה במט"ח` (US trades) and `תמורה בשקלים` (TASE trades) in `transactions_YYYY.xlsx` are **already net of `עמלת פעולה`**. Never subtract commissions again from cash balances; add `total_commission` back only when computing pre-commission gross principal (e.g. `app/analytics/profit.py`).
2. **Single-leg FX conversions:** `קניה שח | B USD/ILS` (`symbol = 99028`) has `תמורה במט"ח = 0`. Its USD credit is `+כמות` (`usd_cash_delta = +abs(quantity)`). Small `$7.50`/`$15.00` conversions settle USD trade commissions—do not count them as fees.
3. **Israeli Capital Gains Tax subledger:** `הפקדה/משיכה` rows for `מס לשלם`, `מגן מס`, and `מס עתידי` (`999*`) are non-cash memos (`תמורה בשקלים = 0`), **not** bank transfers. Actual cash tax is `קניה שח | מס ששולם` minus `מכירה שח | זיכוי מס`, plus unpaid `מס לשלם` net of unused `מגן מס`.
4. **TASE pricing units:** `רצף` security prices (`שער ביצוע`) and `B USD/ILS` rates are in **Agorot** (`0.01 ₪`); US stock prices are in `$`; dividend/wire FX rates are in `₪/$`.
5. **No `usd_movements` duplication:** `usd_movements_YYYY.xlsx` is a subset of `transactions_YYYY.xlsx`; use it only for `יתרה במטבע` USD cash verification and fallback FX rates.

## Domain Glossary

- `רצף` (`TASE_BUY` / `TASE_SELL`): Tel Aviv Stock Exchange trade (ILS, price in Agorot).
- `חול מטח` (`US_BUY` / `US_SELL`): US equity trade (USD, price in `$`).
- `הטבה` (`STOCK_SPLIT`): Bonus shares / stock split; changes share count without moving cash.
- `שער יציג`: Bank of Israel daily reference USD/ILS rate.
- `נומינלית מצטברת`: IBI daily portfolio Time-Weighted Return (TWR).

## Boundaries & Escalation

- **Always:** Keep modules focused (~100–350 lines), make surgical changes scoped strictly to the task, and avoid speculative abstractions, single-use wrappers, or unrequested features. Update `AGENTS.md` in the same PR if commands, packages, or invariants change.
- **Docs & comments:** Write short, direct sentences using concrete facts (inputs, units, side effects) instead of vague high-level summaries, trailing `-ing` filler, or hype words ("crucial", "seamless", "robust"). Use periods, commas, or parentheses instead of em dashes or semicolons.
- **Ask First:** Before altering SQLite columns in `app/db.py` (no migration runner exists) or changing whether P&L metrics are gross vs. net of commissions.
- **Never:** Commit `data/*.xlsx` or `data/*.db`, use `--no-verify`, suppress `ruff`/`ty` checks to silence errors, or run `sync_workspace_excel_files` against folders holding unrelated files (it deletes unrecognized files).
- **When Blocked:** If `tests/test_tracker.py` fails only on hardcoded snapshot numbers after the user updated `data/*.xlsx`, report it rather than editing personal snapshot assertions without asking.

## Done Criteria

- `uv run pre-commit run --all-files` passes with 0 modifications (`ruff`, `ty`, hooks).
- `uv run pytest -v --ignore=tests/test_tracker.py` passes (and `tests/test_tracker.py` reconciles the `profit_attribution` waterfall).
- UI changes are verified in a live browser session or API tests.

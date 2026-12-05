# IBI Brokerage Tracker

Local personal-finance dashboard (FastAPI + SQLite + vanilla ES modules) for analyzing an Israeli **IBI** brokerage account in **₪ ILS** and **$ USD**.

## Features

- **Net Bank Transfers:** Exact bank deposits minus withdrawals (`₪` bank transfers + `$` external wires).
- **Portfolio Performance & USD/ILS Overlay:** Historical portfolio value vs. net invested capital (`₪` & `$`), Time-Weighted Return (`נומינלית מצטברת`), and daily `USD/ILS` exchange-rate overlay.
- **Profit & Return Attribution:** Exact additive waterfall decomposing Overall Net Profit into:
  - Sold stocks profit, Open stocks gain, Dividends received, Referral/interest credits (`מבצע חבר מביא חבר`), `USD/ILS` currency impact, and Broker & Tax drag.
- **Broker & Tax Drag:** Commissions (`עמלות`), FX conversion spreads (vs. cached Bank of Israel `שער יציג` or manual `agorot/$` override), custody fees (`דמי טיפול`), overdraft interest (`ריבית חובה`), 25% US dividend tax, and Israeli capital gains tax (`מס ששולם` / `זיכוי מס` / `מס לשלם` / `מגן מס`).
- **Idempotent Yearly Uploads:** Drop updated yearly `.xlsx` exports into the web UI or `data/`; overlapping date ranges update cleanly without duplicating rows.

## Data Files (`data/`)

1. **`transactions_YYYY.xlsx` (`תנועות בחשבון` — Core Required):** 13-column master cash & trade ledger. Works standalone (even without `portfolio_YYYY.xlsx`, falling back to cost-basis mode).
2. **`usd_movements_YYYY.xlsx` (`תנועות במט"ח` — Optional):** 10-column USD sub-ledger used solely to verify exact penny-level `יתרה במטבע` USD cash.
3. **`portfolio_YYYY.xlsx` (`ערך החשבון` — Optional Valuation Layer):** 4-column daily mark-to-market account value and daily return `%`.

## Quick Start

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

```powershell
# Install dependencies (copy mode avoids Windows Smart App Control blocks on hardlinks)
uv sync --link-mode=copy

# Run the web dashboard at http://127.0.0.1:8000
uv run python run.py

# Synthetic tests. This is what CI runs, and it does not need data/*.xlsx.
uv run python -m pytest -m "not requires_data" -v

# Full suite. tests/test_tracker.py also checks this account's exports in data/.
# Those two files are gitignored, so the module skips when they are absent.
uv run python -m pytest -v

# Lint, format, and type-check
uv run pre-commit run --all-files
```

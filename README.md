# IBI Brokerage Tracker

[![Tests](https://github.com/Avuvos/ibi-tracker/actions/workflows/tests.yml/badge.svg)](https://github.com/Avuvos/ibi-tracker/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**See your entire IBI brokerage account clearly in one place.**
IBI's own platforms make it hard to understand aggregated performance across **₪ ILS** and **$ USD**. This local dashboard lays it out simply:

- **Net deposits vs. portfolio value:** Compare how much you deposited overall against what your portfolio is worth today.
- **Holdings, returns & dividends:** See exactly what makes up your portfolio and where your profits come from.
- **Taxes & broker fees:** Track every commission, FX spread, custody fee, and tax paid across your account.


## Preview

The screenshots below use synthetic demo data.

**Overview and Performance Timeline.** Displays net bank deposits, mark-to-market portfolio value, Time-Weighted Return (`נומינלית מצטברת`), total broker and tax drag, and the daily `USD/ILS` exchange-rate overlay.

![Dashboard overview and performance timeline](docs/images/app/dashboard-overview.png)

**Profit Attribution and Broker Drag.** Decomposes net profit into realized gains, open-position gains, dividends, promo bonuses, `USD/ILS` currency impact, commissions, FX conversion spreads, custody fees, and taxes.

![Profit attribution and broker drag](docs/images/app/profit-and-drag.png)

**Holdings, Closed Deals, and Transactions Ledger.** Reconstructs open share counts, cost basis, closed buy-and-sell deals, and a filterable ledger from yearly `transactions_YYYY.xlsx` exports.

![Holdings, closed deals, and transactions ledger](docs/images/app/holdings-and-deals.png)

## Quick Start

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

1. **Configure `.env` (for automatic SPARK sync):** copy `.env.example` to `.env` and set your IBI SPARK login (`SPARK_USERNAME` and `SPARK_PASSWORD`).
2. **Install and start the server:**
   ```
   uv sync
   uv run run.py
   ```
3. **Sync your data:** open [http://127.0.0.1:8000](http://127.0.0.1:8000) and click **Sync from SPARK**. The first sync may download Chromium (on Linux only, if the browser fails to start, run `sudo uv run playwright install-deps chromium`).

Prefer not to store credentials in `.env`? You can upload `.xlsx` files manually instead. See [Manual Excel Exports (`data/`)](#manual-excel-exports-data) below.

## Features

- **Net Bank Transfers:** Exact bank deposits minus withdrawals (`₪` bank transfers + `$` external wires).
- **Portfolio Performance & USD/ILS Overlay:** Historical portfolio value vs. net invested capital (`₪` & `$`), Time-Weighted Return (`נומינלית מצטברת`), and daily `USD/ILS` exchange-rate overlay.
- **Profit & Return Attribution:** Exact additive waterfall decomposing Overall Net Profit into:
  - Sold stocks profit, Open stocks gain, Dividends received, Referral/interest credits (`מבצע חבר מביא חבר`), `USD/ILS` currency impact, and Broker & Tax drag.
- **Broker & Tax Drag:** Commissions (`עמלות`), FX conversion spreads (vs. cached Bank of Israel `שער יציג` or manual `agorot/$` override), custody fees (`דמי טיפול`), overdraft interest (`ריבית חובה`), 25% US dividend tax, and Israeli capital gains tax (`מס ששולם` / `זיכוי מס` / `מס לשלם` / `מגן מס`).
- **Idempotent Yearly Uploads:** Drop updated yearly `.xlsx` exports into the web UI or `data/`. Overlapping date ranges update cleanly without duplicating rows.

## Manual Excel Exports (`data/`)

`data/` **is app-managed storage** (alongside `data/ibi_tracker.db`). You can upload SPARK exports with any filename; the app normalizes them to `transactions_YYYY.xlsx`, `portfolio_YYYY.xlsx`, and `usd_movements_YYYY.xlsx`, removes duplicate drops, and **deletes invalid files** (wrong schema, empty workbook, Excel lock files, and similar). Do not keep personal notes or unrelated files in `data/`, as they will be removed on re-scan.

If you prefer manual exports instead of `.env` auto-sync, download yearly `.xlsx` files from IBI SPARK as described below.

**What to get (per calendar year):**

| File | Need it? | What it does |
| --- | --- | --- |
| `transactions_YYYY.xlsx` | **Yes** | Full account ledger. Required for almost everything. |
| `portfolio_YYYY.xlsx` | **Recommended** | Daily account value. Needed for the top chart, TWR, and unrealized gains. |
| `usd_movements_YYYY.xlsx` | Optional | Exact USD cash only. Does not replace `transactions`. |

**Where in SPARK:** log in at [sparkibi.ordernet.co.il](https://sparkibi.ordernet.co.il/#/auth). For each file, open **החשבון שלי**, export **יצוא לאקסל** for one **calendar year** (SPARK’s default filename is fine).

| Save as | Go to | Choose |
| --- | --- | --- |
| `transactions_YYYY.xlsx` | **החשבון שלי → תנועות** | Tab **תנועות**, filter **שנה** (use **הכל** for all actions) |
| `usd_movements_YYYY.xlsx` | **החשבון שלי → תנועות** | Tab **דוח תנועות מט"ח** (next to **תנועות**) |
| `portfolio_YYYY.xlsx` | **החשבון שלי → תשואות** | Tab **תשואות** (not **גרף תשואות**), **תקופה: יומית**, pick **שנה** |

![תנועות and דוח תנועות מט"ח](docs/images/ibi-exports/spark-transactions-and-usd-movements.png)

![תשואות יומית](docs/images/ibi-exports/spark-portfolio-returns.png)

**Load into the app:** upload in the UI (per-file summary: type, year, saved name, and any errors), or copy exports into `data/` and click **Re-scan data/**. Re-uploading the same year updates that date range only (`data/*.xlsx` is gitignored).

**Wrong export?** The app matches Hebrew headers: transactions = 13 columns (incl. `יתרה שקלית`), USD report = 10 columns (incl. `יתרה במטבע`), portfolio = `תאריך`, `ערך החשבון`, `נומינלית`, `הפקדה/משיכה`. USD/ILS rates come from the Bank of Israel automatically (no file).

## Tests and lint

```
uv run pytest -v
uv run pre-commit run --all-files
```

## Privacy & Disclaimer

- **Local-only by design:** Binds to `127.0.0.1` without authentication. Do not expose this server on a LAN or public internet.
- **Data handling:** Uploaded `.xlsx` files and `ibi_tracker.db` stay local under `data/`. Outbound network requests are limited to daily `USD/ILS` reference rates from the Bank of Israel (`app/fx.py`) and, if you click **Sync from SPARK** with `.env` credentials, read-only sync against `auth.ibi.co.il` and `sparkibi.ordernet.co.il`.
- **Unofficial tool:** Not affiliated with IBI Investment House or Ordernet. Trademarks belong to their respective owners.

## License

[MIT](LICENSE). Calculations are for personal portfolio tracking only and do not constitute financial or tax advice.

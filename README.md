# IBI Brokerage Tracker

Local personal-finance dashboard (FastAPI + SQLite + vanilla ES modules) for analyzing an Israeli **IBI** brokerage account in **₪ ILS** and **$ USD**.

## Features

- **Net Bank Transfers:** Exact bank deposits minus withdrawals (`₪` bank transfers + `$` external wires).
- **Portfolio Performance & USD/ILS Overlay:** Historical portfolio value vs. net invested capital (`₪` & `$`), Time-Weighted Return (`נומינלית מצטברת`), and daily `USD/ILS` exchange-rate overlay.
- **Profit & Return Attribution:** Exact additive waterfall decomposing Overall Net Profit into:
  - Sold stocks profit, Open stocks gain, Dividends received, Referral/interest credits (`מבצע חבר מביא חבר`), `USD/ILS` currency impact, and Broker & Tax drag.
- **Broker & Tax Drag:** Commissions (`עמלות`), FX conversion spreads (vs. cached Bank of Israel `שער יציג` or manual `agorot/$` override), custody fees (`דמי טיפול`), overdraft interest (`ריבית חובה`), 25% US dividend tax, and Israeli capital gains tax (`מס ששולם` / `זיכוי מס` / `מס לשלם` / `מגן מס`).
- **Idempotent Yearly Uploads:** Drop updated yearly `.xlsx` exports into the web UI or `data/`. Overlapping date ranges update cleanly without duplicating rows.

## Data Files (`data/`)

All inputs are yearly **Excel (`.xlsx`) exports** from your **IBI** brokerage account. Drop them into the dashboard upload panel or copy them into `data/` and click **Re-scan data/**. Imports are **idempotent**: re-uploading the same year replaces only the overlapping date window (no duplicate rows).

Personal exports are **gitignored** (`data/*.xlsx`). The app auto-imports any new workbook on startup.

### Where to download each file (IBI SPARK)

Log in at **[sparkibi.ordernet.co.il](https://sparkibi.ordernet.co.il/#/auth)** (IBI SPARK), or use the link from [IBI’s SPARK page](https://www.ibi.co.il/solutions/trading/trading-platforms/spark/). Open **החשבון שלי** (My Account) and follow the paths below.

Export each report to **Excel** for the [year you are tracking](#yearly-export-tips). Look for **יצוא לאקסל**, often via a **≡** menu or button at the **top-left** of the report. [IBI’s short SPARK guide (PDF)](https://www.ibi.co.il/wp-content/uploads/2021/05/%D7%9E%D7%93%D7%A8%D7%99%D7%9A-%D7%9C%D7%A1%D7%A4%D7%90%D7%A8%D7%A7.pdf) shows the same flow.

If IBI renames a menu item, check the **column headers** in the next subsection. The importer only accepts the three schemas listed there.

| Save as | SPARK path | Tab / report in SPARK |
| --- | --- | --- |
| `transactions_YYYY.xlsx` | **החשבון שלי → תנועות** | **תנועות** (main ledger, filter by **שנה** / תקופה) |
| `usd_movements_YYYY.xlsx` | **החשבון שלי → תנועות** | **דוח תנועות מט"ח** (same screen, adjacent tab) |
| `portfolio_YYYY.xlsx` | **החשבון שלי → תשואות** | **תשואות** (not **גרף תשואות**). **תקופה: יומית** and pick a **שנה**. |

#### Ledger exports: `transactions` + `usd_movements` (same screen)

**`transactions_YYYY.xlsx` is required.** It is the master **תנועות בחשבון** ledger: trades, deposits, fees, taxes, FX, and dividends. Almost every dashboard feature needs it.

Go to **החשבון שלי → תנועות**, choose the **תנועות** tab, pick the **year** (and action filter **הכל** if you want the full ledger), then export to Excel → save as `transactions_YYYY.xlsx`.

**`usd_movements_YYYY.xlsx` is optional.** On that **same** תנועות page, open the tab **דוח תנועות מט"ח** next to **תנועות**, use the same year filter, and export to `usd_movements_YYYY.xlsx`. It helps with exact USD cash (`יתרה במטבע`). It does **not** replace the main transactions file.

![SPARK: תנועות and דוח תנועות מט"ח tabs with year filter](docs/ibi-exports/spark-transactions-and-usd-movements.png)

#### Daily account value: `portfolio`

**`portfolio_YYYY.xlsx` is strongly recommended** for the top timeline chart, headline net profit vs. deposits, time-weighted return (`נומינלית`), and **open-stock** gain in the profit waterfall. Each row is one **trading day** with IBI’s mark-to-market **ערך החשבון** (total account value in ₪), daily **נומינלית** return %, and **הפקדה/משיכה** on flow days.

Go to **החשבון שלי → תשואות**, open the **תשואות** tab (the table, not **גרף תשואות**), set **תקופה** to **יומית**, pick the **שנה** you want, then export to Excel as `portfolio_YYYY.xlsx`.

![SPARK: תשואות tab, daily period and year, ערך החשבון columns](docs/ibi-exports/spark-portfolio-returns.png)

**Not from a file:** daily **USD/ILS** rates for charts and FX-spread math are fetched from the **[Bank of Israel](https://www.boi.org.il/)** representative rate (`RER_USD_ILS`), cached in SQLite, with fallback to rates implied by your IBI exports when BoI is unreachable. Use **Force Refresh BoI FX** in the upload panel to refresh.

#### Recognizing the correct workbook (column headers)

The app detects file type **only** from Hebrew column headers (after trimming spaces):

1. **`transactions_YYYY.xlsx`**: **13 columns**, including `מס' נייר / סימבול`, `תמורה בשקלים`, `יתרה שקלית`, `אומדן מס רווחי הון`.
2. **`usd_movements_YYYY.xlsx`**: **10 columns**, including `סימבול` (not `מס' נייר / סימבול`), `שער מחיר`, and **`יתרה במטבע`**. Rows here already appear in `transactions_YYYY.xlsx`. Do **not** use this file as a second cash ledger for profit math.
3. **`portfolio_YYYY.xlsx`**: **4 columns:** `תאריך`, `ערך החשבון`, `נומינלית`, `הפקדה/משיכה`.

Rename downloads to `transactions_2025.xlsx`, `portfolio_2025.xlsx`, `usd_movements_2025.xlsx`, etc. (`YYYY` = dominant calendar year in the file). Multi-year slices get merged into the matching yearly canonical name when you upload through the UI.

#### Yearly export tips

- Export **one calendar year at a time** (e.g. `01/01/2025`–`31/12/2025`) for each report type you use. For the first year of the account, start from **account opening** through `31/12`.
- Re-export and re-upload after IBI posts **late corrections** (tax settlements, dividend adjustments, split accounting).
- `transactions` rows in the Excel file are usually **newest-first**. The importer replays them in chronological order automatically.

### What each file powers (priority)

What each dashboard section needs. **Minimum** is enough to run. **Best** adds the optional export.

| Priority | Dashboard area | Minimum | Best |
| --- | --- | --- | --- |
| **1. Core** | **Portfolio timeline chart** (top): value vs. net invested, ₪/$ toggle, USD/ILS overlay | `transactions_YYYY` (cost-basis from the ledger, not daily market prices) | `portfolio_YYYY` (daily mark-to-market, matches deposits cleanly) |
| **1. Core** | **KPI: Net bank transfers** (₪ bank + $ wires) | `transactions_YYYY` | `portfolio_YYYY` (better **USD wire → ₪** on deposit days via `הפקדה/משיכה`) |
| **2. Performance** | **Net profit** and **profit attribution** | `transactions_YYYY` | `portfolio_YYYY` (unrealized open-stock gain. Without portfolio, unrealized stays **0**) |
| **2. Performance** | **Time-weighted return** (`נומינלית מצטברת`) | (none) | `portfolio_YYYY` |
| **3. Costs & tax** | **Broker drag** (fees, FX spread, taxes) | `transactions_YYYY` | BoI FX cache (automatic). Optional manual agorot/$ in the UI. |
| **4. Detail** | **Holdings** and **transactions ledger** | `transactions_YYYY` | `usd_movements_YYYY` for exact USD cash (`יתרה במטבע`) |

**Start with** at least one **`transactions_YYYY.xlsx`**. Add **`portfolio_YYYY.xlsx`** for the same years if you want the daily chart and full profit breakdown. **`usd_movements_YYYY.xlsx`** is optional unless you care about penny-level USD cash.

### File reference (short)

1. **`transactions_YYYY.xlsx`** (`תנועות בחשבון`, **required**): Master ledger. Runs the app in cost-basis mode without portfolio.
2. **`portfolio_YYYY.xlsx`** (`ערך החשבון`, **recommended**): Daily account value and `נומינלית`. Unlocks MTM chart and unrealized gains.
3. **`usd_movements_YYYY.xlsx`** (`תנועות במט"ח`, **optional**): USD sub-ledger and `יתרה במטבע` verification.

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

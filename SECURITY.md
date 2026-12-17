# Security Policy

## Scope & Design

**IBI Brokerage Tracker** is a single-user local web application built to run on `127.0.0.1` only.

- **No authentication:** Anyone who can reach the HTTP server can read your ledger and upload or replace `.xlsx` files. Do not bind it to `0.0.0.0` or expose it to a LAN or the public internet without adding authentication and TLS in front of it.
- **Local storage:** Uploaded `.xlsx` exports and `data/ibi_tracker.db` remain on your local disk.
- **Credentials:** Optional `SPARK_USERNAME` and `SPARK_PASSWORD` live only in repo-root `.env` (gitignored), are never stored in SQLite, and are never returned by API responses or rendered in the UI.
- **Outbound network:** Daily `USD/ILS` reference rates are fetched from the Bank of Israel (`app/fx.py`). When **Sync from SPARK** is triggered, read-only requests are sent to `auth.ibi.co.il` and `sparkibi.ordernet.co.il` (`app/spark_sync/`).

## Reporting a Vulnerability

If you discover a security issue, please report it privately via [GitHub Security Advisories](https://github.com/Avuvos/ibi-tracker/security/advisories/new) or open an issue if it is non-sensitive.

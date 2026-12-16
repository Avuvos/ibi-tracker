# Security Policy

## Scope & Design

**IBI Brokerage Tracker** is a single-user local web application built to run on `127.0.0.1` only.

- **No authentication:** Anyone who can reach the HTTP server can read your ledger and upload or replace `.xlsx` files. Do not bind it to `0.0.0.0` or expose it to a LAN or the public internet without adding authentication and TLS in front of it.
- **Local storage:** Uploaded `.xlsx` exports and `data/ibi_tracker.db` remain on your local disk.
- **Outbound network:** The only outbound request is fetching daily `USD/ILS` reference rates from the Bank of Israel (`app/fx.py`).

## Reporting a Vulnerability

If you discover a security issue, please report it privately via [GitHub Security Advisories](https://github.com/Avuvos/ibi-tracker/security/advisories/new) or open an issue if it is non-sensitive.

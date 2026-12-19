"""Read-only IBI SPARK Auth0 login and Ordernet JSON client."""

import json
import re
import subprocess
import sys
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self

import requests

if TYPE_CHECKING:
    from playwright.sync_api import Response

SPARK_BASE = "https://sparkibi.ordernet.co.il"
CACHE_DIR = Path.home() / ".cache" / "ibi-tracker-spark"
ALLOWED_GET_PATHS = frozenset(
    {
        "DataProvider/GetStaticData",
        "Account/GetNewAccountTransactions",
        "Account/GetNewAccountDollarTransactions",
        "Account/GetAccountDailyYields",
    }
)
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Accept-Language": "he",
}
SPARK_AUTH_ENTRY_GOTO_MS = 90_000
SPARK_AUTH0_REDIRECT_MS = 60_000
SPARK_POST_LOGIN_REDIRECT_MS = 40_000
SPARK_TOKEN_POLL_MS = 500
SPARK_TOKEN_POLL_MAX_TICKS = 80
SPARK_HTML_TIMEOUT_S = 40
SPARK_JS_TIMEOUT_S = 90
SPARK_API_TIMEOUT_S = 60


class SparkError(RuntimeError):
    """SPARK sync error mapped to an HTTP status code."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        """Store message and HTTP status code."""
        super().__init__(message)
        self.status_code = status_code


def _launch_and_login(username: str, password: str) -> str:
    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    token: str | None = None

    def catch_auth0(resp: "Response") -> None:
        nonlocal token
        if "/api/Auth/AuthenticateAuth0" in resp.url and resp.request.method == "POST":
            with suppress(ValueError, TypeError):
                body = resp.json()
                if body.get("a") in ("Success", "PasswordExpiredGrace") and body.get("l"):
                    token = str(body["l"])

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.on("response", catch_auth0)
            page.goto(f"{SPARK_BASE}/#/auth", timeout=SPARK_AUTH_ENTRY_GOTO_MS)
            page.wait_for_url(re.compile(r"https://auth\.ibi\.co\.il/"), timeout=SPARK_AUTH0_REDIRECT_MS)
            page.locator("#username").fill(username)
            page.locator('input[type="password"]').fill(password)
            page.get_by_role("button", name="Login").click()
            page.wait_for_url(re.compile(rf"^{re.escape(SPARK_BASE)}/"), timeout=SPARK_POST_LOGIN_REDIRECT_MS)
            for _ in range(SPARK_TOKEN_POLL_MAX_TICKS):
                if token:
                    break
                page.wait_for_timeout(SPARK_TOKEN_POLL_MS)
        finally:
            browser.close()

    if not token:
        raise SparkError("Auth0 login finished without an Ordernet bearer token.")
    return token


def login_ibi(username: str, password: str) -> str:
    """Log into IBI Auth0 via headless Chromium and return the Ordernet bearer token."""
    try:
        return _launch_and_login(username, password)
    except SparkError:
        raise
    except Exception as exc:
        text = str(exc)
        if "Executable doesn't exist" in text:
            try:
                subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
            except subprocess.CalledProcessError as install_exc:
                raise SparkError("Could not install Chromium. Run: uv run playwright install chromium", status_code=503) from install_exc
            return _launch_and_login(username, password)
        if "shared libraries" in text.lower() or "libnspr" in text.lower():
            raise SparkError("Linux: run sudo uv run playwright install-deps chromium, then retry.", status_code=503) from exc
        if "Timeout" in type(exc).__name__:
            raise SparkError("SPARK login timed out. Check SPARK_USERNAME and SPARK_PASSWORD in .env.") from exc
        raise SparkError(f"SPARK login failed: {exc}") from exc


def fetch_type_maps(session: requests.Session) -> dict[str, dict[str, str]]:
    """Fetch and cache Ordernet field-decoding maps from app.min.js."""
    html = session.get(SPARK_BASE, headers={**REQUEST_HEADERS, "Accept": "text/html,*/*"}, timeout=SPARK_HTML_TIMEOUT_S).text
    ver_match = re.search(r"app\.min\.js\?v=[0-9_]+", html)
    ver = ver_match.group(0) if ver_match else "app.min.js"
    cache = CACHE_DIR / f"types-ibi-{ver.split('=')[-1]}.json"
    if cache.is_file():
        return json.loads(cache.read_text(encoding="utf-8"))

    js = session.get(f"{SPARK_BASE}/{ver}", headers={**REQUEST_HEADERS, "Accept": "*/*"}, timeout=SPARK_JS_TIMEOUT_S).text
    maps = {name: dict(re.findall(r'(\w+):"([^"]+)"', body)) for name, body in re.findall(r"types\.([A-Za-z0-9_]+)=function\(\)\{this\.__map__=\{(.*?)\}", js)}
    if len(maps) < 50:  # noqa: PLR2004
        raise SparkError(f"Type-map extraction failed ({len(maps)} maps).")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(maps, ensure_ascii=False), encoding="utf-8")
    return maps


def decode_payload(obj: object, maps: dict[str, dict[str, str]]) -> object:
    """Recursively expand compressed Ordernet keys using extracted type maps."""
    if isinstance(obj, list):
        return [decode_payload(item, maps) for item in obj]
    if not isinstance(obj, dict):
        return obj
    fields = maps.get(str(obj.get("_t")), {})
    return {fields.get(k, k): decode_payload(v, maps) for k, v in obj.items() if k != "_t"}


@dataclass(frozen=True, slots=True)
class SparkSession:
    """Authenticated read-only Ordernet API session."""

    session: requests.Session
    token: str
    maps: dict[str, dict[str, str]]
    account_key: str

    @classmethod
    def connect(cls, username: str, password: str) -> Self:
        """Authenticate via Auth0, load type maps, and resolve the primary account key."""
        token = login_ibi(username, password)
        session = requests.Session()
        maps = fetch_type_maps(session)
        static = cls(session, token, maps, "").get_json("DataProvider/GetStaticData")
        acc_blk = next((item for item in (static if isinstance(static, list) else []) if isinstance(item, dict) and item.get("b") == "ACC"), {})
        accounts = [item.get("_k") for item in acc_blk.get("a", []) if isinstance(item, dict) and item.get("_k")]
        if not accounts:
            raise SparkError("No SPARK brokerage account found on this login.")
        return cls(session, token, maps, str(accounts[0]))

    def get_json(self, path: str, **params: str | int) -> object:
        """Execute an allowlisted read-only GET call against Ordernet."""
        if path not in ALLOWED_GET_PATHS:
            raise ValueError(f"Disallowed SPARK GET path: {path}")
        resp = self.session.get(
            f"{SPARK_BASE}/api/{path}",
            params=params,
            headers={**REQUEST_HEADERS, "Referer": f"{SPARK_BASE}/", "Authorization": f"Bearer {self.token}"},
            timeout=SPARK_API_TIMEOUT_S,
        )
        resp.raise_for_status()
        return resp.json()

    def fetch_rows(self, path: str, **params: str | int) -> list[dict[str, Any]]:
        """Fetch an Ordernet endpoint for this account and return decoded row dicts."""
        decoded = decode_payload(self.get_json(path, accountKey=self.account_key, **params), self.maps)
        if not isinstance(decoded, list):
            raise SparkError(f"Unexpected non-list response from SPARK endpoint {path}.")
        return [row for row in decoded if isinstance(row, dict)]

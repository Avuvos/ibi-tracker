"""FastAPI route handlers for the IBI dashboard API."""

from pathlib import Path
from typing import Any

import requests
from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.analytics import compute_dashboard
from app.db import get_conn, update_settings
from app.enums import FxSource, FxSpreadMode
from app.fx import ensure_fx_rates
from app.imports import import_excel_bytes, sync_workspace_excel_files
from app.ledger import TransactionFilter, count_hidden_memos, query_transactions
from app.spark_sync import SparkError, sync_spark_to_workspace

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_FX_MANUAL_AGOROT = 50

router = APIRouter()


class SettingsUpdate(BaseModel):
    """Partial update for FX spread mode and the manual agorot override."""

    fx_spread_mode: str | None = None
    fx_manual_agorot: float | None = None


def _db_path(request: Request) -> Path:
    return request.app.state.db_path


def _data_dir(request: Request) -> Path:
    return request.app.state.data_dir


@router.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    """Serve the single-page dashboard HTML."""
    return FileResponse(str(STATIC_DIR / "index.html"))


@router.get("/api/dashboard")
def get_dashboard(request: Request, year: int | None = Query(default=None)) -> dict[str, Any]:
    """Return full dashboard analytics scoped to one year or all time."""
    with get_conn(_db_path(request)) as conn:
        return compute_dashboard(conn, year=year)


@router.get("/api/transactions")
def get_transactions(
    request: Request,
    year: int | None = Query(default=None),
    category: str | None = Query(default=None),
    currency: str | None = Query(default=None),
    search: str | None = Query(default=None),
    include_memos: bool = Query(default=False),
) -> dict[str, Any]:
    """Return filtered ledger transactions and hidden tax-memo count."""
    with get_conn(_db_path(request)) as conn:
        filters = TransactionFilter(year=year, category=category, currency=currency, search=search, include_memos=include_memos)
        rows = query_transactions(conn, filters)
        memo_count = count_hidden_memos(conn, year=year)
        return {"count": len(rows), "hidden_memo_count": memo_count, "transactions": rows}


@router.post("/api/upload")
async def upload_excel_files(request: Request, files: list[UploadFile] = File(...)) -> dict[str, Any]:
    """Parse and upsert uploaded IBI .xlsx exports into SQLite and data/."""
    if not files:
        raise HTTPException(status_code=400, detail="No files provided.")

    imported: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    with get_conn(_db_path(request)) as conn:
        for uf in files:
            fname = uf.filename or "upload.xlsx"
            if not fname.lower().endswith((".xlsx", ".xls")):
                failed.append({"original_filename": fname, "reason": "Unsupported file type. Please upload an .xlsx export."})
                continue
            try:
                imported.append(import_excel_bytes(conn, fname, await uf.read(), save_canonical=True, canonical_dir=_data_dir(request)))
            except ValueError as exc:
                failed.append({"original_filename": fname, "reason": str(exc)})
        fx_status = ensure_fx_rates(conn)

    return {"status": "ok", "imported": imported, "failed": failed, "fx_sync": fx_status}


@router.post("/api/resync")
def resync_workspace(request: Request) -> dict[str, Any]:
    """Scan data/ for new or updated Excel files and refresh FX rates."""
    with get_conn(_db_path(request)) as conn:
        scan = sync_workspace_excel_files(conn, _data_dir(request))
        return {"status": "ok", "synced": scan["imported"], "failed": scan["failed"], "fx_sync": ensure_fx_rates(conn)}


@router.post("/api/spark/sync")
def sync_spark_endpoint(request: Request, year: int | None = Query(default=None)) -> dict[str, Any]:
    """Fetch missing/current years from IBI SPARK, write canonical .xlsx files, and re-import."""
    try:
        with get_conn(_db_path(request)) as conn:
            return sync_spark_to_workspace(conn, _data_dir(request), year=year)
    except SparkError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"SPARK API request failed: {exc}") from exc


@router.post("/api/sync-boi")
def sync_boi_endpoint(request: Request) -> dict[str, Any]:
    """Force refresh Bank of Israel USD/ILS rates and activate BoI spread mode."""
    with get_conn(_db_path(request)) as conn:
        fx_res = ensure_fx_rates(conn, force_refresh=True)
        if fx_res["status"] == FxSource.LOCAL_IBI_FILES or fx_res["status"] == "local_failover":
            raise HTTPException(status_code=502, detail="Bank of Israel API unreachable; using local IBI failover rates.")
        update_settings(conn, {"fx_spread_mode": FxSpreadMode.BOI})
        return {"status": "ok", "fx_sync": fx_res}


@router.put("/api/settings")
def put_settings(request: Request, payload: SettingsUpdate) -> dict[str, Any]:
    """Validate and persist FX spread mode or manual agorot override."""
    updates: dict[str, str] = {}
    if payload.fx_spread_mode is not None:
        if payload.fx_spread_mode not in (FxSpreadMode.BOI, FxSpreadMode.MANUAL):
            raise HTTPException(status_code=400, detail="fx_spread_mode must be 'boi' or 'manual'.")
        updates["fx_spread_mode"] = payload.fx_spread_mode
    if payload.fx_manual_agorot is not None:
        if not (0 <= payload.fx_manual_agorot <= MAX_FX_MANUAL_AGOROT):
            raise HTTPException(status_code=400, detail=f"fx_manual_agorot must be between 0 and {MAX_FX_MANUAL_AGOROT}.")
        updates["fx_manual_agorot"] = str(payload.fx_manual_agorot)

    with get_conn(_db_path(request)) as conn:
        if updates.get("fx_spread_mode") == FxSpreadMode.BOI:
            ensure_fx_rates(conn)
        return {"status": "ok", "settings": update_settings(conn, updates)}

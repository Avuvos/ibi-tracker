"""FastAPI routes for the local IBI dashboard."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.db import DATA_DIR, DEFAULT_DB_PATH, get_conn, init_db, update_settings
from app.drag import compute_dashboard
from app.enums import FxSpreadMode, TransactionCategory
from app.fx import ensure_fx_rates
from app.imports import import_excel_bytes, sync_workspace_excel_files
from app.positions import query_transactions

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_FX_MANUAL_AGOROT = 50


class SettingsUpdate(BaseModel):
    """Partial update for FX spread mode and the manual agorot override."""

    fx_spread_mode: str | None = None
    fx_manual_agorot: float | None = None


def create_app(
    db_path: Path = DEFAULT_DB_PATH,
    data_dir: Path = DATA_DIR,
    auto_sync_on_startup: bool = True,
) -> FastAPI:
    """Build the FastAPI app bound to a database and data directory."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        init_db(db_path)
        if auto_sync_on_startup:
            with get_conn(db_path) as conn:
                sync_workspace_excel_files(conn, data_dir)
                ensure_fx_rates(conn)
        yield

    app = FastAPI(title="IBI Brokerage Tracker", version="0.3.0", lifespan=lifespan)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(str(STATIC_DIR / "index.html"))

    @app.get("/api/dashboard")
    def get_dashboard(year: int | None = Query(default=None)) -> dict[str, Any]:
        with get_conn(db_path) as conn:
            return compute_dashboard(conn, year=year)

    @app.get("/api/transactions")
    def get_transactions(
        year: int | None = Query(default=None),
        category: str | None = Query(default=None),
        currency: str | None = Query(default=None),
        search: str | None = Query(default=None),
        include_memos: bool = Query(default=False),
    ) -> dict[str, Any]:
        with get_conn(db_path) as conn:
            rows = query_transactions(conn, year=year, category=category, currency=currency, search=search, include_memos=include_memos)
            memo_count = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM transactions WHERE is_non_cash_memo = 1 AND category != '{TransactionCategory.STOCK_SPLIT}'" + (" AND year = ?" if year is not None else ""),
                (year,) if year is not None else (),
            ).fetchone()["cnt"]
            return {"count": len(rows), "hidden_memo_count": memo_count, "transactions": rows}

    @app.post("/api/upload")
    async def upload_excel_files(files: list[UploadFile] = File(...)) -> dict[str, Any]:
        if not files:
            raise HTTPException(status_code=400, detail="No files provided.")

        imported: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []
        with get_conn(db_path) as conn:
            for uf in files:
                fname = uf.filename or "upload.xlsx"
                if not fname.lower().endswith((".xlsx", ".xls")):
                    failed.append({"original_filename": fname, "reason": "Unsupported file type. Please upload an .xlsx export."})
                    continue
                try:
                    imported.append(import_excel_bytes(conn, fname, await uf.read(), save_canonical=True, canonical_dir=data_dir))
                except ValueError as exc:
                    failed.append({"original_filename": fname, "reason": str(exc)})
            fx_status = ensure_fx_rates(conn)

        return {"status": "ok", "imported": imported, "failed": failed, "fx_sync": fx_status}

    @app.post("/api/resync")
    def resync_workspace() -> dict[str, Any]:
        with get_conn(db_path) as conn:
            scan = sync_workspace_excel_files(conn, data_dir)
            return {
                "status": "ok",
                "synced": scan["imported"],
                "failed": scan["failed"],
                "fx_sync": ensure_fx_rates(conn),
            }

    @app.post("/api/sync-boi")
    def sync_boi_endpoint() -> dict[str, Any]:
        with get_conn(db_path) as conn:
            fx_res = ensure_fx_rates(conn, force_refresh=True)
            if fx_res["status"] == "local_failover":
                raise HTTPException(status_code=502, detail="Bank of Israel API unreachable; using local IBI failover rates.")
            update_settings(conn, {"fx_spread_mode": FxSpreadMode.BOI})
            return {"status": "ok", "fx_sync": fx_res}

    @app.put("/api/settings")
    def put_settings(payload: SettingsUpdate) -> dict[str, Any]:
        updates: dict[str, str] = {}
        if payload.fx_spread_mode is not None:
            if payload.fx_spread_mode not in (FxSpreadMode.BOI, FxSpreadMode.MANUAL):
                raise HTTPException(status_code=400, detail="fx_spread_mode must be 'boi' or 'manual'.")
            updates["fx_spread_mode"] = payload.fx_spread_mode
        if payload.fx_manual_agorot is not None:
            if not (0 <= payload.fx_manual_agorot <= MAX_FX_MANUAL_AGOROT):
                raise HTTPException(status_code=400, detail=f"fx_manual_agorot must be between 0 and {MAX_FX_MANUAL_AGOROT}.")
            updates["fx_manual_agorot"] = str(payload.fx_manual_agorot)

        with get_conn(db_path) as conn:
            if updates.get("fx_spread_mode") == FxSpreadMode.BOI:
                ensure_fx_rates(conn)
            return {"status": "ok", "settings": update_settings(conn, updates)}

    return app


app = create_app()

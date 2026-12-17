"""FastAPI application factory for the local IBI dashboard."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.db import DATA_DIR, DEFAULT_DB_PATH, get_conn, init_db
from app.fx import ensure_fx_rates
from app.imports import sync_workspace_excel_files
from app.routes import STATIC_DIR, router


def create_app(
    db_path: Path = DEFAULT_DB_PATH,
    data_dir: Path = DATA_DIR,
    auto_sync_on_startup: bool = True,
) -> FastAPI:
    """Build the FastAPI app bound to a SQLite database and data directory."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
        load_dotenv(Path(__file__).resolve().parent.parent / ".env")
        init_db(db_path)
        if auto_sync_on_startup:
            with get_conn(db_path) as conn:
                sync_workspace_excel_files(conn, data_dir)
                ensure_fx_rates(conn)
        yield

    app = FastAPI(title="IBI Brokerage Tracker", version="0.3.0", lifespan=lifespan)
    app.state.db_path = db_path
    app.state.data_dir = data_dir

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(router)
    return app


app = create_app()

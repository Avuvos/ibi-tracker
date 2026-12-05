"""Temp databases so tests never open the user's ledger."""

from pathlib import Path

import pytest

from app.db import init_db


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Fresh SQLite file with the application schema."""
    path = tmp_path / "ibi.db"
    init_db(path)
    return path

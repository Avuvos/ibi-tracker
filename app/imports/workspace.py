"""Scan and normalize .xlsx files in data/."""

import hashlib
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any

from app.db import DATA_DIR
from app.imports.config import IbiExportKind  # noqa: TC001 — enum values used as group keys at runtime
from app.imports.importers import import_excel_bytes
from app.imports.workbook import detect_file_kind, export_year, load_ibi_dataframe


def _purge_invalid_data_file(path: Path, failed: list[dict[str, str]], reason: str) -> None:
    failed.append({"original_filename": path.name, "reason": reason})
    path.unlink(missing_ok=True)


def sync_workspace_excel_files(conn: sqlite3.Connection, directory: Path = DATA_DIR) -> dict[str, list[dict[str, str]]]:
    """Import dropped .xlsx files, keep the latest per kind/year, and normalize names in data/."""
    imported: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    if not directory.exists():
        return {"imported": imported, "failed": failed}

    known_sha = {r["sha256"] for r in conn.execute("SELECT sha256 FROM imported_files").fetchall()}
    groups: dict[tuple[IbiExportKind, int], list[tuple[Path, bytes, str, str]]] = defaultdict(list)

    for path in sorted(directory.glob("*.xlsx")):
        if path.name.startswith("~$"):
            path.unlink(missing_ok=True)
            continue
        content = path.read_bytes()
        try:
            df = load_ibi_dataframe(content)
            file_kind = detect_file_kind(set(df.columns))
            export_yr, _, max_date = export_year(df, file_kind)
        except ValueError as exc:
            _purge_invalid_data_file(path, failed, str(exc))
            continue
        sha = hashlib.sha256(content).hexdigest()
        groups[(file_kind, export_yr)].append((path, content, sha, max_date))

    for (file_kind, year), items in groups.items():
        items.sort(key=lambda item: (item[3], item[0].stat().st_mtime))
        winner_path, winner_content, winner_sha, _ = items[-1]
        canonical_name = f"{file_kind}_{year}.xlsx"
        try:
            if winner_sha not in known_sha:
                imported.append(import_excel_bytes(conn, winner_path.name, winner_content, save_canonical=True, canonical_dir=directory))
                known_sha.add(winner_sha)
            for path, *_ in items:
                if path.name != canonical_name:
                    path.unlink(missing_ok=True)
        except ValueError as exc:
            _purge_invalid_data_file(winner_path, failed, str(exc))

    return {"imported": imported, "failed": failed}
